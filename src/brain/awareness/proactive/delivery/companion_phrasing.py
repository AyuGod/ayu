"""
src/brain/awareness/proactive/delivery/companion_phrasing.py
═══════════════════════════════════════════════════════════════════════════════
Transforms deliberated `SocialDecision` + `AffectiveState` + `ReasoningTrace`
into natural, emotionally resonant human-companion speech & UI payloads.
"""

from __future__ import annotations

import uuid
from typing import Any

from brain.awareness.proactive.contracts import (
    CompanionTurn,
    ModalityTier,
    ProactiveEvent,
    SituationSnapshot,
    SocialDecision,
    UserFlowState,
)
from brain.awareness.proactive.emotion import AffectiveState, CareStance
from brain.awareness.proactive.reasoning import ReasoningTrace


def _tier_to_channel(tier: ModalityTier) -> str:
    return {
        ModalityTier.SILENT_RECORD: "SILENT_LOG",
        ModalityTier.ORB_AURA_PULSE: "AURA_PULSE",
        ModalityTier.HUD_WHISPER: "HUD_NOTICE",
        ModalityTier.SOFT_VOICE_NUDGE: "VOICE_INTERRUPT",
        ModalityTier.URGENT_VOICE_INTERRUPT: "CRITICAL_ALERT",
    }.get(tier, "HUD_NOTICE")


def _contextual_opener(
    flow: UserFlowState,
    sit: SituationSnapshot,
    count: int,
    affect: AffectiveState | None,
) -> str:
    if affect is not None and affect.care_stance == CareStance.GENTLE_EMPATHY:
        return "Hey — no rush at all, just checking in gently"
    if affect is not None and affect.care_stance == CareStance.ENCOURAGING_PARTNER:
        return "Nice — looks like things eased up smoothly"
    if flow == UserFlowState.RETURNED_FROM_AWAY:
        return (
            f"Welcome back. While you stepped away, {count} quick updates came in"
            if count > 1
            else "Welcome back — quick heads-up while you were away"
        )
    if flow == UserFlowState.TASK_BREAKPOINT:
        return (
            f"Quick heads-up between tasks — {count} things worth noting"
            if count > 1
            else "Since you just paused for a moment"
        )
    if flow == UserFlowState.IDLE_PRESENT:
        return (
            f"Whenever you have a second, here are {count} quick things"
            if count > 1
            else "Quick thing whenever you have a moment"
        )
    return "Heads-up"


