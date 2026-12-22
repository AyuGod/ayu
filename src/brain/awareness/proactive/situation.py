"""
src/brain/awareness/proactive/situation.py
═══════════════════════════════════════════════════════════════════════════════
Contextual Awareness, Flow-State Modeling & Optimal Intervention Timing Engine.

Builds on top of authoritative high-level HW & veto math (`timing.py`):
  - `veto_class(hw)`: ABSOLUTE / HARD / UNKNOWN / NONE
  - `receptivity(hw, r_circ)`: mathematical receptivity (R_soft, R_t)
  - `forecast_slots()` + `plan_timing()`: 3-action Bellman optimal stopping
    (ACT_NOW vs DEFER vs DIGEST)

Adds human-like situational intelligence:
  - Flow-state detection (`DEEP_FLOW`, `TASK_BREAKPOINT`, `RETURNED_FROM_AWAY`, ...)
  - App-switch cadence & context-thrashing / frustration scoring
  - Screen & active-document context tracking (with privacy masking on SENSITIVE windows)
  - Call-end & study-break transition boundary detection
"""

from __future__ import annotations

import datetime
import threading
import time
from collections import deque
from typing import Any

from brain.awareness.proactive.contracts import (
    ScreenContext,
    SituationSnapshot,
    UserFlowState,
)
from brain.awareness.proactive.hooks.cognitive_hooks import (
    HwSnapshot,
    clamp,
    forecast_slots,
    plan_timing,
    receptivity,
    veto_class,
)
from brain.awareness.proactive.hooks.hardware_hooks import (
    read_active_window_profile,
    read_live_hw_snapshot,
)
from brain.awareness.proactive.hooks.user_and_focus_hooks import safe_get_study_status
from brain.awareness.proactive.sensory.user_mood import UserMoodEngine, UserMoodSnapshot

# Category focus weights: higher weight means interrupting carries higher social cost
_CATEGORY_FOCUS_PENALTY: dict[str, float] = {
    "SENSITIVE": 1.00,
    "GAMING": 0.85,
    "COMMUNICATION": 0.80,
    "DEVELOPMENT": 0.65,
    "RESEARCH": 0.60,
    "CREATIVE": 0.60,
    "PRODUCTIVITY": 0.50,
    "BROWSER": 0.40,
    "MEDIA": 0.30,
    "GENERAL": 0.25,
    "SYSTEM": 0.20,
}


