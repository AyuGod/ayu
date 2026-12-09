"""
src/brain/awareness/proactive/sensory/presence_signals.py
═══════════════════════════════════════════════════════════════════════════════
Sensory & Embodied POV Signal Producer.
Transforms `SituationSnapshot` transitions and `StudyGuard` telemetry into
human-aware `ProactiveEvent` triggers without duplicating CV/VAD/pHash logic.
"""

from __future__ import annotations

import math
import time

from brain.awareness.proactive.contracts import (
    ModalityTier,
    ProactiveEvent,
    ProactivePOV,
    SituationSnapshot,
    UserFlowState,
)
from brain.awareness.proactive.hooks.user_and_focus_hooks import safe_get_study_status


class SensoryPresenceSignals:
    """Generates empathetic presence, return-from-away, frustration recovery & fatigue cues."""

    def __init__(self) -> None:
        self._last_flow: UserFlowState | None = None
        self._last_frustration_emit: float = 0.0
        self._last_return_emit: float = 0.0
        self._last_victory_emit: float = 0.0
        self._peak_frustration_seen: float = 0.0
        self._last_poll_ts: float = 0.0
        self._last_study_alert: str = ""

    def poll(self, sit: SituationSnapshot, now: float | None = None) -> list[ProactiveEvent]:
        curr = time.time() if now is None else now
        events: list[ProactiveEvent] = []
        dt = max(0.0, curr - self._last_poll_ts) if self._last_poll_ts else 0.0
        self._last_poll_ts = curr
        decay = math.exp(-dt / 900.0) if dt > 0 else 1.0
        self._peak_frustration_seen = max(self._peak_frustration_seen * decay, sit.frustration_score)

        # 1. Return-from-away warm check-in (only once per AFK gap)
        if (
            sit.flow_state == UserFlowState.RETURNED_FROM_AWAY
            and self._last_flow == UserFlowState.AWAY
            and (curr - self._last_return_emit) > 600.0
        ):
            self._last_return_emit = curr
            events.append(
                ProactiveEvent(
                    pov=ProactivePOV.SENSORY,
                    event_type="USER_RETURNED_PRESENCE",
                    title="Welcome back",
                    message="You're back at the desk; ready whenever you want a quick catch-up.",
                    severity=0.30,
                    urgency=0.35,
                    confidence=0.85,
                    ttl_s=120.0,
                    requires_breakpoint=False,
                    min_tier=ModalityTier.SILENT_RECORD,
                    max_tier=ModalityTier.ORB_AURA_PULSE,
                    created_at=curr,
                )
            )

        # 2. Multi-signal frustration / stress empathy check-in
        try:
            from core.thresholds import get_threshold

            frust_th = float(get_threshold("proactive_mood", "frustration_empathy_threshold", 0.62))
            frust_cd = float(get_threshold("proactive_mood", "frustration_empathy_cooldown_s", 1200.0))
            vic_peak_min = float(get_threshold("proactive_mood", "victory_peak_frustration_min", 0.55))
            vic_rec_max = float(get_threshold("proactive_mood", "victory_recovery_max", 0.25))
        except Exception:
            frust_th, frust_cd, vic_peak_min, vic_rec_max = 0.62, 1200.0, 0.55, 0.25

        if (
            sit.frustration_score >= frust_th
            and sit.flow_state in (UserFlowState.TASK_BREAKPOINT, UserFlowState.IDLE_PRESENT)
            and (curr - self._last_frustration_emit) > frust_cd
        ):
            self._last_frustration_emit = curr
            app = sit.screen.process_name or "tasks"
            driver = getattr(sit, "frustration_driver", "none")
            if driver == "error_loop":
                title, msg = (
                    "Stuck on an error?",
                    f"You've been hitting that error in {app} for a while — want another pair of eyes on it?",
                )
            elif driver in ("vocal_stress", "negative_text"):
                title, msg = (
                    "Rough stretch noticed",
                    "You sound a bit stressed — want to take a quick breather or hand something off to me?",
                )
            elif driver == "input_agitation":
                title, msg = (
                    "Fighting with the editor?",
                    f"Looks like {app} is giving you a hard time — want me to help untangle it?",
                )
            elif driver == "fatigue_strain" or getattr(sit, "mood_label", "") == "exhausted":
                title, msg = (
                    "Running low on battery",
                    "You've been pushing hard and seem pretty drained — good moment for water or a short reset.",
                )
            else:
                title, msg = (
                    "Bouncing between windows",
                    f"You've been going back and forth across {app} and another window — want me to inspect what's blocking you?",
                )
            events.append(
                ProactiveEvent(
                    pov=ProactivePOV.SENSORY,
                    event_type="CONTEXT_THRASH_EMPATHY",
                    title=title,
                    message=msg,
                    severity=0.52,
                    urgency=0.45,
                    confidence=sit.frustration_score,
                    ttl_s=300.0,
                    requires_breakpoint=True,
                    min_tier=ModalityTier.ORB_AURA_PULSE,
                    max_tier=ModalityTier.SOFT_VOICE_NUDGE,
                    metadata={
                        "frustration_score": sit.frustration_score,
                        "frustration_driver": driver,
                        "mood_label": getattr(sit, "mood_label", "calm"),
                        "switches_60s": sit.window_switches_60s,
                    },
                    created_at=curr,
                )
            )

        # 3. Recovery / quiet victory notice when frustration resolves smoothly at a breakpoint
        if (
            self._peak_frustration_seen >= vic_peak_min
            and sit.frustration_score < vic_rec_max
            and sit.flow_state in (UserFlowState.TASK_BREAKPOINT, UserFlowState.IDLE_PRESENT)
            and (curr - self._last_victory_emit) > 1800.0
        ):
            self._last_victory_emit = curr
            self._peak_frustration_seen = 0.0
            events.append(
                ProactiveEvent(
                    pov=ProactivePOV.SENSORY,
                    event_type="VICTORY_MILESTONE",
                    title="Smooth recovery",
                    message="Looks like things settled down cleanly after that intense stretch.",
                    severity=0.38,
                    urgency=0.25,
                    confidence=0.78,
                    ttl_s=240.0,
                    requires_breakpoint=True,
                    min_tier=ModalityTier.ORB_AURA_PULSE,
                    max_tier=ModalityTier.HUD_WHISPER,
                    created_at=curr,
                )
            )

        # 4. Passive StudyGuard alert bridge (only if a study session is already running)
        if sit.study_active:
            st = safe_get_study_status()
            alert = str(st.get("last_alert") or "").strip()
            if alert and alert != self._last_study_alert:
                self._last_study_alert = alert
                events.append(
                    ProactiveEvent(
                        pov=ProactivePOV.SENSORY,
                        event_type="STUDY_GUARD_INTERVENTION",
                        title="Focus Sentinel notice",
                        message=alert,
                        severity=0.65,
                        urgency=0.70,
                        confidence=0.90,
                        ttl_s=240.0,
                        requires_breakpoint=False,
                        min_tier=ModalityTier.HUD_WHISPER,
                        max_tier=ModalityTier.SOFT_VOICE_NUDGE,
                        created_at=curr,
                    )
                )

        self._last_flow = sit.flow_state
        return events


__all__ = ["SensoryPresenceSignals"]