class CompanionPhrasing:
    """Builds natural spoken prompts shaped by emotional stance & pre-speech reasoning."""

    @staticmethod
    def render(
        decision: SocialDecision,
        sit: SituationSnapshot,
        user_name: str | None = None,
        *,
        affect: AffectiveState | None = None,
        reasoning: ReasoningTrace | None = None,
    ) -> CompanionTurn:
        if not user_name:
            from core.config import get_user_callsign

            user_name = get_user_callsign()
        events: list[ProactiveEvent] = list(decision.events)
        eff_tier = reasoning.chosen_tier if reasoning is not None else decision.tier
        channel = _tier_to_channel(eff_tier)

        if len(events) == 1:
            ev = events[0]
            title = ev.title
            body = ev.message
        else:
            title = f"{len(events)} companion updates"
            body = " | ".join(f"{ev.title}: {ev.message}" for ev in events)

        def _origin_tag(ev: ProactiveEvent) -> str:
            meta = ev.metadata if isinstance(ev.metadata, dict) else {}
            if meta.get("is_phone_notification") or "phone" in str(meta.get("source") or "").lower() or ev.event_type == "INCOMING_CALL":
                return "[Phone]"
            if ev.pov.value == "system":
                return "[PC]"
            if ev.pov.value == "communication":
                return "[Chat]"
            if ev.pov.value == "memory":
                return "[Memory]"
            if ev.pov.value == "environmental":
                return "[World]"
            return f"[{ev.pov.value.title()}]"

        opener = _contextual_opener(sit.flow_state, sit, len(events), affect)
        bullets = "; ".join(f"{_origin_tag(ev)} {ev.title} — {ev.message}" for ev in events)
        coalesce_guard = (
            " Keep [PC] and [Phone] events strictly separate — never mix their causes or suggest phone fixes for PC issues."
            if len(events) > 1
            else ""
        )
        tone = reasoning.tone_directive if reasoning is not None else "warm_brief"
        commit_ids = [
            str(e.metadata["commitment_id"])
            for e in events
            if isinstance(e.metadata, dict) and e.metadata.get("commitment_id")
        ]
        commit_hint = (
            f" [commitment_ids={','.join(commit_ids)}: if user reschedules/completes/dismisses THIS reminder, "
            "call manage_commitment; if ignored or topic changes, do not call it]"
            if commit_ids
            else ""
        )

        has_incoming_call = any(e.event_type == "INCOMING_CALL" for e in events)
        has_informative_voice = any(e.event_type == "INFORMATIVE_MESSAGE_VOICE" for e in events)
        if has_incoming_call:
            call_ev = next(e for e in events if e.event_type == "INCOMING_CALL")
            meta = call_ev.metadata if isinstance(call_ev.metadata, dict) else {}
            caller = str(meta.get("caller") or "someone")
            app_label = str(meta.get("app_label") or "phone")
            cat = str(meta.get("call_category") or "normal")
            is_pri = bool(meta.get("is_priority_call", False))
            spoken_prompt = (
                f"[Dynamic Incoming Call Alert for {user_name} (caller={caller}, channel={app_label}, "
                f"priority={is_pri}, category={cat}, tone={tone})]: "
                f"Inform {user_name} naturally and dynamically in 1 short conversational sentence "
                "(varying your wording like a real human companion in their natural language/vibe, "
                "never using a rigid template). Mention who is calling and where if relevant."
            )
        elif has_informative_voice:
            inf_items = []
            for e in events:
                if e.event_type == "INFORMATIVE_MESSAGE_VOICE" and isinstance(e.metadata, dict):
                    s_name = str(e.metadata.get("spoken_sender") or "someone")
                    summ = str(e.metadata.get("summary") or e.message)
                    note = str(e.metadata.get("companion_note") or "")
                    item = f"{s_name}: {summ}" + (f" (companion advice: {note})" if note else "")
                    inf_items.append(item)
                else:
                    inf_items.append(f"{e.title} — {e.message}")
            inf_bullets = "; ".join(inf_items)
            spoken_prompt = (
                f"[Proactive Companion Message Alert for {user_name} (tone={tone})]: {inf_bullets}. "
                f"Speak naturally from your own side to {user_name} in 1-2 conversational sentences like a loyal human companion "
                f"(e.g., '{user_name}, Farhan is asking about taking the keys as he is going to college — you should quickly take them'). "
                "Include all helpful context, add a brief caring suggestion from your side, and do NOT mention the messaging app/platform unless relevant."
            )
        elif eff_tier >= ModalityTier.URGENT_VOICE_INTERRUPT:
            spoken_prompt = (
                f"[Calm Direct Companion Notice for {user_name} (tone={tone}){commit_hint}]: {bullets}. "
                f"Alert the user calmly, crisply, and clearly in 1 sentence without robotic tags.{coalesce_guard}"
            )
        else:
            stance_hint = affect.care_stance.value if affect is not None else "WARM_PRESENCE"
            tone_cue = ""
            try:
                from speech.tone import ToneEngine

                active_prof = ToneEngine().evaluate(sit=sit, affect=affect)
                tone_cue = f" | vocal={active_prof.preset.value}:{active_prof.pace}"
            except Exception:
                pass
            spoken_prompt = (
                f"[Natural Human Companion Check-in for {user_name} ({opener} | tone={tone}, stance={stance_hint}{tone_cue}){commit_hint}]: "
                f"{bullets}. Share warmly in 1-2 natural conversational sentences like a thoughtful human friend; "
                f"never sound robotic or repeat system headers.{coalesce_guard}"
            )

        try:
            from core.guardrails import sanitize_egress_text

            body = sanitize_egress_text(body)
            spoken_prompt = sanitize_egress_text(spoken_prompt)
        except Exception:
            pass

        meta: dict[str, Any] = {
            "coalesced": decision.coalesced,
            "reason": decision.reason,
            "intervenability": round(sit.intervenability, 3),
            "score": round(decision.score, 3),
            "dedup_keys": [e.dedup_key for e in events],
        }
        if affect is not None:
            meta["affect"] = affect.to_dict()
        if reasoning is not None:
            meta["reasoning"] = reasoning.to_dict()

        return CompanionTurn(
            turn_id=f"cturn_{uuid.uuid4().hex[:10]}",
            tier=eff_tier,
            channel_name=channel,
            spoken_prompt=spoken_prompt,
            display_title=title[:120],
            display_body=body[:500],
            flow_state=sit.flow_state,
            events=events,
            metadata=meta,
        )


__all__ = ["CompanionPhrasing"]