class SituationEngine:
    """
    Continuously fuses hardware state, window transitions, screen-diff breakpoints,
    VAD voice telemetry, and AI turn cadence into a `SituationSnapshot`.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._last_process: str = ""
        self._last_category: str = "GENERAL"
        self._last_window_change_ts: float = 0.0
        self._window_switch_times: deque[float] = deque(maxlen=40)
        self._prev_idle_s: float = 0.0
        self._away_started_ts: float | None = None
        self._last_away_duration_s: float = 0.0
        self._work_session_start_ts: float | None = None
        self._last_active_ts: float = time.time()
        self._returned_until_ts: float = 0.0
        self._returned_from_hold_until_ts: float = 0.0
        self._visual_breakpoint_until_ts: float = 0.0
        self._last_visual_delta: int = 0
        self._prev_in_call: bool = False
        self._call_ended_at_ts: float = 0.0
        self._ai_speaking: bool = False
        self._focus_mode: bool = False
        self._vad_prob: float = 0.0
        self._last_ai_turn_ts: float = 0.0
        self._latest_snapshot: SituationSnapshot | None = None
        self.mood_engine = UserMoodEngine()
        self._cognitive_state_mgr: Any | None = None
        self._phone_bridge: Any | None = None
        self._session_baseline: Any | None = None
        try:
            from brain.cognitive.sensory.screen_glimpse import ScreenGlimpseReader

            self._screen_glimpse: Any | None = ScreenGlimpseReader()
        except Exception:
            self._screen_glimpse = None
        try:
            from brain.cognitive.sensory.activity_timeline import ActivityTimeline

            self._activity_timeline: Any | None = ActivityTimeline()
        except Exception:
            self._activity_timeline = None

    def bind_screen_glimpse(self, reader: Any) -> None:
        """Bind a custom ScreenGlimpseReader (or test double)."""
        with self._lock:
            self._screen_glimpse = reader

    def bind_activity_timeline(self, timeline: Any) -> None:
        """Bind a custom ActivityTimeline (or test double)."""
        with self._lock:
            self._activity_timeline = timeline

    # ── External Live Hooks ──────────────────────────────────────────────────

    def bind_cognitive_state(self, state_manager: Any) -> None:
        """Bind `CognitiveStateManager` so live PAD mood updates sync directly into cognitive."""
        with self._lock:
            self._cognitive_state_mgr = state_manager

    def bind_phone_bridge(self, phone_bridge: Any) -> None:
        """Bind `PhoneBridge` so live phone screen/app/media state fuses into cross-device presence."""
        with self._lock:
            self._phone_bridge = phone_bridge

    def bind_session_baseline(self, baseline: Any) -> None:
        """Bind `SessionBaseline` for personalized circadian silence/activity forecasting."""
        with self._lock:
            self._session_baseline = baseline

    def notify_user_text(self, text: str, *, now: float | None = None) -> None:
        """Feed user chat or voice transcript text into the PAD mood engine."""
        with self._lock:
            self.mood_engine.ingest_user_text(text, now=now)

    def notify_input_agitation(self, intensity: float, *, now: float | None = None) -> None:
        """Feed rate-only Backspace/Undo burst intensity (ignored on sensitive screens)."""
        with self._lock:
            latest = self._latest_snapshot
            is_sens = bool(latest.password_focus or latest.screen.is_sensitive) if latest else False
            self.mood_engine.ingest_input_agitation(intensity, is_sensitive=is_sens, now=now)

    def update_voice_state(
        self,
        *,
        ai_speaking: bool | None = None,
        focus_mode: bool | None = None,
        vad_prob: float | None = None,
        user_mood_valence: float | None = None,
        rms_energy: float | None = None,
        speech_burst_rate: float | None = None,
        ai_turn_completed: bool = False,
    ) -> None:
        with self._lock:
            now = time.time()
            if ai_speaking is not None:
                self._ai_speaking = bool(ai_speaking)
            if focus_mode is not None:
                self._focus_mode = bool(focus_mode)
            if vad_prob is not None:
                self._vad_prob = float(clamp(vad_prob, 0.0, 1.0))
            if ai_turn_completed:
                self._last_ai_turn_ts = now
            latest = self._latest_snapshot
            in_call = bool(latest.in_call) if latest else False
            self.mood_engine.ingest_voice_telemetry(
                vad_prob=self._vad_prob,
                rms_energy=rms_energy,
                speech_burst_rate=speech_burst_rate,
                in_call=in_call,
                explicit_valence=user_mood_valence,
                now=now,
            )

    def notify_visual_diff(self, delta: int, is_breakpoint: bool = False) -> None:
        with self._lock:
            self._last_visual_delta = int(delta)
            if is_breakpoint:
                self._visual_breakpoint_until_ts = time.time() + 18.0

    def notify_window_switch(self, process_name: str, category: str) -> None:
        with self._lock:
            now = time.time()
            norm = (process_name or "").lower().strip()
            if norm and norm != self._last_process:
                self._last_process = norm
                self._last_category = (category or "GENERAL").upper()
                self._last_window_change_ts = now
                self._window_switch_times.append(now)
                self.mood_engine.record_window(norm, now=now)

    # ── Mathematical Model Helpers ───────────────────────────────────────────

    @staticmethod
    def _circadian_receptivity(now_ts: float) -> float:
        """Bell-shaped daily receptivity curve peaking during active daytime hours."""
        hour = datetime.datetime.fromtimestamp(now_ts).hour
        if 9 <= hour <= 20:
            return 0.78
        if 7 <= hour < 9 or 20 < hour <= 22:
            return 0.58
        return 0.30

    def _compute_frustration(
        self,
        now: float,
        switches_60s: int,
        screen: ScreenContext,
        continuous_work_s: float = 0.0,
        in_call: bool = False,
    ) -> UserMoodSnapshot:
        """
        Estimate real-world user mood (PAD) & frustration from multi-signal telemetry.
        """
        return self.mood_engine.evaluate(
            now,
            switches_60s=switches_60s,
            screen=screen,
            continuous_work_s=continuous_work_s,
            in_call=in_call,
        )

    # ── Main Evaluation ──────────────────────────────────────────────────────

    def evaluate(
        self,
        *,
        hw_override: HwSnapshot | None = None,
        window_override: dict[str, Any] | None = None,
        study_override: dict[str, Any] | None = None,
        now: float | None = None,
    ) -> SituationSnapshot:
        """
        Compute a complete `SituationSnapshot` combining HW seqlock telemetry,
        veto & Bellman stopping math, screen context, and human flow transitions.
        """
        with self._lock:
            curr = float(now if now is not None else time.time())

            hw = hw_override or read_live_hw_snapshot(
                vad_prob=self._vad_prob,
                focus_mode=self._focus_mode,
            )
            win = window_override if window_override is not None else read_active_window_profile()
            study = study_override if study_override is not None else safe_get_study_status()

            proc = str(win.get("process_name") or "")
            cat = str(win.get("category") or "GENERAL").upper()
            title = str(win.get("title") or "")
            doc = str(win.get("active_document") or "")
            is_sens = bool(win.get("is_sensitive", False)) or cat == "SENSITIVE" or hw.password

            # Privacy protection: blank title/doc if screen is sensitive
            if is_sens:
                title = "[SENSITIVE]"
                doc = ""

            visual_bp = (curr <= self._visual_breakpoint_until_ts) or bool(getattr(hw, "visual_breakpoint", False))
            screen = ScreenContext(
                process_name=proc,
                window_title=title[:120],
                category=cat,
                active_document=doc[:160],
                app_confidence=float(win.get("confidence") or 0.0),
                is_dev=bool(win.get("is_dev", False)) or cat == "DEVELOPMENT",
                is_comm=bool(win.get("is_comm", False)) or cat == "COMMUNICATION",
                is_browser=bool(win.get("is_browser", False)) or cat == "BROWSER",
                is_sensitive=is_sens,
                visual_diff_delta=self._last_visual_delta,
                visual_breakpoint=visual_bp,
            )

            # Track window switches cleanly
            norm_proc = proc.lower().strip()
            if norm_proc and norm_proc != self._last_process:
                self._last_process = norm_proc
                self._last_category = cat
                self._last_window_change_ts = curr
                self._window_switch_times.append(curr)

            while self._window_switch_times and (curr - self._window_switch_times[0]) > 60.0:
                self._window_switch_times.popleft()
            switches_60s = len(self._window_switch_times)

            # Track call-just-ended transition with a 10s decompression breath before opening
            if self._prev_in_call and not hw.call:
                self._call_ended_at_ts = curr
            self._prev_in_call = bool(hw.call)

            # Track AFK -> returned & continuous active focus work
            try:
                from core.thresholds import get_threshold

                hold_s = float(get_threshold("proactive_social", "unresponsive_hold_s", 60.0))
            except Exception:
                hold_s = 60.0
            idle_s = float(hw.idle_s)
            if idle_s >= 300.0 and self._away_started_ts is None:
                self._away_started_ts = curr - idle_s
            if self._prev_idle_s >= hold_s and idle_s < 5.0:
                self._returned_from_hold_until_ts = curr + 30.0
            if self._prev_idle_s >= 300.0 and idle_s < 5.0:
                away_dur = self._prev_idle_s
                if self._away_started_ts is not None:
                    away_dur = max(away_dur, curr - self._away_started_ts)
                self._last_away_duration_s = away_dur
                self._away_started_ts = None
                self._returned_until_ts = curr + 30.0
                self._work_session_start_ts = curr
            elif idle_s >= 180.0:
                self._work_session_start_ts = None
            elif self._work_session_start_ts is None and idle_s < 30.0:
                self._work_session_start_ts = curr
            if idle_s < 300.0 and curr > self._returned_until_ts:
                self._away_started_ts = None
                self._last_away_duration_s = 0.0
            if idle_s >= hold_s:
                self._returned_from_hold_until_ts = 0.0
            self._prev_idle_s = idle_s
            continuous_work_s = (curr - self._work_session_start_ts) if self._work_session_start_ts else 0.0
            dwell_s = (curr - self._last_window_change_ts) if self._last_window_change_ts > 0.0 else 0.0
            unresponsive_hold = idle_s >= hold_s and float(hw.vad) < 0.30 and not self._ai_speaking
            just_returned_from_hold = curr <= self._returned_from_hold_until_ts and not unresponsive_hold

            mood_snap = self._compute_frustration(
                curr,
                switches_60s,
                screen,
                continuous_work_s=continuous_work_s,
                in_call=bool(hw.call),
            )
            frustration = mood_snap.frustration_score
            if self._cognitive_state_mgr is not None and hasattr(self._cognitive_state_mgr, "update_affect"):
                try:
                    self._cognitive_state_mgr.update_affect(
                        mood_snap.pleasure,
                        mood_snap.arousal,
                        mood_snap.dominance,
                    )
                except Exception:
                    pass

            # High-Level HW Veto & Mathematical Receptivity
            v_cls = veto_class(hw)
            r_circ = self._circadian_receptivity(curr)
            r_soft, r_t = receptivity(hw, r_circ)

            # Flow-State Classification
            recent_switch = (curr - self._last_window_change_ts) <= 15.0 and self._last_window_change_ts > 0.0
            just_returned = curr <= self._returned_until_ts
            since_call_end = (curr - self._call_ended_at_ts) if self._call_ended_at_ts > 0.0 else 9999.0
            in_post_call_guard = 0.0 <= since_call_end < 55.0 and (since_call_end < 10.0 or frustration >= 0.45)
            just_left_call = (
                10.0 <= since_call_end <= 55.0
                and frustration < 0.45
                and idle_s >= 2.0
            )

            if v_cls in ("ABSOLUTE", "HARD", "UNKNOWN") or self._focus_mode:
                flow = UserFlowState.HARD_VETO
            elif self._ai_speaking or float(hw.vad) >= 0.30:
                flow = UserFlowState.SPEAKING_OR_LISTENING
            elif just_returned:
                flow = UserFlowState.RETURNED_FROM_AWAY
            elif idle_s >= 300.0:
                flow = UserFlowState.AWAY
            elif not in_post_call_guard and (just_left_call or ((recent_switch or visual_bp) and 1.5 <= idle_s <= 20.0)):
                flow = UserFlowState.TASK_BREAKPOINT
            elif 12.0 <= idle_s < 300.0:
                flow = UserFlowState.IDLE_PRESENT
            elif continuous_work_s >= 600.0 and switches_60s <= 2 and idle_s < 3.0:
                flow = UserFlowState.DEEP_FLOW
            else:
                flow = UserFlowState.ACTIVE_TASK

            # Intervenability score blending mathematical R_t, flow bonus, and app penalty
            cat_pen = _CATEGORY_FOCUS_PENALTY.get(cat, 0.35)
            flow_bonus = {
                UserFlowState.HARD_VETO: -1.0,
                UserFlowState.SPEAKING_OR_LISTENING: -0.60,
                UserFlowState.AWAY: -0.45,
                UserFlowState.DEEP_FLOW: -0.25,
                UserFlowState.ACTIVE_TASK: -0.05,
                UserFlowState.IDLE_PRESENT: 0.18,
                UserFlowState.TASK_BREAKPOINT: 0.32,
                UserFlowState.RETURNED_FROM_AWAY: 0.35,
            }[flow]
            raw_intervenability = r_t + flow_bonus - (0.20 * cat_pen)
            if v_cls != "NONE":
                raw_intervenability = 0.0
            intervenability = float(clamp(raw_intervenability, 0.0, 1.0))

            # Run 3-Action Bellman Optimal Stopping over 8 future 3-minute slots
            busy_prob = [0.75 if v_cls != "NONE" else 0.15] + [0.15] * 8
            b_prob = [0.85 if flow in (UserFlowState.TASK_BREAKPOINT, UserFlowState.RETURNED_FROM_AWAY) else 0.25] + [0.45] * 8
            slots = forecast_slots(
                r0=r_soft,
                r_circ=r_circ,
                busy_prob=busy_prob,
                b_prob=b_prob,
                K=8,
                delta_s=180.0,
            )
            timing_dec = plan_timing(
                p_cal=0.75,
                benefit=0.80,
                tau_p_s=900.0,
                c_eff=0.55 + 0.35 * cat_pen,
                fc=slots,
                delta_s=180.0,
                now=curr,
                veto=v_cls,
            )
            # Upgrade DEFER -> ACT_NOW when strictly inside a golden breakpoint window
            timing_action = timing_dec.action
            delay_s = float(timing_dec.slot * 180.0)
            if v_cls == "NONE" and flow in (UserFlowState.TASK_BREAKPOINT, UserFlowState.RETURNED_FROM_AWAY):
                timing_action = "ACT_NOW"
                delay_s = 0.0

            sec_since_turn = (curr - self._last_ai_turn_ts) if self._last_ai_turn_ts > 0 else 999.0

            # Fuse live phone presence into cross-device state
            cross_state = "PC_ACTIVE" if idle_s < 12.0 else ("AWAY" if idle_s >= 300.0 else "PC_IDLE")
            phone_app = ""
            if self._phone_bridge is not None and hasattr(self._phone_bridge, "get_phone_presence"):
                try:
                    pp = self._phone_bridge.get_phone_presence(max_age_s=20.0, now=curr) or {}
                    if pp.get("fresh") and pp.get("screen_on"):
                        phone_app = str(pp.get("platform") or pp.get("foreground_pkg") or "")
                        if pp.get("media_active") and idle_s >= 12.0:
                            cross_state = "PHONE_MEDIA"
                        elif idle_s < 12.0:
                            cross_state = "CROSS_DEVICE_MULTITASK"
                        else:
                            cross_state = "PHONE_BREAK"
                except Exception:
                    pass
            elif flow == UserFlowState.DEEP_FLOW:
                cross_state = "PC_DEEP"

            active_err_sig = ""
            ui_context_preview = ""
            context_confidence = 0.0
            context_tier = "silent" if is_sens else "fallback"
            app_hint = ""
            if self._activity_timeline is not None:
                try:
                    self._activity_timeline.record_window_switch(
                        process_name=screen.process_name,
                        category=screen.category,
                        active_document=screen.active_document,
                        dwell_s=dwell_s,
                        is_sensitive=is_sens,
                        now=curr,
                    )
                except Exception:
                    pass
            if self._screen_glimpse is not None and not is_sens:
                try:
                    gl = self._screen_glimpse.maybe_glimpse(
                        process_name=screen.process_name,
                        is_sensitive=is_sens,
                        dwell_s=dwell_s,
                        frustration_score=frustration,
                        window_title=title,
                        category=cat,
                        visual_changed=bool(visual_bp or self._last_visual_delta >= 12),
                        hwnd=int(win.get("hwnd") or 0),
                        now=curr,
                    )
                    if gl is not None:
                        if gl.error_signature:
                            active_err_sig = gl.error_signature
                        ui_context_preview = " ".join(str(gl.text_preview or "").split())[:160]
                        context_confidence = float(getattr(gl, "confidence", 0.0) or 0.0)
                        context_tier = str(getattr(gl, "speech_tier", "fallback") or "fallback")
                        app_hint = str(getattr(gl, "app_hint", "") or "")
                        if self._activity_timeline is not None:
                            self._activity_timeline.record_glimpse(
                                process_name=screen.process_name,
                                ui_hint=ui_context_preview or app_hint,
                                error_signature=active_err_sig,
                                speech_tier=context_tier,
                                is_sensitive=is_sens,
                                dwell_s=dwell_s,
                                now=curr,
                            )
                except Exception:
                    pass

            screen.ui_context_preview = ui_context_preview
            screen.context_confidence = context_confidence
            screen.context_tier = context_tier
            screen.app_hint = app_hint

            recent_summary = ""
            if self._activity_timeline is not None:
                try:
                    recent_summary = str(self._activity_timeline.format_summary(now=curr) or "")
                except Exception:
                    recent_summary = ""

            snap = SituationSnapshot(
                timestamp=curr,
                flow_state=flow,
                veto_class=v_cls,
                r_soft=float(r_soft),
                r_effective=float(r_t),
                intervenability=intervenability,
                timing_action=timing_action,
                recommended_delay_s=delay_s,
                idle_s=idle_s,
                vad_prob=float(hw.vad),
                in_call=bool(hw.call),
                screen_share=bool(hw.screen_share),
                dnd=bool(hw.dnd),
                password_focus=is_sens,
                ai_speaking=self._ai_speaking,
                focus_mode=self._focus_mode,
                window_switches_60s=switches_60s,
                frustration_score=frustration,
                frustration_driver=mood_snap.dominant_driver,
                mood_label=mood_snap.mood_label,
                pad_affect=(mood_snap.pleasure, mood_snap.arousal, mood_snap.dominance),
                continuous_work_s=continuous_work_s,
                away_duration_s=(
                    self._last_away_duration_s
                    if flow == UserFlowState.RETURNED_FROM_AWAY
                    else (max(idle_s, curr - self._away_started_ts) if flow == UserFlowState.AWAY and self._away_started_ts is not None else 0.0)
                ),
                dwell_s=dwell_s,
                unresponsive_hold=unresponsive_hold,
                just_returned_from_hold=just_returned_from_hold,
                seconds_since_last_ai_turn=sec_since_turn,
                study_active=bool(study.get("active", False)),
                cross_device_state=cross_state,
                phone_app=phone_app,
                active_error_signature=active_err_sig,
                screen=screen,
                recent_event_summary=recent_summary,
            )
            self._latest_snapshot = snap
            return snap

    def get_latest_snapshot(self) -> SituationSnapshot | None:
        with self._lock:
            return self._latest_snapshot


__all__ = ["SituationEngine"]
