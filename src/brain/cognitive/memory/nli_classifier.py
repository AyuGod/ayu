"""
Local Multilingual ONNX NLI Cross-Encoder (`OnnxNliClassifier`).
═══════════════════════════════════════════════════════════════════
Provides zero-shot semantic, negation, and context classification across 100+
languages using `multilingual-MiniLMv2-L6-mnli-xnli` with an `.env` precision
switch (`AYU_NLI_PRECISION=fp32|int8`).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np

logger = logging.getLogger("AYU.Cognitive.NLI")

_NLI_LOCK = threading.RLock()
_NLI_INSTANCE: OnnxNliClassifier | None = None
_NLI_LOAD_ATTEMPTED = False

_H_CRIT = (
    "This is a life-safety emergency, security breach, or critical crisis requiring immediate action."
)
_REACTION_HYPOTHESES: dict[str, str] = {
    "DISMISS_NEGATIVE": (
        "The user is annoyed by this notification and wants the assistant to stop, be quiet, or not notify them."
    ),
    "ENGAGED_POSITIVE": (
        "The user appreciates this alert, acknowledges it, or wants to act on or discuss it."
    ),
    "UNRELATED_NEUTRAL": (
        "The user is talking about something unrelated or not reacting to the notification."
    ),
}
_ADDRESSEE_HYPOTHESES: dict[str, str] = {
    "AI_DIRECTED": (
        "The speaker is directly addressing an AI voice assistant with a command, request, or question."
    ),
    "HUMAN_PEER": (
        "The speaker is chatting casually with another human nearby or talking about a third person."
    ),
}
_H_URG = (
    "This is time-sensitive or urgent and needs attention soon."
)


def _discover_nli_dir() -> Path | None:
    env_dir = os.environ.get("COGNITIVE_NLI_MODEL_DIR", "").strip()
    candidates: list[Path] = []
    if env_dir:
        candidates.append(Path(env_dir))
    candidates.append(Path.cwd() / ".config" / "models" / "multilingual-MiniLMv2-L6-mnli-xnli")
    candidates.append(Path(__file__).resolve().parents[4] / ".config" / "models" / "multilingual-MiniLMv2-L6-mnli-xnli")

    for cand in candidates:
        onnx_sub = cand / "onnx"
        if (onnx_sub / "model.onnx").is_file() and (onnx_sub / "tokenizer.json").is_file():
            return onnx_sub
        if (cand / "model.onnx").is_file() and (cand / "tokenizer.json").is_file():
            return cand
    return None


def _ensure_int8_model(fp32_path: Path) -> Path:
    int8_path = fp32_path.with_name("model_int8.onnx")
    if int8_path.is_file():
        return int8_path
    try:
        from onnxruntime.quantization import QuantType, quantize_dynamic

        tmp_path = fp32_path.with_name("model_int8.onnx.tmp")
        logger.info("[NLI] Quantizing %s -> %s (INT8)...", fp32_path.name, int8_path.name)
        quantize_dynamic(
            model_input=str(fp32_path),
            model_output=str(tmp_path),
            weight_type=QuantType.QInt8,
        )
        os.replace(tmp_path, int8_path)
        logger.info("[NLI] INT8 quantization complete: %s", int8_path)
        return int8_path
    except Exception as exc:
        logger.warning("[NLI] INT8 quantization failed (%s); falling back to FP32.", exc)
        return fp32_path


class OnnxNliClassifier:
    """Thread-safe batched ONNX Runtime NLI Cross-Encoder with bounded LRU cache."""

    def __init__(
        self,
        model_dir: Path | str | None = None,
        *,
        precision: str | None = None,
        cache_size: int = 512,
    ) -> None:
        base = Path(model_dir) if model_dir else _discover_nli_dir()
        if base is None:
            raise FileNotFoundError("multilingual-MiniLMv2-L6-mnli-xnli ONNX model directory not found.")
        if (base / "onnx" / "model.onnx").is_file():
            base = base / "onnx"

        import onnxruntime as ort
        from tokenizers import Tokenizer

        req_prec = (precision or os.environ.get("AYU_NLI_PRECISION", "fp32")).strip().lower()
        fp32_path = base / "model.onnx"
        if not fp32_path.is_file():
            raise FileNotFoundError(f"ONNX model not found at {fp32_path}")

        if req_prec == "int8":
            model_path = _ensure_int8_model(fp32_path)
            self.precision = "int8" if model_path.name == "model_int8.onnx" else "fp32"
        else:
            model_path = fp32_path
            self.precision = "fp32"

        cfg: dict[str, Any] = {}
        cfg_path = base / "config.json"
        if cfg_path.is_file():
            try:
                cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            except Exception:
                cfg = {}

        id2label = cfg.get("id2label") if isinstance(cfg.get("id2label"), dict) else {}
        label2id = {str(v).lower(): int(k) for k, v in id2label.items()}
        self._entail_idx = label2id.get("entailment", 0)
        self._contra_idx = label2id.get("contradiction", 2)
        pad_id = int(cfg.get("pad_token_id", 1))

        self._tokenizer = Tokenizer.from_file(str(base / "tokenizer.json"))
        self._tokenizer.enable_truncation(max_length=192)
        self._tokenizer.enable_padding(pad_id=pad_id, pad_token="<pad>")

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, min(4, (os.cpu_count() or 2)))
        opts.inter_op_num_threads = 1
        self._session = ort.InferenceSession(
            str(model_path),
            sess_options=opts,
            providers=["CPUExecutionProvider"],
        )
        self._input_names = {inp.name for inp in self._session.get_inputs()}
        self._infer_lock = threading.Lock()
        self._cache_lock = threading.Lock()
        self._cache_size = max(32, cache_size)
        self._cache: OrderedDict[str, list[float]] = OrderedDict()
        logger.info("[NLI] Loaded %s (%s)", model_path.name, self.precision.upper())

    def score_hypotheses(
        self,
        premise: str,
        hypotheses: Sequence[str],
        *,
        max_length: int = 192,
    ) -> list[float]:
        """Return P(entailment) for each hypothesis."""
        return self._score_label_probs(premise, hypotheses, label_idx=self._entail_idx, max_length=max_length)

    def score_contradiction(
        self,
        premise: str,
        hypotheses: Sequence[str],
        *,
        max_length: int = 192,
    ) -> list[float]:
        """Return P(contradiction) for each hypothesis against the premise."""
        return self._score_label_probs(premise, hypotheses, label_idx=self._contra_idx, max_length=max_length)

    def _score_label_probs(
        self,
        premise: str,
        hypotheses: Sequence[str],
        *,
        label_idx: int,
        max_length: int = 192,
    ) -> list[float]:
        text = (premise or "").strip()
        hyps = [str(h or "").strip() for h in hypotheses]
        if not text or not hyps:
            return [0.0 for _ in hyps]

        h_digest = hashlib.sha256(
            f"{self.precision}|{label_idx}|{max_length}|{text}|{'||'.join(hyps)}".encode("utf-8", errors="ignore")
        ).hexdigest()[:24]
        with self._cache_lock:
            cached = self._cache.get(h_digest)
            if cached is not None:
                self._cache.move_to_end(h_digest)
                return list(cached)

        pairs = [(text, h) for h in hyps]
        with self._infer_lock:
            self._tokenizer.enable_truncation(max_length=max_length)
            encs = self._tokenizer.encode_batch(pairs)
            input_ids = np.asarray([e.ids for e in encs], dtype=np.int64)
            attn_mask = np.asarray([e.attention_mask for e in encs], dtype=np.int64)
            feed: dict[str, Any] = {
                "input_ids": input_ids,
                "attention_mask": attn_mask,
            }
            if "token_type_ids" in self._input_names:
                feed["token_type_ids"] = np.asarray([e.type_ids for e in encs], dtype=np.int64)
            logits = self._session.run(None, feed)[0]

        logits_f = np.asarray(logits, dtype=np.float32)
        logits_f = logits_f - np.max(logits_f, axis=1, keepdims=True)
        exp_all = np.exp(logits_f)
        probs_3 = exp_all / np.sum(exp_all, axis=1, keepdims=True)
        probs = probs_3[:, label_idx].tolist()
        out = [float(p) for p in probs]

        with self._cache_lock:
            self._cache[h_digest] = out
            if len(self._cache) > self._cache_size:
                self._cache.popitem(last=False)
        return list(out)

    def classify_best(
        self,
        premise: str,
        label_hypotheses: Mapping[str, str],
    ) -> tuple[str, float, float]:
        """Return (best_label, best_prob, margin_over_second)."""
        if not label_hypotheses:
            return "UNKNOWN", 0.0, 0.0
        labels = list(label_hypotheses.keys())
        hyps = [label_hypotheses[k] for k in labels]
        probs = self.score_hypotheses(premise, hyps)
        ranked = sorted(zip(labels, probs), key=lambda x: -x[1])
        best_lbl, best_p = ranked[0]
        second_p = ranked[1][1] if len(ranked) > 1 else 0.0
        return best_lbl, float(best_p), float(best_p - second_p)


def get_nli_classifier(*, force_reload: bool = False) -> OnnxNliClassifier | None:
    """Return process-wide singleton `OnnxNliClassifier`, or None if unavailable."""
    global _NLI_INSTANCE, _NLI_LOAD_ATTEMPTED
    with _NLI_LOCK:
        if _NLI_INSTANCE is not None and not force_reload:
            return _NLI_INSTANCE
        if _NLI_LOAD_ATTEMPTED and not force_reload:
            return None
        _NLI_LOAD_ATTEMPTED = True
        try:
            _NLI_INSTANCE = OnnxNliClassifier()
            return _NLI_INSTANCE
        except Exception as exc:
            logger.debug("[NLI] Local NLI classifier unavailable: %s", exc)
            _NLI_INSTANCE = None
            return None


def classify_urgency_nli(text: str) -> tuple[bool, bool] | None:
    """
    Semantic criticality/urgency classification via local NLI.
    Returns `(is_critical, is_urgent)` or `None` if NLI is unavailable.
    """
    nli = get_nli_classifier()
    if nli is None or not (text or "").strip():
        return None
    try:
        p_crit, p_urg = nli.score_hypotheses(text, [_H_CRIT, _H_URG])
        is_crit = p_crit >= 0.45
        is_urg = is_crit or p_urg >= 0.45
        return is_crit, is_urg
    except Exception:
        return None


def classify_proactive_reaction_nli(
    utterance: str,
    alert_context: str = "",
    *,
    min_confidence: float = 0.48,
    min_margin: float = 0.12,
) -> tuple[str, float]:
    """
    Zero-keyword multilingual NLI classification of a user's spoken reaction
    following a proactive alert.
    Returns `(label, confidence)` where label is one of:
      `DISMISS_NEGATIVE` | `ENGAGED_POSITIVE` | `UNRELATED_NEUTRAL`.
    """
    text = (utterance or "").strip()
    if not text:
        return "UNRELATED_NEUTRAL", 0.0
    nli = get_nli_classifier()
    if nli is None:
        return "UNRELATED_NEUTRAL", 0.0
    premise = f"Assistant alert: {alert_context.strip()}\nUser said: {text}" if (alert_context or "").strip() else text
    try:
        best_lbl, best_p, margin = nli.classify_best(premise, _REACTION_HYPOTHESES)
        if best_lbl in ("DISMISS_NEGATIVE", "ENGAGED_POSITIVE") and best_p >= min_confidence and margin >= min_margin:
            return best_lbl, float(best_p)
        return "UNRELATED_NEUTRAL", float(best_p)
    except Exception:
        return "UNRELATED_NEUTRAL", 0.0


def classify_addressee_nli(
    utterance: str,
    recent_context: str = "",
    *,
    min_confidence: float = 0.52,
    min_margin: float = 0.08,
) -> tuple[str, float] | None:
    """
    Zero-keyword multilingual NLI disambiguation for borderline speech addressee turns.
    Returns `("AI_DIRECTED" | "HUMAN_PEER", confidence)` or `None` if ambiguous/unavailable.
    """
    text = (utterance or "").strip()
    if not text:
        return None
    nli = get_nli_classifier()
    if nli is None:
        return None
    premise = f"Recent context: {recent_context.strip()}\nUtterance: {text}" if (recent_context or "").strip() else text
    try:
        best_lbl, best_p, margin = nli.classify_best(premise, _ADDRESSEE_HYPOTHESES)
        if best_p >= min_confidence and margin >= min_margin:
            return best_lbl, float(best_p)
        return None
    except Exception:
        return None


__all__ = [
    "OnnxNliClassifier",
    "classify_addressee_nli",
    "classify_proactive_reaction_nli",
    "classify_urgency_nli",
    "get_nli_classifier",
]

