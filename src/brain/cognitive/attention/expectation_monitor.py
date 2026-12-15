"""
A.Y.U. Cognitive Engine v4.0 — Session-Start Expectation Monitor & SLA Tracker (FIX-08)
═══════════════════════════════════════════════════════════════════════════════════════
Replaces bursty per-tick Hawkes processes with a robust 168-bin baseline and deterministic SLAs:
  1. Conversation Session Start: Defined strictly when (t_msg - t_prev_msg) >= 30 minutes.
     Filters back-and-forth chat bursts into true conversational sessions.
  2. 168-Bin Empirical Baselines: Tracks (day_of_week, hour_bin) for each contact (7 x 24 = 168 cells),
     storing session counts N_{c,d,h} and exposure hours E_{c,d,h} in SQLite arrival_baselines.
  3. Deterministic SLA Timers: Evaluates WAITING_ON_OTHER counterparty deadlines and self-promises.
  4. Channel Health Awareness (FIX-01): Suspends SLA and absence timers if the contact's primary
     channel is OFFLINE, DEGRADED, or MDM_BLOCKED.
  5. Slack Escalation & ToM Exemption: Escalates priority as deadline nears; exempts commitments
     from Theory-of-Mind suppression when slack s_j(t) <= 2.0h.
"""

from __future__ import annotations

import datetime
import logging
import sqlite3
import time
from dataclasses import dataclass

from brain.cognitive.memory.commitment_engine import (
    CommitmentType,
    SplitStateCommitmentEngine,
)
from brain.cognitive.sensory.coverage import SensorCoverageMonitor

logger = logging.getLogger("AYU.Cognitive.Attention.ExpectationMonitor")


@dataclass
class SessionStartRecord:
    contact_id: str
    timestamp: float
    day_of_week: int
    hour_bin: int
    channel_id: str = ""


@dataclass
class OverdueExpectationAlert:
    commitment_id: str
    title: str
    counterparty: str
    commitment_type: CommitmentType
    due_timestamp: float
    current_priority: float
    slack_hours: float
    is_overdue: bool
    is_imminent: bool
    exempt_from_tom_suppression: bool = True
    channel_id: str = ""
    due_conf: float = 0.5


