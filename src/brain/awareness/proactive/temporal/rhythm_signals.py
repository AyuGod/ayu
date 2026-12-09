"""
src/brain/awareness/proactive/temporal/rhythm_signals.py
═══════════════════════════════════════════════════════════════════════════════
Temporal, Circadian & Wellness Pacing Signal Producer.
Delivers human-like break reminders after long deep-work stretches and daily
wrap-up nudges exclusively at natural breakpoint transitions.
"""

from __future__ import annotations

import datetime
import time

from brain.awareness.proactive.contracts import (
    ModalityTier,
    ProactiveEvent,
    ProactivePOV,
    SituationSnapshot,
    UserFlowState,
)
from brain.awareness.proactive.hooks.user_and_focus_hooks import safe_get_user_name
from brain.memory.routine import DailyRoutineStore, get_daily_routine_store


class TemporalRhythmSignals:
    """Generates morning orientation, healthy focus breaks, routine-aware late-night care & evening wrap-ups."""

    def __init__(
        self,
        *,
        break_after_work_s: float | None = None,
        routine_store: DailyRoutineStore | None = None,
    ) -> None:
        if break_after_work_s is None:
            try:
                from core.thresholds import get_threshold

                break_after_work_s = float(get_threshold("proactive_mood", "deep_work_break_after_s", 5400.0))
            except Exception:
                break_after_work_s = 5400.0
        self.break_after_work_s = float(break_after_work_s)
        self.routine_store = routine_store or get_daily_routine_store()
        self._last_break_nudge_ts: float = 0.0
        self._last_morning_date: str = ""
        self._last_late_night_date: str = ""
        self._last_eod_date: str = ""

    def export_state(self) -> dict[str, object]:
        """Serialize daily markers so restarts do not re-emit morning/evening check-ins."""
        return {
            "last_morning_date": self._last_morning_date,
            "last_late_night_date": self._last_late_night_date,
            "last_eod_date": self._last_eod_date,
            "last_break_nudge_ts": self._last_break_nudge_ts,
        }

    def load_state(self, data: object) -> None:
        """Restore daily orientation and break markers from persisted proactive state."""
        if not isinstance(data, dict):
            return
        self._last_morning_date = str(data.get("last_morning_date") or "")
        self._last_late_night_date = str(data.get("last_late_night_date") or "")
        self._last_eod_date = str(data.get("last_eod_date") or "")
        try:
            self._last_break_nudge_ts = float(data.get("last_break_nudge_ts") or 0.0)
        except (TypeError, ValueError):
            pass

    def poll(self, sit: SituationSnapshot, now: float | None = None) -> list[ProactiveEvent]:
        curr = time.time() if now is None else now
        events: list[ProactiveEvent] = []
        dt = datetime.datetime.fromtimestamp(curr)
        today = dt.strftime("%Y-%m-%d")

        # 1. Morning orientation at first calm desktop moment
        try:
            from core.thresholds import get_threshold

            m_start = int(get_threshold("proactive_mood", "morning_start_hour", 6))
            m_end = int(get_threshold("proactive_mood", "morning_end_hour", 10))
        except Exception:
            m_start, m_end = 6, 10
        if (
            m_start <= dt.hour <= m_end
            and today != self._last_morning_date
            and sit.flow_state in (UserFlowState.RETURNED_FROM_AWAY, UserFlowState.IDLE_PRESENT, UserFlowState.TASK_BREAKPOINT)
        ):
            today_items = self.routine_store.get_items_for_date(today)
            # Avoid double-greeting right after a fresh boot when startup.py already greeted the user
            recently_booted = False
            try:
                from brain.awareness.proactive.startup import DEFAULT_STARTUP_STATE_FILE
                import json as _json

                if DEFAULT_STARTUP_STATE_FILE.is_file():
                    sdata = _json.loads(DEFAULT_STARTUP_STATE_FILE.read_text(encoding="utf-8"))
                    if isinstance(sdata, dict) and sdata.get("last_boot_date") == today:
                        last_boot = float(sdata.get("last_boot_ts") or 0.0)
                        if (curr - last_boot) < 1800.0:
                            recently_booted = True
            except Exception:
                pass

            if recently_booted and not today_items:
                self._last_morning_date = today
            else:
                if today_items:
                    first = today_items[0]
                    morning_msg = f"Fresh start today — your first routine item is {first.title} at {first.time_str}."
                else:
                    morning_msg = "Fresh start today — say the word if you want a quick rundown of open items or messages."
                events.append(
                    ProactiveEvent(
                        pov=ProactivePOV.TEMPORAL,
                        event_type="MORNING_ORIENTATION",
                        title="Good morning",
                        message=morning_msg,
                        severity=0.42,
                        urgency=0.30,
                        confidence=0.80,
                        dedup_key=f"temp:morning:{today}",
                        ttl_s=1200.0,
                        requires_breakpoint=True,
                        min_tier=ModalityTier.HUD_WHISPER,
                        max_tier=ModalityTier.SOFT_VOICE_NUDGE,
                        created_at=curr,
                    )
                )

        # 2. Stretch/hydration nudge after 90m continuous focus — wait until a natural breakpoint!
        if (
            sit.continuous_work_s >= self.break_after_work_s
            and sit.flow_state in (UserFlowState.TASK_BREAKPOINT, UserFlowState.IDLE_PRESENT)
            and (curr - self._last_break_nudge_ts) > self.break_after_work_s
        ):
            self._last_break_nudge_ts = curr
            mins = int(sit.continuous_work_s // 60)
            events.append(
                ProactiveEvent(
                    pov=ProactivePOV.TEMPORAL,
                    event_type="DEEP_WORK_BREAK_NUDGE",
                    title="Quick stretch break",
                    message=f"You've been focused straight through for about {mins} minutes — good spot for water and a 2-minute stretch.",
                    severity=0.45,
                    urgency=0.35,
                    confidence=0.85,
                    dedup_key=f"temp:break:{int(curr // 3600)}",
                    ttl_s=600.0,
                    requires_breakpoint=True,
                    min_tier=ModalityTier.HUD_WHISPER,
                    max_tier=ModalityTier.SOFT_VOICE_NUDGE,
                    created_at=curr,
                )
            )

        # 3. Routine-aware late-night rest check (23:00..03:59) when actively working
        is_late_night = dt.hour >= 23 or dt.hour < 4
        is_working = sit.continuous_work_s >= 1800.0 or sit.flow_state in (
            UserFlowState.ACTIVE_TASK,
            UserFlowState.DEEP_FLOW,
            UserFlowState.TASK_BREAKPOINT,
            UserFlowState.IDLE_PRESENT,
        )
        if (
            is_late_night
            and is_working
            and today != self._last_late_night_date
            and sit.flow_state not in (UserFlowState.HARD_VETO, UserFlowState.AWAY, UserFlowState.SPEAKING_OR_LISTENING)
        ):
            anchor = self.routine_store.get_tomorrow_early_anchor(curr)
            if anchor is not None and anchor.sleep_hours_if_now < anchor.min_sleep_hours:
                user_name = safe_get_user_name()
                events.append(
                    ProactiveEvent(
                        pov=ProactivePOV.TEMPORAL,
                        event_type="LATE_NIGHT_CARE",
                        title="Time to sleep — early morning ahead",
                        message=(
                            f"{user_name}, you should sleep now — tomorrow is {anchor.title} at {anchor.time_str} "
                            f"and you have to wake up early (about {anchor.sleep_hours_if_now:.1f}h sleep left)."
                        ),
                        severity=0.68,
                        urgency=0.58,
                        confidence=0.92,
                        dedup_key=f"temp:latenight:{today}",
                        ttl_s=1800.0,
                        requires_breakpoint=False,
                        min_tier=ModalityTier.HUD_WHISPER,
                        max_tier=ModalityTier.SOFT_VOICE_NUDGE,
                        metadata={
                            "tomorrow_event": anchor.title,
                            "tomorrow_time": anchor.time_str,
                            "sleep_hours_left": anchor.sleep_hours_if_now,
                            "source": anchor.source,
                        },
                        created_at=curr,
                    )
                )
            elif (
                ((dt.hour == 23 and dt.minute >= 30) or dt.hour < 4)
                and sit.continuous_work_s >= 2700.0
                and sit.flow_state in (UserFlowState.TASK_BREAKPOINT, UserFlowState.IDLE_PRESENT)
            ):
                events.append(
                    ProactiveEvent(
                        pov=ProactivePOV.TEMPORAL,
                        event_type="LATE_NIGHT_CARE",
                        title="Getting late",
                        message="It's getting pretty late and you've been going steady — remember to save and get some rest soon.",
                        severity=0.52,
                        urgency=0.35,
                        confidence=0.85,
                        dedup_key=f"temp:latenight:{today}",
                        ttl_s=1800.0,
                        requires_breakpoint=True,
                        min_tier=ModalityTier.HUD_WHISPER,
                        max_tier=ModalityTier.SOFT_VOICE_NUDGE,
                        created_at=curr,
                    )
                )

        # 4. Evening wrap-up reminder at transition window (19:30..21:30)
        mins_of_day = dt.hour * 60 + dt.minute
        if (
            (19 * 60 + 30) <= mins_of_day <= (21 * 60 + 30)
            and today != self._last_eod_date
            and sit.flow_state in (UserFlowState.TASK_BREAKPOINT, UserFlowState.IDLE_PRESENT, UserFlowState.RETURNED_FROM_AWAY)
        ):
            anchor = self.routine_store.get_tomorrow_early_anchor(curr)
            if anchor is not None:
                eod_msg = (
                    f"Heads up: tomorrow starts early with {anchor.title} at {anchor.time_str}. "
                    "Want a quick recap of today's open promises before wrapping up?"
                )
            else:
                eod_msg = "Want a quick recap of today's open promises or tomorrow's priorities before wrapping up?"
            events.append(
                ProactiveEvent(
                    pov=ProactivePOV.TEMPORAL,
                    event_type="END_OF_DAY_WRAPUP",
                    title="Evening wrap-up",
                    message=eod_msg,
                    severity=0.40,
                    urgency=0.30,
                    confidence=0.80,
                    dedup_key=f"temp:eod:{today}",
                    ttl_s=1800.0,
                    requires_breakpoint=True,
                    min_tier=ModalityTier.HUD_WHISPER,
                    max_tier=ModalityTier.SOFT_VOICE_NUDGE,
                    created_at=curr,
                )
            )

        return events

    def confirm_delivered(self, events: list[ProactiveEvent], now: float | None = None) -> None:
        """Mark daily temporal flags only after downstream policy & reasoning confirm delivery."""
        curr = time.time() if now is None else now
        today = datetime.datetime.fromtimestamp(curr).strftime("%Y-%m-%d")
        for ev in events:
            if ev.event_type == "MORNING_ORIENTATION":
                self._last_morning_date = today
            elif ev.event_type == "LATE_NIGHT_CARE":
                self._last_late_night_date = today
            elif ev.event_type == "END_OF_DAY_WRAPUP":
                self._last_eod_date = today
            elif ev.event_type == "DEEP_WORK_BREAK_NUDGE":
                self._last_break_nudge_ts = curr


__all__ = ["TemporalRhythmSignals"]
