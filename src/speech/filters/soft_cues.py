"""
src/speech/filters/soft_cues.py
═══════════════════════════════════════════════════════════════════════════════
Soft Cues & Conversational State Weighting Engine for A.Y.U.

Evaluates ambient contextual indicators as dynamic probability modifiers,
NEVER as rigid binary gates:
- Direct Name Anchoring ("A.Y.U", "Jarvis") -> Positive boost (+0.35).
- Conversational Attention Lease (<10s since last action) -> Positive boost (+0.25).
- Physical Workstation Engagement (Recent keystrokes / clicks) -> Mild boost (+0.15).
- Rapid Interlocutor Alternation (Second speaker active) -> Damping (-0.30).
- Peer vocative detection handled exclusively by ContentIntentClassifier.
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional

from .dynamic_model import contains_phrase_tokens, tokenize_words

logger = logging.getLogger("AYU.Speech.Filters.SoftCues")

_ASSISTANT_NAMES = (
    "ayu",
    "a.y.u",
    "a.y.u.",
    "a y u",
    "jarvis",
    "eyu",
    "gemini",
    "assistant",
)


@dataclass
class SoftCuesEvaluation:
    net_adjustment: float
    name_detected: bool
    lease_active: bool
    workstation_active: bool
    interlocutor_penalty: bool
    peer_penalty: bool
    details: Dict[str, float]


class SoftCuesEngine:
    """Computes soft context adjustments for addressee confidence."""

    def __init__(self, lease_duration_seconds: float = 18.0):
        self.lease_duration = float(lease_duration_seconds)
        self._last_system_action_time: float = 0.0
        self._last_user_input_time: float = 0.0
        self._last_interlocutor_turn_time: float = 0.0

    def record_system_action(self) -> None:
        """Opens or extends the Conversational Attention Lease."""
        self._last_system_action_time = time.monotonic()
        logger.debug("[SoftCues] Conversational attention lease extended (+%.1fs)", self.lease_duration)

    def record_physical_input(self) -> None:
        """Records keyboard or mouse interaction telemetry."""
        self._last_user_input_time = time.monotonic()

    def record_interlocutor_detected(self) -> None:
        """Flags that an external voice or rapid human turn-taking was observed."""
        self._last_interlocutor_turn_time = time.monotonic()

    @property
    def is_lease_active(self) -> bool:
        """Checks if the conversational follow-up lease is currently active."""
        if self._last_system_action_time <= 0:
            return False
        return (time.monotonic() - self._last_system_action_time) <= self.lease_duration

    def evaluate(
        self,
        transcript: str,
        context: Optional[Dict[str, Any]] = None,
    ) -> SoftCuesEvaluation:
        """
        Calculates net soft-cue probability adjustments [-0.60 to +0.60].
        Note: Linguistic peer vocatives ('bhai', 'yaar') are solely managed by
        ContentIntentClassifier to prevent double-penalty distortion.
        """
        now = time.monotonic()
        clean = (transcript or "").lower()
        details: Dict[str, float] = {}

        # 1. Direct Assistant Name Mention (token/phrase boundary match)
        words = tokenize_words(clean)
        has_name = any(contains_phrase_tokens(words, name) for name in _ASSISTANT_NAMES)
        if has_name:
            details["name_mention"] = 0.35

        # 2. Attention Lease Active (Conversational Continuity)
        lease_active = self.is_lease_active
        if lease_active:
            # Decay lease boost as timer approaches expiry
            remaining = self.lease_duration - (now - self._last_system_action_time)
            lease_weight = 0.25 * max(0.2, remaining / self.lease_duration)
            details["attention_lease"] = round(lease_weight, 3)

        # 3. Workstation Input Telemetry (Keyboard / Mouse activity within 30s)
        has_input = False
        if self._last_user_input_time > 0 and (now - self._last_user_input_time) <= 30.0:
            has_input = True
            details["physical_input"] = 0.15

        # 4. Interlocutor Penalty (Rapid alternating physical dialogue within 3s)
        has_interlocutor = False
        if self._last_interlocutor_turn_time > 0 and (now - self._last_interlocutor_turn_time) <= 3.0:
            has_interlocutor = True
            details["interlocutor_active"] = -0.30

        net = sum(details.values())
        clamped_net = max(-0.60, min(0.60, net))

        return SoftCuesEvaluation(
            net_adjustment=round(clamped_net, 3),
            name_detected=has_name,
            lease_active=lease_active,
            workstation_active=has_input,
            interlocutor_penalty=has_interlocutor,
            peer_penalty=False,  # Exclusively handled by intent classifier
            details=details,
        )


__all__ = ["SoftCuesEngine", "SoftCuesEvaluation"]