class ExpectationMonitor:
    """
    Manages 168-bin contact arrival baselines and deterministic SLA evaluations.
    """

    SESSION_GAP_SECONDS = 1800.0  # 30 minutes gap defines a new session start

    def __init__(
        self,
        conn: sqlite3.Connection | None = None,
        commitment_engine: SplitStateCommitmentEngine | None = None,
        coverage_monitor: SensorCoverageMonitor | None = None,
    ):
        self.conn = conn
        self.commitment_engine = commitment_engine
        self.coverage_monitor = coverage_monitor
        self._last_message_ts: dict[str, float] = {}
        self._contact_channels: dict[str, str] = {}
        self._baselines_cache: dict[tuple[str, int, int], tuple[int, float]] = {}

        if self.conn:
            self._load_baselines()

    def _load_baselines(self) -> None:
        if not self.conn:
            return
        cursor = self.conn.cursor()
        try:
            cursor.execute("SELECT contact_id, day_of_week, hour_bin, session_starts, exposure_hours FROM arrival_baselines")
            cols = [d[0] for d in (cursor.description or ())]
            for raw_row in cursor.fetchall():
                row = raw_row if hasattr(raw_row, "keys") else dict(zip(cols, raw_row))
                key = (row["contact_id"], row["day_of_week"], row["hour_bin"])
                self._baselines_cache[key] = (int(row["session_starts"]), float(row["exposure_hours"]))
        except Exception as e:
            logger.debug("[ExpectationMonitor] Baselines load note: %s", e)

    def record_message_arrival(
        self,
        contact_id: str,
        timestamp: float | None = None,
        channel_id: str = "",
    ) -> bool:
        """
        Records an incoming message from a contact.
        Returns True if this message marks a new Conversation Session Start (gap >= 30m).
        """
        curr = timestamp if timestamp is not None else time.time()
        c_id = contact_id.lower().strip()
        if not c_id:
            return False

        if channel_id:
            self._contact_channels[c_id] = channel_id

        last_ts = self._last_message_ts.get(c_id)
        is_new_session = (last_ts is None) or ((curr - last_ts) >= self.SESSION_GAP_SECONDS)
        self._last_message_ts[c_id] = curr

        if is_new_session:
            dt = datetime.datetime.fromtimestamp(curr)
            dow = dt.weekday()      # 0 = Monday .. 6 = Sunday
            hour = dt.hour          # 0 .. 23

            key = (c_id, dow, hour)
            cur_count, cur_exp = self._baselines_cache.get(key, (0, 0.0))
            new_count = cur_count + 1
            new_exp = cur_exp + 0.5  # Approximate 30m conversational exposure
            self._baselines_cache[key] = (new_count, new_exp)

            if self.conn:
                try:
                    with self.conn:
                        self.conn.execute(
                            """
                            INSERT INTO arrival_baselines
                            (contact_id, day_of_week, hour_bin, session_starts, exposure_hours)
                            VALUES (?, ?, ?, ?, ?)
                            ON CONFLICT(contact_id, day_of_week, hour_bin) DO UPDATE SET
                                session_starts = session_starts + 1,
                                exposure_hours = exposure_hours + 0.5
                            """,
                            (c_id, dow, hour, new_count, new_exp)
                        )
                except Exception as e:
                    logger.debug("[ExpectationMonitor] DB baseline persist note: %s", e)

            logger.info("[ExpectationMonitor] New session start for '%s' (DoW=%d, Hour=%d). Total sessions in bin: %d",
                        c_id, dow, hour, self.get_baseline_sessions(c_id, dow, hour))
            return True

        return False

    def get_baseline_sessions(self, contact_id: str, day_of_week: int, hour_bin: int) -> int:
        """Returns historical session start count for a contact in a specific 168-bin slot."""
        c_id = contact_id.lower().strip()
        return self._baselines_cache.get((c_id, day_of_week, hour_bin), (0, 0.0))[0]

    def check_overdue_expectations(
        self,
        now: float | None = None,
    ) -> list[OverdueExpectationAlert]:
        """
        Evaluates active commitments and SLAs against current clock (FIX-08).
        Suspends alerts if the contact's primary channel is not ONLINE (FIX-01).
        """
        if not self.commitment_engine:
            return []

        curr = now if now is not None else time.time()
        if hasattr(self.commitment_engine, "expire_stale"):
            self.commitment_engine.expire_stale(now=curr)
        open_commits = self.commitment_engine.get_open_commitments()
        alerts: list[OverdueExpectationAlert] = []

        for c in open_commits:
            if c.status == "SNOOZED" and curr >= c.next_eval_ts:
                c.status = "OPEN"
                if hasattr(self.commitment_engine, "_log"):
                    self.commitment_engine._log("status", c)
            if c.status != "OPEN" or curr < c.next_eval_ts:
                continue

            # Channel Health Invariant (FIX-01): If channel is blind, suspend absence/SLA timers
            c_party = c.counterparty.lower().strip()
            channel_id = self._contact_channels.get(c_party, "")
            if self.coverage_monitor and channel_id:
                if not self.coverage_monitor.monitored(channel_id, now=curr):
                    logger.debug("[ExpectationMonitor] SLA check for '%s' suspended: channel '%s' not ONLINE.",
                                 c.title, channel_id)
                    continue

            # Compute slack and escalated priority:
            # s_j(t) = T_due - t - effort
            due_t = getattr(c, "due_ts", getattr(c, "due_timestamp", curr))
            slack_s = due_t - curr - (c.effort_hours * 3600.0)
            slack_h = slack_s / 3600.0
            cur_prio = c.current_priority(now=curr)

            is_overdue = (curr >= due_t)
            is_imminent = (slack_h <= 2.0)

            if is_overdue or is_imminent:
                c_id_val = getattr(c, "cid", getattr(c, "id", ""))
                alerts.append(OverdueExpectationAlert(
                    commitment_id=c_id_val,
                    title=c.title,
                    counterparty=c.counterparty,
                    commitment_type=c.commitment_type,
                    due_timestamp=due_t,
                    current_priority=cur_prio,
                    slack_hours=slack_h,
                    is_overdue=is_overdue,
                    is_imminent=is_imminent,
                    exempt_from_tom_suppression=True,
                    channel_id=channel_id,
                    due_conf=float(getattr(c, "due_conf", 0.5)),
                ))

        alerts.sort(key=lambda a: (-a.current_priority, a.slack_hours))
        return alerts
