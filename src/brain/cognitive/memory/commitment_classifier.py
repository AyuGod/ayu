"""
Dual-Stage Commitment Classifier (Stage 1 Local Math/ONNX -> Stage 2 Cached LLM Verification).

Stage 0: Fast noise, phatic, and non-deliverable venting gate (0 ms, 0 tokens).
Stage 1: Structural EN/Hinglish action+deadline scoring paired with local ONNX
         `multilingual-e5-small` cosine prototype margin (< 1 ms when embedded).
Stage 2: Cached Gemini Flash Lite (`gemini-3.5-flash-lite`) cross-check for
         ambiguous grey-zone messages and thread-scoped reply relation checks
         (`COMPLETED`, `DEFERRED_RESCHEDULE`, `ACKNOWLEDGED_STILL_OPEN`, `UNRELATED_TOPIC`).
         Offline / missing-key mode strictly rejects grey-zone candidates to avoid spam.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import os
import re
import sqlite3
import threading
import time
import unicodedata
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from brain.cognitive.security.pseudonymizer import scrub_secrets
from brain.cognitive.utils import norm

logger = logging.getLogger("AYU.Cognitive.CommitmentClassifier")

_NLI_INTENT_HYPOTHESES: dict[str, str] = {
    "DONE": "The sender says the task is already finished, sent, uploaded, or completed.",
    "DEFERRED": "The sender says they will do the task later, tomorrow, or in the future.",
    "DELEGATED": "The sender is asking or waiting for the other person to do the task or reply.",
    "RECEIPT_ACK": "The sender confirms they received or got the file or message.",
    "SELF_PROMISE": "The sender promises or commits to doing a task or sending something.",
    "WAITING_ON_OTHER": "The sender is waiting on someone else to send something or act.",
    "INCOMING_REQUEST": "The sender is asking or requesting the recipient to do a task or reply.",
    "NONE": "This is casual banter, venting, scolding, or a greeting with no actionable task.",
}


def _unicode_signals(text: str) -> dict[str, Any]:
    """Script-agnostic Unicode tokenization, Shannon entropy, and punctuation signals."""
    tokens: list[str] = []
    cur: list[str] = []
    has_question = False
    has_digit = False
    for ch in text or "":
        if ch.isalnum():
            cur.append(ch.lower())
            if ch.isdigit():
                has_digit = True
        else:
            if cur:
                tokens.append("".join(cur))
                cur.clear()
            if unicodedata.category(ch).startswith("P") and "QUESTION" in unicodedata.name(ch, ""):
                has_question = True
    if cur:
        tokens.append("".join(cur))

    char_counts: dict[str, int] = {}
    for ch in (text or "").lower():
        if not ch.isspace():
            char_counts[ch] = char_counts.get(ch, 0) + 1
    total = sum(char_counts.values())
    entropy = 0.0
    if total > 0:
        for cnt in char_counts.values():
            p = cnt / total
            entropy -= p * math.log2(p)
    return {
        "tokens": tokens,
        "token_count": len(tokens),
        "has_question": has_question,
        "has_digit": has_digit,
        "char_entropy": entropy,
    }


@dataclass(frozen=True)
class ClassificationVerdict:
    decision: str          # "FAST_ACCEPT" | "AMBIGUOUS" | "REJECT"
    is_commitment: bool
    suggested_ctype: str   # "SELF_PROMISE" | "WAITING_ON_OTHER" | "INCOMING_REQUEST" | "NONE"
    confidence: float
    reason: str
    due_hint: str = ""
    used_llm: bool = False


def _default_router_llm_verifier(system_prompt: str, user_prompt: str) -> dict[str, Any] | None:
    """Invoke A.Y.U. configured LLM router first, falling back to direct Gemini Flash Lite."""
    try:
        from routers.llm_router import dispatch_llm_completion
    except ImportError:
        try:
            from src.routers.llm_router import dispatch_llm_completion
        except ImportError:
            dispatch_llm_completion = None  # type: ignore[assignment]

    if dispatch_llm_completion is not None:
        try:
            coro = dispatch_llm_completion(
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                max_tokens=200,
                temperature=0.0,
                escalate=False,
                enable_prompt_cache=False,
            )
            if asyncio.iscoroutine(coro):
                try:
                    asyncio.get_running_loop()
                    with ThreadPoolExecutor(max_workers=1) as pool:
                        resp = pool.submit(asyncio.run, coro).result(timeout=20.0)
                except RuntimeError:
                    resp = asyncio.run(coro)
            else:
                resp = coro
            raw = str(getattr(resp, "content", "") or "").strip()
            if raw:
                start = raw.find("{")
                end = raw.rfind("}")
                if start != -1 and end > start:
                    parsed = json.loads(raw[start : end + 1])
                    if isinstance(parsed, dict):
                        return parsed
        except Exception as exc:
            logger.debug("[CommitmentClassifier] Router LLM verifier note: %s", exc)

    return _default_gemini_commitment_verifier(system_prompt, user_prompt)


def _default_gemini_commitment_verifier(system_prompt: str, user_prompt: str) -> dict[str, Any] | None:
    """Query Gemini Flash Lite (`gemini-3.5-flash-lite`) if an API key is configured; returns None offline."""
    api_key = ""
    for mod_name in ("src.speech.gemini", "speech.gemini"):
        try:
            mod = __import__(mod_name, fromlist=["get_gemini_api_key"])
            api_key = (mod.get_gemini_api_key() or "").strip()
            if api_key:
                break
        except Exception:
            pass
    if not api_key:
        api_key = (
            os.environ.get("GEMINI_API_KEY_MAIN")
            or os.environ.get("GEMINI_API_KEY")
            or os.environ.get("GOOGLE_API_KEY")
            or ""
        ).strip()
    if not api_key:
        return None

    try:
        from google import genai
        from google.genai import types as gtypes

        client = genai.Client(api_key=api_key)
        for model in ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite"):
            try:
                resp = client.models.generate_content(
                    model=model,
                    contents=user_prompt,
                    config=gtypes.GenerateContentConfig(
                        system_instruction=system_prompt,
                        temperature=0.0,
                        max_output_tokens=180,
                        response_mime_type="application/json",
                    ),
                )
                raw_txt = (getattr(resp, "text", None) or "").strip()
                if not raw_txt:
                    continue
                if raw_txt.startswith("```"):
                    raw_txt = raw_txt.strip("`").removeprefix("json").strip()
                data = json.loads(raw_txt)
                if isinstance(data, dict):
                    return data
            except Exception as inner:
                logger.debug("[CommitmentClassifier] Gemini model '%s' failed: %s", model, inner)
    except Exception as exc:
        logger.debug("[CommitmentClassifier] Gemini verifier unavailable: %s", exc)
    return None


class DualCommitmentClassifier:
    """
    Two-stage local-math + cached-LLM commitment gatekeeper.
    Supports both synchronous verification (tests) and non-blocking async queuing.
    """

    def __init__(
        self,
        *,
        embedder: Any | None = None,
        llm_verifier: Callable[[str, str], dict[str, Any] | None] | None = None,
        cache_path: Path | None = None,
        use_default_llm: bool = True,
        conn: sqlite3.Connection | None = None,
        max_learned: int = 200,
    ) -> None:
        self.embedder = embedder
        self.llm_verifier = llm_verifier or (_default_router_llm_verifier if use_default_llm else None)
        self.cache_path = Path(cache_path) if cache_path else None
        self.conn = conn
        self.max_learned = max(20, int(max_learned))
        self._pos_vecs: np.ndarray | None = None
        self._neg_vecs: np.ndarray | None = None
        self._intent_vecs: dict[str, np.ndarray] = {}
        self._learned_vecs: dict[str, np.ndarray] = {}
        self._cache_lock = threading.RLock()
        self._cache: dict[str, dict[str, Any]] = {}
        self._executor: ThreadPoolExecutor | None = None
        self._load_cache()
        self._load_learned_prototypes()

    def _load_cache(self) -> None:
        if not self.cache_path or not self.cache_path.is_file():
            return
        with self._cache_lock:
            try:
                data = json.loads(self.cache_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self._cache = data
            except Exception:
                self._cache = {}

    def _save_cache(self) -> None:
        if not self.cache_path:
            return
        with self._cache_lock:
            try:
                self.cache_path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.cache_path.with_suffix(".tmp")
                tmp.write_text(json.dumps(self._cache, ensure_ascii=False, indent=2), encoding="utf-8")
                os.replace(tmp, self.cache_path)
            except Exception:
                pass

    def _has_semantic_embedder(self) -> bool:
        if self.embedder is None:
            return False
        ver = str(getattr(self.embedder, "model_version", ""))
        return not ver.startswith("hashing-stub")

    def _load_learned_prototypes(self) -> None:
        if not self.conn:
            return
        with self._cache_lock:
            try:
                cur = self.conn.execute(
                    "SELECT label, vec_blob FROM commitment_learned_prototypes ORDER BY updated_ts DESC LIMIT ?",
                    (self.max_learned,),
                )
                grouped: dict[str, list[np.ndarray]] = {}
                for lbl, blob in cur.fetchall():
                    if not blob:
                        continue
                    arr = np.frombuffer(blob, dtype=np.float32).copy()
                    if arr.size > 0:
                        grouped.setdefault(str(lbl), []).append(arr)
                self._learned_vecs = {k: np.stack(v).astype(np.float32) for k, v in grouped.items() if v}
            except sqlite3.Error:
                pass

    def learn_exemplar(
        self,
        label: str,
        text: str,
        *,
        confidence: float = 0.9,
        vec: np.ndarray | None = None,
    ) -> None:
        """Persist a high-confidence LLM verdict vector so Tier 1 recognizes similar slang locally next time."""
        if not label or confidence < 0.85 or not self._has_semantic_embedder():
            return
        clean = norm(scrub_secrets(text or "")[0])
        if not clean:
            return
        try:
            v = vec
            if v is None:
                emb = self.embedder
                if emb is None:
                    return
                v = emb.embed(clean, mode="passage")
            arr = np.asarray(v, dtype=np.float32).reshape(-1)
            n = float(np.linalg.norm(arr))
            if n <= 1e-9:
                return
            arr = (arr / n).astype(np.float32)
        except Exception:
            return

        with self._cache_lock:
            existing = self._learned_vecs.get(label)
            if existing is not None and len(existing) > 0:
                sims = existing @ arr
                if float(np.max(sims)) >= 0.96:
                    return
                self._learned_vecs[label] = np.vstack([existing, arr[None, :]]).astype(np.float32)
            else:
                self._learned_vecs[label] = arr[None, :].astype(np.float32)

            if self.conn:
                try:
                    with self.conn:
                        self.conn.execute(
                            """
                            INSERT INTO commitment_learned_prototypes (label, text_preview, vec_blob, confidence, hits, updated_ts)
                            VALUES (?, ?, ?, ?, 1, ?)
                            """,
                            (label, clean[:120], arr.tobytes(), float(confidence), time.time()),
                        )
                        self.conn.execute(
                            """
                            DELETE FROM commitment_learned_prototypes
                            WHERE id NOT IN (
                                SELECT id FROM commitment_learned_prototypes ORDER BY updated_ts DESC LIMIT ?
                            )
                            """,
                            (self.max_learned,),
                        )
                except sqlite3.Error:
                    pass

    def _match_learned(self, q_arr: np.ndarray, candidates: tuple[str, ...] | None = None) -> tuple[str, float]:
        """Return (best_learned_label, best_sim) across learned slang vectors."""
        with self._cache_lock:
            if not self._learned_vecs:
                return "UNKNOWN", 0.0
            best_lbl, best_sim = "UNKNOWN", 0.0
            keys = candidates or tuple(self._learned_vecs.keys())
            for lbl in keys:
                mat = self._learned_vecs.get(lbl)
                if mat is not None and len(mat) > 0 and mat.shape[1] == q_arr.shape[0]:
                    s = float(np.max(mat @ q_arr))
                    if s > best_sim:
                        best_lbl, best_sim = lbl, s
            return best_lbl, best_sim

    def _ensure_prototypes(self) -> bool:
        """Return True if local NLI or learned vectors are available."""
        try:
            from brain.cognitive.memory.nli_classifier import get_nli_classifier

            if get_nli_classifier() is not None:
                return True
        except Exception:
            pass
        return bool(self._learned_vecs)

    def classify_intent(
        self,
        text: str,
        *,
        candidates: tuple[str, ...] | None = None,
        vec: np.ndarray | None = None,
    ) -> tuple[str, float, float]:
        """
        Multilingual ONNX NLI Cross-Encoder intent classifier (with learned-vector fallback).
        Returns (best_label, best_prob, margin_over_second_best).
        """
        labels = candidates or tuple(k for k in _NLI_INTENT_HYPOTHESES if k != "NONE")
        try:
            from brain.cognitive.memory.nli_classifier import get_nli_classifier

            nli = get_nli_classifier()
            if nli is not None:
                hyp_map = {lbl: _NLI_INTENT_HYPOTHESES[lbl] for lbl in labels if lbl in _NLI_INTENT_HYPOTHESES}
                if hyp_map:
                    return nli.classify_best(text, hyp_map)
        except Exception:
            pass

        emb = self.embedder
        if not self._learned_vecs or emb is None or not self._has_semantic_embedder():
            return "UNKNOWN", 0.0, 0.0
        try:
            q = vec if vec is not None else emb.embed(text, mode="query")
            q_arr = np.asarray(q, dtype=np.float32)
            n = float(np.linalg.norm(q_arr))
            if n <= 1e-9:
                return "UNKNOWN", 0.0, 0.0
            q_arr = q_arr / n
            lbl, sim = self._match_learned(q_arr, candidates=labels)
            return lbl, sim, sim
        except Exception:
            return "UNKNOWN", 0.0, 0.0

    def semantic_margin(self, text: str, vec: np.ndarray | None = None) -> float | None:
        """Compute NLI commitment vs non-commitment margin in [-1.0, 1.0]."""
        try:
            from brain.cognitive.memory.nli_classifier import get_nli_classifier

            nli = get_nli_classifier()
            if nli is not None:
                p_pos, p_neg = nli.score_hypotheses(
                    text,
                    [
                        "This message is an actionable commitment, promise, request, or task update.",
                        _NLI_INTENT_HYPOTHESES["NONE"],
                    ],
                )
                return float(p_pos - 0.85 * p_neg)
        except Exception:
            pass
        return None

    def stage1_screen(
        self,
        text: str,
        *,
        direction: str = "outgoing",
        lexical_hits: dict[str, bool] | None = None,
        deadline_src: str = "DEFAULT",
        vec: np.ndarray | None = None,
    ) -> ClassificationVerdict:
        """Pure Unicode structural screen + local ONNX NLI Cross-Encoder (zero commitment.map regexes)."""
        clean = norm(text)
        sig = _unicode_signals(clean)
        tokens = sig["tokens"]
        is_semantic = self._has_semantic_embedder()

        # Step 0: Reject empty, emoji-only, or ultra-low-entropy 1-token micro-turns
        if not tokens or sig["char_entropy"] < 1.2 or (len(tokens) <= 1 and len(tokens[0]) <= 3 and not sig["has_question"]):
            return ClassificationVerdict("REJECT", False, "NONE", 0.95, "phatic_or_insufficient_content")

        # Learned slang fast-path (< 3 ms)
        emb = self.embedder
        if is_semantic and self._learned_vecs and (vec is not None or emb is not None):
            try:
                q_v = vec if vec is not None else emb.embed(clean, mode="query")  # type: ignore[union-attr]
                q_arr = np.asarray(q_v, dtype=np.float32).reshape(-1)
                qn = float(np.linalg.norm(q_arr))
                if qn > 1e-9:
                    q_arr = q_arr / qn
                    l_cands = ("WAITING_ON_OTHER", "INCOMING_REQUEST", "NONE") if direction == "incoming" else ("SELF_PROMISE", "WAITING_ON_OTHER", "NONE")
                    l_lbl, l_sim = self._match_learned(q_arr, candidates=l_cands)
                    if l_sim >= 0.88:
                        if l_lbl == "NONE":
                            return ClassificationVerdict("REJECT", False, "NONE", 0.90, f"learned_reject={l_sim:.3f}")
                        return ClassificationVerdict("FAST_ACCEPT", True, l_lbl, 0.88, f"learned_slang:{l_lbl}={l_sim:.3f}")
            except Exception:
                pass

        # Fast promise + explicit deadline path (avoids NLI neutral bias on short future promises)
        lex = lexical_hits or {}
        has_dl = deadline_src != "DEFAULT" or bool(re.search(r"\b(?:today|tonight|tomorrow)\b", clean))
        if has_dl and len(tokens) >= 4:
            if direction == "incoming" and re.search(r"\b(?:i\s+will|i'll|i'm\s+gonna|i\s+am\s+going\s+to)\b", clean) and not lex.get("deleg"):
                return ClassificationVerdict("FAST_ACCEPT", True, "WAITING_ON_OTHER", 0.85, "explicit_incoming_promise")
            if direction == "outgoing" and (lex.get("fut") or re.search(r"\b(?:i\s+will|i'll|i'm\s+gonna|i\s+am\s+going\s+to)\b", clean)):
                return ClassificationVerdict("FAST_ACCEPT", True, "SELF_PROMISE", 0.88, "explicit_self_promise")

        # Local ONNX NLI Cross-Encoder screening (3-class P(entailment))
        cands = ("WAITING_ON_OTHER", "INCOMING_REQUEST", "NONE") if direction == "incoming" else ("SELF_PROMISE", "WAITING_ON_OTHER", "NONE")
        lbl, prob, margin = self.classify_intent(clean, candidates=cands, vec=vec)
        if lbl != "UNKNOWN":
            if lbl == "NONE":
                if has_dl and len(tokens) >= 4:
                    return ClassificationVerdict("AMBIGUOUS", False, "INCOMING_REQUEST" if direction == "incoming" else "SELF_PROMISE", 0.52, "nli_none_with_deadline")
                return ClassificationVerdict("REJECT", False, "NONE", max(0.80, prob), f"nli_reject={prob:.3f}")
            if prob >= 0.45 and margin >= 0.12:
                return ClassificationVerdict("FAST_ACCEPT", True, lbl, prob, f"nli_intent:{lbl}={prob:.3f}")
            if prob >= 0.25 or (len(tokens) >= 4 and (sig["has_question"] or has_dl)):
                return ClassificationVerdict("AMBIGUOUS", False, lbl, prob, f"nli_grey_zone:{lbl}={prob:.3f}")
            return ClassificationVerdict("REJECT", False, "NONE", 1.0 - prob, f"nli_low={prob:.3f}")

        # Fallback if NLI is unavailable (e.g., stripped test env without onnxruntime)
        if deadline_src in ("RELATIVE", "EXPLICIT", "WEEKDAY") or lex.get("fut") or lex.get("deleg"):
            ctype = "INCOMING_REQUEST" if direction == "incoming" else ("WAITING_ON_OTHER" if lex.get("deleg") else "SELF_PROMISE")
            return ClassificationVerdict("AMBIGUOUS", False, ctype, 0.54, "offline_nli_unavailable")
        return ClassificationVerdict("REJECT", False, "NONE", 0.85, "no_commitment_signal")

    def verify_with_llm(
        self,
        text: str,
        *,
        direction: str = "outgoing",
        context_lines: Sequence[str] = (),
    ) -> ClassificationVerdict:
        """Stage 2 cross-check via cached LLM router; learns high-confidence slang for Tier 1."""
        scrubbed, _ = scrub_secrets(text or "")
        sig = _unicode_signals(norm(scrubbed))
        ctx_list = [scrub_secrets(c)[0][:140] for c in context_lines if c and str(c).strip()][-5:]
        ctx_key = "|".join(norm(c) for c in ctx_list) if (ctx_list and sig["token_count"] <= 4) else ""
        key = hashlib.sha256(f"{direction}:{norm(scrubbed)}||{ctx_key}".encode("utf-8", errors="ignore")).hexdigest()[:24]
        with self._cache_lock:
            cached = self._cache.get(key)
        if isinstance(cached, dict):
            return ClassificationVerdict(
                decision="FAST_ACCEPT" if cached.get("is_commitment") else "REJECT",
                is_commitment=bool(cached.get("is_commitment")),
                suggested_ctype=str(cached.get("ctype") or "NONE"),
                confidence=float(cached.get("confidence", 0.8)),
                reason=f"cached_llm:{cached.get('reason', '')}",
                due_hint=str(cached.get("due_hint") or ""),
                used_llm=True,
            )

        if not self.llm_verifier:
            return ClassificationVerdict("REJECT", False, "NONE", 0.70, "offline_strict_reject", used_llm=False)

        sys_p = (
            "You classify chat messages in ANY language or slang for an AI personal assistant commitment ledger. "
            "Determine if the message represents a REAL actionable promise, task obligation, or deadline request "
            "(NOT casual politeness, venting/scolding, jokes, or banter). "
            'Return strict JSON: {"is_commitment": bool, "ctype": "SELF_PROMISE"|"WAITING_ON_OTHER"|"INCOMING_REQUEST"|"NONE", '
            '"confidence": float, "due_hint": string, "due_offset_hours": number|null, "reason": string}.'
        )
        ctx_block = ("\nRecent thread context:\n" + "\n".join(f"- {c}" for c in ctx_list)) if ctx_list else ""
        usr_p = f"Direction: {direction}{ctx_block}\nMessage: {scrubbed[:400]}"
        res = self.llm_verifier(sys_p, usr_p)
        if not isinstance(res, dict):
            return ClassificationVerdict("REJECT", False, "NONE", 0.70, "llm_unavailable_strict_reject", used_llm=False)

        is_c = bool(res.get("is_commitment", False))
        ctype = str(res.get("ctype") or ("INCOMING_REQUEST" if direction == "incoming" else "SELF_PROMISE"))
        if not is_c:
            ctype = "NONE"
        due_hint = str(res.get("due_hint") or "")
        if not due_hint and isinstance(res.get("due_offset_hours"), (int, float)):
            due_hint = f"in {float(res['due_offset_hours']):.2f} hours"
        conf = float(res.get("confidence", 0.85))
        entry = {
            "is_commitment": is_c,
            "ctype": ctype,
            "confidence": conf,
            "due_hint": due_hint,
            "reason": str(res.get("reason") or "llm_verified")[:120],
        }
        with self._cache_lock:
            self._cache[key] = entry
        self._save_cache()
        self.learn_exemplar(ctype if is_c else "NONE", scrubbed, confidence=conf)
        return ClassificationVerdict(
            decision="FAST_ACCEPT" if is_c else "REJECT",
            is_commitment=is_c,
            suggested_ctype=ctype,
            confidence=entry["confidence"],
            reason=entry["reason"],
            due_hint=entry["due_hint"],
            used_llm=True,
        )

    def submit_async(self, fn: Callable[[], None]) -> None:
        """Queue non-blocking Stage-2 verification callback on bounded background executor."""
        if self._executor is None:
            self._executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="AYUCommitVerify")
        self._executor.submit(fn)

    def classify_reply_relation(
        self,
        commitment_title: str,
        reply_text: str,
        *,
        is_done_lexical: bool = False,
        is_defer_lexical: bool = False,
    ) -> dict[str, Any]:
        """
        Thread-scoped multilingual reply relation check against an open commitment:
        Returns {"relation": "COMPLETED"|"DEFERRED_RESCHEDULE"|"ACKNOWLEDGED_STILL_OPEN"|"UNRELATED_TOPIC", "due_hint": str}.
        """
        clean_reply = norm(reply_text)
        sig = _unicode_signals(clean_reply)
        tokens = sig["tokens"]
        meaningful = [tok for tok in tokens if len(tok) >= 2]
        if not meaningful:
            return {"relation": "UNRELATED_TOPIC", "due_hint": ""}

        if is_done_lexical and not is_defer_lexical:
            return {"relation": "COMPLETED", "due_hint": ""}

        c_tokens = {tok for tok in _unicode_signals(norm(commitment_title))["tokens"] if len(tok) >= 3}
        overlap = len(c_tokens & set(meaningful))
        intent_lbl, intent_prob, intent_margin = self.classify_intent(
            clean_reply, candidates=("DONE", "DEFERRED", "DELEGATED", "RECEIPT_ACK", "NONE")
        )

        if intent_lbl == "DONE" and intent_prob >= 0.18 and intent_margin >= 0.03 and not is_defer_lexical:
            return {"relation": "COMPLETED", "due_hint": ""}

        if is_defer_lexical and not is_done_lexical and (overlap > 0 or intent_prob >= 0.45):
            return {"relation": "DEFERRED_RESCHEDULE", "due_hint": clean_reply}

        if not self.llm_verifier:
            if overlap == 0 and intent_prob < 0.55 and not is_defer_lexical:
                return {"relation": "UNRELATED_TOPIC", "due_hint": ""}
            if is_defer_lexical:
                return {"relation": "DEFERRED_RESCHEDULE", "due_hint": clean_reply}
            if intent_lbl == "DEFERRED" and intent_prob >= 0.55 and intent_margin >= 0.10:
                return {"relation": "DEFERRED_RESCHEDULE", "due_hint": clean_reply}
            return {"relation": "UNRELATED_TOPIC", "due_hint": ""}

        c_scrub, _ = scrub_secrets(commitment_title[:240])
        r_scrub, _ = scrub_secrets(reply_text[:300])
        cache_key = hashlib.sha256(f"rel:{norm(c_scrub)}||{norm(r_scrub)}".encode("utf-8", errors="ignore")).hexdigest()[:24]
        with self._cache_lock:
            cached = self._cache.get(cache_key)
        if isinstance(cached, dict) and cached.get("relation"):
            return cached

        sys_p = (
            "Given an open commitment title and a later message in any language in the same chat thread, "
            "classify how the reply relates to that specific commitment. "
            'Return strict JSON: {"relation": "COMPLETED"|"DEFERRED_RESCHEDULE"|"ACKNOWLEDGED_STILL_OPEN"|"UNRELATED_TOPIC", '
            '"due_hint": string, "due_offset_hours": number|null}.'
        )
        usr_p = f"Open Commitment: {c_scrub}\nReply: {r_scrub}"
        res = self.llm_verifier(sys_p, usr_p)
        if isinstance(res, dict):
            rel = str(res.get("relation") or "UNRELATED_TOPIC").upper().strip()
            if rel not in ("COMPLETED", "DEFERRED_RESCHEDULE", "ACKNOWLEDGED_STILL_OPEN", "UNRELATED_TOPIC"):
                rel = "UNRELATED_TOPIC"
            due_hint = str(res.get("due_hint") or "")
            if not due_hint and isinstance(res.get("due_offset_hours"), (int, float)):
                due_hint = f"in {float(res['due_offset_hours']):.2f} hours"
            out = {"relation": rel, "due_hint": due_hint}
            with self._cache_lock:
                self._cache[cache_key] = out
            self._save_cache()
            if rel == "COMPLETED":
                self.learn_exemplar("DONE", r_scrub, confidence=0.90)
            elif rel == "DEFERRED_RESCHEDULE":
                self.learn_exemplar("DEFERRED", r_scrub, confidence=0.90)
            return out

        return {"relation": "UNRELATED_TOPIC", "due_hint": ""}


__all__ = ["ClassificationVerdict", "DualCommitmentClassifier"]
