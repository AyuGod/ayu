#!/usr/bin/env python3
"""
addressee_nn.py (v3.0) - Dynamic, multilingual, pure-NumPy Gate-2 addressee
classifier, Step-2 local telemetry logger, and rollout runtime for A.Y.U.

Design:
  * Gate 1 (WHO) is a hard veto — never bypassed by wake words or leases.
  * Gate 2 (TO WHOM) fuses 22 language-agnostic/contextual features with:
      1. Pure-NumPy out-of-fold character n-gram probe (handles any script,
         Hinglish, and ASR spelling drift with zero hardcoded word lists)
      2. Pure-NumPy out-of-fold L2-regularized E5 embedding probe + class
         centroid margin (supervised multilingual bottleneck)
      3. Bagged 5-MLP ensemble + golden-section temperature calibration
      4. Active-learning split protection ("active_learning" -> TRAIN only;
         "random" sessions -> train/val/test so thresholds stay calibrated)

CLI:
  gradcheck | demo | verify-log | train | eval | predict | kappa | shadow

Only dependency: numpy (plus Python stdlib).
"""
from __future__ import annotations

import argparse
from collections import Counter, deque
import datetime as _dt
import json
import math
import os
import re
import time
import uuid
import wave
from typing import Any, Sequence

import numpy as np

SCHEMA_VERSION = "3.0"
CLASSES = ("TO_HUMAN", "TO_AI")
TO_HUMAN, TO_AI = 0, 1
UNSURE_LABEL = "UNSURE"

# --------------------------------------------------------------------------
# 1. Feature schema (22 base features — zero static language word lists)
# --------------------------------------------------------------------------
FEATURE_NAMES = [
    "intent_score",            # 0..1 from intent_classifier / dynamic_model
    "semantic_to_ai_prob",     # 0..1 from SemanticAddresseeEngine
    "name_mentioned",          # 0/1 assistant name in transcript / wake word
    "secs_since_last_ai",      # seconds since A.Y.U. last spoke (log1p)
    "ai_asked_question",       # 0/1 A.Y.U.'s last utterance was a question
    "other_speaker_recent",    # 0/1 a non-owner voice in the last ~10 s
    "peer_penalty",            # 0..1 existing peer/third-person penalty
    "speaker_z",               # Gate-1 AS-Norm z-score (weak context feature)
    "utt_duration_s",          # utterance length in seconds (log1p)
    "words_per_sec",           # speaking rate
    "n_words",                 # token count (log1p)
    "is_question",             # 0/1 punctuation-based question marker
    "pitch_range_norm",        # frozen per-speaker z-scored YIN pitch range
    "rms_norm",                # frozen per-speaker z-scored loudness
    "keyboard_active",         # 0/1 from input_monitor
    "gaze_facing",             # 0/1 head pose toward screen (0 if unknown)
    "gaze_known",              # 0/1 camera signal available
    "non_latin_ratio",         # 0..1 Unicode non-Latin script token share
    "command_proto_sim",       # 0..1 max cosine sim to multilingual E5 command prototypes
    "prev_turn_to_ai",         # 0/1 previous owner turn was addressed to A.Y.U.
    "turn_gap_s",              # seconds since previous owner turn (log1p)
    "alternation_rate",        # 0..1 rapid interlocutor alternation
]
LOG_FEATURES = {"secs_since_last_ai", "n_words", "turn_gap_s", "utt_duration_s"}
DEFAULTS = {"secs_since_last_ai": 600.0, "turn_gap_s": 60.0}

# Backward-compatible aliases if reading older v1/v2 JSONL logs
LEGACY_ALIASES = {
    "non_latin_ratio": "hinglish_ratio",
    "command_proto_sim": "imperative_tool_word",
}


def _safe_float(val: Any, default: float = 0.0) -> float:
    if val is None:
        return default
    try:
        x = float(val)
    except (TypeError, ValueError):
        return default
    return x if math.isfinite(x) else default


def sanitize_feature_dict(d: dict[str, Any]) -> dict[str, float]:
    """Return all 22 raw features as clean finite floats."""
    gaze_known = _safe_float(d.get("gaze_known", 0.0), 0.0) > 0.5
    clean: dict[str, float] = {}
    for name in FEATURE_NAMES:
        default = DEFAULTS.get(name, 0.0)
        raw = d.get(name, d.get(LEGACY_ALIASES.get(name, ""), default))
        x = _safe_float(raw, default)
        if name == "gaze_facing" and not gaze_known:
            x = 0.0
        if name in LOG_FEATURES:
            x = max(x, 0.0)
        clean[name] = x
    return clean


def features_to_vector(d: dict[str, Any]) -> np.ndarray:
    """Dict of raw features -> numeric vector of shape (22,)."""
    clean = sanitize_feature_dict(d)
    v = np.empty(len(FEATURE_NAMES), dtype=np.float64)
    for i, name in enumerate(FEATURE_NAMES):
        x = clean[name]
        if name in LOG_FEATURES:
            x = math.log1p(x)
        v[i] = x
    return v


class Standardizer:
    """Zero-mean / unit-variance scaling fitted on the TRAIN split only."""

    def __init__(self):
        self.mu: np.ndarray | None = None
        self.sd: np.ndarray | None = None

    def fit(self, X: np.ndarray) -> "Standardizer":
        self.mu = X.mean(axis=0)
        sd = X.std(axis=0)
        sd[sd < 1e-6] = 1.0
        self.sd = sd
        return self

    def __call__(self, X: np.ndarray) -> np.ndarray:
        return (X - self.mu) / self.sd


# --------------------------------------------------------------------------
# 2. Language-agnostic feature extractors (Prosody, Script/Text, Dialogue)
# --------------------------------------------------------------------------
class ProsodyExtractor:
    """Pure-NumPy YIN F0 pitch-range and RMS loudness extractor with frozen
    per-speaker z-score normalization (never auto-updated on live turns)."""

    def __init__(
        self,
        pitch_mean_st: float = 5.0,
        pitch_std_st: float = 2.5,
        rms_mean_db: float = -24.0,
        rms_std_db: float = 6.0,
        fmin: float = 75.0,
        fmax: float = 400.0,
        yin_threshold: float = 0.15,
    ):
        self.pitch_mean_st = float(pitch_mean_st)
        self.pitch_std_st = max(float(pitch_std_st), 1e-3)
        self.rms_mean_db = float(rms_mean_db)
        self.rms_std_db = max(float(rms_std_db), 1e-3)
        self.fmin = float(fmin)
        self.fmax = float(fmax)
        self.yin_threshold = float(yin_threshold)

    def _yin_frame_f0(self, frame: np.ndarray, sr: int, tau_min: int, tau_max: int) -> float:
        n = len(frame)
        W = n - tau_max
        if W <= tau_min:
            return 0.0
        x = frame - frame.mean()
        if float(np.dot(x, x)) < 1e-10:
            return 0.0
        x0 = x[:W]
        sq = np.concatenate(([0.0], np.cumsum(x * x)))
        e0 = sq[W]
        e_tau = sq[W:W + tau_max + 1] - sq[:tau_max + 1]
        n_fft = 1 << (n + W - 1).bit_length()
        r = np.fft.irfft(
            np.fft.rfft(x, n_fft) * np.conj(np.fft.rfft(x0, n_fft)), n_fft
        )[:tau_max + 1]
        d = np.maximum(e0 + e_tau - 2.0 * r, 0.0)

        cmndf = np.ones_like(d)
        csum = np.cumsum(d[1:])
        denom = np.where(csum > 1e-12, csum, 1.0)
        taus = np.arange(1, tau_max + 1, dtype=np.float64)
        cmndf[1:] = np.where(csum > 1e-12, d[1:] * taus / denom, 1.0)

        tau = -1
        for t in range(tau_min, tau_max):
            if cmndf[t] < self.yin_threshold:
                while t + 1 < tau_max and cmndf[t + 1] < cmndf[t]:
                    t += 1
                tau = t
                break
        if tau < 0:
            return 0.0
        if 1 <= tau < tau_max:
            s0, s1, s2 = cmndf[tau - 1], cmndf[tau], cmndf[tau + 1]
            den = s0 - 2.0 * s1 + s2
            shift = 0.5 * (s0 - s2) / den if abs(den) > 1e-12 else 0.0
            tau_f = tau + max(-0.5, min(0.5, shift))
        else:
            tau_f = float(tau)
        return float(sr / tau_f) if tau_f > 0 else 0.0

    def extract_raw(self, audio: np.ndarray, sr: int = 16000) -> tuple[float, float]:
        x = np.asarray(audio, dtype=np.float64).reshape(-1)
        if x.size == 0:
            return self.pitch_mean_st, self.rms_mean_db
        if np.max(np.abs(x)) > 1.5:
            x = x / 32768.0
        tau_min = max(2, int(sr / self.fmax))
        tau_max = max(tau_min + 2, int(sr / self.fmin))
        frame_len = max(int(0.040 * sr), tau_max * 2 + 16)
        hop = max(1, int(0.015 * sr))
        if x.size < frame_len:
            x = np.pad(x, (0, frame_len - x.size))

        f0s, rms_vals = [], []
        for start in range(0, x.size - frame_len + 1, hop):
            fr = x[start:start + frame_len]
            rms = float(np.sqrt(np.mean(fr * fr) + 1e-12))
            if rms > 0.005:
                rms_vals.append(20.0 * math.log10(rms + 1e-8))
                f0 = self._yin_frame_f0(fr, sr, tau_min, tau_max)
                if self.fmin <= f0 <= self.fmax:
                    f0s.append(f0)

        rms_db = float(np.median(rms_vals)) if rms_vals else float(
            20.0 * math.log10(float(np.sqrt(np.mean(x * x) + 1e-12)) + 1e-8)
        )
        if len(f0s) >= 3:
            p10, p90 = np.percentile(f0s, [10, 90])
            pitch_st = 12.0 * math.log2(max(p90, 1e-3) / max(p10, 1e-3))
        else:
            pitch_st = self.pitch_mean_st
        return float(pitch_st), float(rms_db)

    def fit_speaker_baseline(self, clips: Sequence[np.ndarray], sr: int = 16000) -> "ProsodyExtractor":
        """Fit frozen stats once from Boss enrollment clips."""
        stats = [self.extract_raw(c, sr=sr) for c in clips if len(c) > 0]
        if len(stats) >= 2:
            arr = np.asarray(stats, dtype=np.float64)
            self.pitch_mean_st = float(arr[:, 0].mean())
            self.pitch_std_st = max(float(arr[:, 0].std()), 0.5)
            self.rms_mean_db = float(arr[:, 1].mean())
            self.rms_std_db = max(float(arr[:, 1].std()), 1.0)
        return self

    def save_baseline(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as f:
            json.dump({
                "pitch_mean_st": self.pitch_mean_st,
                "pitch_std_st": self.pitch_std_st,
                "rms_mean_db": self.rms_mean_db,
                "rms_std_db": self.rms_std_db,
            }, f, indent=2)

    @classmethod
    def load_baseline(cls, path: str) -> "ProsodyExtractor":
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return cls(
            pitch_mean_st=d["pitch_mean_st"],
            pitch_std_st=d["pitch_std_st"],
            rms_mean_db=d["rms_mean_db"],
            rms_std_db=d["rms_std_db"],
        )

    def extract(self, audio: np.ndarray, sr: int = 16000) -> dict[str, float]:
        pitch_st, rms_db = self.extract_raw(audio, sr=sr)
        p_z = (pitch_st - self.pitch_mean_st) / self.pitch_std_st
        r_z = (rms_db - self.rms_mean_db) / self.rms_std_db
        return {
            "pitch_range_norm": float(np.clip(p_z, -4.0, 4.0)),
            "rms_norm": float(np.clip(r_z, -4.0, 4.0)),
        }


class TextFeatureExtractor:
    """Language-agnostic text & prototype extractor (zero static keyword sets)."""

    _TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)
    _QUESTION_MARKS = ("?", "\u061f", "\uff1f", "\u00bf")

    def __init__(
        self,
        assistant_names: Sequence[str] = ("ayu", "a.y.u", "a y u"),
        command_prototypes: np.ndarray | None = None,
    ):
        self.assistant_names = tuple(n.lower() for n in assistant_names)
        self.command_prototypes: np.ndarray | None = None
        if command_prototypes is not None:
            self.set_command_prototypes(command_prototypes)

    def set_command_prototypes(self, prototypes: np.ndarray) -> None:
        """Store L2-normalized E5 embeddings (shape: K x D) of example commands."""
        P = np.asarray(prototypes, dtype=np.float64)
        if P.ndim == 1:
            P = P[None, :]
        norms = np.linalg.norm(P, axis=1, keepdims=True)
        self.command_prototypes = P / np.maximum(norms, 1e-12)

    def score_command_prototype(self, embedding: np.ndarray | None) -> float:
        """Zero-shot multilingual command similarity in [0, 1] via E5 prototypes."""
        if embedding is None or self.command_prototypes is None:
            return 0.0
        e = np.asarray(embedding, dtype=np.float64).reshape(-1)
        norm = float(np.linalg.norm(e))
        if norm < 1e-12 or e.shape[0] != self.command_prototypes.shape[1]:
            return 0.0
        sims = self.command_prototypes @ (e / norm)
        return float(np.clip(0.5 * (float(np.max(sims)) + 1.0), 0.0, 1.0))

    def extract(
        self,
        transcript: str,
        utt_duration_s: float = 0.0,
        embedding: np.ndarray | None = None,
    ) -> dict[str, float]:
        text = (transcript or "").strip()
        lower = text.lower()
        tokens = self._TOKEN_RE.findall(lower)
        n_words = len(tokens)

        # Unicode non-Latin script ratio (Devanagari, Bengali, Tamil, Arabic, CJK, etc.)
        if n_words > 0:
            non_latin = sum(
                1 for tok in tokens if any(ord(ch) > 0x024F and ch.isalpha() for ch in tok)
            )
            non_latin_ratio = non_latin / n_words
        else:
            non_latin_ratio = 0.0

        is_q = any(qm in text for qm in self._QUESTION_MARKS)
        name_hit = any(
            re.search(rf"(?<!\w){re.escape(nm)}(?!\w)", lower)
            for nm in self.assistant_names
        )

        dur = max(float(utt_duration_s), 0.0)
        wps = (n_words / dur) if dur > 0.05 else 0.0

        return {
            "n_words": float(n_words),
            "words_per_sec": float(wps),
            "utt_duration_s": dur,
            "is_question": 1.0 if is_q else 0.0,
            "non_latin_ratio": float(non_latin_ratio),
            "command_proto_sim": self.score_command_prototype(embedding),
            "name_mentioned": 1.0 if name_hit else 0.0,
        }


