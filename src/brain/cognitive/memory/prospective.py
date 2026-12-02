"""
A.Y.U. Cognitive Engine v3.5 — Subsystem M5: Prospective Memory (Future Intentions)
══════════════════════════════════════════════════════════════════════════════════
Implements context-cued prospective memory ("Remember to do Y when X happens"):
1. Multi-Index Lookup: time, person/entity, app, breakpoint, and topic triggers.
2. Context Trigger Matching with Deadline Escalation.
3. Exponential Snooze Backoff (persists without nagging, expires to digest after 4 snoozes).
"""

from __future__ import annotations

import json
import logging
import math
import sqlite3
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

import numpy as np

logger = logging.getLogger("AYU.Cognitive.Memory.Prospective")


@dataclass
class Intention:
    id: str
    content: str
    triggers: Dict[str, Any]            # {"time": ..., "person": ..., "app": ..., "topic_vec": ...}
    p0: float                           # Initial base priority in [0, 1]
    created_ts: float
    expires_ts: float
    status: str = "PENDING"             # PENDING | TRIGGERED | SNOOZED | DONE | EXPIRED
    snooze_count: int = 0
    confidence: float = 0.90
    next_ts: float = field(default_factory=time.time)
    metadata: Dict[str, Any] = field(default_factory=dict)


