"""
Local ONNX & Pluggable Semantic Embedding Engine
═══════════════════════════════════════════════
Replaces the lexical CRC32 HashingEmbedder with local CPU ONNX semantic embeddings
compatible with the existing 384-d INT8 SQLite vector index.

Zero hardcoding:
- Reads model path, dimension, pooling strategy ("mean" or "cls"), L2 normalization,
  and asymmetric prefixes (e.g. E5 "query: " / "passage: ") from EmbedderSpec / embedder.json.
- Requires only `onnxruntime`, `tokenizers`, and `numpy` (no PyTorch or Transformers bloat).
- Degrades cleanly to HashingEmbedder only if model files are absent and fallback_to_hash=True.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
import zlib
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable

import numpy as np

from brain.cognitive.core.config import EmbedderSpec
from brain.cognitive.utils import unit_vec

logger = logging.getLogger("AYU.Cognitive.Memory.Embedder")

EmbedMode = Literal["query", "passage"]


@runtime_checkable
class EmbedderProtocol(Protocol):
    dim: int
    model_version: str

    def embed(self, text: str, *, mode: EmbedMode = "passage") -> np.ndarray: ...

    def embed_batch(
        self, texts: Sequence[str], *, mode: EmbedMode = "passage"
    ) -> np.ndarray: ...


class HashingEmbedder:
    """Fast deterministic CRC32 lexical hashing embedder (fallback / unit tests)."""

    def __init__(self, dim: int = 384):
        self.dim = int(dim)
        self.model_version = f"hashing-stub-{self.dim}"

    def embed(self, text: str, *, mode: EmbedMode = "passage") -> np.ndarray:
        v = np.zeros(self.dim, np.float32)
        t = (
            (text or "")
            .replace("\u2019", "'")
            .replace("\u2018", "'")
            .replace("\u201c", '"')
            .replace("\u201d", '"')
            .lower()
            .strip()
        )
        feats = re.findall(r"\w+", t) + [t[i : i + 3] for i in range(max(0, len(t) - 2))]
        for f in feats:
            h = zlib.crc32(f.encode("utf-8"))
            v[h % self.dim] += 1.0 if (h >> 16) & 1 else -1.0
        return unit_vec(v)

    def embed_batch(
        self, texts: Sequence[str], *, mode: EmbedMode = "passage"
    ) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        return np.stack([self.embed(t, mode=mode) for t in texts]).astype(np.float32)


class OnnxTextEmbedder:
    """
    Zero-hardcoding local ONNX Runtime text embedder using Hugging Face `tokenizers`.
    Driven completely by `EmbedderSpec` / sidecar `embedder.json`.
    """

    def __init__(self, spec: EmbedderSpec):
        if not spec.model_dir:
            raise ValueError("OnnxTextEmbedder requires spec.model_dir")

        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.spec = spec
        mdir = Path(spec.model_dir).expanduser().resolve()
        model_path = mdir / spec.model_file
        tok_path = mdir / spec.tokenizer_file
        if not model_path.is_file():
            raise FileNotFoundError(f"ONNX model not found: {model_path}")
        if not tok_path.is_file():
            raise FileNotFoundError(f"Tokenizer file not found: {tok_path}")

        self._lock = threading.RLock()
        self._tokenizer = Tokenizer.from_file(str(tok_path))
        self._tokenizer.enable_truncation(max_length=int(spec.max_length))
        pad_id = self._tokenizer.token_to_id("<pad>")
        if pad_id is None:
            pad_id = self._tokenizer.token_to_id("[PAD]") or 0
        pad_tok = self._tokenizer.id_to_token(pad_id) or "<pad>"
        self._tokenizer.enable_padding(pad_id=pad_id, pad_token=pad_tok)

        sess_opts = ort.SessionOptions()
        if spec.intra_op_threads > 0:
            sess_opts.intra_op_num_threads = int(spec.intra_op_threads)
        self._session = ort.InferenceSession(
            str(model_path),
            sess_options=sess_opts,
            providers=["CPUExecutionProvider"],
        )
        self._input_names = {i.name for i in self._session.get_inputs()}

        # Auto-inspect output hidden dimension when available
        out_shape = self._session.get_outputs()[0].shape
        detected_dim = out_shape[-1] if out_shape and isinstance(out_shape[-1], int) else None
        self.dim = int(detected_dim or spec.dim)
        self.model_version = f"onnx:{spec.model_id or mdir.name}:{self.dim}"

    def _apply_prefix(self, text: str, mode: EmbedMode) -> str:
        clean = (text or "").strip()
        prefix = self.spec.query_prefix if mode == "query" else self.spec.passage_prefix
        if prefix and not clean.lower().startswith(prefix.lower()):
            return prefix + clean
        return clean

    def _pool(self, last_hidden: np.ndarray, attention_mask: np.ndarray) -> np.ndarray:
        if last_hidden.ndim == 2:
            pooled = last_hidden.astype(np.float32)
        elif self.spec.pooling.lower() == "cls":
            pooled = last_hidden[:, 0, :].astype(np.float32)
        else:
            mask = attention_mask[..., None].astype(np.float32)
            denom = np.clip(mask.sum(axis=1), 1e-9, None)
            pooled = (last_hidden.astype(np.float32) * mask).sum(axis=1) / denom

        if self.spec.l2_normalize:
            norms = np.linalg.norm(pooled, axis=1, keepdims=True)
            pooled = pooled / np.clip(norms, 1e-9, None)
        return pooled.astype(np.float32)

    def embed_batch(
        self, texts: Sequence[str], *, mode: EmbedMode = "passage"
    ) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        prepared = [self._apply_prefix(t, mode) for t in texts]
        with self._lock:
            encoded = self._tokenizer.encode_batch(prepared)
            input_ids = np.array([e.ids for e in encoded], dtype=np.int64)
            attn_mask = np.array([e.attention_mask for e in encoded], dtype=np.int64)
            feed: dict[str, Any] = {
                "input_ids": input_ids,
                "attention_mask": attn_mask,
            }
            if "token_type_ids" in self._input_names:
                feed["token_type_ids"] = np.array([e.type_ids for e in encoded], dtype=np.int64)
            outputs = self._session.run(None, feed)
        return self._pool(np.asarray(outputs[0], dtype=np.float32), attn_mask)

    def embed(self, text: str, *, mode: EmbedMode = "passage") -> np.ndarray:
        if not (text or "").strip():
            return np.zeros(self.dim, dtype=np.float32)
        return self.embed_batch([text], mode=mode)[0]


_ONNX_CACHE: dict[tuple[str, int], OnnxTextEmbedder] = {}
_ONNX_CACHE_LOCK = threading.Lock()


def create_embedder(
    spec: EmbedderSpec | None = None,
    *,
    model_dir: str | Path | None = None,
) -> EmbedderProtocol:
    """
    Factory creating a semantic OnnxTextEmbedder when model artifacts & ORT/tokenizers
    are available, falling back cleanly to HashingEmbedder only if configured.
    Caches loaded OnnxTextEmbedder instances by resolved model directory & thread count.
    """
    eff_spec = spec or EmbedderSpec()
    if model_dir is not None:
        mdir = Path(model_dir).expanduser().resolve()
        if mdir.is_dir():
            eff_spec = EmbedderSpec.from_dir(mdir, provider=eff_spec.provider)
    elif eff_spec.model_dir is None:
        # Optional non-hardcoded discovery in env var or cwd/.config/models/*
        env_dir = os.environ.get("COGNITIVE_EMBED_MODEL_DIR")
        if env_dir and Path(env_dir).is_dir():
            eff_spec = EmbedderSpec.from_dir(Path(env_dir))
        else:
            models_root = Path.cwd() / ".config" / "models"
            if models_root.is_dir():
                for sub in sorted(models_root.iterdir()):
                    if sub.is_dir() and ((sub / "embedder.json").is_file() or ((sub / "model.onnx").is_file() and (sub / "tokenizer.json").is_file())):
                        eff_spec = EmbedderSpec.from_dir(sub)
                        break

    if eff_spec.provider in ("auto", "onnx") and eff_spec.model_dir:
        try:
            cache_key = (str(Path(eff_spec.model_dir).expanduser().resolve()), int(eff_spec.intra_op_threads))
            with _ONNX_CACHE_LOCK:
                emb = _ONNX_CACHE.get(cache_key)
                if emb is None:
                    emb = OnnxTextEmbedder(eff_spec)
                    _ONNX_CACHE[cache_key] = emb
                    logger.info("[Embedder] Loaded ONNX semantic embedder: %s", emb.model_version)
            return emb
        except Exception as exc:
            if not eff_spec.fallback_to_hash:
                raise
            logger.warning("[Embedder] ONNX unavailable (%s); falling back to HashingEmbedder.", exc)

    if eff_spec.provider == "onnx" and not eff_spec.fallback_to_hash:
        raise RuntimeError(f"ONNX embedder requested but unavailable for model_dir={eff_spec.model_dir!r}")

    return HashingEmbedder(dim=eff_spec.dim)


def download_onnx_model(
    repo_id: str,
    target_dir: str | Path,
    *,
    onnx_filename: str | None = None,
    query_prefix: str = "",
    passage_prefix: str = "",
) -> Path:
    """Downloads an ONNX embedding model & tokenizer from Hugging Face Hub and writes embedder.json."""
    from huggingface_hub import HfApi, hf_hub_download

    out = Path(target_dir).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    tmp_dir = out / "_hf_download"
    tmp_dir.mkdir(exist_ok=True)

    api = HfApi()
    repo_files = set(api.list_repo_files(repo_id))

    if onnx_filename is None:
        candidates = (
            "onnx/model_quantized.onnx",
            "onnx/model_int8.onnx",
            "onnx/model_qint8_avx512_vnni.onnx",
            "onnx/model.onnx",
            "model.onnx",
        )
        onnx_filename = next((c for c in candidates if c in repo_files), "")
        if not onnx_filename:
            raise FileNotFoundError(f"No ONNX model found in {repo_id}")

    tok_filename = next((c for c in ("onnx/tokenizer.json", "tokenizer.json") if c in repo_files), "")
    if not tok_filename:
        raise FileNotFoundError(f"No tokenizer.json found in {repo_id}")

    pulls = [(onnx_filename, "model.onnx"), (tok_filename, "tokenizer.json")]
    for optional_src, local_dst in (
        ("onnx/config.json", "config.json"),
        ("config.json", "config.json"),
        ("1_Pooling/config.json", "pooling_config.json"),
    ):
        if optional_src in repo_files and not any(d == local_dst for _, d in pulls):
            pulls.append((optional_src, local_dst))

    try:
        for src_name, dst_name in pulls:
            downloaded = hf_hub_download(repo_id=repo_id, filename=src_name, local_dir=str(tmp_dir))
            Path(downloaded).replace(out / dst_name)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    if not query_prefix and not passage_prefix and "e5" in repo_id.lower():
        query_prefix = "query: "
        passage_prefix = "passage: "

    spec = EmbedderSpec.from_dir(out, model_id=repo_id, query_prefix=query_prefix, passage_prefix=passage_prefix)
    meta = {
        "embedder_id": spec.model_id,
        "model_file": spec.model_file,
        "tokenizer_file": spec.tokenizer_file,
        "dim": spec.dim,
        "max_length": spec.max_length,
        "pooling": spec.pooling,
        "l2_normalize": spec.l2_normalize,
        "query_prefix": spec.query_prefix,
        "passage_prefix": spec.passage_prefix,
    }
    (out / "embedder.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return out