class DialogueStateTracker:
    """Maintains turn history (last 3 turns for labeling/LLM context) and
    replaces the old 18-second threshold-dropping lease with temporal features."""

    def __init__(self, other_window_s: float = 10.0, alt_window_s: float = 15.0, history_len: int = 3):
        self.other_window_s = float(other_window_s)
        self.alt_window_s = float(alt_window_s)
        self.last_ai_ts: float | None = None
        self.last_ai_asked_question: bool = False
        self.last_owner_ts: float | None = None
        self.last_owner_to_ai: bool = False
        self._events: deque[tuple[float, str]] = deque(maxlen=64)
        self.turn_history: deque[dict[str, Any]] = deque(maxlen=history_len)

    def _prune(self, now: float) -> None:
        cutoff = now - max(self.other_window_s, self.alt_window_s)
        while self._events and self._events[0][0] < cutoff:
            self._events.popleft()

    def record_ai_utterance(
        self,
        text: str = "",
        ts: float | None = None,
        asked_question: bool | None = None,
    ) -> None:
        now = time.time() if ts is None else float(ts)
        self.last_ai_ts = now
        self.last_ai_asked_question = (
            ("?" in text) if asked_question is None else bool(asked_question)
        )
        self._events.append((now, "ai"))
        if text:
            self.turn_history.append({"speaker": "AYU", "text": text.strip(), "timestamp": now})
        self._prune(now)

    def record_other_speaker(self, text: str = "", ts: float | None = None) -> None:
        now = time.time() if ts is None else float(ts)
        self._events.append((now, "other"))
        if text:
            self.turn_history.append({"speaker": "OTHER", "text": text.strip(), "timestamp": now})
        self._prune(now)

    def record_owner_turn(
        self,
        addressed_to_ai: bool,
        text: str = "",
        ts: float | None = None,
    ) -> None:
        now = time.time() if ts is None else float(ts)
        self.last_owner_ts = now
        self.last_owner_to_ai = bool(addressed_to_ai)
        self._events.append((now, "owner"))
        if text:
            self.turn_history.append({
                "speaker": "OWNER",
                "text": text.strip(),
                "to_ai": bool(addressed_to_ai),
                "timestamp": now,
            })
        self._prune(now)

    def get_recent_turns(self) -> list[dict[str, Any]]:
        return list(self.turn_history)

    def get_features(self, ts: float | None = None) -> dict[str, float]:
        now = time.time() if ts is None else float(ts)
        self._prune(now)

        secs_since_ai = (
            max(0.0, now - self.last_ai_ts)
            if self.last_ai_ts is not None
            else DEFAULTS["secs_since_last_ai"]
        )
        turn_gap = (
            max(0.0, now - self.last_owner_ts)
            if self.last_owner_ts is not None
            else DEFAULTS["turn_gap_s"]
        )
        ai_q = 1.0 if (self.last_ai_asked_question and secs_since_ai <= 30.0) else 0.0
        prev_ai = 1.0 if (self.last_owner_to_ai and turn_gap <= 60.0) else 0.0
        other_recent = any(
            spk == "other" and (now - t) <= self.other_window_s
            for t, spk in self._events
        )
        human_seq = [
            spk for t, spk in self._events
            if spk in ("owner", "other") and (now - t) <= self.alt_window_s
        ]
        if len(human_seq) >= 2:
            switches = sum(1 for a, b in zip(human_seq, human_seq[1:]) if a != b)
            alt_rate = switches / (len(human_seq) - 1)
        else:
            alt_rate = 0.0

        return {
            "secs_since_last_ai": float(secs_since_ai),
            "ai_asked_question": ai_q,
            "other_speaker_recent": 1.0 if other_recent else 0.0,
            "prev_turn_to_ai": prev_ai,
            "turn_gap_s": float(turn_gap),
            "alternation_rate": float(alt_rate),
        }


