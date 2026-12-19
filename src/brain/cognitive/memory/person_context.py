"""
A.Y.U. Cognitive Engine — Per-Person Cross-Platform Memory & Contradiction Engine
═════════════════════════════════════════════════════════════════════════════════
Indexes external messages across all platforms (WhatsApp, Instagram, Discord,
Telegram, etc.) under canonical `person_id` identities and runs a 4-stage
zero-LLM local funnel:
  Stage 0: Noise/ack gate & claim classification
  Stage 1: Per-person semantic retrieval (cosine similarity over embeddings)
  Stage 2: Local ONNX NLI contradiction scoring (P(contradiction) * sim * decay)
  Stage 3: Behavioral drift (reply latency z-score & unresolved deflection)
"""

from __future__ import annotations

import logging
import math
import re
import sqlite3
import threading
import time
import unicodedata
import uuid
from dataclasses import dataclass, field
from typing import Any

import numpy as np

logger = logging.getLogger("AYU.Cognitive.Memory.PersonContext")

_NOISE_EXACT: frozenset[str] = frozenset({
    "ok", "okay", "okie", "k", "kk", "hmm", "hmmm", "haan", "ha", "yes", "no",
    "nah", "yep", "yup", "lol", "lmao", "rofl", "haha", "hehe", "nice", "cool",
    "great", "thanks", "thank you", "thx", "ty", "gm", "gn", "bye", "seen",
})
_MEDIA_ONLY_RE = re.compile(r"^\[(?:image|photo|video|audio|voice|sticker|gif|media|file)\]$", re.IGNORECASE)
_QUESTION_RE = re.compile(r"\?|\b(?:kab|kya|kyu|kyun|when|where|why|how|what|who|did you|will you|can you)\b", re.IGNORECASE)
_DENIAL_RE = re.compile(r"\b(?:never|didn't|did not|not me|maine kab|kab bola|nahi bola|no i didn't|wasn't me|false|lie)\b", re.IGNORECASE)
_PROMISE_RE = re.compile(r"\b(?:will|i'll|bhej dunga|kar dunga|de dunga|by tomorrow|kal|tonight|promise|sure i'll)\b", re.IGNORECASE)


def _normalize_platform(platform: str) -> str:
    p = (platform or "chat").lower().strip()
    for tok, fam in (
        ("whatsapp", "whatsapp"),
        ("instagram", "instagram"),
        ("insta", "instagram"),
        ("telegram", "telegram"),
        ("discord", "discord"),
        ("slack", "slack"),
        ("sms", "sms"),
    ):
        if tok in p:
            return fam
    return p or "chat"


_HANDLE_LIKE_RE = re.compile(r"^@?[a-z0-9._-]{3,}$", re.IGNORECASE)


def _is_noise_message(text: str) -> bool:
    clean = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text or "").strip())
    if len(clean) < 4:
        return True
    if _MEDIA_ONLY_RE.match(clean):
        return True
    stripped = re.sub(r"[^\w\s]", "", clean.lower()).strip()
    if stripped in _NOISE_EXACT or len(stripped) < 3:
        return True
    # Bare usernames/handles (e.g. sumann05__, kaur4kaur8, thread_9, yadavaarti.1)
    if " " not in clean and _HANDLE_LIKE_RE.match(clean):
        return True
    # Short 1-2 word name/label fragments without claim cues (e.g. "Ansh Chauhan", "sneha chauhan")
    words = stripped.split()
    if len(words) < 3 and not (_DENIAL_RE.search(clean) or _PROMISE_RE.search(clean) or _QUESTION_RE.search(clean)):
        return True
    return False


def _classify_claim_type(text: str) -> str:
    if _DENIAL_RE.search(text):
        return "DENIAL"
    if _PROMISE_RE.search(text):
        return "PROMISE"
    if _QUESTION_RE.search(text):
        return "QUESTION"
    return "FACT"