class ProspectiveMemoryManager:
    """
    Subsystem M5: Manages prospective intentions and context-cued activation.
    """

    def __init__(
        self,
        conn: sqlite3.Connection,
        default_lead_time_sec: float = 300.0,
        gamma_deadline: float = 2.0,
        tau_deadline_hours: float = 6.0,
        base_snooze_delay_sec: float = 600.0,   # 10 minutes base
        max_snooze_count: int = 4,
    ):
        self.conn = conn
        self.default_lead_time = default_lead_time_sec
        self.gamma_deadline = gamma_deadline
        self.tau_deadline_sec = tau_deadline_hours * 3600.0
        self.base_snooze_sec = base_snooze_delay_sec
        self.max_snoozes = max_snooze_count

        self._intentions: Dict[str, Intention] = {}
        self._load_intentions()

    def _load_intentions(self):
        cursor = self.conn.cursor()
        cursor.execute("SELECT * FROM intentions WHERE status IN ('PENDING', 'SNOOZED')")
        for row in cursor.fetchall():
            trig = json.loads(row["triggers"]) if row["triggers"] else {}
            it = Intention(
                id=row["id"],
                content=row["content"],
                triggers=trig,
                p0=row["p0"],
                created_ts=row["created_ts"],
                expires_ts=row["expires_ts"],
                status=row["status"],
                snooze_count=row["snooze_count"],
                confidence=row["confidence"],
                next_ts=row["next_ts"],
            )
            self._intentions[it.id] = it

    def register_intention(
        self,
        content: str,
        triggers: Dict[str, Any],
        base_priority: float = 0.60,
        expires_in_hours: float = 48.0,
        now: Optional[float] = None,
    ) -> Intention:
        """
        Creates a new prospective memory intention.
        triggers may contain: 'person', 'app', 'time', 'breakpoint', 'topic_vec'
        """
        curr_time = now if now is not None else time.time()
        it_id = f"int_{uuid.uuid4().hex[:8]}"
        expires_ts = curr_time + (expires_in_hours * 3600.0)

        it = Intention(
            id=it_id,
            content=content,
            triggers=triggers,
            p0=base_priority,
            created_ts=curr_time,
            expires_ts=expires_ts,
            status="PENDING",
            snooze_count=0,
            confidence=0.90,
            next_ts=curr_time,
        )

        self._intentions[it.id] = it
        with self.conn:
            self.conn.execute(
                """
                INSERT OR REPLACE INTO intentions
                (id, content, triggers, p0, created_ts, expires_ts, status, snooze_count, confidence, next_ts)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (it.id, it.content, json.dumps(triggers), it.p0, it.created_ts,
                 it.expires_ts, it.status, it.snooze_count, it.confidence, it.next_ts)
            )

        logger.info("[Prospective] Registered intention '%s' (p0=%.2f, expires in %.1fh)",
                    content, base_priority, expires_in_hours)
        return it

    def evaluate_triggers(
        self,
        active_entities: Optional[Set[str]] = None,
        active_app: str = "",
        focus_vector: Optional[np.ndarray] = None,
        breakpoint_detected: bool = False,
        now: Optional[float] = None,
    ) -> List[Tuple[Intention, float]]:
        """
        Checks all active intentions against the current operational context.
        Returns: list of (triggered_intention, escalated_priority)
        """
        curr_time = now if now is not None else time.time()
        ents = {e.lower().strip() for e in active_entities} if active_entities else set()
        triggered: List[Tuple[Intention, float]] = []

        for it in list(self._intentions.values()):
            if it.status not in ("PENDING", "SNOOZED"):
                continue

            # Check expiration
            if curr_time > it.expires_ts:
                it.status = "EXPIRED"
                self._update_status(it)
                continue

            # Respect snooze cooldown
            if curr_time < it.next_ts:
                continue

            trig = it.triggers
            m_time = 0.0
            m_entity = 0.0
            m_app = 0.0
            m_topic = 0.0
            m_bp = 0.0

            # 1. Time Trigger
            if "time" in trig:
                t_target = float(trig["time"])
                lead = float(trig.get("lead_time", self.default_lead_time))
                if curr_time >= (t_target - lead):
                    m_time = 1.0

            # 2. Person / Entity Trigger
            if "person" in trig:
                req_person = str(trig["person"]).lower().strip()
                if req_person in ents:
                    m_entity = 1.0

            # 3. App Trigger
            if "app" in trig and active_app:
                req_app = str(trig["app"]).lower().strip()
                if req_app in active_app.lower():
                    m_app = 1.0

            # 4. Breakpoint Trigger
            if trig.get("breakpoint") and breakpoint_detected:
                m_bp = 1.0

            # 5. Topic Embedding Trigger
            if "topic_vec" in trig and focus_vector is not None:
                t_vec = np.array(trig["topic_vec"], dtype=np.float32)
                cos = float(np.dot(t_vec, focus_vector))
                if cos >= 0.75:
                    m_topic = cos

            # Unified Trigger Match Strength
            match_score = max(m_time, m_entity, m_app, m_bp, m_topic)

            if match_score > 0.0:
                # Deadline Escalation
                rem_sec = max(0.0, it.expires_ts - curr_time)
                deadline_factor = math.exp(-rem_sec / self.tau_deadline_sec)
                escalated_prio = it.p0 * (1.0 + self.gamma_deadline * deadline_factor) * (1.0 + 0.50 * match_score)
                escalated_prio = float(np.clip(escalated_prio, 0.0, 1.0))

                triggered.append((it, escalated_prio))

        triggered.sort(key=lambda x: x[1], reverse=True)
        return triggered

    def snooze(self, intention_id: str, now: Optional[float] = None) -> Optional[Intention]:
        """
        Snoozes an intention with exponential backoff:
          t_next = now + delta_0 * 2^{snooze_count}
        Expires to digest after max_snoozes (4).
        """
        it = self._intentions.get(intention_id)
        if not it:
            return None

        curr_time = now if now is not None else time.time()
        it.snooze_count += 1

        if it.snooze_count > self.max_snoozes:
            it.status = "EXPIRED"
            logger.info("[Prospective] Intention '%s' exceeded max snoozes -> EXPIRED to digest.", it.content)
        else:
            backoff_sec = self.base_snooze_sec * (2 ** (it.snooze_count - 1))
            it.next_ts = curr_time + backoff_sec
            it.status = "SNOOZED"
            logger.info("[Prospective] Snoozed intention '%s' (count=%d, delay=%.1f min)",
                        it.content, it.snooze_count, backoff_sec / 60.0)

        self._update_status(it)
        return it

    def mark_completed(self, intention_id: str):
        """Marks intention as completed."""
        it = self._intentions.get(intention_id)
        if it:
            it.status = "DONE"
            self._update_status(it)
            self._intentions.pop(intention_id, None)

    def _update_status(self, it: Intention):
        with self.conn:
            self.conn.execute(
                "UPDATE intentions SET status = ?, snooze_count = ?, next_ts = ? WHERE id = ?",
                (it.status, it.snooze_count, it.next_ts, it.id)
            )