# --------------------------------------------------------------------------
# 3. Learned Dynamic Multilingual Probes (Pure NumPy, Out-of-Fold on TRAIN)
# --------------------------------------------------------------------------
class CharNgramProbe:
    """Data-driven character 3-4-gram Naive Bayes log-odds scorer.
    Adapts automatically to English, Hinglish, Hindi, Bengali, and ASR typos
    (e.g., 'karo'/'kro'/'kardo') with zero hardcoded lexicons."""

    _WS_RE = re.compile(r"\s+")

    def __init__(self, ngram_range: tuple[int, int] = (3, 4), max_features: int = 4000, alpha: float = 1.0):
        self.ngram_range = (int(ngram_range[0]), int(ngram_range[1]))
        self.max_features = int(max_features)
        self.alpha = float(alpha)
        self.vocab: dict[str, int] = {}
        self.log_weights: np.ndarray = np.zeros(0, dtype=np.float64)
        self.bias: float = 0.0

    def _extract_ngrams(self, text: str) -> set[str]:
        s = self._WS_RE.sub(" ", (text or "").strip().lower())
        if not s:
            return set()
        padded = f"<{s}>"
        grams: set[str] = set()
        lo, hi = self.ngram_range
        n = len(padded)
        for k in range(lo, hi + 1):
            for i in range(0, max(0, n - k + 1)):
                grams.add(padded[i:i + k])
        return grams

    def fit(self, transcripts: Sequence[str], y: np.ndarray) -> "CharNgramProbe":
        y = np.asarray(y, dtype=int)
        doc_sets = [self._extract_ngrams(t) for t in transcripts]
        df = Counter()
        for gs in doc_sets:
            df.update(gs)
        # Keep n-grams appearing in at least 2 turns, capped at max_features
        kept = [g for g, c in df.most_common(self.max_features) if c >= 2]
        self.vocab = {g: i for i, g in enumerate(kept)}
        V = len(kept)
        if V == 0:
            self.log_weights = np.zeros(0, dtype=np.float64)
            self.bias = 0.0
            return self

        cnt_pos = np.zeros(V, dtype=np.float64)
        cnt_neg = np.zeros(V, dtype=np.float64)
        n_pos = float(np.sum(y == TO_AI))
        n_neg = float(np.sum(y == TO_HUMAN))

        for gs, lbl in zip(doc_sets, y):
            target = cnt_pos if lbl == TO_AI else cnt_neg
            for g in gs:
                idx = self.vocab.get(g)
                if idx is not None:
                    target[idx] += 1.0

        # Bernoulli Naive Bayes log-odds per feature
        p_pos = (cnt_pos + self.alpha) / (n_pos + 2.0 * self.alpha)
        p_neg = (cnt_neg + self.alpha) / (n_neg + 2.0 * self.alpha)
        self.log_weights = np.log(p_pos / p_neg) - np.log((1.0 - p_pos) / (1.0 - p_neg))
        self.bias = float(
            math.log((n_pos + 1.0) / (n_neg + 1.0))
            + np.sum(np.log((1.0 - p_pos) / (1.0 - p_neg)))
        )
        return self

    def score_logits(self, transcripts: Sequence[str]) -> np.ndarray:
        out = np.full(len(transcripts), self.bias, dtype=np.float64)
        if len(self.vocab) == 0:
            return np.zeros(len(transcripts), dtype=np.float64)
        for i, t in enumerate(transcripts):
            s = self.bias
            for g in self._extract_ngrams(t):
                idx = self.vocab.get(g)
                if idx is not None:
                    s += float(self.log_weights[idx])
            out[i] = float(np.clip(s, -12.0, 12.0))
        return out

    def to_dict_and_arrays(self) -> tuple[dict[str, Any], dict[str, np.ndarray]]:
        inv = [g for g, _ in sorted(self.vocab.items(), key=lambda kv: kv[1])]
        meta = {
            "ngram_range": list(self.ngram_range),
            "max_features": self.max_features,
            "alpha": self.alpha,
            "bias": self.bias,
            "vocab": inv,
        }
        arrs = {"ngram_log_weights": self.log_weights}
        return meta, arrs

    @classmethod
    def from_dict_and_arrays(cls, meta: dict[str, Any], arrs: Any) -> "CharNgramProbe":
        obj = cls(
            ngram_range=tuple(meta["ngram_range"]),
            max_features=int(meta["max_features"]),
            alpha=float(meta["alpha"]),
        )
        obj.vocab = {g: i for i, g in enumerate(meta["vocab"])}
        obj.bias = float(meta["bias"])
        obj.log_weights = np.asarray(arrs["ngram_log_weights"], dtype=np.float64)
        return obj


class SupervisedE5Probe:
    """Supervised pure-NumPy L2-regularized logistic bottleneck + class-centroid
    margin on 384-dim multilingual-e5-small embeddings. Replaces naive PCA so
    the compressed features specifically separate TO_AI vs TO_HUMAN."""

    def __init__(self, l2: float = 10.0, steps: int = 250, lr: float = 0.05):
        self.l2 = float(l2)
        self.steps = int(steps)
        self.lr = float(lr)
        self.w: np.ndarray | None = None
        self.b: float = 0.0
        self.mu_ai: np.ndarray | None = None
        self.mu_human: np.ndarray | None = None

    @staticmethod
    def _l2_norm(E: np.ndarray) -> np.ndarray:
        E = np.asarray(E, dtype=np.float64)
        n = np.linalg.norm(E, axis=1, keepdims=True)
        return E / np.maximum(n, 1e-12)

    def fit(self, E: np.ndarray, y: np.ndarray) -> "SupervisedE5Probe":
        En = self._l2_norm(E)
        y = np.asarray(y, dtype=np.float64)
        n, d = En.shape

        # Balanced sample weights
        n_pos = max(float(np.sum(y == 1)), 1.0)
        n_neg = max(float(np.sum(y == 0)), 1.0)
        sw = np.where(y == 1, n / (2.0 * n_pos), n / (2.0 * n_neg))

        # Class centroids for cosine margin feature
        ai_m = y == 1
        hu_m = y == 0
        mu_ai = En[ai_m].mean(axis=0) if ai_m.any() else np.zeros(d)
        mu_hu = En[hu_m].mean(axis=0) if hu_m.any() else np.zeros(d)
        self.mu_ai = mu_ai / max(float(np.linalg.norm(mu_ai)), 1e-12)
        self.mu_human = mu_hu / max(float(np.linalg.norm(mu_hu)), 1e-12)

        # Strongly L2-regularized logistic regression via Adam
        w = np.zeros(d, dtype=np.float64)
        b = 0.0
        mw = np.zeros_like(w); vw = np.zeros_like(w)
        mb = 0.0; vb = 0.0
        b1, b2, eps = 0.9, 0.999, 1e-8
        sw_sum = float(sw.sum())

        for t in range(1, self.steps + 1):
            z = np.clip(En @ w + b, -20.0, 20.0)
            p = 1.0 / (1.0 + np.exp(-z))
            err = sw * (p - y) / sw_sum
            gw = En.T @ err + (self.l2 / n) * w
            gb = float(err.sum())

            mw = b1 * mw + (1 - b1) * gw
            vw = b2 * vw + (1 - b2) * (gw * gw)
            mb = b1 * mb + (1 - b1) * gb
            vb = b2 * vb + (1 - b2) * (gb * gb)
            w -= self.lr * (mw / (1 - b1 ** t)) / (np.sqrt(vw / (1 - b2 ** t)) + eps)
            b -= self.lr * (mb / (1 - b1 ** t)) / (math.sqrt(vb / (1 - b2 ** t)) + eps)

        self.w = w
        self.b = float(b)
        return self

    def transform(self, E: np.ndarray) -> np.ndarray:
        """Return 2-column array: [supervised_logit, centroid_cosine_margin]."""
        En = self._l2_norm(E)
        logit = np.clip(En @ self.w + self.b, -12.0, 12.0)
        margin = (En @ self.mu_ai) - (En @ self.mu_human)
        return np.column_stack([logit, margin])


def _group_kfold_indices(groups: Sequence[str], k: int = 5, seed: int = 0) -> list[np.ndarray]:
    """Assign whole sessions round-robin into k folds for leak-free OOF probes."""
    rng = np.random.default_rng(seed)
    by_g: dict[str, list[int]] = {}
    for i, g in enumerate(groups):
        by_g.setdefault(g, []).append(i)
    ugs = list(by_g.keys())
    rng.shuffle(ugs)
    ugs.sort(key=lambda g: len(by_g[g]), reverse=True)
    k = max(2, min(k, len(ugs)))
    folds: list[list[int]] = [[] for _ in range(k)]
    sizes = [0] * k
    for g in ugs:
        idx = int(np.argmin(sizes))
        folds[idx].extend(by_g[g])
        sizes[idx] += len(by_g[g])
    return [np.array(sorted(f), dtype=int) for f in folds]


# --------------------------------------------------------------------------
# 4. Stable Math, AdamW, MLP with manual backprop
# --------------------------------------------------------------------------
def log_softmax(z: np.ndarray) -> np.ndarray:
    z_shift = z - z.max(axis=1, keepdims=True)
    lse = np.log(np.exp(z_shift).sum(axis=1, keepdims=True))
    return z_shift - lse


def softmax(z: np.ndarray) -> np.ndarray:
    return np.exp(log_softmax(z))


def nll(logits: np.ndarray, y: np.ndarray) -> float:
    lp = log_softmax(logits)
    return float(-np.mean(lp[np.arange(len(y)), y]))


def loss_and_grad(logits: np.ndarray, y: np.ndarray, class_w: np.ndarray, smoothing: float):
    n, C = logits.shape
    lp = log_softmax(logits)
    p = np.exp(lp)
    q = np.full((n, C), smoothing / (C - 1), dtype=logits.dtype)
    q[np.arange(n), y] = 1.0 - smoothing
    w = class_w[y]
    sw = float(w.sum())
    loss = float(-(w * (q * lp).sum(axis=1)).sum() / sw)
    grad = (w[:, None] * (p - q)) / sw
    return loss, grad


class Adam:
    def __init__(self, params, b1: float = 0.9, b2: float = 0.999, eps: float = 1e-8):
        self.b1, self.b2, self.eps = b1, b2, eps
        self.m = [np.zeros_like(p) for p in params]
        self.v = [np.zeros_like(p) for p in params]
        self.t = 0

    def step(self, params, grads, lr: float, weight_decay: float = 0.0) -> None:
        self.t += 1
        c1 = 1.0 - self.b1 ** self.t
        c2 = 1.0 - self.b2 ** self.t
        for k, (p, g) in enumerate(zip(params, grads)):
            self.m[k] = self.b1 * self.m[k] + (1.0 - self.b1) * g
            self.v[k] = self.b2 * self.v[k] + (1.0 - self.b2) * (g * g)
            m_hat = self.m[k] / c1
            v_hat = self.v[k] / c2
            p -= lr * m_hat / (np.sqrt(v_hat) + self.eps)
            if weight_decay and k % 2 == 0:
                p -= lr * weight_decay * p


