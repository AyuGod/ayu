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

import hashlib
import json
import logging
import os
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

from brain.cognitive.security.pseudonymizer import scrub_secrets
from brain.cognitive.utils import norm

logger = logging.getLogger("AYU.Cognitive.CommitmentClassifier")

# Meaningful deliverable/action verbs (EN + Hinglish)
_ACTION_RE = re.compile(
    r"\b(?:"
    r"send|share|deliver|submit|finish|complete|fix|check|review|upload|attach|"
    r"pay|prepare|write|call|meet|update|confirm|forward|email|mail|bring|drop|"
    r"sign|fill|solve|deploy|push|create|make|Arrange|handle|resolve|reply|"
    r"bhej(?:na|unga|ungi|ta|ti|do|dena|dijiye|diya)?|"
    r"kar(?:na|unga|ungi|ta|ti|do|dena|dijiye|diya)?|"
    r"dekh(?:na|unga|ungi|ta|ti|lo|lena)?|"
    r"bata(?:na|unga|ungi|o|do|dena)?|"
    r"likh|bna|bhijwa|laa?na|nikal|mil"
    r")\b",
    re.IGNORECASE,
)

# Clear scolding / irritation / casual venting without an action promise
_VENTING_RE = re.compile(
    r"\b(?:"
    r"dimag\s*kharab|dimaag\s*kharab|pagal|bakwas|bkwas|chup|nikal\s*ja|"
    r"mat\s+k(?:a)?r(?:o)?|mt\s+kr(?:o)?|kya\s+bakwas|bhakk|pagalpan"
    r")\b",
    re.IGNORECASE,
)

_PHATIC_ONLY_WORDS: frozenset[str] = frozenset({
    "ok", "okay", "k", "kk", "hmm", "hm", "hmmm", "yes", "yeah", "yep", "no",
    "nope", "nah", "hi", "hey", "hello", "hlo", "please", "plz", "pls", "kindly",
    "thanks", "thank", "you", "thx", "ty", "sorry", "srry", "bye", "gn", "gm",
    "good", "morning", "night", "nice", "great", "cool", "done", "noted",
    "accha", "acha", "theek", "thik", "hai", "haan", "ha", "ji", "bhai",
    "bro", "sir", "maam", "mam", "ji", "re", "yaar", "yar", "me", "mein", "ko",
    "ki", "ka", "ke", "se", "to", "for", "and", "or", "the", "a", "an", "is",
})

_STRONG_DELEG_RE = re.compile(
    r"(?:\b(?:can|could|would|will)\s+you\b|\blet me know\b|"
    r"\bwaiting\s+(?:on|for)\s+you\b|\bneed\s+(?:it|this|you to)\b|"
    r"\bbhej\s+(?:do|dena|dijiye)\b|\bbata\s+(?:do|dena|dijiye)\b|\bkab\s+tak\b)"
)

_PROMISE_PRONOUN_RE = re.compile(
    r"(?:\b(?:i'll|i will|i'm going to|i gonna|ill)\b|\b(?:let me (?!know\b)\w+|get back to you|revert)\b|"
    r"\b(?:dunga|dungi|karunga|karungi|bhejunga|bhejungi|dekhunga|dekhungi|bataunga|bataungi)\b|"
    r"\b(?:karta|karti|dekhta|dekhti|bhejta|bhejti)\s+h(?:u|oon|un)\b)"
)

_POSITIVE_PROTOTYPES: Tuple[str, ...] = (
    "I will send or complete this work for you tomorrow or later",
    "Please send the document, report, or details by this evening",
    "Main kal ya shaam tak kaam karke bhej dunga",
    "Waiting for you to fix, check, or share the file with me",
    "Could you call me back or review the project before deadline",
    "Already sent the file and finished the pending task",
)

_NEGATIVE_PROTOTYPES: Tuple[str, ...] = (
    "Ok please thanks sorry hi hello good night",
    "Dimag kharab mat karo raat me stop irritating me",
    "Casual banter joke laughing nothing important to do",
    "Kya haal hai bhai kaise ho random greeting",
)


@dataclass(frozen=True)
class ClassificationVerdict:
    decision: str          # "FAST_ACCEPT" | "AMBIGUOUS" | "REJECT"
    is_commitment: bool
    suggested_ctype: str   # "SELF_PROMISE" | "WAITING_ON_OTHER" | "INCOMING_REQUEST" | "NONE"
    confidence: float
    reason: str
    due_hint: str = ""
    used_llm: bool = False