@dataclass
class PersonAnomaly:
    """Detected contradiction, behavioral drift, or deflection for a person."""

    anomaly_type: str       # PERSON_CONTRADICTION | REPLY_LATENCY_DRIFT | UNRESOLVED_DEFLECTION
    person_id: str
    display_name: str
    platform: str
    current_text: str
    current_ts: float
    score: float
    past_text: str = ""
    past_platform: str = ""
    past_ts: float = 0.0
    nli_contradiction: float = 0.0
    semantic_sim: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)

    def format_summary(self) -> str:
        if self.anomaly_type == "PERSON_CONTRADICTION":
            days_ago = max(0, int(round((self.current_ts - self.past_ts) / 86400.0)))
            when_str = f"{days_ago}d ago" if days_ago >= 1 else "earlier"
            plat_str = f" on {self.past_platform.title()}" if self.past_platform else ""
            return (
                f"{self.display_name} ({self.platform.title()}) is saying '{self.current_text[:90]}', "
                f"but {when_str}{plat_str} they said '{self.past_text[:90]}'."
            )
        if self.anomaly_type == "REPLY_LATENCY_DRIFT":
            return f"{self.display_name}'s reply latency on {self.platform.title()} spiked significantly (z={self.score:.1f})."
        return f"{self.display_name} deflected an open question on {self.platform.title()} without resolving it."