class MLP:
    def __init__(
        self,
        in_dim: int,
        hidden: Sequence[int] = (64, 32),
        n_classes: int = 2,
        dropout: float = 0.15,
        weight_decay: float = 1e-3,
        leak: float = 0.01,
        seed: int = 0,
        dtype=np.float64,
    ):
        self.hidden = tuple(int(h) for h in hidden)
        self.n_classes = int(n_classes)
        self.dropout = float(dropout)
        self.wd = float(weight_decay)
        self.leak = float(leak)
        self.rng = np.random.default_rng(seed)
        sizes = [int(in_dim), *self.hidden, self.n_classes]
        self.params: list[np.ndarray] = []
        for i in range(len(sizes) - 1):
            last = i == len(sizes) - 2
            scale = math.sqrt((1.0 if last else 2.0) / sizes[i])
            self.params.append(self.rng.normal(0.0, scale, (sizes[i], sizes[i + 1])).astype(dtype))
            self.params.append(np.zeros(sizes[i + 1], dtype=dtype))
        self.L = len(sizes) - 1

    def forward(self, X: np.ndarray, train: bool = False) -> tuple[np.ndarray, list[tuple[np.ndarray, np.ndarray, np.ndarray | None]]]:
        a = X
        caches: list[tuple[np.ndarray, np.ndarray, np.ndarray | None]] = []
        for i in range(self.L):
            W, b = self.params[2 * i], self.params[2 * i + 1]
            z = a @ W + b
            if i < self.L - 1:
                h = np.where(z > 0, z, self.leak * z)
                mask = None
                if train and self.dropout > 0.0:
                    mask = (self.rng.random(h.shape) >= self.dropout) / (1.0 - self.dropout)
                    h = h * mask
                caches.append((a, z, mask))
                a = h
            else:
                caches.append((a, z, None))
                return z, caches
        raise RuntimeError("MLP has no layers")

    def logits(self, X: np.ndarray) -> np.ndarray:
        return self.forward(X, train=False)[0]

    def backward(
        self,
        dlogits: np.ndarray,
        caches: list[tuple[np.ndarray, np.ndarray, np.ndarray | None]],
    ) -> list[np.ndarray]:
        grads: list[np.ndarray] = [np.empty(0)] * len(self.params)
        dz = dlogits
        for i in reversed(range(self.L)):
            a_in, z, mask = caches[i]
            if i < self.L - 1:
                dh = dz if mask is None else (dz * mask)
                dz = dh * np.where(z > 0, 1.0, self.leak)
            grads[2 * i] = a_in.T @ dz
            grads[2 * i + 1] = dz.sum(axis=0)
            if i > 0:
                dz = dz @ self.params[2 * i].T
        return grads

    def fit(
        self,
        Xtr: np.ndarray,
        ytr: np.ndarray,
        Xva: np.ndarray,
        yva: np.ndarray,
        epochs: int = 400,
        batch: int = 64,
        lr: float = 3e-3,
        warmup: int = 5,
        patience: int = 40,
        smoothing: float = 0.05,
        clip: float = 5.0,
        class_balance: bool = True,
        verbose: bool = False,
    ) -> dict[str, Any]:
        n, C = Xtr.shape[0], self.n_classes
        if class_balance:
            cnt = np.bincount(ytr, minlength=C).astype(np.float64)
            class_w = n / (C * np.maximum(cnt, 1.0))
        else:
            class_w = np.ones(C, dtype=np.float64)
        opt = Adam(self.params)
        best = (float("inf"), [p.copy() for p in self.params], 0)
        hist: dict[str, Any] = {"train": [], "val": []}

        for ep in range(epochs):
            if warmup > 0 and ep < warmup:
                lr_t = lr * (ep + 1) / warmup
            else:
                prog = (ep - warmup) / max(1, epochs - warmup)
                lr_t = lr * (0.01 + 0.99 * 0.5 * (1.0 + math.cos(math.pi * prog)))
            order = self.rng.permutation(n)
            tot = 0.0
            for s in range(0, n, batch):
                idx = order[s:s + batch]
                logits, caches = self.forward(Xtr[idx], train=True)
                loss, dl = loss_and_grad(logits, ytr[idx], class_w, smoothing)
                grads = self.backward(dl, caches)
                gn = math.sqrt(sum(float((g * g).sum()) for g in grads))
                if gn > clip:
                    scale = clip / gn
                    grads = [g * scale for g in grads]
                opt.step(self.params, grads, lr_t, self.wd)
                tot += loss * len(idx)

            v = nll(self.logits(Xva), yva)
            hist["train"].append(tot / n)
            hist["val"].append(v)
            if v < best[0] - 1e-5:
                best = (v, [p.copy() for p in self.params], ep)
            if verbose and (ep % 20 == 0 or ep == epochs - 1):
                print(f"  epoch {ep:4d}  lr {lr_t:.5f}  train {tot / n:.4f}  val_nll {v:.4f}")
            if ep - best[2] >= patience:
                break

        self.params = best[1]
        hist["best_epoch"] = best[2]
        return hist


def gradient_check(seed: int = 0, tol: float = 1e-6) -> float:
    rng = np.random.default_rng(seed)
    net = MLP(7, (9, 5), dropout=0.0, seed=seed)
    X = rng.normal(size=(12, 7))
    y = rng.integers(0, 2, 12)
    cw = np.array([1.0, 1.7])
    logits, caches = net.forward(X, train=False)
    _, dl = loss_and_grad(logits, y, cw, 0.05)
    grads = net.backward(dl, caches)
    worst, eps = 0.0, 1e-6
    for k, p in enumerate(net.params):
        flat = p.reshape(-1)
        for j in rng.choice(flat.size, size=min(8, flat.size), replace=False):
            old = flat[j]
            flat[j] = old + eps
            lp = loss_and_grad(net.logits(X), y, cw, 0.05)[0]
            flat[j] = old - eps
            lm = loss_and_grad(net.logits(X), y, cw, 0.05)[0]
            flat[j] = old
            num = (lp - lm) / (2.0 * eps)
            ana = grads[k].reshape(-1)[j]
            worst = max(worst, abs(num - ana) / max(1e-8, abs(num) + abs(ana)))
    print(f"gradient check: worst relative error = {worst:.2e}  -> {'PASS' if worst < tol else 'FAIL'}")
    return worst


# --------------------------------------------------------------------------
# 5. Calibration, thresholds, metrics, kappa, permutation importance
# --------------------------------------------------------------------------
def fit_temperature(logits: np.ndarray, y: np.ndarray) -> float:
    grid = np.exp(np.linspace(math.log(0.25), math.log(8.0), 120))
    idx = int(np.argmin([nll(logits / T, y) for T in grid]))
    lo = float(grid[max(0, idx - 1)])
    hi = float(grid[min(len(grid) - 1, idx + 1)])
    phi = (math.sqrt(5.0) - 1.0) / 2.0
    c, d = hi - phi * (hi - lo), lo + phi * (hi - lo)
    fc, fd = nll(logits / c, y), nll(logits / d, y)
    for _ in range(25):
        if fc < fd:
            hi, d, fd = d, c, fc
            c = hi - phi * (hi - lo)
            fc = nll(logits / c, y)
        else:
            lo, c, fc = c, d, fd
            d = lo + phi * (hi - lo)
            fd = nll(logits / d, y)
    return float(0.5 * (lo + hi))


def auc_score(s: np.ndarray, y: np.ndarray) -> float:
    order = np.argsort(s, kind="mergesort")
    ss = s[order]
    ranks = np.empty(len(s), dtype=np.float64)
    i = 0
    while i < len(ss):
        j = i
        while j + 1 < len(ss) and ss[j + 1] == ss[i]:
            j += 1
        ranks[order[i:j + 1]] = (i + j) / 2.0 + 1.0
        i = j + 1
    pos = y == 1
    n1, n0 = int(pos.sum()), int((~pos).sum())
    if n1 == 0 or n0 == 0:
        return float("nan")
    return float((ranks[pos].sum() - n1 * (n1 + 1) / 2.0) / (n1 * n0))


def ece_score(p: np.ndarray, y: np.ndarray, bins: int = 10) -> float:
    edges = np.linspace(0.0, 1.0, bins + 1)
    e = 0.0
    for a, b in zip(edges[:-1], edges[1:]):
        m = (p >= a) & ((p < b) if b < 1.0 else (p <= b))
        if m.any():
            e += float(m.mean()) * abs(float(p[m].mean()) - float(y[m].mean()))
    return float(e)


def _quantile_compat(arr: np.ndarray, q: float, method: str) -> float:
    q_fn: Any = np.quantile
    try:
        return float(q_fn(arr, q, method=method))
    except TypeError:
        return float(q_fn(arr, q, interpolation=method))


def choose_thresholds(
    p: np.ndarray, y: np.ndarray, max_false_respond: float = 0.02, max_false_ignore: float = 0.03
) -> tuple[float, float]:
    ph, pa = p[y == TO_HUMAN], p[y == TO_AI]
    hi = _quantile_compat(ph, 1.0 - max_false_respond, "higher") if len(ph) else 0.8
    lo = _quantile_compat(pa, max_false_ignore, "lower") if len(pa) else 0.2
    return float(max(hi, 0.5)), float(min(lo, 0.5))


def evaluate(p: np.ndarray, y: np.ndarray, hi: float | None = None, lo: float | None = None) -> dict[str, Any]:
    pred = (p >= 0.5).astype(int)
    tp = int(((pred == 1) & (y == 1)).sum())
    fp = int(((pred == 1) & (y == 0)).sum())
    fn = int(((pred == 0) & (y == 1)).sum())
    prec, rec = tp / max(tp + fp, 1), tp / max(tp + fn, 1)
    pc = np.clip(p, 1e-12, 1.0 - 1e-12)
    out: dict[str, Any] = {
        "n": int(len(y)),
        "accuracy": float((pred == y).mean()) if len(y) else float("nan"),
        "precision": float(prec),
        "recall": float(rec),
        "f1": float(2.0 * prec * rec / max(prec + rec, 1e-12)),
        "auc": auc_score(p, y),
        "logloss": float(-np.mean(y * np.log(pc) + (1 - y) * np.log(1 - pc))) if len(y) else float("nan"),
        "ece": ece_score(p, y) if len(y) else float("nan"),
    }
    if hi is not None and lo is not None:
        resp, sil = p > hi, p < lo
        conf = ~(resp | sil)
        h, a = y == TO_HUMAN, y == TO_AI
        out["false_respond_rate"] = float(resp[h].mean()) if h.any() else float("nan")
        out["false_ignore_rate"] = float(sil[a].mean()) if a.any() else float("nan")
        out["confirm_rate"] = float(conf.mean()) if len(y) else float("nan")
        dec = ~conf
        out["accuracy_when_decided"] = (
            float((resp[dec] == (y[dec] == 1)).mean()) if dec.any() else float("nan")
        )
    return out


def evaluate_unsure(p_unsure: np.ndarray, hi: float, lo: float) -> dict[str, Any]:
    if len(p_unsure) == 0:
        return {"n": 0}
    resp, sil = p_unsure > hi, p_unsure < lo
    conf = ~(resp | sil)
    return {
        "n": int(len(p_unsure)),
        "confirm_rate": float(conf.mean()),
        "respond_rate": float(resp.mean()),
        "silence_rate": float(sil.mean()),
    }


def cohens_kappa(labels_a: Sequence[str], labels_b: Sequence[str]) -> float:
    if len(labels_a) != len(labels_b) or len(labels_a) == 0:
        raise ValueError("Label sequences must be non-empty and equal length")
    n = len(labels_a)
    cats = sorted(set(labels_a) | set(labels_b))
    po = sum(a == b for a, b in zip(labels_a, labels_b)) / n
    pe = sum(
        (sum(x == c for x in labels_a) / n) * (sum(x == c for x in labels_b) / n)
        for c in cats
    )
    if abs(1.0 - pe) < 1e-12:
        return 1.0 if abs(1.0 - po) < 1e-12 else 0.0
    return float((po - pe) / (1.0 - pe))


