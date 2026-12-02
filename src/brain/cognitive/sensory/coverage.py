"""
A.Y.U. Cognitive Engine v4.1 — Sensor Coverage & Gap Ledger (P-05)
═══════════════════════════════════════════════════════════════════
Tracks live health and coverage contracts across all sensor channels:
  - ONLINE: Heartbeat received within channel-specific timeout; listener connected.
  - DEGRADED: Notification listener active, but lockscreen/OS redacted text body.
  - OFFLINE: Phone companion disconnected or process terminated.
  - MDM_BLOCKED: Policy / MDM denied read permissions.
  - PLATFORM_UNSUPPORTED: Platform cannot expose channel (e.g. iOS notification bodies).
"""

from __future__ import annotations

import enum
import logging
import sqlite3
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Set, Tuple

logger = logging.getLogger("AYU.Cognitive.Sensory.Coverage")

ONLINE = "ONLINE"
DEGRADED = "DEGRADED"
OFFLINE = "OFFLINE"
MDM_BLOCKED = "MDM_BLOCKED"
UNSUPPORTED = "PLATFORM_UNSUPPORTED"


class ChannelStatus(str, enum.Enum):
    ONLINE = "ONLINE"
    DEGRADED = "DEGRADED"
    OFFLINE = "OFFLINE"
    MDM_BLOCKED = "MDM_BLOCKED"
    PLATFORM_UNSUPPORTED = "PLATFORM_UNSUPPORTED"


@dataclass
class ChannelCoverageRecord:
    channel_id: str
    status: str
    last_heartbeat_ts: float
    detail: str = ""