def _default_gemini_commitment_verifier(system_prompt: str, user_prompt: str) -> Optional[Dict[str, Any]]:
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
        embedder: Optional[Any] = None,
        llm_verifier: Optional[Callable[[str, str], Optional[Dict[str, Any]]]] = None,
        cache_path: Optional[Path] = None,
        use_default_llm: bool = True,
    ) -> None:
        self.embedder = embedder
        self.llm_verifier = llm_verifier or (_default_gemini_commitment_verifier if use_default_llm else None)
        self.cache_path = Path(cache_path) if cache_path else None
        self._pos_vecs: Optional[np.ndarray] = None
        self._neg_vecs: Optional[np.ndarray] = None
        self._cache: Dict[str, Dict[str, Any]] = {}
        self._executor: Optional[ThreadPoolExecutor] = None
        self._load_cache()

    def _load_cache(self) -> None:
        if not self.cache_path or not self.cache_path.is_file():
            return
        try:
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self._cache = data
        except Exception:
            self._cache = {}

    def _save_cache(self) -> None:
        if not self.cache_path:
            return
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

    def _ensure_prototypes(self) -> bool:
        emb = self.embedder
        if emb is None or not self._has_semantic_embedder():
            return False
        if self._pos_vecs is not None and self._neg_vecs is not None:
            return True
        try:
            self._pos_vecs = emb.embed_batch(list(_POSITIVE_PROTOTYPES), mode="passage")
            self._neg_vecs = emb.embed_batch(list(_NEGATIVE_PROTOTYPES), mode="passage")
            return True
        except Exception as exc:
            logger.debug("[CommitmentClassifier] Prototype embed failed: %s", exc)
            return False

    def semantic_margin(self, text: str, vec: Optional[np.ndarray] = None) -> Optional[float]:
        """Compute cosine similarity margin between positive and negative commitment prototypes."""
        emb = self.embedder
        if not self._ensure_prototypes() or self._pos_vecs is None or self._neg_vecs is None:
            return None
        try:
            q = vec
            if q is None:
                if emb is None:
                    return None
                q = emb.embed(text, mode="query")
            q_arr = np.asarray(q, dtype=np.float32)
            n = float(np.linalg.norm(q_arr))
            if n <= 1e-9:
                return None
            q_arr = q_arr / n
            pos_max = float(np.max(self._pos_vecs @ q_arr))
            neg_max = float(np.max(self._neg_vecs @ q_arr))
            return pos_max - 0.85 * neg_max
        except Exception:
            return None

    def stage1_screen(
        self,
        text: str,
        *,
        direction: str = "outgoing",
        lexical_hits: Optional[Dict[str, bool]] = None,
        deadline_src: str = "DEFAULT",
        vec: Optional[np.ndarray] = None,
    ) -> ClassificationVerdict:
        """Fast Step-0 + Stage-1 structural & ONNX prototype screen (< 2ms)."""
        clean = norm(text)
        tokens = re.findall(r"[a-z0-9']+", clean)
        meaningful = [tok for tok in tokens if tok not in _PHATIC_ONLY_WORDS and len(tok) >= 2]

        # Step 0: Reject trivial / pure politeness ("Please", "Ok thanks", emoji-only)
        if not meaningful or (len(tokens) <= 2 and not _ACTION_RE.search(clean)):
            return ClassificationVerdict("REJECT", False, "NONE", 0.95, "phatic_or_insufficient_content")

        # Venting / scolding without clear action deliverable -> reject
        if _VENTING_RE.search(clean) and not _ACTION_RE.search(clean):
            return ClassificationVerdict("REJECT", False, "NONE", 0.92, "non_action_venting")

        lex = lexical_hits or {}
        has_action = bool(_ACTION_RE.search(clean))
        has_strong_deleg = bool(_STRONG_DELEG_RE.search(clean))
        has_promise_pronoun = bool(_PROMISE_PRONOUN_RE.search(clean))
        has_explicit_time = deadline_src in ("RELATIVE", "EXPLICIT", "WEEKDAY")
        sem = self.semantic_margin(clean, vec=vec)

        if direction == "incoming":
            # Incoming promise from sender ("I will send you pdf tomorrow") -> WAITING_ON_OTHER
            if has_promise_pronoun and (has_action or lex.get("fut") or deadline_src != "DEFAULT"):
                if sem is None or sem >= -0.04:
                    return ClassificationVerdict("FAST_ACCEPT", True, "WAITING_ON_OTHER", 0.85, "explicit_incoming_promise")
            # Incoming request needs strong/explicit ask + action or action verb + explicit timeframe
            if ((has_strong_deleg or lex.get("deleg")) and has_action) or (has_action and has_explicit_time) or (has_action and "?" in text):
                if sem is None or sem >= -0.04:
                    return ClassificationVerdict("FAST_ACCEPT", True, "INCOMING_REQUEST", 0.85, "explicit_incoming_request")
            if sem is not None and sem >= 0.04 and (has_action or "?" in text):
                return ClassificationVerdict("AMBIGUOUS", False, "INCOMING_REQUEST", 0.55, f"grey_zone_sem={sem:.3f}")
            if (has_strong_deleg or lex.get("deleg")) and len(meaningful) >= 3:
                return ClassificationVerdict("AMBIGUOUS", False, "INCOMING_REQUEST", 0.52, "grey_zone_polite_ask")
            return ClassificationVerdict("REJECT", False, "NONE", 0.88, "incoming_not_a_request")

        # Outgoing screening (SELF_PROMISE / WAITING_ON_OTHER)
        fut_flag = bool(lex.get("fut"))
        deleg_flag = bool(lex.get("deleg"))

        strong_self = has_promise_pronoun and (has_action or fut_flag or deadline_src != "DEFAULT")
        strong_wait = has_strong_deleg and (has_action or deadline_src != "DEFAULT")

        if strong_self or strong_wait:
            if sem is not None and sem < -0.05:
                return ClassificationVerdict("AMBIGUOUS", False, "SELF_PROMISE" if strong_self else "WAITING_ON_OTHER", 0.50, f"sem_contradict={sem:.3f}")
            ctype = "SELF_PROMISE" if strong_self else "WAITING_ON_OTHER"
            return ClassificationVerdict("FAST_ACCEPT", True, ctype, 0.88, "explicit_action_promise")

        if fut_flag or deleg_flag:
            # Bare time/polite trigger without promise pronoun or strong delegation -> never fast-accept!
            if sem is not None and sem < -0.02:
                return ClassificationVerdict("REJECT", False, "NONE", 0.84, f"sem_reject={sem:.3f}")
            if not has_action and not has_explicit_time:
                return ClassificationVerdict("REJECT", False, "NONE", 0.85, "bare_temporal_or_polite_marker")
            ctype = "WAITING_ON_OTHER" if deleg_flag and not fut_flag else "SELF_PROMISE"
            return ClassificationVerdict("AMBIGUOUS", False, ctype, 0.55, "grey_zone_lexical_candidate")

        if sem is not None and sem >= 0.06 and has_action:
            return ClassificationVerdict("AMBIGUOUS", False, "SELF_PROMISE", 0.52, f"grey_zone_sem_only={sem:.3f}")

        return ClassificationVerdict("REJECT", False, "NONE", 0.90, "no_commitment_signal")

    def verify_with_llm(self, text: str, *, direction: str = "outgoing") -> ClassificationVerdict:
        """Stage 2 cross-check via cached Gemini Flash Lite; strict reject when offline."""
        scrubbed, _ = scrub_secrets(text or "")
        key = hashlib.sha256(f"{direction}:{norm(scrubbed)}".encode("utf-8", errors="ignore")).hexdigest()[:24]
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
            "You classify chat messages strictly for an AI personal assistant commitment ledger. "
            "Determine if the message represents a REAL actionable promise, task obligation, or deadline request "
            "(NOT casual politeness like 'Please', venting/scolding like 'Dimag kharab mt kro', jokes, or banter). "
            'Return strict JSON: {"is_commitment": bool, "ctype": "SELF_PROMISE"|"WAITING_ON_OTHER"|"INCOMING_REQUEST"|"NONE", '
            '"confidence": float, "due_hint": string, "reason": string}.'
        )
        usr_p = f"Direction: {direction}\nMessage: {scrubbed[:400]}"
        res = self.llm_verifier(sys_p, usr_p)
        if not isinstance(res, dict):
            return ClassificationVerdict("REJECT", False, "NONE", 0.70, "llm_unavailable_strict_reject", used_llm=False)

        is_c = bool(res.get("is_commitment", False))
        ctype = str(res.get("ctype") or ("INCOMING_REQUEST" if direction == "incoming" else "SELF_PROMISE"))
        if not is_c:
            ctype = "NONE"
        entry = {
            "is_commitment": is_c,
            "ctype": ctype,
            "confidence": float(res.get("confidence", 0.85)),
            "due_hint": str(res.get("due_hint") or ""),
            "reason": str(res.get("reason") or "llm_verified")[:120],
        }
        self._cache[key] = entry
        self._save_cache()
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
    ) -> Dict[str, Any]:
        """
        Thread-scoped reply relation check against an open commitment:
        Returns {"relation": "COMPLETED"|"DEFERRED_RESCHEDULE"|"ACKNOWLEDGED_STILL_OPEN"|"UNRELATED_TOPIC", "due_hint": str}.
        """
        clean_reply = norm(reply_text)
        tokens = re.findall(r"[a-z0-9']+", clean_reply)
        meaningful = [tok for tok in tokens if tok not in _PHATIC_ONLY_WORDS and len(tok) >= 2]
        if not meaningful:
            return {"relation": "UNRELATED_TOPIC", "due_hint": ""}

        if is_done_lexical:
            return {"relation": "COMPLETED", "due_hint": ""}

        # Cheap word overlap + optional ONNX cosine similarity between commitment and reply
        c_tokens = {tok for tok in re.findall(r"[a-z0-9']+", norm(commitment_title)) if tok not in _PHATIC_ONLY_WORDS and len(tok) >= 3}
        overlap = len(c_tokens & set(meaningful))
        sim: Optional[float] = None
        emb = self.embedder
        if emb is not None and self._has_semantic_embedder():
            try:
                v1 = np.asarray(emb.embed(commitment_title, mode="passage"), dtype=np.float32)
                v2 = np.asarray(emb.embed(clean_reply, mode="query"), dtype=np.float32)
                denom = float(np.linalg.norm(v1) * np.linalg.norm(v2))
                if denom > 1e-9:
                    sim = float((v1 @ v2) / denom)
            except Exception:
                sim = None

        if overlap == 0 and (sim is not None and sim < 0.74) and not is_defer_lexical:
            return {"relation": "UNRELATED_TOPIC", "due_hint": ""}

        if is_defer_lexical and (overlap > 0 or (sim is not None and sim >= 0.78)):
            return {"relation": "DEFERRED_RESCHEDULE", "due_hint": clean_reply}

        if not self.llm_verifier:
            if is_defer_lexical:
                return {"relation": "DEFERRED_RESCHEDULE", "due_hint": clean_reply}
            return {"relation": "UNRELATED_TOPIC", "due_hint": ""}

        c_scrub, _ = scrub_secrets(commitment_title[:240])
        r_scrub, _ = scrub_secrets(reply_text[:300])
        cache_key = hashlib.sha256(f"rel:{norm(c_scrub)}||{norm(r_scrub)}".encode("utf-8", errors="ignore")).hexdigest()[:24]
        cached = self._cache.get(cache_key)
        if isinstance(cached, dict) and cached.get("relation"):
            return cached

        sys_p = (
            "Given an open commitment title and a later outgoing message in the same chat thread, "
            "classify how the reply relates to that specific commitment. "
            'Return strict JSON: {"relation": "COMPLETED"|"DEFERRED_RESCHEDULE"|"ACKNOWLEDGED_STILL_OPEN"|"UNRELATED_TOPIC", '
            '"due_hint": string}.'
        )
        usr_p = f"Open Commitment: {c_scrub}\nOutgoing Reply: {r_scrub}"
        res = self.llm_verifier(sys_p, usr_p)
        if isinstance(res, dict):
            rel = str(res.get("relation") or "UNRELATED_TOPIC").upper().strip()
            if rel not in ("COMPLETED", "DEFERRED_RESCHEDULE", "ACKNOWLEDGED_STILL_OPEN", "UNRELATED_TOPIC"):
                rel = "UNRELATED_TOPIC"
            out = {"relation": rel, "due_hint": str(res.get("due_hint") or "")}
            self._cache[cache_key] = out
            self._save_cache()
            return out

        return {"relation": "UNRELATED_TOPIC", "due_hint": ""}


__all__ = ["ClassificationVerdict", "DualCommitmentClassifier"]