# --------------------------------------------------------------------------
# 6. Model Container (Ensemble + Dynamic Probes + Calibration + Versioning)
# --------------------------------------------------------------------------
class AddresseeModel:
    def __init__(
        self,
        std: Standardizer,
        members: list[MLP],
        temps: list[float],
        hi: float = 0.8,
        lo: float = 0.3,
        ngram_probe: CharNgramProbe | None = None,
        e5_probe: SupervisedE5Probe | None = None,
        metadata: dict[str, Any] | None = None,
    ):
        self.std = std
        self.members = members
        self.temps = [float(t) for t in temps]
        self.hi = float(hi)
        self.lo = float(lo)
        self.ngram_probe = ngram_probe
        self.e5_probe = e5_probe
        self.metadata = dict(metadata or {})

    def _assemble_features(
        self,
        X_raw: np.ndarray,
        transcripts: Sequence[str] | None = None,
        E_raw: np.ndarray | None = None,
    ) -> np.ndarray:
        parts = [np.asarray(X_raw, dtype=np.float64)]
        n = parts[0].shape[0]
        if self.ngram_probe is not None:
            if transcripts is None:
                parts.append(np.zeros((n, 1), dtype=np.float64))
            else:
                parts.append(self.ngram_probe.score_logits(transcripts)[:, None])
        if self.e5_probe is not None:
            if E_raw is None:
                parts.append(np.zeros((n, 2), dtype=np.float64))
            else:
                parts.append(self.e5_probe.transform(E_raw))
        return np.hstack(parts)

    def proba_std_with_uncertainty(self, Xs: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        ps = np.stack(
            [softmax(m.logits(Xs) / T)[:, TO_AI] for m, T in zip(self.members, self.temps)],
            axis=0,
        )
        return ps.mean(axis=0), ps.std(axis=0)

    def proba_std(self, Xs: np.ndarray) -> np.ndarray:
        return self.proba_std_with_uncertainty(Xs)[0]

    def predict_proba(
        self,
        X_raw: np.ndarray,
        transcripts: Sequence[str] | None = None,
        E_raw: np.ndarray | None = None,
    ) -> np.ndarray:
        return self.proba_std(self.std(self._assemble_features(X_raw, transcripts, E_raw)))

    def predict_proba_with_uncertainty(
        self,
        X_raw: np.ndarray,
        transcripts: Sequence[str] | None = None,
        E_raw: np.ndarray | None = None,
    ) -> tuple[np.ndarray, np.ndarray]:
        return self.proba_std_with_uncertainty(
            self.std(self._assemble_features(X_raw, transcripts, E_raw))
        )

    def decide(self, p: float) -> str:
        return "RESPOND" if p > self.hi else ("SILENCE" if p < self.lo else "OFFER_CONFIRMATION")

    def predict_one(
        self,
        feature_dict: dict[str, Any],
        transcript: str = "",
        embedding: np.ndarray | None = None,
    ) -> dict[str, Any]:
        x = features_to_vector(feature_dict)[None, :]
        e = None if embedding is None else np.asarray(embedding, dtype=np.float64).reshape(1, -1)
        mean_p, std_p = self.predict_proba_with_uncertainty(x, [transcript], e)
        p = float(mean_p[0])
        return {"p_to_ai": p, "p_std": float(std_p[0]), "decision": self.decide(p)}

    def save(self, path: str) -> None:
        assert self.std.mu is not None and self.std.sd is not None
        arrs: dict[str, Any] = {"mu": self.std.mu, "sd": self.std.sd}
        meta: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "created_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
            "hi": self.hi,
            "lo": self.lo,
            "temps": self.temps,
            "n_members": len(self.members),
            "hidden": list(self.members[0].hidden),
            "leak": self.members[0].leak,
            "n_in": int(self.members[0].params[0].shape[0]),
            "features": list(FEATURE_NAMES),
            "has_ngram_probe": self.ngram_probe is not None,
            "has_e5_probe": self.e5_probe is not None,
            "metadata": self.metadata,
        }
        if self.ngram_probe is not None:
            ng_meta, ng_arrs = self.ngram_probe.to_dict_and_arrays()
            meta["ngram_probe"] = ng_meta
            arrs.update(ng_arrs)
        if self.e5_probe is not None:
            meta["e5_probe"] = {"l2": self.e5_probe.l2, "b": self.e5_probe.b}
            assert self.e5_probe.w is not None
            assert self.e5_probe.mu_ai is not None
            assert self.e5_probe.mu_human is not None
            arrs["e5_w"] = self.e5_probe.w
            arrs["e5_mu_ai"] = self.e5_probe.mu_ai
            arrs["e5_mu_human"] = self.e5_probe.mu_human
        for k, m in enumerate(self.members):
            for i, p in enumerate(m.params):
                arrs[f"m{k}_p{i}"] = p
        arrs["meta"] = np.asarray(json.dumps(meta))
        savez_fn: Any = np.savez_compressed
        savez_fn(path, **arrs)

    @staticmethod
    def load(path: str, strict_schema: bool = True) -> "AddresseeModel":
        z = np.load(path, allow_pickle=False)
        meta = json.loads(str(z["meta"]))
        saved_features = meta.get("features")
        if strict_schema and saved_features is not None and list(saved_features) != list(FEATURE_NAMES):
            raise ValueError(f"Feature schema mismatch in {path}: {saved_features} != {FEATURE_NAMES}")
        std = Standardizer()
        std.mu, std.sd = z["mu"], z["sd"]

        ngram_probe = None
        if meta.get("has_ngram_probe"):
            ngram_probe = CharNgramProbe.from_dict_and_arrays(meta["ngram_probe"], z)

        e5_probe = None
        if meta.get("has_e5_probe"):
            e5_probe = SupervisedE5Probe(l2=float(meta["e5_probe"]["l2"]))
            e5_probe.b = float(meta["e5_probe"]["b"])
            e5_probe.w = z["e5_w"]
            e5_probe.mu_ai = z["e5_mu_ai"]
            e5_probe.mu_human = z["e5_mu_human"]

        members = []
        for k in range(int(meta["n_members"])):
            net = MLP(int(meta["n_in"]), meta["hidden"], dropout=0.0, leak=float(meta["leak"]))
            net.params = [z[f"m{k}_p{i}"] for i in range(2 * net.L)]
            members.append(net)

        return AddresseeModel(
            std, members, meta["temps"], float(meta["hi"]), float(meta["lo"]),
            ngram_probe=ngram_probe, e5_probe=e5_probe, metadata=meta.get("metadata", {}),
        )


