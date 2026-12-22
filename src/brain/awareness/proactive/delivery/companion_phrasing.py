"""
src/brain/awareness/proactive/delivery/companion_phrasing.py
═══════════════════════════════════════════════════════════════════════════════
Transforms deliberated `SocialDecision` + `AffectiveState` + `ReasoningTrace`
into natural, emotionally resonant human-companion speech & UI payloads.
"""

from __future__ import annotations

import uuid
from pathlib import Path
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


_SOUL_DIRECTIVE_CACHE: str | None = None


def _load_soul_voice_directive() -> str:
    """Load concise voice/tone directive from SOUL.md (cached)."""
    global _SOUL_DIRECTIVE_CACHE
    if _SOUL_DIRECTIVE_CACHE is not None:
        return _SOUL_DIRECTIVE_CACHE
    base = "Composed, calm, high signal-to-noise, zero filler, crisp 1-2 sentence delivery."
    try:
        soul_path = Path(__file__).resolve().parents[3] / "memory" / "vault" / "raw" / "SOUL.md"
        if soul_path.is_file():
            txt = soul_path.read_text(encoding="utf-8", errors="ignore")
            if "Zero Filler" in txt and "High signal-to-noise" in txt:
                _SOUL_DIRECTIVE_CACHE = base
                return base
    except Exception:
        pass
    _SOUL_DIRECTIVE_CACHE = base
    return base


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

        no_narration = (
            " No-Narration rule: speak directly in first/second person; NEVER narrate or state what app, "
            "window, or file is open unless directly tied to an open commitment or a struggle/break transition."
        )
        ev_types = ",".join(dict.fromkeys(e.event_type for e in events))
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
                f"[Incoming Call for {user_name} (caller={caller}, channel={app_label}, "
                f"priority={is_pri}, category={cat}, tone={tone})]: "
                f"Tell {user_name} directly in 1 short conversational sentence "
                "(varying your wording naturally, no rigid template). Mention who is calling and where if relevant."
                f"{no_narration}"
            )
        elif has_informative_voice:
            inf_items = []
            for e in events:
                if e.event_type == "INFORMATIVE_MESSAGE_VOICE" and isinstance(e.metadata, dict):
                    s_name = str(e.metadata.get("spoken_sender") or "someone")
                    summ = str(e.metadata.get("summary") or e.message)
                    note = str(e.metadata.get("companion_note") or "")
                    item = f"{s_name}: {summ}" + (f" (note: {note})" if note else "")
                    inf_items.append(item)
                else:
                    inf_items.append(f"{e.title} — {e.message}")
            inf_bullets = "; ".join(inf_items)
            spoken_prompt = (
                f"[Direct Message Context for {user_name} (events={ev_types}, tone={tone})]: {inf_bullets}. "
                f"Speak directly in first/second person to {user_name} in 1-2 natural sentences "
                "(no third-person summarizer framing, do not mention the messaging app unless relevant)."
                f"{no_narration}{coalesce_guard}"
            )
        elif eff_tier >= ModalityTier.URGENT_VOICE_INTERRUPT:
            spoken_prompt = (
                f"[Direct Urgent Context for {user_name} (events={ev_types}, tone={tone}){commit_hint}]: {bullets}. "
                f"Tell {user_name} directly and calmly in 1 crisp sentence without robotic tags."
                f"{no_narration}{coalesce_guard}"
            )
        else:
            stance_hint = affect.care_stance.value if affect is not None else "WARM_PRESENCE"
            soul_cue = _load_soul_voice_directive()
            wit_cue = " Light, dry composed wit allowed." if stance_hint == "CURIOUS_COMPANION" else ""
            prep_ev = next((e for e in events if e.event_type == "SPECULATIVE_PREP_READY"), None)
            prep_hint = ""
            if prep_ev is not None and isinstance(prep_ev.metadata, dict) and prep_ev.metadata.get("draft_reply"):
                prep_hint = " Present the pre-drafted reply naturally and ask if you should send it."
            tone_cue = ""
            try:
                from speech.tone import ToneEngine

                active_prof = ToneEngine().evaluate(sit=sit, affect=affect)
                tone_cue = f" | vocal={active_prof.preset.value}:{active_prof.pace}"
            except Exception:
                pass
            flow_hint = ""
            if (
                not getattr(getattr(sit, "screen", None), "is_sensitive", False)
                and getattr(sit, "recent_event_summary", "")
                and any(e.event_type in ("CURIOSITY_INFO_GAP", "DMN_ASSOCIATIVE_CALLBACK") for e in events)
            ):
                flow_hint = f" [Recent flow: {sit.recent_event_summary[:220]}]"
            spoken_prompt = (
                f"[Direct Companion Context for {user_name} (events={ev_types}, opener={opener}, tone={tone}, stance={stance_hint}{tone_cue}){commit_hint}{flow_hint}]: "
                f"{bullets}. Persona: {soul_cue}{wit_cue}{prep_hint} "
                f"Speak directly to {user_name} in 1-2 natural first/second-person sentences; "
                f"never repeat system headers or third-person narration."
                f"{no_narration}{coalesce_guard}"
            )

        try:
            from core.guardrails import sanitize_egress_text

            body = sanitize_egress_text(body)
            spoken_prompt = sanitize_egress_text(spoken_prompt)
        except Exception:
            pass

        meta: dict[str, Any] = {
            "coalesced": decision.coalesced,
            "sequential_drain": bool((decision.metadata or {}).get("sequential_drain", False)),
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