class CoverageMonitor:
    """
    Maintains the live Sensor Coverage Matrix across desktop and mobile channels (P-05):
    - Per-channel timeouts (e.g. 1200s for Android Doze vs 120s default).
    - Listener connectivity verification (listener_connected=False does NOT refresh heartbeat).
    - Continuous gap ledger tracking offline windows.
    - PLATFORM_UNSUPPORTED support.
    """
    def __init__(
        self,
        default_timeout_s: float = 120.0,
        conn: Optional[sqlite3.Connection] = None,
    ):
        self.default_timeout_s = default_timeout_s
        self.conn = conn
        self.timeout: Dict[str, float] = {}
        self.last_hb: Dict[str, float] = {}
        self.redacted: Dict[str, bool] = {}
        self.blocked: Set[str] = set()
        self.unsupported: Set[str] = set()
        self.gaps: Dict[str, List[Tuple[float, float]]] = {}

        if self.conn:
            self._load_from_db()

    def _load_from_db(self) -> None:
        if self.conn is None:
            return
        try:
            cursor = self.conn.cursor()
            cursor.execute("SELECT channel_id, status, last_heartbeat_ts, timeout_s, detail FROM sensor_coverage")
            for row in cursor.fetchall():
                cid = row["channel_id"]
                st = row["status"]
                hb = row["last_heartbeat_ts"]
                to = row["timeout_s"]
                self.timeout[cid] = to
                if hb is not None:
                    self.last_hb[cid] = hb
                if st == MDM_BLOCKED:
                    self.blocked.add(cid)
                elif st == UNSUPPORTED:
                    self.unsupported.add(cid)
                elif st == DEGRADED:
                    self.redacted[cid] = True
        except Exception as e:
            logger.debug("[CoverageMonitor] Load from DB note: %s", e)

    def register(
        self,
        channel: str,
        timeout_s: Optional[float] = None,
        platform_supported: bool = True,
    ) -> None:
        if timeout_s is not None:
            self.timeout[channel] = timeout_s
        if not platform_supported:
            self.unsupported.add(channel)

    def mark_blocked(self, channel: str) -> None:
        self.blocked.add(channel)

    def heartbeat(
        self,
        channel: str,
        now: Optional[float] = None,
        listener_connected: bool = True,
        body_redacted: bool = False,
    ) -> None:
        if body_redacted:
            self.redacted[channel] = True
        if not listener_connected:
            return  # Process alive but blind: do NOT refresh (P-05)

        curr = now if now is not None else time.time()
        prev = self.last_hb.get(channel)
        to = self.timeout.get(channel, self.default_timeout_s)

        if prev is not None and curr - prev > to:
            self.gaps.setdefault(channel, []).append((prev, curr))
            if self.conn:
                try:
                    with self.conn:
                        self.conn.execute(
                            "INSERT INTO coverage_gaps(channel_id, gap_start, gap_end) VALUES (?, ?, ?)",
                            (channel, prev, curr),
                        )
                except Exception as e:
                    logger.debug("[CoverageMonitor] Save gap note: %s", e)

        self.last_hb[channel] = curr
        self.redacted[channel] = body_redacted

        if self.conn:
            st = self.status(channel, curr)
            try:
                with self.conn:
                    self.conn.execute(
                        """
                        INSERT INTO sensor_coverage(channel_id, status, last_heartbeat_ts, timeout_s, detail)
                        VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(channel_id) DO UPDATE SET
                          status=excluded.status,
                          last_heartbeat_ts=excluded.last_heartbeat_ts,
                          timeout_s=excluded.timeout_s
                        """,
                        (channel, st, curr, to, "Listener active" if listener_connected else "Listener disconnected"),
                    )
            except Exception as e:
                logger.debug("[CoverageMonitor] Persist heartbeat note: %s", e)

    def status(self, channel: str, now: Optional[float] = None) -> str:
        curr = now if now is not None else time.time()
        if channel in self.unsupported:
            return UNSUPPORTED
        if channel in self.blocked:
            return MDM_BLOCKED

        hb = self.last_hb.get(channel)
        if hb is None or curr - hb > self.timeout.get(channel, self.default_timeout_s):
            return OFFLINE
        return DEGRADED if self.redacted.get(channel) else ONLINE

    def monitored(self, channel: str, now: Optional[float] = None) -> bool:
        """Absence and SLA timers run only while this returns True."""
        return self.status(channel, now) == ONLINE

    def is_channel_monitored(self, channel: str, now: Optional[float] = None) -> bool:
        """Alias for monitored()."""
        return self.monitored(channel, now)

    def mark_degraded(self, channel: str, now: Optional[float] = None, detail: str = "") -> None:
        """Marks channel as degraded (e.g. notifications received with redacted text)."""
        curr = now if now is not None else time.time()
        self.redacted[channel] = True
        self.heartbeat(channel=channel, now=curr, body_redacted=True)

    def gaps_since(self, channel: str, t0: float) -> List[Tuple[float, float]]:
        return [g for g in self.gaps.get(channel, []) if g[1] >= t0]

    def record_heartbeat(self, channel_id: str, now: Optional[float] = None, detail: str = "") -> None:
        curr = now if now is not None else time.time()
        self.heartbeat(channel=channel_id, now=curr)

    def get_status(self, channel_id: str, now: Optional[float] = None) -> ChannelStatus:
        st_str = self.status(channel_id, now)
        try:
            return ChannelStatus(st_str)
        except ValueError:
            return ChannelStatus.ONLINE

    @property
    def status_map(self) -> Dict[str, str]:
        all_channels = set(self.timeout.keys()) | set(self.last_hb.keys()) | set(self.blocked) | set(self.unsupported)
        return {ch: self.status(ch) for ch in all_channels}

    def get_coverage_report(self, now: Optional[float] = None) -> Dict[str, Any]:
        curr = now if now is not None else time.time()
        report: Dict[str, Any] = {}
        statuses = self.status_map if now is None else {}
        all_channels = set(self.timeout.keys()) | set(self.last_hb.keys()) | set(self.blocked) | set(self.unsupported)
        for ch in all_channels:
            report[ch] = {
                "status": statuses.get(ch) or self.status(ch, curr),
                "last_heartbeat": self.last_hb.get(ch, 0.0),
                "monitored": self.monitored(ch, curr),
            }
        return report


# Backward compatibility alias
SensorCoverageMonitor = CoverageMonitor
