"""
src/brain/awareness/proactive/reasoning.py
═══════════════════════════════════════════════════════════════════════════════
Pre-Speech Deliberative Reasoning Layer ("Think Like a Human Before Speaking").

Before any `SocialDecision` becomes a spoken turn or HUD notice, `PreSpeechReasoner`
asks 3 human questions across Cognitive utility, Situation timing, and Affective stance:
  1. Why am I speaking? (Real value vs trivial noise)
  2. How is the user feeling right now? (Respects stress, DND, rough-call space)
  3. If I speak, what emotional tone & brevity fits this exact human moment?

Produces an inspectable `ReasoningTrace` (can approve, tone-shift, downgrade to HUD/Aura,
or hold silently until a better moment).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from brain.awareness.proactive.contracts import (
    ModalityTier,
    SituationSnapshot,
    SocialDecision,
    UserFlowState,
)
from brain.awareness.proactive.emotion import AffectiveState, CareStance


@dataclass
class ReasoningTrace:
    """Inspectable inner deliberation executed prior to every proactive output."""

    should_deliver: bool
    chosen_tier: ModalityTier
    tone_directive: str         # calm_direct | warm_brief | gentle_care | upbeat_note | quiet_card
    inner_thought: str
    reason_tags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "should_deliver": self.should_deliver,
            "chosen_tier": self.chosen_tier.name,
            "tone_directive": self.tone_directive,
            "inner_thought": self.inner_thought,
            "reason_tags": self.reason_tags,
        }


class PreSpeechReasoner:
    """Deliberates over candidate interventions through human social + emotional reasoning."""

    @staticmethod
    def deliberate(
        decision: SocialDecision,
        sit: SituationSnapshot,
        affect: AffectiveState,
    ) -> ReasoningTrace:
        tier = decision.tier
        events = decision.events
        is_critical = any(e.severity >= 0.85 for e in events)
        types = [e.event_type for e in events]
        tags: list[str] = [affect.care_stance.value, sit.flow_state.value]

        # 1. Critical Emergency Path -> Calm, crisp anchor (even under DND unless ABSOLUTE lock)
        if is_critical:
            if sit.veto_class == "ABSOLUTE":
                return ReasoningTrace(
                    should_deliver=True,
                    chosen_tier=ModalityTier.ORB_AURA_PULSE,
                    tone_directive="quiet_card",
                    inner_thought=(
                        "Critical signal detected while screen-sharing or in a password field; "
                        "keep voice silent and pulse the orb safely."
                    ),
                    reason_tags=tags + ["ABSOLUTE_PRIVACY_GUARD"],
                )
            return ReasoningTrace(
                should_deliver=True,
                chosen_tier=ModalityTier.URGENT_VOICE_INTERRUPT if not sit.ai_speaking else ModalityTier.HUD_WHISPER,
                tone_directive="calm_direct",
                inner_thought=(
                    f"Urgent situation ({', '.join(types)}): bypass normal quiet gaps and speak calmly and directly."
                ),
                reason_tags=tags + ["EMERGENCY_CALM_ANCHOR"],
            )

        # 2. Protective Silence -> User has DND on, is on a call, or needs emotional breathing room
        if affect.care_stance == CareStance.PROTECTIVE_SILENCE:
            can_speak_later = any(e.max_tier >= ModalityTier.SOFT_VOICE_NUDGE for e in events)
            if can_speak_later and sit.veto_class != "ABSOLUTE":
                return ReasoningTrace(
                    should_deliver=False,
                    chosen_tier=ModalityTier.SOFT_VOICE_NUDGE,
                    tone_directive="warm_brief",
                    inner_thought=(
                        "User has DND/call active; defer spoken item until the next quiet opening instead of dropping to HUD."
                    ),
                    reason_tags=tags + ["PROTECTIVE_SILENCE_DEFER"],
                )
            downgraded = ModalityTier.ORB_AURA_PULSE if sit.veto_class == "ABSOLUTE" else ModalityTier.SILENT_RECORD
            return ReasoningTrace(
                should_deliver=(downgraded != ModalityTier.SILENT_RECORD),
                chosen_tier=downgraded,
                tone_directive="quiet_card",
                inner_thought=(
                    "User has DND/call/privacy lock active; hold spoken thoughts quietly like a respectful human."
                ),
                reason_tags=tags + ["PROTECTIVE_SILENCE_HOLD"],
            )

        # 3. Gentle Empathy Stance -> User looks stressed/drained; suppress chipper chatter or lower voice volume
        if affect.care_stance == CareStance.GENTLE_EMPATHY:
            empathy_allowed = any(
                t in ("CONTEXT_THRASH_EMPATHY", "LATE_NIGHT_CARE", "SECURITY_INJECTION_BLOCKED", "LOW_BATTERY_WARNING")
                for t in types
            )
            if not empathy_allowed and tier >= ModalityTier.SOFT_VOICE_NUDGE:
                return ReasoningTrace(
                    should_deliver=True,
                    chosen_tier=ModalityTier.HUD_WHISPER,
                    tone_directive="quiet_card",
                    inner_thought=(
                        f"Stress load is elevated ({affect.stress_load:.2f}); avoid talking aloud for routine items, "
                        "leave a quiet HUD note instead."
                    ),
                    reason_tags=tags + ["EMPATHY_SOFTEN_TO_HUD"],
                )
            return ReasoningTrace(
                should_deliver=True,
                chosen_tier=tier,
                tone_directive="gentle_care",
                inner_thought=(
                    f"User is carrying stress/fatigue ({affect.stress_load:.2f}); speak softly with genuine care, no pressure."
                ),
                reason_tags=tags + ["EMPATHETIC_CARE_CHECKIN"],
            )

        # 4. Encouraging / Curious Companion -> Natural conversational opening
        if affect.care_stance == CareStance.ENCOURAGING_PARTNER:
            return ReasoningTrace(
                should_deliver=True,
                chosen_tier=tier,
                tone_directive="upbeat_note",
                inner_thought="User just navigated through dense effort into a calm opening; brief warm encouragement fits.",
                reason_tags=tags + ["ENCOURAGING_MOMENT"],
            )

        # 5. Deep Flow defer & Voice-First guard (respects SocialPolicyEngine's voice_ok / min_voice_gap_s)
        high_urgent_sys = any(e.severity >= 0.86 and e.urgency >= 0.90 for e in events)
        can_speak = any(e.max_tier >= ModalityTier.SOFT_VOICE_NUDGE for e in events)
        if sit.flow_state == UserFlowState.DEEP_FLOW and can_speak and not high_urgent_sys:
            return ReasoningTrace(
                should_deliver=False,
                chosen_tier=ModalityTier.SOFT_VOICE_NUDGE,
                tone_directive="warm_brief",
                inner_thought="User is in deep flow; defer spoken item until the next natural breakpoint.",
                reason_tags=tags + ["DEEP_FLOW_DEFER_FOR_VOICE"],
            )

        return ReasoningTrace(
            should_deliver=True,
            chosen_tier=tier,
            tone_directive="warm_brief",
            inner_thought=f"Natural opening ({sit.flow_state.value}) with {affect.care_stance.value}; share concisely.",
            reason_tags=tags + ["NATURAL_COMPANION_TURN"],
        )


__all__ = ["PreSpeechReasoner", "ReasoningTrace"]
