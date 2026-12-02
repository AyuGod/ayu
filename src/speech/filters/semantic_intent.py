"""
src/speech/filters/semantic_intent.py
═══════════════════════════════════════════════════════════════════════════════
Dynamic Multilingual Semantic Intent & Addressee Engine for A.Y.U.

Replaces static keyword matching and intent_classifier.map with a local,
sub-15ms semantic architecture powered by `multilingual-e5-small` ONNX:
1. Mean-Centered Contrastive Prototype Bank (TO_AI vs TO_HUMAN across
   English, Devanagari Hindi, and Romanized Hinglish).
2. Dynamic Tool-Domain Semantic Index (embeds active tool names & descriptions).
3. Discourse Coherence (semantic alignment against recent assistant turns).
4. Episodic k-NN Correction Memory (.telemetry/semantic_memory.npz).
5. Online Calibrated Logistic Fusion Head (.telemetry/semantic_head.json).
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import json
import logging
import math
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from core.config import (
    SEMANTIC_EMBEDDER_DIR as _DEFAULT_EMBEDDER_DIR,
    SEMANTIC_HEAD_FILE as _DEFAULT_HEAD_FILE,
    SEMANTIC_MEMORY_FILE as _DEFAULT_MEMORY_FILE,
)

logger = logging.getLogger("AYU.Speech.Filters.SemanticIntent")

_SEED_AI_PROTOTYPES: Tuple[str, ...] = (
    # English commands & system requests
    "open terminal and run the tests",
    "find memory_cortex.py on the drive",
    "check why the server is rejecting unauthorized requests",
    "show me the recent system logs",
    "search the codebase for this function",
    "open chrome browser and check status",
    "explain what happened in the last build",
    "summarize this file for me",
    "restart the background process",
    "what is the current cpu and memory usage",
    "play music or skip to the next track",
    # Direct queries & conversational control to AI
    "can you hear me",
    "why are you not speaking",
    "what can you do for me",
    "who are you",
    "are you listening right now",
    "try that again in capital letters",
    "yes go ahead and do it",
    "check the second one instead",
    # Hindi & Hinglish AI-directed requests
    "देखो टेस्ट में क्या हुआ",
    "सिस्टम का स्टेटस बताओ",
    "स्क्रीन पर क्या दिख रहा है",
    "मेरा लास्ट कमिट चेक करो",
    "ये फाइल खोलो और एरर समझाओ",
    "क्या तुम्हें मेरी आवाज़ आ रही है",
    "भाई फाइल खोलो टर्मिनल में",
    "यार चेक करो सर्वर चल रहा है या नहीं",
    "अगला गाना चलाओ या आवाज़ कम करो",
)

_SEED_HUMAN_PROTOTYPES: Tuple[str, ...] = (
    # English peer chatter & third-person speech
    "did you eat lunch yet",
    "mom is dinner ready",
    "dude let us go get pizza tonight",
    "on a call right now talk to you later",
    "tell him I will call back in five minutes",
    "she said she is coming home soon",
    "bro where are you going right now",
    "pass me the water bottle please",
    # Hindi & Hinglish peer / family / third-person chatter
    "bhai kal milte chai peene",
    "khana khaya kya tune",
    "paani le aana bhai",
    "papa ko phone kar dena shaam ko",
    "tune dekha wo movie kal raat",
    "call pe hu baad mein baat karte hain",
    "arey yaar kya scene hai aajkal",
    "sharmaji kal aayenge shaam ko",
    "भाई पानी ले आना",
    "मम्मी खाना दे दो",
    "क्या हो गया मेरे भाई को",
    "उसने क्या गलती की थी",
    "वो बोला कि कल आएगा",
    "पापा को फ़ोन कर देना शाम को",
    "ज़रा बोतल पास करना यार",
    "उसने मुझे बताया ही नहीं",
    "अरे सुन ना क्या बात हो गई",
)


class E5OnnxEmbedder:
    """
    Thread-safe shared ONNX embedder for `multilingual-e5-small` with LRU cache.
    Gracefully degrades (is_available=False) if model files or deps are absent.
    """

    _instances: Dict[str, "E5OnnxEmbedder"] = {}
    _instances_lock = threading.Lock()

    @classmethod
    def get_shared(cls, model_dir: Optional[Path] = None) -> "E5OnnxEmbedder":
        target = Path(model_dir) if model_dir is not None else _DEFAULT_EMBEDDER_DIR
        key = str(target.resolve()) if target.exists() else str(target)
        with cls._instances_lock:
            inst = cls._instances.get(key)
            if inst is None:
                inst = cls(target)
                cls._instances[key] = inst
            return inst

    def __init__(self, model_dir: Optional[Path] = None, cache_size: int = 256) -> None:
        self.model_dir = Path(model_dir) if model_dir is not None else _DEFAULT_EMBEDDER_DIR
        self._cache_size = max(32, int(cache_size))
        self._cache: OrderedDict[str, np.ndarray] = OrderedDict()
        self._init_lock = threading.Lock()
        self._infer_lock = threading.Lock()
        self._cache_lock = threading.Lock()
        self._session: Optional[Any] = None
        self._tokenizer: Optional[Any] = None
        self._available: Optional[bool] = None
        self._warmed = False

    def _ensure_loaded(self) -> bool:
        if self._available is not None:
            return self._available
        with self._init_lock:
            if self._available is not None:
                return self._available
            model_path = self.model_dir / "model.onnx"
            tok_path = self.model_dir / "tokenizer.json"
            if not model_path.is_file() or not tok_path.is_file():
                logger.info("Semantic embedder files absent at %s; using fallback.", self.model_dir)
                self._available = False
                return False
            try:
                import onnxruntime as ort
                from tokenizers import Tokenizer

                opts = ort.SessionOptions()
                opts.intra_op_num_threads = 2
                opts.inter_op_num_threads = 1
                opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL

                self._tokenizer = Tokenizer.from_file(str(tok_path))
                self._tokenizer.enable_truncation(max_length=128)
                self._session = ort.InferenceSession(
                    str(model_path),
                    sess_options=opts,
                    providers=["CPUExecutionProvider"],
                )
                self._available = True
                logger.info("Loaded multilingual-e5-small semantic embedder from %s", self.model_dir)
            except Exception as e:
                logger.warning("Semantic embedder load failed (%s); falling back to Naive Bayes.", e)
                self._session = None
                self._tokenizer = None
                self._available = False
            return self._available

    @property
    def is_available(self) -> bool:
        return self._ensure_loaded()

    def warm_up(self) -> bool:
        """Compiles ONNX graph so the first live turn has zero cold-start spike."""
        if not self._ensure_loaded():
            return False
        if self._warmed:
            return True
        vec = self.embed("warmup check", prefix="query: ")
        self._warmed = vec is not None
        return self._warmed

    def embed(self, text: str, prefix: str = "query: ") -> Optional[np.ndarray]:
        clean = (text or "").strip()
        if not clean or not self._ensure_loaded():
            return None
        key = f"{prefix}{clean}"
        with self._cache_lock:
            cached = self._cache.get(key)
            if cached is not None:
                self._cache.move_to_end(key)
                return cached

        vec = self._encode_uncached(key)
        if vec is not None:
            with self._cache_lock:
                self._cache[key] = vec
                self._cache.move_to_end(key)
                while len(self._cache) > self._cache_size:
                    self._cache.popitem(last=False)
        return vec

    def embed_batch(self, texts: Sequence[str], prefix: str = "query: ") -> Optional[np.ndarray]:
        items = [(t or "").strip() for t in texts if (t or "").strip()]
        if not items or not self._ensure_loaded():
            return None
        results: List[Optional[np.ndarray]] = [None] * len(items)
        missing_indices: List[int] = []
        missing_keys: List[str] = []

        with self._cache_lock:
            for idx, item in enumerate(items):
                key = f"{prefix}{item}"
                cached = self._cache.get(key)
                if cached is not None:
                    self._cache.move_to_end(key)
                    results[idx] = cached
                else:
                    missing_indices.append(idx)
                    missing_keys.append(key)

        if missing_keys:
            encoded = self._encode_batch_uncached(missing_keys)
            if encoded is None:
                return None
            with self._cache_lock:
                for idx, key, vec in zip(missing_indices, missing_keys, encoded):
                    results[idx] = vec
                    self._cache[key] = vec
                    self._cache.move_to_end(key)
                    while len(self._cache) > self._cache_size:
                        self._cache.popitem(last=False)

        valid = [v for v in results if v is not None]
        if len(valid) != len(items):
            return None
        return np.stack(valid).astype(np.float32)

    def _encode_uncached(self, prefixed_text: str) -> Optional[np.ndarray]:
        batch = self._encode_batch_uncached([prefixed_text])
        if batch is None or len(batch) == 0:
            return None
        return batch[0]

    def _encode_batch_uncached(self, prefixed_texts: Sequence[str]) -> Optional[np.ndarray]:
        if self._tokenizer is None or self._session is None:
            return None
        try:
            with self._infer_lock:
                self._tokenizer.enable_padding(pad_id=0, pad_token="<pad>")
                encodings = self._tokenizer.encode_batch(list(prefixed_texts))
                ids = np.array([e.ids for e in encodings], dtype=np.int64)
                mask = np.array([e.attention_mask for e in encodings], dtype=np.int64)
                feeds: Dict[str, Any] = {}
                for inp in self._session.get_inputs():
                    if inp.name == "input_ids":
                        feeds[inp.name] = ids
                    elif inp.name == "attention_mask":
                        feeds[inp.name] = mask
                    else:
                        feeds[inp.name] = np.zeros_like(ids)
                out = self._session.run(None, feeds)[0]
            m = mask[..., None].astype(np.float32)
            pooled = (out * m).sum(axis=1) / np.clip(m.sum(axis=1), 1e-9, None)
            norms = np.linalg.norm(pooled, axis=-1, keepdims=True)
            norms = np.where(norms > 1e-9, norms, 1.0)
            return (pooled / norms).astype(np.float32)
        except Exception as e:
            logger.debug("E5 ONNX batch encoding failed: %s", e)
            return None


@dataclass
class SemanticIntentScore:
    available: bool
    ai_probability: float
    proto_margin: float
    ctx_margin: float
    tool_similarity: float
    discourse_coherence: float
    memory_signal: float
    human_dominance: float


class SemanticAddresseeEngine:
    """
    Zero-keyword semantic addressee classifier combining:
    - Mean-centered contrastive prototypes (TO_AI vs TO_HUMAN)
    - Dynamic tool-domain embeddings
    - Multi-turn discourse coherence
    - Episodic k-NN correction memory
    - Online L2-regularized logistic fusion head
    """

    # Default calibrated logistic head:
    # [proto_margin, ctx_margin, tool_sim, discourse_coh, memory_signal, q_or_short, lease_active]
    DEFAULT_HEAD_WEIGHTS = np.array([5.5, 2.5, 2.2, 1.6, 3.8, 0.35, 0.45], dtype=np.float32)
    DEFAULT_HEAD_BIAS = -0.35

    def __init__(
        self,
        embedder_dir: Optional[Path] = None,
        head_path: Optional[Path] = None,
        memory_path: Optional[Path] = None,
        max_memory_items: int = 500,
    ) -> None:
        self._embedder = E5OnnxEmbedder.get_shared(embedder_dir)
        self._head_path = Path(head_path) if head_path is not None else _DEFAULT_HEAD_FILE
        self._memory_path = Path(memory_path) if memory_path is not None else _DEFAULT_MEMORY_FILE
        self._max_memory_items = max(50, int(max_memory_items))

        self._lock = threading.Lock()
        self._proto_ready = False
        self._mean_vec: Optional[np.ndarray] = None
        self._ai_centered: Optional[np.ndarray] = None
        self._hm_centered: Optional[np.ndarray] = None

        # Dynamic tool embeddings (raw unit vectors + centered vectors)
        self._tool_raw: Optional[np.ndarray] = None
        self._tool_centered: Optional[np.ndarray] = None
        self._tool_texts: List[str] = []

        # Online logistic head
        self._w = self.DEFAULT_HEAD_WEIGHTS.copy()
        self._b = float(self.DEFAULT_HEAD_BIAS)

        # Episodic k-NN correction ring buffer
        self._mem_vecs: List[np.ndarray] = []
        self._mem_labels: List[float] = []  # +1.0 for to_ai, -1.0 for to_human
        self._mem_weights: List[float] = []
        self._mem_texts: List[str] = []

        self._load_state()

    @property
    def is_available(self) -> bool:
        return self._embedder.is_available

    def warm_up(self) -> bool:
        """Pre-warms the ONNX model and builds prototype centroids."""
        if not self._embedder.warm_up():
            return False
        return self._ensure_prototypes()

    def _ensure_prototypes(self) -> bool:
        if self._proto_ready:
            return True
        with self._lock:
            if self._proto_ready:
                return True
            if not self._embedder.is_available:
                return False
            e_ai = self._embedder.embed_batch(_SEED_AI_PROTOTYPES, prefix="query: ")
            e_hm = self._embedder.embed_batch(_SEED_HUMAN_PROTOTYPES, prefix="query: ")
            if e_ai is None or e_hm is None:
                return False
            all_vecs = np.vstack([e_ai, e_hm])
            mean_vec = np.mean(all_vecs, axis=0).astype(np.float32)
            self._mean_vec = mean_vec
            self._ai_centered = self._center_matrix(e_ai, mean_vec)
            self._hm_centered = self._center_matrix(e_hm, mean_vec)
            if self._tool_raw is not None:
                self._tool_centered = self._center_matrix(self._tool_raw, mean_vec)
            self._proto_ready = True
            return True

    @staticmethod
    def _center_vec(vec: np.ndarray, mean_vec: Optional[np.ndarray]) -> np.ndarray:
        c = vec - mean_vec if mean_vec is not None else vec
        norm = float(np.linalg.norm(c))
        return (c / norm if norm > 1e-9 else vec).astype(np.float32)

    @staticmethod
    def _center_matrix(mat: np.ndarray, mean_vec: Optional[np.ndarray]) -> np.ndarray:
        c = mat - mean_vec[np.newaxis, :] if mean_vec is not None else mat
        norms = np.linalg.norm(c, axis=-1, keepdims=True)
        norms = np.where(norms > 1e-9, norms, 1.0)
        return (c / norms).astype(np.float32)

    def register_tool_declarations(self, declarations: Sequence[Dict[str, Any]]) -> None:
        """Dynamically embeds active tool names/descriptions for semantic tool-domain awareness."""
        texts: List[str] = []
        for decl in declarations or ():
            if not isinstance(decl, dict):
                continue
            name = str(decl.get("name", "") or "").replace("_", " ").strip()
            desc = str(decl.get("description", "") or "").strip()
            combined = f"{name}: {desc}".strip(": ")
            if combined:
                texts.append(combined[:240])
        if not texts or not self._embedder.is_available:
            return
        embs = self._embedder.embed_batch(texts, prefix="passage: ")
        if embs is None:
            return
        with self._lock:
            self._tool_texts = texts
            self._tool_raw = embs
            self._tool_centered = (
                self._center_matrix(embs, self._mean_vec)
                if self._mean_vec is not None
                else embs
            )

    def _extract_feature_vector(
        self,
        transcript: str,
        recent_turns: Optional[Sequence[Dict[str, Any]]] = None,
        has_active_task_lease: bool = False,
    ) -> Optional[Tuple[np.ndarray, Dict[str, float]]]:
        clean = (transcript or "").strip()
        if not clean or not self._ensure_prototypes():
            return None

        u_raw = self._embedder.embed(clean, prefix="query: ")
        if u_raw is None:
            return None
        u_cen = self._center_vec(u_raw, self._mean_vec)

        with self._lock:
            ai_mat = self._ai_centered
            hm_mat = self._hm_centered
            tool_mat = self._tool_centered
            mean_vec = self._mean_vec
            mem_vecs = list(self._mem_vecs)
            mem_labels = list(self._mem_labels)
            mem_weights = list(self._mem_weights)

        if ai_mat is None or hm_mat is None:
            return None

        # 1. Prototype margin on utterance
        ai_sims = np.sort(ai_mat @ u_cen)[-3:]
        hm_sims = np.sort(hm_mat @ u_cen)[-3:]
        proto_margin = float(np.mean(ai_sims) - np.mean(hm_sims))

        # 2. Discourse coherence & contextual prototype margin against last assistant turn
        last_ai_text = ""
        if recent_turns:
            for turn in reversed(list(recent_turns)[-4:]):
                if turn.get("role") == "assistant":
                    t = str(turn.get("text") or turn.get("content") or "").strip()
                    if t:
                        last_ai_text = t[:180]
                        break

        discourse_coh = 0.0
        ctx_margin = proto_margin
        if last_ai_text:
            ai_vec_raw = self._embedder.embed(last_ai_text, prefix="query: ")
            if ai_vec_raw is not None:
                ai_vec_cen = self._center_vec(ai_vec_raw, mean_vec)
                discourse_coh = max(0.0, float(np.dot(u_cen, ai_vec_cen)))
            ctx_raw = self._embedder.embed(f"{last_ai_text} | {clean}", prefix="query: ")
            if ctx_raw is not None:
                ctx_cen = self._center_vec(ctx_raw, mean_vec)
                c_ai = float(np.mean(np.sort(ai_mat @ ctx_cen)[-3:]))
                c_hm = float(np.mean(np.sort(hm_mat @ ctx_cen)[-3:]))
                ctx_margin = c_ai - c_hm

        # 3. Dynamic tool-domain similarity
        tool_sim = 0.0
        if tool_mat is not None and len(tool_mat) > 0:
            tool_sim = max(0.0, float(np.max(tool_mat @ u_cen)))

        # 4. Episodic k-NN correction memory
        memory_signal = 0.0
        if mem_vecs:
            mem_mat = np.stack(mem_vecs)
            sims = mem_mat @ u_cen
            # Look at top matches above high semantic similarity threshold
            best_idx = np.argsort(sims)[-5:]
            num = 0.0
            den = 0.0
            for idx in best_idx:
                s = float(sims[idx])
                if s >= 0.72:
                    w = ((s - 0.72) / 0.28) * mem_weights[idx]
                    num += w * mem_labels[idx]
                    den += w
            if den > 0:
                memory_signal = max(-1.0, min(1.0, num / max(1.0, den)))

        # 5. Utterance question/brevity & lease signals
        is_q = 1.0 if ("?" in clean or "।" in clean and len(clean.split()) <= 6) else 0.0
        lease_f = 1.0 if has_active_task_lease else 0.0

        x = np.array(
            [proto_margin, ctx_margin, tool_sim, discourse_coh, memory_signal, is_q, lease_f],
            dtype=np.float32,
        )
        info = {
            "proto_margin": round(proto_margin, 4),
            "ctx_margin": round(ctx_margin, 4),
            "tool_sim": round(tool_sim, 4),
            "discourse_coh": round(discourse_coh, 4),
            "memory_signal": round(memory_signal, 4),
        }
        return x, info

    def score(
        self,
        transcript: str,
        recent_turns: Optional[Sequence[Dict[str, Any]]] = None,
        has_active_task_lease: bool = False,
    ) -> SemanticIntentScore:
        extracted = self._extract_feature_vector(
            transcript=transcript,
            recent_turns=recent_turns,
            has_active_task_lease=has_active_task_lease,
        )
        if extracted is None:
            return SemanticIntentScore(
                available=False,
                ai_probability=0.5,
                proto_margin=0.0,
                ctx_margin=0.0,
                tool_similarity=0.0,
                discourse_coherence=0.0,
                memory_signal=0.0,
                human_dominance=0.0,
            )

        x, info = extracted
        with self._lock:
            logit = float(np.dot(self._w, x) + self._b)
        logit = max(-12.0, min(12.0, logit))
        prob = 1.0 / (1.0 + math.exp(-logit))

        # Strong human dominance: negative prototype & context margin + low tool sim
        human_dom = max(0.0, min(1.0, -min(info["proto_margin"], 0.0) * 2.2 - info["tool_sim"] * 0.4))
        if info["memory_signal"] < -0.35:
            human_dom = max(human_dom, min(1.0, -info["memory_signal"]))

        return SemanticIntentScore(
            available=True,
            ai_probability=round(prob, 4),
            proto_margin=info["proto_margin"],
            ctx_margin=info["ctx_margin"],
            tool_similarity=info["tool_sim"],
            discourse_coherence=info["discourse_coh"],
            memory_signal=info["memory_signal"],
            human_dominance=round(human_dom, 4),
        )

    def add_correction(
        self,
        transcript: str,
        label: str,
        weight: float = 1.0,
        persist: bool = True,
    ) -> bool:
        """Adds an explicit/implicit correction to episodic k-NN memory and nudges the logistic head."""
        if label not in ("to_ai", "to_human"):
            return False
        clean = (transcript or "").strip()
        if not clean or not self._ensure_prototypes():
            return False

        extracted = self._extract_feature_vector(clean)
        u_raw = self._embedder.embed(clean, prefix="query: ")
        if u_raw is None or extracted is None:
            return False
        u_cen = self._center_vec(u_raw, self._mean_vec)
        x, _ = extracted

        target = 1.0 if label == "to_ai" else 0.0
        mem_lbl = 1.0 if label == "to_ai" else -1.0
        safe_w = max(0.25, min(2.0, float(weight)))

        with self._lock:
            # Deduplicate near-identical entries in episodic ring buffer
            replaced = False
            for i, vec in enumerate(self._mem_vecs):
                if float(np.dot(vec, u_cen)) >= 0.96:
                    self._mem_vecs[i] = u_cen
                    self._mem_labels[i] = mem_lbl
                    self._mem_weights[i] = safe_w
                    self._mem_texts[i] = clean[:160]
                    replaced = True
                    break
            if not replaced:
                self._mem_vecs.append(u_cen)
                self._mem_labels.append(mem_lbl)
                self._mem_weights.append(safe_w)
                self._mem_texts.append(clean[:160])
                while len(self._mem_vecs) > self._max_memory_items:
                    self._mem_vecs.pop(0)
                    self._mem_labels.pop(0)
                    self._mem_weights.pop(0)
                    self._mem_texts.pop(0)

            # Single online L2-regularized SGD step toward prior-anchored weights
            logit = max(-12.0, min(12.0, float(np.dot(self._w, x) + self._b)))
            pred = 1.0 / (1.0 + math.exp(-logit))
            err = (pred - target) * safe_w
            lr = 0.08
            l2 = 0.02
            grad_w = err * x + l2 * (self._w - self.DEFAULT_HEAD_WEIGHTS)
            self._w = np.clip(self._w - lr * grad_w, -1.0, 10.0).astype(np.float32)
            # Keep prototype & memory weights positively oriented
            self._w[0] = max(2.0, float(self._w[0]))
            self._w[4] = max(1.5, float(self._w[4]))
            self._b = max(-2.0, min(2.0, self._b - lr * err))

        if persist:
            self.save_state()
        return True

    def train_from_events(self, labeled_events: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
        """Rebuilds episodic correction memory and calibrates logistic head from labeled events."""
        valid = [
            e for e in (labeled_events or [])
            if e.get("user_label") in ("to_ai", "to_human") and (e.get("transcript") or "").strip()
        ]
        if not valid:
            return {"status": "skipped", "reason": "No labeled semantic events."}
        if not self._ensure_prototypes():
            return {"status": "skipped", "reason": "Semantic embedder unavailable."}

        # Rebuild episodic memory from explicit/implicit feedback
        features: List[np.ndarray] = []
        targets: List[float] = []
        sample_weights: List[float] = []

        texts = [(e.get("transcript") or "").strip() for e in valid]
        raw_vecs = self._embedder.embed_batch(texts, prefix="query: ")
        if raw_vecs is None:
            return {"status": "skipped", "reason": "Batch embedding failed."}

        new_mem_vecs: List[np.ndarray] = []
        new_mem_labels: List[float] = []
        new_mem_weights: List[float] = []
        new_mem_texts: List[str] = []

        for evt, u_raw in zip(valid, raw_vecs):
            txt = (evt.get("transcript") or "").strip()
            lbl = evt["user_label"]
            w = max(0.25, min(2.0, float(evt.get("feedback_weight", 1.0))))
            u_cen = self._center_vec(u_raw, self._mean_vec)
            new_mem_vecs.append(u_cen)
            new_mem_labels.append(1.0 if lbl == "to_ai" else -1.0)
            new_mem_weights.append(w)
            new_mem_texts.append(txt[:160])

            meta = evt.get("metadata") or {}
            lease = bool(evt.get("has_active_task_lease") or meta.get("lease_active", False))
            ext = self._extract_feature_vector(
                txt,
                recent_turns=meta.get("recent_turns"),
                has_active_task_lease=lease,
            )
            if ext is not None:
                features.append(ext[0])
                targets.append(1.0 if lbl == "to_ai" else 0.0)
                sample_weights.append(w)

        with self._lock:
            self._mem_vecs = new_mem_vecs[-self._max_memory_items :]
            self._mem_labels = new_mem_labels[-self._max_memory_items :]
            self._mem_weights = new_mem_weights[-self._max_memory_items :]
            self._mem_texts = new_mem_texts[-self._max_memory_items :]

            if len(features) >= 6:
                X = np.stack(features)
                y = np.array(targets, dtype=np.float32)
                sw = np.array(sample_weights, dtype=np.float32)
                w_vec = self.DEFAULT_HEAD_WEIGHTS.copy()
                b_val = float(self.DEFAULT_HEAD_BIAS)
                lr = 0.12
                l2 = 0.05
                for _ in range(40):
                    logits = np.clip(X @ w_vec + b_val, -12.0, 12.0)
                    preds = 1.0 / (1.0 + np.exp(-logits))
                    diff = (preds - y) * sw
                    grad_w = (X.T @ diff) / len(y) + l2 * (w_vec - self.DEFAULT_HEAD_WEIGHTS)
                    grad_b = float(np.mean(diff)) + l2 * (b_val - self.DEFAULT_HEAD_BIAS)
                    w_vec = np.clip(w_vec - lr * grad_w, -1.0, 10.0).astype(np.float32)
                    w_vec[0] = max(2.0, float(w_vec[0]))
                    w_vec[4] = max(1.5, float(w_vec[4]))
                    b_val = max(-2.0, min(2.0, b_val - lr * grad_b))
                self._w = w_vec
                self._b = b_val

        self.save_state()
        return {
            "status": "trained",
            "labeled_count": len(features),
            "memory_items": len(self._mem_vecs),
        }

    def save_state(self) -> None:
        with self._lock:
            head_payload = {
                "weights": [round(float(v), 5) for v in self._w.tolist()],
                "bias": round(float(self._b), 5),
                "memory_count": len(self._mem_vecs),
            }
            mem_vecs = np.stack(self._mem_vecs) if self._mem_vecs else np.zeros((0, 384), dtype=np.float32)
            mem_labels = np.array(self._mem_labels, dtype=np.float32)
            mem_weights = np.array(self._mem_weights, dtype=np.float32)
        try:
            self._head_path.parent.mkdir(parents=True, exist_ok=True)
            self._head_path.write_text(json.dumps(head_payload, indent=2), encoding="utf-8")
            self._memory_path.parent.mkdir(parents=True, exist_ok=True)
            np.savez_compressed(
                self._memory_path,
                vecs=mem_vecs,
                labels=mem_labels,
                weights=mem_weights,
            )
        except Exception as e:
            logger.debug("Could not persist semantic intent state: %s", e)

    def _load_state(self) -> None:
        if self._head_path.is_file():
            try:
                data = json.loads(self._head_path.read_text(encoding="utf-8"))
                w_list = data.get("weights")
                if isinstance(w_list, list) and len(w_list) == len(self.DEFAULT_HEAD_WEIGHTS):
                    self._w = np.array([float(v) for v in w_list], dtype=np.float32)
                if "bias" in data:
                    self._b = float(data["bias"])
            except Exception as e:
                logger.debug("Could not load semantic head: %s", e)

        if self._memory_path.is_file():
            try:
                data = np.load(self._memory_path)
                vecs = data["vecs"]
                labels = data["labels"]
                weights = data["weights"]
                if len(vecs) == len(labels) == len(weights) and len(vecs) > 0:
                    self._mem_vecs = [vecs[i].astype(np.float32) for i in range(len(vecs))]
                    self._mem_labels = [float(labels[i]) for i in range(len(labels))]
                    self._mem_weights = [float(weights[i]) for i in range(len(weights))]
                    self._mem_texts = [""] * len(self._mem_vecs)
            except Exception as e:
                logger.debug("Could not load semantic memory: %s", e)


__all__ = ["E5OnnxEmbedder", "SemanticAddresseeEngine", "SemanticIntentScore"]
