"""
A.Y.U. Cognitive Engine v3.0 — Multi-Modal Escalation Ladder
═══════════════════════════════════════════════════════════
Implements the progressive, non-nagging notification ladder:
  Level 1: AURA_PULSE      (Ambient avatar glow / tray pulse, 0 sound, 0 text)
  Level 2: HUD_NOTICE      (Passive corner pill, non-focus-stealing)
  Level 3: VOICE_INTERRUPT (Spoken briefing, strictly during micro-pauses)
  Level 4: CRITICAL_ALERT  (Audible chime + focus-stealing system modal)

Enforces Voice Vetoes: If screen-sharing, in a call, or DND is active,
verbal interruption is strictly demoted to HUD or visual modal.
"""

from __future__ import annotations

import enum
import logging
import time
from dataclasses import dataclass

logger = logging.getLogger("AYU.Cognitive.Escalation")


class NotificationChannel(str, enum.Enum):
    AURA_PULSE = "AURA_PULSE"
    HUD_NOTICE = "HUD_NOTICE"
    VOICE_INTERRUPT = "VOICE_INTERRUPT"
    CRITICAL_ALERT = "CRITICAL_ALERT"


@dataclass
class EscalationRecord:
    proposal_id: str
    current_channel: NotificationChannel
    initial_channel: NotificationChannel
    created_at: float
    last_escalated_at: float
    ack_timeout_sec: float
    stakes: float
    priority: float
    acknowledged: bool = False
    escalation_count: int = 0


class EscalationManager:
    """
    Manages delivery channel selection and unacknowledged escalation ladders.
    """

    CHANNEL_ORDER = [
        NotificationChannel.AURA_PULSE,
        NotificationChannel.HUD_NOTICE,
        NotificationChannel.VOICE_INTERRUPT,
        NotificationChannel.CRITICAL_ALERT,
    ]

    def __init__(self, default_ack_timeout_sec: float | None = None):
        if default_ack_timeout_sec is None:
            try:
                from core.thresholds import get_threshold

                default_ack_timeout_sec = float(get_threshold("cognitive_attention", "escalation_ack_timeout_s", 180.0))
            except Exception:
                default_ack_timeout_sec = 180.0
        self.default_ack_timeout = float(default_ack_timeout_sec)
        self._active_records: dict[str, EscalationRecord] = {}

    def select_initial_channel(
        self,
        priority: float,
        stakes: float,
        is_critical: bool = False,
        voice_permitted: bool = True,
        receptivity: float = 1.0,
    ) -> NotificationChannel:
        """
        Determines the lightest appropriate initial channel based on priority and vetoes.
        """
        try:
            from core.thresholds import get_threshold

            crit_stakes = float(get_threshold("cognitive_attention", "escalation_critical_stakes", 0.85))
        except Exception:
            crit_stakes = 0.85
        if is_critical or stakes >= crit_stakes:
            # Critical emergency: respect voice/receptivity gate unless explicitly is_critical
            if is_critical or (voice_permitted and receptivity >= 0.50):
                return NotificationChannel.CRITICAL_ALERT
            return NotificationChannel.HUD_NOTICE

        # High priority with high receptivity & voice allowed
        if priority >= 0.75 and voice_permitted and receptivity >= 0.65:
            return NotificationChannel.VOICE_INTERRUPT

        # Standard informative priority
        if priority >= 0.40:
            return NotificationChannel.HUD_NOTICE

        # Subtle ambient hint
        return NotificationChannel.AURA_PULSE

    def register_dispatch(
        self,
        proposal_id: str,
        priority: float,
        stakes: float,
        is_critical: bool = False,
        voice_permitted: bool = True,
        receptivity: float = 1.0,
        now: float | None = None,
    ) -> NotificationChannel:
        """
        Registers an active dispatch and returns the chosen delivery channel.
        """
        current_time = now if now is not None else time.time()
        channel = self.select_initial_channel(
            priority=priority,
            stakes=stakes,
            is_critical=is_critical,
            voice_permitted=voice_permitted,
            receptivity=receptivity,
        )

        # Enforce voice veto: demote VOICE_INTERRUPT to HUD_NOTICE if voice not permitted
        if channel == NotificationChannel.VOICE_INTERRUPT and not voice_permitted:
            logger.info("[Escalation] Demoting VOICE_INTERRUPT -> HUD_NOTICE due to voice veto.")
            channel = NotificationChannel.HUD_NOTICE

        rec = EscalationRecord(
            proposal_id=proposal_id,
            current_channel=channel,
            initial_channel=channel,
            created_at=current_time,
            last_escalated_at=current_time,
            ack_timeout_sec=self.default_ack_timeout,
            stakes=stakes,
            priority=priority,
        )
        self._active_records[proposal_id] = rec
        return channel

    def evaluate_escalation(
        self,
        proposal_id: str,
        now: float | None = None,
        voice_permitted: bool = True,
    ) -> NotificationChannel | None:
        """
        Checks if an unacknowledged notification should escalate up the ladder.
        Returns the new channel if escalated, or None.
        """
        rec = self._active_records.get(proposal_id)
        if not rec or rec.acknowledged:
            return None

        current_time = now if now is not None else time.time()
        elapsed = current_time - rec.last_escalated_at

        # Only escalate if elapsed exceeds ack timeout and stakes remain moderate-high
        if elapsed < rec.ack_timeout_sec or rec.stakes < 0.50:
            return None

        # Check current index in ladder
        try:
            curr_idx = self.CHANNEL_ORDER.index(rec.current_channel)
        except ValueError:
            return None

        if curr_idx >= len(self.CHANNEL_ORDER) - 1:
            return None  # Already at highest rung

        next_idx = curr_idx + 1
        next_channel = self.CHANNEL_ORDER[next_idx]

        # Check voice veto on escalation
        if next_channel == NotificationChannel.VOICE_INTERRUPT and not voice_permitted:
            # Skip directly to CRITICAL_ALERT or stay at HUD
            if rec.stakes >= 0.80:
                next_channel = NotificationChannel.CRITICAL_ALERT
            else:
                return None

        rec.current_channel = next_channel
        rec.last_escalated_at = current_time
        rec.escalation_count += 1
        logger.info("[Escalation] Escalating proposal %s: %s -> %s",
                    proposal_id, self.CHANNEL_ORDER[curr_idx], next_channel)
        return next_channel

    def acknowledge(self, proposal_id: str):
        """Marks proposal as acknowledged by user, terminating the escalation ladder."""
        if proposal_id in self._active_records:
            self._active_records[proposal_id].acknowledged = True
            logger.debug("[Escalation] Proposal %s acknowledged.", proposal_id)

    def close(self, proposal_id: str):
        """Purges record completely."""
        self._active_records.pop(proposal_id, None)