class PersonContextTracker:
    """
    Canonical per-person cross-platform memory & zero-LLM contradiction detector.
    """

    def __init__(
        self,
        conn: sqlite3.Connection,
        *,
        embedder: Any | None = None,
        nli_classifier: Any | None = None,
        contradiction_threshold: float = 0.72,
        sim_threshold: float = 0.68,
        tau_mem_days: float = 14.0,
        lookback_days: float = 30.0,
    ) -> None:
        self.conn = conn
        self._embedder = embedder
        self._nli = nli_classifier
        self.contradiction_threshold = float(contradiction_threshold)
        self.sim_threshold = float(sim_threshold)
        self.tau_mem_s = float(tau_mem_days) * 86400.0
        self.lookback_s = float(lookback_days) * 86400.0
        self._lock = threading.RLock()
        self._recent_lat_zspikes: dict[str, int] = {}

    def _get_nli(self) -> Any | None:
        if self._nli is not None:
            return self._nli
        try:
            from brain.cognitive.memory.nli_classifier import get_nli_classifier

            self._nli = get_nli_classifier()
        except Exception:
            self._nli = None
        return self._nli

    def _embed(self, text: str) -> np.ndarray | None:
        if self._embedder is None:
            return None
        try:
            vec = np.asarray(self._embedder.embed(text, mode="query"), dtype=np.float32)
            norm = float(np.linalg.norm(vec))
            if norm <= 1e-9:
                return None
            return vec / norm
        except Exception:
            return None

    def resolve_person_id(
        self,
        platform: str,
        sender_id: str,
        sender_name: str,
        *,
        address_book: Any | None = None,
    ) -> tuple[str, str]:
        """Resolve cross-platform handle into canonical (person_id, display_name)."""
        plat = _normalize_platform(platform)
        handle = (sender_id or sender_name or "unknown").strip().lower()
        display = (sender_name or sender_id or "Unknown").strip()

        with self._lock:
            row = self.conn.execute(
                "SELECT pa.person_id, p.display_name FROM person_aliases pa "
                "JOIN persons p ON p.person_id = pa.person_id "
                "WHERE pa.platform = ? AND pa.handle = ?",
                (plat, handle),
            ).fetchone()
            if row:
                return str(row[0]), str(row[1])

            canonical_name = ""
            if address_book is not None:
                try:
                    from brain.cognitive.security.pseudonymizer import Identity

                    canonical_name = str(address_book.contact_for(Identity.make(plat, handle)) or "").strip()
                except Exception:
                    canonical_name = ""

            key_seed = (canonical_name or display or handle).lower().strip()
            slug = re.sub(r"[^a-z0-9_]+", "_", key_seed).strip("_") or "unknown"
            person_id = f"p_{slug[:48]}"
            final_name = canonical_name or display

            self.conn.execute(
                "INSERT OR IGNORE INTO persons(person_id, display_name, importance) VALUES (?, ?, 0.5)",
                (person_id, final_name),
            )
            self.conn.execute(
                "INSERT OR REPLACE INTO person_aliases(platform, handle, person_id, confidence) VALUES (?, ?, ?, 1.0)",
                (plat, handle, person_id),
            )
            self.conn.commit()
            return person_id, final_name

    def link_alias(self, person_id: str, platform: str, handle: str, confidence: float = 1.0) -> None:
        """Explicitly bind another platform handle (e.g. Instagram) to an existing person_id."""
        plat = _normalize_platform(platform)
        h = (handle or "").strip().lower()
        if not h or not person_id:
            return
        with self._lock:
            self.conn.execute(
                "INSERT OR REPLACE INTO person_aliases(platform, handle, person_id, confidence) VALUES (?, ?, ?, ?)",
                (plat, h, person_id, float(confidence)),
            )
            self.conn.commit()

    def _update_latency_drift(
        self,
        person_id: str,
        display_name: str,
        platform: str,
        direction: str,
        ts: float,
    ) -> PersonAnomaly | None:
        row = self.conn.execute(
            "SELECT reply_lat_count, reply_lat_mean_s, reply_lat_m2, last_msg_ts, last_msg_direction "
            "FROM persons WHERE person_id = ?",
            (person_id,),
        ).fetchone()
        if not row:
            return None

        cnt, mean_s, m2, last_ts, last_dir = int(row[0]), float(row[1]), float(row[2]), row[3], row[4]
        anomaly: PersonAnomaly | None = None

        # Only measure reply latency on direction flip within 7 days
        if last_ts is not None and last_dir and last_dir != direction:
            lat = max(0.0, ts - float(last_ts))
            if 1.0 <= lat <= 7.0 * 86400.0:
                if cnt >= 5 and m2 > 0:
                    std = math.sqrt(m2 / max(1, cnt - 1))
                    if std > 1.0:
                        z = (lat - mean_s) / std
                        if z > 2.5:
                            streak = self._recent_lat_zspikes.get(person_id, 0) + 1
                            self._recent_lat_zspikes[person_id] = streak
                            if streak >= 3:
                                anomaly = PersonAnomaly(
                                    anomaly_type="REPLY_LATENCY_DRIFT",
                                    person_id=person_id,
                                    display_name=display_name,
                                    platform=platform,
                                    current_text="",
                                    current_ts=ts,
                                    score=z,
                                    metadata={"latency_s": round(lat, 1), "mean_s": round(mean_s, 1)},
                                )
                        else:
                            self._recent_lat_zspikes[person_id] = 0

                cnt += 1
                delta = lat - mean_s
                mean_s += delta / cnt
                m2 += delta * (lat - mean_s)

        self.conn.execute(
            "UPDATE persons SET reply_lat_count=?, reply_lat_mean_s=?, reply_lat_m2=?, "
            "last_msg_ts=?, last_msg_direction=? WHERE person_id=?",
            (cnt, mean_s, m2, ts, direction, person_id),
        )
        return anomaly

    def observe_message(
        self,
        *,
        platform: str,
        sender_id: str,
        sender_name: str,
        text: str,
        direction: str = "incoming",
        ts: float | None = None,
        source_msg_id: str = "",
        address_book: Any | None = None,
        open_question_text: str | None = None,
    ) -> list[PersonAnomaly]:
        """Run the 4-stage zero-LLM funnel on a message and persist the claim."""
        curr_ts = float(time.time() if ts is None else ts)
        plat = _normalize_platform(platform)
        dir_norm = "outgoing" if str(direction).lower().strip() == "outgoing" else "incoming"
        clean_text = re.sub(r"\s+", " ", (text or "").strip())

        person_id, display_name = self.resolve_person_id(
            plat, sender_id, sender_name, address_book=address_book
        )
        anomalies: list[PersonAnomaly] = []

        with self._lock:
            lat_anom = self._update_latency_drift(person_id, display_name, plat, dir_norm, curr_ts)
            if lat_anom is not None:
                anomalies.append(lat_anom)

            # Stage 0: Noise gate
            if _is_noise_message(clean_text):
                self.conn.commit()
                return anomalies

            claim_type = _classify_claim_type(clean_text)
            vec = self._embed(clean_text)

            # Stage 1 & 2: Retrieve same-person past claims + NLI contradiction (incoming vs past incoming)
            if dir_norm == "incoming" and vec is not None:
                cutoff = curr_ts - self.lookback_s
                rows = self.conn.execute(
                    "SELECT claim_id, platform, text, embedding, created_at FROM person_claims "
                    "WHERE person_id = ? AND direction = 'incoming' AND valid_to IS NULL "
                    "AND created_at >= ? AND embedding IS NOT NULL "
                    "ORDER BY created_at DESC LIMIT 300",
                    (person_id, cutoff),
                ).fetchall()

                candidates: list[tuple[float, str, str, str, float]] = []
                for cid, past_plat, past_text, blob, past_ts in rows:
                    past_vec = np.frombuffer(blob, dtype=np.float32)
                    if past_vec.shape != vec.shape:
                        continue
                    sim = float(np.dot(vec, past_vec))
                    if sim >= self.sim_threshold:
                        candidates.append((sim, str(cid), str(past_plat), str(past_text), float(past_ts)))

                candidates.sort(key=lambda x: x[0], reverse=True)
                top_k = candidates[:3]
                if top_k:
                    nli = self._get_nli()
                    if nli is not None and hasattr(nli, "score_contradiction"):
                        for sim, past_cid, past_plat, past_text, past_ts in top_k:
                            try:
                                p_contra = float(nli.score_contradiction(past_text, [clean_text])[0])
                            except Exception:
                                p_contra = 0.0
                            age_s = max(0.0, curr_ts - past_ts)
                            decay = math.exp(-age_s / self.tau_mem_s)
                            score = p_contra * sim * decay
                            if score >= self.contradiction_threshold:
                                anomalies.append(
                                    PersonAnomaly(
                                        anomaly_type="PERSON_CONTRADICTION",
                                        person_id=person_id,
                                        display_name=display_name,
                                        platform=plat,
                                        current_text=clean_text,
                                        current_ts=curr_ts,
                                        score=score,
                                        past_text=past_text,
                                        past_platform=past_plat,
                                        past_ts=past_ts,
                                        nli_contradiction=p_contra,
                                        semantic_sim=sim,
                                        metadata={"past_claim_id": past_cid},
                                    )
                                )
                                break

                # Stage 3b: Unresolved deflection check against an open question
                if open_question_text and len(clean_text) > 15:
                    q_vec = self._embed(open_question_text)
                    if q_vec is not None and q_vec.shape == vec.shape:
                        q_sim = float(np.dot(vec, q_vec))
                        if q_sim < 0.35 and claim_type != "QUESTION":
                            anomalies.append(
                                PersonAnomaly(
                                    anomaly_type="UNRESOLVED_DEFLECTION",
                                    person_id=person_id,
                                    display_name=display_name,
                                    platform=plat,
                                    current_text=clean_text,
                                    current_ts=curr_ts,
                                    score=1.0 - q_sim,
                                    past_text=open_question_text,
                                    past_platform=plat,
                                    past_ts=curr_ts,
                                    semantic_sim=q_sim,
                                )
                            )

            # Persist new claim
            claim_id = f"clm_{uuid.uuid4().hex[:12]}"
            blob = vec.astype(np.float32).tobytes() if vec is not None else None
            self.conn.execute(
                "INSERT INTO person_claims(claim_id, person_id, platform, direction, text, claim_type, "
                "embedding, valid_from, valid_to, source_msg_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)",
                (claim_id, person_id, plat, dir_norm, clean_text, claim_type, blob, curr_ts, source_msg_id, curr_ts),
            )
            self.conn.commit()

        return anomalies

    def get_person_claims(self, person_id: str, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT claim_id, platform, direction, text, claim_type, created_at "
            "FROM person_claims WHERE person_id = ? ORDER BY created_at DESC LIMIT ?",
            (person_id, max(1, int(limit))),
        ).fetchall()
        return [
            {
                "claim_id": r[0],
                "platform": r[1],
                "direction": r[2],
                "text": r[3],
                "claim_type": r[4],
                "created_at": r[5],
            }
            for r in rows
        ]
