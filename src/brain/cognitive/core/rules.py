"""
A.Y.U. Cognitive Engine v3.0 — Explicit Operator Rules Engine
════════════════════════════════════════════════════════════
Enforces the fundamental v3.0 principle:
"User-stated rules outrank anything learned."

Provides deterministic overrides that bypass probabilistic ML scoring:
- Time-of-day quiet hours and explicit focus blocks ("no voice until 3 PM")
- VIP contacts (mandatory surfacing, bypasses accumulator thresholds)
- Global DND / presentation mode hard vetoes
- Blacklisted terms and forbidden execution domains
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime

from brain.cognitive.core.config import get_cognitive_config

logger = logging.getLogger("AYU.Cognitive.Rules")


@dataclass
class RuleEvaluationResult:
    is_blocked: bool = False
    forced_action: str | None = None     # e.g., "suppress" | "voice_interrupt" | "hud_notice"
    bypass_accumulator: bool = False
    hard_veto_voice: bool = False
    matched_rule: str = ""
    reason: str = ""


class ExplicitUserRules:
    """
    User-stated rule store and deterministic override arbiter.
    """

    def __init__(self):
        self._lock = threading.RLock()
        self.dnd_active: bool = False
        self.no_voice_until_epoch: float = 0.0
        self.quiet_hours_enabled: bool = False
        self.quiet_hours_start: int = 22     # 10 PM
        self.quiet_hours_end: int = 7        # 7 AM
        self.vip_contacts: set[str] = set()
        self.muted_topics: set[str] = set()
        self.critical_keywords: set[str] = set(get_cognitive_config().critical_keywords)

    def set_dnd(self, enabled: bool):
        with self._lock:
            self.dnd_active = enabled

    def set_no_voice_until(self, timestamp: float):
        with self._lock:
            self.no_voice_until_epoch = timestamp

    def add_vip_contact(self, contact: str):
        with self._lock:
            self.vip_contacts.add(contact.lower().strip())

    def remove_vip_contact(self, contact: str):
        with self._lock:
            self.vip_contacts.discard(contact.lower().strip())

    def mute_topic(self, topic: str):
        with self._lock:
            self.muted_topics.add(topic.lower().strip())

    def configure_quiet_hours(self, start_hour: int, end_hour: int, enabled: bool = True):
        """Sets active quiet hours interval (e.g. 22 to 7) and enable state."""
        with self._lock:
            self.quiet_hours_start = start_hour
            self.quiet_hours_end = end_hour
            self.quiet_hours_enabled = enabled

    def is_in_quiet_hours(self, hour: int | None = None) -> bool:
        """Evaluates whether given hour falls within quiet hours."""
        if not self.quiet_hours_enabled:
            return False
        if self.quiet_hours_start == self.quiet_hours_end:
            return False  # Disabled
        h = hour if hour is not None else datetime.now().hour
        if self.quiet_hours_start > self.quiet_hours_end:
            # Crosses midnight (e.g. 22:00 to 07:00)
            return h >= self.quiet_hours_start or h < self.quiet_hours_end
        else:
            return self.quiet_hours_start <= h < self.quiet_hours_end

    def evaluate(
        self,
        sender: str,
        text: str,
        is_screen_sharing: bool = False,
        now: float | None = None,
    ) -> RuleEvaluationResult:
        """
        Evaluates explicit rule constraints against candidate event.
        Guarantees deterministic overrides.
        """
        current_time = now if now is not None else time.time()
        current_hour = datetime.fromtimestamp(current_time).hour
        snd = sender.lower().strip()
        low_text = text.lower() if text else ""

        with self._lock:
            # 1. Critical Stakes Check: Overrides DND and quiet hours (NLI semantic + explicit keyword fallback)
            from brain.cognitive.memory.nli_classifier import classify_urgency_nli

            nli_urg = classify_urgency_nli(text or "")
            if nli_urg is not None and nli_urg[0]:
                return RuleEvaluationResult(
                    is_blocked=False,
                    bypass_accumulator=True,
                    hard_veto_voice=is_screen_sharing,
                    matched_rule="CRITICAL_STAKES_OVERRIDE",
                    reason="Semantic critical stakes detected via local NLI",
                )
            for crit in self.critical_keywords:
                if crit in low_text:
                    return RuleEvaluationResult(
                        is_blocked=False,
                        bypass_accumulator=True,
                        hard_veto_voice=is_screen_sharing,  # Still protect screen share privacy
                        matched_rule="CRITICAL_STAKES_OVERRIDE",
                        reason=f"Matched critical stakes keyword '{crit}'",
                    )

            # 2. Hard Screen Sharing Protection
            if is_screen_sharing:
                return RuleEvaluationResult(
                    hard_veto_voice=True,
                    matched_rule="SCREEN_SHARING_PRIVACY_VETO",
                    reason="Screen is being shared to colleagues; spoken voice & HUD banners blocked",
                )

            # 3. Explicit DND Mode
            if self.dnd_active:
                return RuleEvaluationResult(
                    is_blocked=True,
                    forced_action="suppress",
                    matched_rule="DND_ACTIVE",
                    reason="Operator explicitly enabled Do Not Disturb mode",
                )

            # 4. Explicit "No Voice Until" Timer
            if current_time < self.no_voice_until_epoch:
                rem_mins = (self.no_voice_until_epoch - current_time) / 60.0
                return RuleEvaluationResult(
                    hard_veto_voice=True,
                    matched_rule="NO_VOICE_UNTIL_RULE",
                    reason=f"Operator commanded no voice speech for next {rem_mins:.1f} minutes",
                )

            # 5. Muted Topic
            for muted in self.muted_topics:
                if muted in low_text:
                    return RuleEvaluationResult(
                        is_blocked=True,
                        forced_action="suppress",
                        matched_rule="TOPIC_MUTED",
                        reason=f"Topic '{muted}' is explicitly muted by user",
                    )

            # 6. Quiet Hours
            if self.is_in_quiet_hours(hour=current_hour):
                # VIP contacts can still produce silent HUD notices, but voice is blocked
                if snd in self.vip_contacts:
                    return RuleEvaluationResult(
                        hard_veto_voice=True,
                        forced_action="hud_notice",
                        matched_rule="QUIET_HOURS_VIP_EXCEPTION",
                        reason=f"Quiet hours active, but '{sender}' is VIP contact (allowed via HUD)",
                    )
                return RuleEvaluationResult(
                    is_blocked=True,
                    forced_action="suppress",
                    matched_rule="QUIET_HOURS_ACTIVE",
                    reason="Currently in configured quiet hours",
                )

            # 7. VIP Contact During Normal Hours
            if snd in self.vip_contacts:
                return RuleEvaluationResult(
                    bypass_accumulator=True,
                    matched_rule="VIP_CONTACT",
                    reason=f"Contact '{sender}' is designated VIP; bypasses evidence accumulator",
                )

        # No rule triggers: Proceed to normal cognitive pipeline
        return RuleEvaluationResult()