# --------------------------------------------------------------------------
# 7. Step-2 Local Telemetry Logger & Gate-1/Gate-2 Runtime Controller
# --------------------------------------------------------------------------
class TurnTelemetryLogger:
    """Writes Step-2 local telemetry: 16 kHz mono WAV clip + JSONL record with
    all 22 raw features, E5 embedding, transcript, and previous 3 turns.
    Never leaves the device and never triggers implicit retraining."""

    def __init__(
        self,
        log_path: str = ".telemetry/nn_turns.jsonl",
        clips_dir: str = ".telemetry/clips",
        save_audio: bool = True,
        max_clips: int = 500,
    ):
        self.log_path = log_path
        self.clips_dir = clips_dir
        self.save_audio = bool(save_audio)
        self.max_clips = max(0, int(max_clips))
        if os.path.dirname(self.log_path):
            os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
        if self.save_audio:
            os.makedirs(self.clips_dir, exist_ok=True)

    def _prune_old_clips(self) -> None:
        if self.max_clips <= 0 or not os.path.isdir(self.clips_dir):
            return
        try:
            clips: list[tuple[float, str]] = []
            with os.scandir(self.clips_dir) as it:
                for entry in it:
                    if entry.is_file() and entry.name.endswith(".wav"):
                        try:
                            clips.append((entry.stat().st_mtime, entry.path))
                        except OSError:
                            pass
            if len(clips) <= self.max_clips:
                return
            clips.sort(key=lambda item: item[0])
            for _, old_path in clips[: len(clips) - self.max_clips]:
                try:
                    os.unlink(old_path)
                except OSError:
                    pass
        except Exception:
            pass

    def _write_wav(self, turn_id: str, audio: np.ndarray, sr: int = 16000) -> str:
        x = np.asarray(audio, dtype=np.float64).reshape(-1)
        if x.size == 0:
            return ""
        if np.max(np.abs(x)) <= 1.5:
            pcm16 = np.clip(np.round(x * 32767.0), -32768, 32767).astype(np.int16)
        else:
            pcm16 = np.clip(np.round(x), -32768, 32767).astype(np.int16)
        wav_path = os.path.join(self.clips_dir, f"{turn_id}.wav")
        with wave.open(wav_path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(int(sr))
            wf.writeframes(pcm16.tobytes())
        self._prune_old_clips()
        return wav_path

    def log_turn(
        self,
        features: dict[str, float],
        transcript: str,
        prev_turns: Sequence[dict[str, Any]],
        session_id: str,
        audio: np.ndarray | None = None,
        sr: int = 16000,
        embedding: np.ndarray | None = None,
        p_to_ai: float | None = None,
        p_std: float | None = None,
        nn_decision: str | None = None,
        applied_decision: str | None = None,
        old_arbiter_decision: str | None = None,
        mode: str = "log_only",
        source: str = "random",
        ts: float | None = None,
    ) -> dict[str, Any]:
        now = time.time() if ts is None else float(ts)
        turn_id = f"{int(now * 1000)}_{uuid.uuid4().hex[:6]}"
        clean_feats = sanitize_feature_dict(features)
        audio_ref = self._write_wav(turn_id, audio, sr=sr) if (self.save_audio and audio is not None) else ""
        emb_list = (
            [round(float(v), 6) for v in np.asarray(embedding).reshape(-1)]
            if embedding is not None else None
        )
        record = {
            "id": turn_id,
            "schema_version": SCHEMA_VERSION,
            "timestamp": now,
            "session": session_id,
            "source": source,  # "random" (val/test eligible) or "active_learning" (train only)
            "transcript": transcript,
            "prev_turns": list(prev_turns)[-3:],
            "audio_ref": audio_ref,
            "features": clean_feats,
            "feature_vector_checksum": float(np.sum(features_to_vector(clean_feats))),
            "embedding": emb_list,
            "p_to_ai": p_to_ai,
            "p_std": p_std,
            "nn_decision": nn_decision,
            "applied_decision": applied_decision,
            "old_arbiter_decision": old_arbiter_decision,
            "disagreed": (
                old_arbiter_decision is not None
                and nn_decision is not None
                and old_arbiter_decision != nn_decision
            ),
            "mode": mode,
        }
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        return record


def verify_log_reconstruction(log_path: str) -> tuple[int, int]:
    """Step-2 acceptance check: every logged turn reconstructs the exact
    identical 22-dim feature vector offline."""
    total = mismatches = 0
    with open(log_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            r = json.loads(line)
            if "features" not in r:
                continue
            total += 1
            vec = features_to_vector(r["features"])
            chk = r.get("feature_vector_checksum")
            if not np.all(np.isfinite(vec)) or (chk is not None and abs(float(vec.sum()) - float(chk)) > 1e-9):
                mismatches += 1
    return total, mismatches


class AddresseeRuntime:
    """Drop-in Gate-1 + Gate-2 controller supporting:
      * log_only       (Step 2: collect features before first model is trained)
      * shadow         (Step 8: run NN beside old arbiter, change no behavior)
      * confirm_only   (Step 9: SILENCE or OFFER_CONFIRMATION only)
      * full           (Step 10: RESPOND / OFFER_CONFIRMATION / SILENCE)
      * wake_word_only (Kill switch: requires Gate 1 + wake word)
    """

    VALID_MODES = ("log_only", "shadow", "confirm_only", "full", "wake_word_only")

    def __init__(
        self,
        model: AddresseeModel | None = None,
        mode: str = "log_only",
        telemetry: TurnTelemetryLogger | None = None,
        text_extractor: TextFeatureExtractor | None = None,
        dialogue_tracker: DialogueStateTracker | None = None,
        prosody_extractor: ProsodyExtractor | None = None,
    ):
        if mode not in self.VALID_MODES:
            raise ValueError(f"mode must be one of {self.VALID_MODES}, got {mode!r}")
        if mode in ("shadow", "confirm_only", "full") and model is None:
            raise ValueError(f"mode={mode!r} requires a loaded AddresseeModel")
        self.model = model
        self.mode = mode
        self.telemetry = telemetry
        self.text_extractor = text_extractor or TextFeatureExtractor()
        self.dialogue_tracker = dialogue_tracker or DialogueStateTracker()
        self.prosody_extractor = prosody_extractor or ProsodyExtractor()

    def build_features(
        self,
        transcript: str,
        utt_duration_s: float,
        intent_score: float = 0.5,
        semantic_to_ai_prob: float = 0.5,
        peer_penalty: float = 0.0,
        speaker_z: float = 0.0,
        keyboard_active: float = 0.0,
        gaze_facing: float = 0.0,
        gaze_known: float = 0.0,
        audio: np.ndarray | None = None,
        sr: int = 16000,
        embedding: np.ndarray | None = None,
        wake_word: bool = False,
        ts: float | None = None,
    ) -> dict[str, float]:
        feats: dict[str, Any] = {}
        feats.update(self.dialogue_tracker.get_features(ts=ts))
        feats.update(self.text_extractor.extract(transcript, utt_duration_s=utt_duration_s, embedding=embedding))
        if audio is not None and len(audio) > 0:
            feats.update(self.prosody_extractor.extract(audio, sr=sr))
        else:
            feats.setdefault("pitch_range_norm", 0.0)
            feats.setdefault("rms_norm", 0.0)

        feats["intent_score"] = intent_score
        feats["semantic_to_ai_prob"] = semantic_to_ai_prob
        feats["peer_penalty"] = peer_penalty
        feats["speaker_z"] = speaker_z
        feats["keyboard_active"] = keyboard_active
        feats["gaze_known"] = gaze_known
        feats["gaze_facing"] = gaze_facing if _safe_float(gaze_known) > 0.5 else 0.0
        if wake_word:
            feats["name_mentioned"] = 1.0
        return sanitize_feature_dict(feats)

    def evaluate_turn(
        self,
        gate1_passed: bool,
        features: dict[str, Any],
        transcript: str = "",
        audio: np.ndarray | None = None,
        sr: int = 16000,
        embedding: np.ndarray | None = None,
        wake_word: bool = False,
        old_arbiter_decision: str | None = None,
        session_id: str | None = None,
        source: str = "random",
        ts: float | None = None,
    ) -> dict[str, Any]:
        now = time.time() if ts is None else float(ts)
        clean_feats = sanitize_feature_dict(features)
        if wake_word:
            clean_feats["name_mentioned"] = 1.0

        # Hard Gate-1 veto (never bypassed, even if wake_word=True)
        if not gate1_passed:
            self.dialogue_tracker.record_other_speaker(text=transcript, ts=now)
            return {
                "gate1_passed": False,
                "p_to_ai": 0.0,
                "p_std": 0.0,
                "nn_decision": "SILENCE",
                "decision": "SILENCE",
                "mode": self.mode,
                "reason": "gate1_rejected",
            }

        prev_turns = self.dialogue_tracker.get_recent_turns()

        if self.mode == "log_only":
            p_to_ai, p_std, nn_decision = None, None, None
            applied = old_arbiter_decision or "SILENCE"
            reason = "step2_log_only"
        elif self.mode == "wake_word_only":
            p_to_ai, p_std = (1.0 if wake_word else 0.0), 0.0
            nn_decision = "RESPOND" if wake_word else "SILENCE"
            applied = nn_decision
            reason = "kill_switch_wake_word_only"
        else:
            assert self.model is not None
            pred = self.model.predict_one(clean_feats, transcript=transcript, embedding=embedding)
            p_to_ai, p_std, nn_decision = pred["p_to_ai"], pred["p_std"], pred["decision"]
            if self.mode == "shadow":
                applied = old_arbiter_decision or "SILENCE"
                reason = "shadow_mode"
            elif self.mode == "confirm_only":
                applied = "OFFER_CONFIRMATION" if nn_decision == "RESPOND" else nn_decision
                reason = "confirm_only_mode"
            else:
                applied = nn_decision
                reason = "full_mode"

        if self.telemetry is not None:
            sid = session_id or _dt.datetime.fromtimestamp(now).strftime("%Y-%m-%d")
            self.telemetry.log_turn(
                features=clean_feats,
                transcript=transcript,
                prev_turns=prev_turns,
                session_id=sid,
                audio=audio,
                sr=sr,
                embedding=embedding,
                p_to_ai=p_to_ai,
                p_std=p_std,
                nn_decision=nn_decision,
                applied_decision=applied,
                old_arbiter_decision=old_arbiter_decision,
                mode=self.mode,
                source=source,
                ts=now,
            )

        self.dialogue_tracker.record_owner_turn(
            addressed_to_ai=(applied == "RESPOND"), text=transcript, ts=now
        )
        return {
            "gate1_passed": True,
            "p_to_ai": p_to_ai,
            "p_std": p_std,
            "nn_decision": nn_decision,
            "decision": applied,
            "mode": self.mode,
            "reason": reason,
        }


# --------------------------------------------------------------------------
# 8. Active-Learning-Safe Splitting, Training Pipeline & Data Loaders
# --------------------------------------------------------------------------
def split_indices(
    y: np.ndarray,
    groups: Sequence[str] | None = None,
    sources: Sequence[str] | None = None,
    fractions: tuple[float, float, float] = (0.70, 0.15, 0.15),
    seed: int = 0,
) -> list[np.ndarray]:
    """Group-stratified split that strictly keeps 'active_learning' rows inside
    TRAIN so val/test calibration and thresholds reflect unfiltered room traffic."""
    rng = np.random.default_rng(seed)
    n = len(y)
    train_only_idx = [
        i for i in range(n)
        if sources is not None and sources[i] == "active_learning"
    ]
    pool_idx = [i for i in range(n) if i not in set(train_only_idx)]
    if not pool_idx:
        raise ValueError("Cannot build val/test splits: all rows are marked active_learning.")

    if groups is None:
        parts: list[list[int]] = [list(train_only_idx), [], []]
        pool_arr = np.array(pool_idx, dtype=int)
        for c in np.unique(y[pool_arr]):
            ii = pool_arr[y[pool_arr] == c]
            rng.shuffle(ii)
            a = int(fractions[0] * len(ii))
            b = a + int(fractions[1] * len(ii))
            parts[0] += ii[:a].tolist()
            parts[1] += ii[a:b].tolist()
            parts[2] += ii[b:].tolist()
        return [np.array(sorted(p), dtype=int) for p in parts]

    by_group: dict[str, list[int]] = {}
    for idx in pool_idx:
        by_group.setdefault(str(groups[idx]), []).append(idx)
    unique_groups = list(by_group.keys())
    if len(unique_groups) < 3:
        raise ValueError(f"Need >= 3 unfiltered sessions for train/val/test, got {len(unique_groups)}")

    rng.shuffle(unique_groups)
    unique_groups.sort(key=lambda g: len(by_group[g]), reverse=True)

    pool_n = len(pool_idx)
    global_pos_rate = float(np.mean(y[pool_idx] == 1))
    target_counts = [f * pool_n for f in fractions]
    parts = [[], [], []]
    part_counts, part_pos = [0, 0, 0], [0, 0, 0]

    for g in unique_groups:
        idxs = by_group[g]
        g_cnt = len(idxs)
        g_pos = int(np.sum(y[idxs] == 1))
        empty = [s for s in range(3) if part_counts[s] == 0]
        if empty:
            best_s = max(empty, key=lambda s: target_counts[s])
        else:
            best_s, best_cost = 0, float("inf")
            for s in range(3):
                new_cnt = part_counts[s] + g_cnt
                new_pos = (part_pos[s] + g_pos) / new_cnt
                size_err = ((new_cnt - target_counts[s]) / max(target_counts[s], 1.0)) ** 2
                if new_cnt > target_counts[s]:
                    size_err *= 2.0
                cost = size_err + 0.5 * (new_pos - global_pos_rate) ** 2
                if cost < best_cost:
                    best_cost, best_s = cost, s
        parts[best_s].extend(idxs)
        part_counts[best_s] += g_cnt
        part_pos[best_s] += g_pos

    # Append train-only active-learning examples exclusively to TRAIN
    parts[0].extend(train_only_idx)
    return [np.array(sorted(p), dtype=int) for p in parts]


def train_pipeline(
    X: np.ndarray,
    y: np.ndarray,
    groups: Sequence[str] | None = None,
    sources: Sequence[str] | None = None,
    transcripts: Sequence[str] | None = None,
    E: np.ndarray | None = None,
    use_ngram_probe: bool = True,
    use_e5_probe: bool = True,
    X_unsure: np.ndarray | None = None,
    transcripts_unsure: Sequence[str] | None = None,
    E_unsure: np.ndarray | None = None,
    n_models: int = 5,
    hidden: Sequence[int] = (64, 32),
    dropout: float = 0.15,
    weight_decay: float = 1e-3,
    seed: int = 0,
    max_false_respond: float = 0.02,
    max_false_ignore: float = 0.03,
    bag: bool = True,
    verbose: bool = False,
    **fit_kw,
) -> tuple[AddresseeModel, dict[str, Any]]:
    tr, va, te = split_indices(y, groups, sources=sources, seed=seed)
    tr_groups = [str(groups[i]) if groups is not None else f"r{i}" for i in tr]
    folds = _group_kfold_indices(tr_groups, k=5, seed=seed)

    tr_parts, va_parts, te_parts = [X[tr]], [X[va]], [X[te]]

    # 1. Out-of-fold Character N-gram probe (if non-empty transcripts exist)
    ngram_probe = None
    has_text = transcripts is not None and any(bool(transcripts[i].strip()) for i in tr)
    if use_ngram_probe and has_text:
        tr_txts = [transcripts[i] for i in tr]
        va_txts = [transcripts[i] for i in va]
        te_txts = [transcripts[i] for i in te]
        oof_ng = np.zeros(len(tr), dtype=np.float64)
        for fold_val in folds:
            mask = np.ones(len(tr), dtype=bool)
            mask[fold_val] = False
            f_tr = np.where(mask)[0]
            p = CharNgramProbe().fit([tr_txts[j] for j in f_tr], y[tr][f_tr])
            oof_ng[fold_val] = p.score_logits([tr_txts[j] for j in fold_val])
        ngram_probe = CharNgramProbe().fit(tr_txts, y[tr])
        tr_parts.append(oof_ng[:, None])
        va_parts.append(ngram_probe.score_logits(va_txts)[:, None])
        te_parts.append(ngram_probe.score_logits(te_txts)[:, None])

    # 2. Out-of-fold Supervised E5 Bottleneck (if 384-dim embeddings exist)
    e5_probe = None
    if use_e5_probe and E is not None:
        oof_e5 = np.zeros((len(tr), 2), dtype=np.float64)
        for fold_val in folds:
            mask = np.ones(len(tr), dtype=bool)
            mask[fold_val] = False
            f_tr = np.where(mask)[0]
            p = SupervisedE5Probe().fit(E[tr][f_tr], y[tr][f_tr])
            oof_e5[fold_val] = p.transform(E[tr][fold_val])
        e5_probe = SupervisedE5Probe().fit(E[tr], y[tr])
        tr_parts.append(oof_e5)
        va_parts.append(e5_probe.transform(E[va]))
        te_parts.append(e5_probe.transform(E[te]))

    Xtr_raw = np.hstack(tr_parts)
    Xva_raw = np.hstack(va_parts)
    Xte_raw = np.hstack(te_parts)

    std = Standardizer().fit(Xtr_raw)
    Xtr, Xva, Xte = std(Xtr_raw), std(Xva_raw), std(Xte_raw)
    ytr, yva, yte = y[tr], y[va], y[te]

    members: list[MLP] = []
    temps: list[float] = []
    rng = np.random.default_rng(seed + 12345)
    for k in range(n_models):
        net = MLP(
            Xtr.shape[1],
            hidden,
            dropout=dropout if len(hidden) > 0 else 0.0,
            weight_decay=weight_decay,
            seed=seed * 1000 + k,
        )
        if bag and n_models > 1:
            bi = rng.integers(0, len(ytr), len(ytr))
            xb, yb = Xtr[bi], ytr[bi]
        else:
            xb, yb = Xtr, ytr
        net.fit(xb, yb, Xva, yva, verbose=verbose and k == 0, **fit_kw)
        temps.append(fit_temperature(net.logits(Xva), yva))
        members.append(net)

    model = AddresseeModel(
        std, members, temps, ngram_probe=ngram_probe, e5_probe=e5_probe
    )
    pva = model.proba_std(Xva)
    model.hi, model.lo = choose_thresholds(pva, yva, max_false_respond, max_false_ignore)

    pte = model.proba_std(Xte)
    report: dict[str, Any] = {
        "val": evaluate(pva, yva, model.hi, model.lo),
        "test": evaluate(pte, yte, model.hi, model.lo),
        "thresholds": {"hi": model.hi, "lo": model.lo},
        "temperatures": temps,
        "split_sizes": [int(len(tr)), int(len(va)), int(len(te))],
        "probes": {"char_ngram": ngram_probe is not None, "supervised_e5": e5_probe is not None},
    }
    if X_unsure is not None and len(X_unsure) > 0:
        pu = model.predict_proba(X_unsure, transcripts_unsure, E_unsure)
        report["unsure"] = evaluate_unsure(pu, model.hi, model.lo)

    model.metadata = {
        "split_sizes": report["split_sizes"],
        "val_metrics": report["val"],
        "test_metrics": report["test"],
        "probes": report["probes"],
    }
    return model, report


def load_jsonl(path: str) -> dict[str, Any]:
    """Load labeled turns (including transcripts, embeddings, sources, and UNSURE)."""
    X, y, g, src, txt, E = [], [], [], [], [], []
    Xu, txtu, Eu = [], [], []
    has_emb = True

    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            r = json.loads(line)
            lbl = r.get("label")
            feats = r.get("features")
            if feats is None:
                continue
            vec = features_to_vector(feats)
            emb = r.get("embedding")
            if emb is None:
                has_emb = False
            if lbl in CLASSES:
                X.append(vec)
                y.append(CLASSES.index(lbl))
                g.append(str(r.get("session", f"auto{len(y) // 40}")))
                src.append(str(r.get("source", "random")))
                txt.append(str(r.get("transcript", "")))
                if emb is not None:
                    E.append(np.asarray(emb, dtype=np.float64))
            elif lbl == UNSURE_LABEL:
                Xu.append(vec)
                txtu.append(str(r.get("transcript", "")))
                if emb is not None:
                    Eu.append(np.asarray(emb, dtype=np.float64))

    return {
        "X": np.asarray(X, dtype=np.float64) if X else np.zeros((0, len(FEATURE_NAMES))),
        "y": np.asarray(y, dtype=int),
        "groups": g,
        "sources": src,
        "transcripts": txt,
        "E": np.asarray(E, dtype=np.float64) if (has_emb and len(E) == len(X) and len(E) > 0) else None,
        "X_unsure": np.asarray(Xu, dtype=np.float64) if Xu else np.zeros((0, len(FEATURE_NAMES))),
        "transcripts_unsure": txtu,
        "E_unsure": np.asarray(Eu, dtype=np.float64) if (has_emb and len(Eu) == len(Xu) and len(Eu) > 0) else None,
    }


def make_synthetic(n: int = 6000, seed: int = 0, hard_frac: float = 0.20, label_noise: float = 0.03):
    """Synthetic multilingual + E5 dataset for pipeline verification only."""
    rng = np.random.default_rng(seed)
    y = (rng.random(n) < 0.5).astype(int)
    hard = rng.random(n) < hard_frac
    ai = y == 1
    B = rng.beta

    def pick(a, b):
        return np.where(ai, a, b)

    raw = {
        "intent_score": np.where(hard, B(3, 3, n), np.where(ai, B(4, 2.2, n), B(2.2, 3.5, n))),
        "semantic_to_ai_prob": np.where(hard, B(3, 3, n), np.where(ai, B(4.5, 2.5, n), B(2.5, 4, n))),
        "name_mentioned": (rng.random(n) < pick(0.22, 0.015)).astype(float),
        "secs_since_last_ai": np.where(rng.random(n) < pick(0.55, 0.15), rng.exponential(8, n), rng.uniform(40, 600, n)),
        "ai_asked_question": (rng.random(n) < pick(0.20, 0.02)).astype(float),
        "other_speaker_recent": (rng.random(n) < pick(0.04, 0.45)).astype(float),
        "peer_penalty": np.where(ai, B(1, 8, n), B(2.5, 4, n)),
        "speaker_z": rng.normal(3.5, 1.0, n),
        "utt_duration_s": np.where(ai, rng.lognormal(0.4, 0.5, n), rng.lognormal(0.9, 0.6, n)),
        "words_per_sec": np.where(ai, rng.normal(2.4, 0.5, n), rng.normal(3.1, 0.7, n)),
        "n_words": np.where(ai, rng.poisson(6, n), rng.poisson(11, n)).astype(float),
        "is_question": (rng.random(n) < pick(0.45, 0.35)).astype(float),
        "pitch_range_norm": np.where(ai, rng.normal(-0.25, 1, n), rng.normal(0.25, 1, n)),
        "rms_norm": np.where(ai, rng.normal(0.15, 1, n), rng.normal(-0.15, 1, n)),
        "keyboard_active": (rng.random(n) < pick(0.35, 0.10)).astype(float),
        "gaze_known": (rng.random(n) < 0.6).astype(float),
        "gaze_facing": (rng.random(n) < pick(0.85, 0.20)).astype(float),
        "non_latin_ratio": np.where(ai, B(1.2, 4, n), B(1.8, 3, n)),
        "command_proto_sim": np.where(hard, B(3, 3, n), np.where(ai, B(4.5, 2.0, n), B(2.0, 4.0, n))),
        "prev_turn_to_ai": (rng.random(n) < pick(0.55, 0.12)).astype(float),
        "turn_gap_s": np.where(ai, rng.exponential(12, n), rng.exponential(6, n)),
        "alternation_rate": np.where(ai, B(1, 10, n), B(2.5, 4, n)),
    }
    X = np.stack([features_to_vector({k: raw[k][i] for k in raw}) for i in range(n)])

    # Synthetic 384-dim E5 embeddings with weak directional signal + noise
    u_dir = rng.normal(0, 1, 384)
    u_dir /= np.linalg.norm(u_dir)
    sign = np.where(hard, 0.0, np.where(ai, 0.35, -0.35))
    E = rng.normal(0, 0.25, (n, 384)) + sign[:, None] * u_dir[None, :]

    ai_phrases = ["open terminal", "timer lagao 5 min", "chrome kholo", "summarize this file", "explain backpropagation"]
    hu_phrases = ["bhai ruk ja", "khana khaya kya", "wait a second yaar", "haan aa raha hoon", "tu dekh le"]
    amb_phrases = ["check karo", "aap dekh paoge na?", "wait a second", "isko dekho"]
    transcripts = [
        amb_phrases[i % len(amb_phrases)] if hard[i]
        else (ai_phrases[i % len(ai_phrases)] if ai[i] else hu_phrases[i % len(hu_phrases)])
        for i in range(n)
    ]

    flip = rng.random(n) < label_noise
    y = np.where(flip, 1 - y, y)
    groups = [f"s{i // 40}" for i in range(n)]
    sources = ["active_learning" if (i % 25 == 0) else "random" for i in range(n)]
    return X, y, groups, sources, transcripts, E


# --------------------------------------------------------------------------
# 9. CLI
# --------------------------------------------------------------------------
def _fmt(r: dict[str, Any]) -> str:
    keys = [
        "accuracy", "f1", "auc", "logloss", "ece",
        "false_respond_rate", "false_ignore_rate", "confirm_rate", "accuracy_when_decided",
    ]
    return "  ".join(f"{k}={r[k]:.4f}" for k in keys if k in r)


def _parse_hidden(spec: str) -> tuple[int, ...]:
    s = spec.strip()
    if not s or s.lower() in ("none", "linear", "0"):
        return ()
    return tuple(int(p.strip()) for p in s.split(",") if p.strip())


def cmd_demo(args) -> None:
    gradient_check()
    print("\nGenerating synthetic multilingual + E5 data ...")
    X, y, g, src, txts, E = make_synthetic(n=args.n, seed=args.seed)
    t0 = time.time()

    _, lr_rep = train_pipeline(X, y, g, sources=src, transcripts=txts, E=E, n_models=1, hidden=(), seed=args.seed, epochs=250, bag=False)
    print("[1] linear baseline (+ OOF probes)\n   test:", _fmt(lr_rep["test"]))

    ens, ens_rep = train_pipeline(X, y, g, sources=src, transcripts=txts, E=E, n_models=args.members, hidden=(64, 32), seed=args.seed, verbose=True)
    print(f"[2] bagged ensemble ({args.members} MLPs + OOF char n-gram + OOF E5 probe)\n   test:", _fmt(ens_rep["test"]))
    print(f"Thresholds: RESPOND > {ens.hi:.3f}, SILENCE < {ens.lo:.3f}")
    print(f"Total time {time.time() - t0:.1f}s")
    if args.out:
        ens.save(args.out)
        print("saved ->", args.out)


def cmd_train(args) -> None:
    d = load_jsonl(args.data)
    X, y, g, src, txts, E = d["X"], d["y"], d["groups"], d["sources"], d["transcripts"], d["E"]
    print(
        f"loaded {len(y)} labeled turns ({int(y.sum())} TO_AI, {int((1 - y).sum())} TO_HUMAN, "
        f"{len(d['X_unsure'])} UNSURE, active_learning={sum(s == 'active_learning' for s in src)})"
    )
    if len(y) < 300:
        print("WARNING: fewer than ~300 labeled turns; thresholds will be noisy.")

    _, base_rep = train_pipeline(
        X, y, g, sources=src, transcripts=txts, E=E,
        use_ngram_probe=not args.no_ngram, use_e5_probe=not args.no_e5,
        n_models=1, hidden=(), seed=args.seed, epochs=300, bag=False,
        max_false_respond=args.max_far, max_false_ignore=args.max_frr,
    )
    print("baseline val :", _fmt(base_rep["val"]))

    model, rep = train_pipeline(
        X, y, g, sources=src, transcripts=txts, E=E,
        use_ngram_probe=not args.no_ngram, use_e5_probe=not args.no_e5,
        X_unsure=d["X_unsure"], transcripts_unsure=d["transcripts_unsure"], E_unsure=d["E_unsure"],
        n_models=args.members, hidden=_parse_hidden(args.hidden),
        dropout=args.dropout, weight_decay=args.wd, seed=args.seed,
        max_false_respond=args.max_far, max_false_ignore=args.max_frr,
        epochs=args.epochs, lr=args.lr, patience=args.patience, verbose=True,
    )
    print("model    val :", _fmt(rep["val"]))
    print("model   test :", _fmt(rep["test"]))
    if "unsure" in rep:
        u = rep["unsure"]
        print(f"UNSURE ({u['n']}): confirm={u['confirm_rate']:.3f}  respond={u['respond_rate']:.3f}  silence={u['silence_rate']:.3f}")

    beats = rep["val"]["logloss"] < base_rep["val"]["logloss"]
    print(f"Baseline check: val logloss {rep['val']['logloss']:.4f} vs {base_rep['val']['logloss']:.4f} -> {'PASS' if beats else 'WARN'}")
    model.save(args.out)
    print("saved ->", args.out)


def cmd_eval(args) -> None:
    model = AddresseeModel.load(args.model)
    d = load_jsonl(args.data)
    p = model.predict_proba(d["X"], d["transcripts"], d["E"])
    res = evaluate(p, d["y"], model.hi, model.lo)
    print(f"Model ({args.model}) on {args.data}:\n  {_fmt(res)}")
    if args.compare:
        prev = AddresseeModel.load(args.compare)
        prev_res = evaluate(prev.predict_proba(d["X"], d["transcripts"], d["E"]), d["y"], prev.hi, prev.lo)
        print(f"Previous ({args.compare}):\n  {_fmt(prev_res)}")
        print(
            f"  delta logloss={res['logloss'] - prev_res['logloss']:+.4f}  "
            f"delta false_respond={res['false_respond_rate'] - prev_res['false_respond_rate']:+.4f}"
        )


def cmd_verify_log(args) -> None:
    total, mismatches = verify_log_reconstruction(args.log)
    status = "PASS" if (total > 0 and mismatches == 0) else "FAIL"
    print(f"log={args.log}  turns={total}  mismatches={mismatches}  -> {status}")


def cmd_predict(args) -> None:
    model = AddresseeModel.load(args.model)
    feats = json.loads(args.json)
    print(json.dumps(model.predict_one(feats, transcript=args.transcript), indent=2))


def cmd_kappa(args) -> None:
    def _read(p: str) -> dict[str, str]:
        out = {}
        with open(p, encoding="utf-8") as f:
            for idx, line in enumerate(f):
                if line.strip():
                    r = json.loads(line)
                    k = str(r.get("id") or r.get("audio_ref") or r.get("timestamp") or idx)
                    if "label" in r:
                        out[k] = str(r["label"])
        return out

    a, b = _read(args.file_a), _read(args.file_b)
    common = sorted(set(a) & set(b))
    if not common:
        raise SystemExit("No overlapping turn IDs between files.")
    k = cohens_kappa([a[i] for i in common], [b[i] for i in common])
    agree = sum(a[i] == b[i] for i in common) / len(common)
    print(f"n={len(common)}  agreement={agree:.4f}  kappa={k:.4f}  -> {'PASS (>=0.80)' if k >= 0.80 else 'FAIL (<0.80)'}")


def cmd_shadow(args) -> None:
    nn_w = old_w = wrong = tot = 0
    with open(args.data, encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            r = json.loads(line)
            lbl, nn_d, old_d = r.get("label"), r.get("nn_decision"), r.get("old_arbiter_decision")
            if lbl not in CLASSES or not nn_d or not old_d or nn_d == old_d:
                continue
            tot += 1
            want = "RESPOND" if lbl == "TO_AI" else "SILENCE"
            if nn_d == want and old_d != want:
                nn_w += 1
            elif old_d == want and nn_d != want:
                old_w += 1
            else:
                wrong += 1
    print(f"disagreements={tot}  nn_right={nn_w}  old_right={old_w}  other={wrong}  -> {'PASS' if nn_w > old_w else 'FAIL'}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("demo")
    d.add_argument("--n", type=int, default=6000)
    d.add_argument("--seed", type=int, default=0)
    d.add_argument("--members", type=int, default=5)
    d.add_argument("--out", default="")
    d.set_defaults(fn=cmd_demo)

    sub.add_parser("gradcheck").set_defaults(fn=lambda a: gradient_check())

    vl = sub.add_parser("verify-log")
    vl.add_argument("--log", required=True)
    vl.set_defaults(fn=cmd_verify_log)

    t = sub.add_parser("train")
    t.add_argument("--data", required=True)
    t.add_argument("--out", default="addressee_model.npz")
    t.add_argument("--members", type=int, default=5)
    t.add_argument("--hidden", default="64,32")
    t.add_argument("--dropout", type=float, default=0.15)
    t.add_argument("--wd", type=float, default=1e-3)
    t.add_argument("--lr", type=float, default=3e-3)
    t.add_argument("--epochs", type=int, default=400)
    t.add_argument("--patience", type=int, default=40)
    t.add_argument("--no-ngram", action="store_true")
    t.add_argument("--no-e5", action="store_true")
    t.add_argument("--seed", type=int, default=0)
    t.add_argument("--max-far", type=float, default=0.02)
    t.add_argument("--max-frr", type=float, default=0.03)
    t.set_defaults(fn=cmd_train)

    ev = sub.add_parser("eval")
    ev.add_argument("--model", required=True)
    ev.add_argument("--data", required=True)
    ev.add_argument("--compare", default="")
    ev.set_defaults(fn=cmd_eval)

    p = sub.add_parser("predict")
    p.add_argument("--model", required=True)
    p.add_argument("--json", required=True)
    p.add_argument("--transcript", default="")
    p.set_defaults(fn=cmd_predict)

    k = sub.add_parser("kappa")
    k.add_argument("file_a")
    k.add_argument("file_b")
    k.set_defaults(fn=cmd_kappa)

    s = sub.add_parser("shadow")
    s.add_argument("--data", required=True)
    s.set_defaults(fn=cmd_shadow)

    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()