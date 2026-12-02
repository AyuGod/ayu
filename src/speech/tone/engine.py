"""
src/speech/tone/engine.py
═══════════════════════════════════════════════════════════════════════════════
Context-aware vocal tone selector with hysteresis, sarcasm safety guardrails,
and explicit user override support.
"""

from __future__ import annotations

import datetime
import threading
import time
from typing import Any, Optional

from brain.awareness.proactive.contracts import SituationSnapshot, UserFlowState
from brain.awareness.proactive.emotion import AffectiveState, CareStance

from .profiles import TONE_PROFILES, TonePreset, ToneProfile

# Safety/empathy presets bypass hysteresis so A.Y.U. never sounds sarcastic during stress.
_IMMEDIATE_PRESETS = frozenset(
    {
        TonePreset.GENTLE_EMPATHY,
        TonePreset.CALM_ANCHOR,
        TonePreset.DISCREET_WHISPER,
    }
)


class ToneEngine:
    """
    Maps Proactive Awareness (`SituationSnapshot`, `AffectiveState`) and Cognitive
    PAD state (`pleasure`, `arousal`, `dominance`) into a smooth `ToneProfile`.
    """

    def __init__(self, *, hold_window_s: float = 45.0) -> None:
        self._lock = threading.RLock()
        self.hold_window_s = max(5.0, float(hold_window_s))
        self._current: ToneProfile = TONE_PROFILES[TonePreset.WARM_COMPANION]
        self._last_change_ts: float = 0.0
        self._override_preset: Optional[TonePreset] = None
        self._override_until_ts: float = 0.0

    def get_current_profile(self) -> ToneProfile:
        with self._lock:
            return self._current

    def set_user_override(
        self,
        preset: Optional[TonePreset],
        *,
        ttl_s: float = 1800.0,
        now: Optional[float] = None,
    ) -> ToneProfile:
        """Allow explicit user requests (e.g. 'be more sarcastic' / 'serious mode')."""
        curr = time.time() if now is None else float(now)
        with self._lock:
            if preset is None:
                self._override_preset = None
                self._override_until_ts = 0.0
                return self._current
            self._override_preset = preset
            self._override_until_ts = curr + max(10.0, float(ttl_s))
            self._current = TONE_PROFILES[preset]
            self._last_change_ts = curr
            return self._current

    def _select_candidate(
        self,
        sit: Optional[SituationSnapshot],
        affect: Optional[AffectiveState],
        cog_state: Optional[Any],
        curr: float,
    ) -> TonePreset:
        # 1. Hard discretion guardrails (call / screen share / sensitive window)
        if sit is not None and (
            sit.in_call or sit.screen_share or sit.password_focus or sit.screen.is_sensitive
        ):
            return TonePreset.DISCREET_WHISPER

        # 2. Extract affect & PAD signals
        frustration = float(getattr(sit, "frustration_score", 0.0) or 0.0) if sit is not None else 0.0
        mood_label = str(getattr(sit, "mood_label", "calm") or "calm").lower() if sit is not None else "calm"
        stance = getattr(affect, "care_stance", None) if affect is not None else None
        valence = float(getattr(affect, "valence", 0.20) or 0.20) if affect is not None else 0.20

        if cog_state is not None:
            pleasure = float(getattr(cog_state, "pleasure", 0.0) or 0.0)
            arousal = float(getattr(cog_state, "arousal", 0.0) or 0.0)
        elif sit is not None:
            pleasure, arousal, _dom = sit.pad_affect
        else:
            pleasure, arousal = 0.20, 0.20

        # 3. Critical / stress / empathy guardrails (never sarcastic here)
        if stance == CareStance.CALM_ANCHOR:
            return TonePreset.CALM_ANCHOR
        if stance == CareStance.PROTECTIVE_SILENCE:
            return TonePreset.DISCREET_WHISPER
        if (
            stance == CareStance.GENTLE_EMPATHY
            or frustration >= 0.45
            or mood_label in ("frustrated", "stressed", "exhausted")
            or valence < -0.15
        ):
            return TonePreset.GENTLE_EMPATHY

        # 4. Explicit user override (when not blocked by stress/discretion guardrails)
        if self._override_preset is not None and curr < self._override_until_ts:
            return self._override_preset

        # 5. Late-night mellow tone
        hour = datetime.datetime.fromtimestamp(curr).hour
        if hour >= 23 or hour < 5:
            return TonePreset.QUIET_LATE_NIGHT

        # 6. Positive / energetic / playful states
        if stance == CareStance.ENCOURAGING_PARTNER or (pleasure >= 0.45 and arousal >= 0.35):
            return TonePreset.ENERGETIC_PARTNER

        if (
            stance == CareStance.CURIOUS_COMPANION
            or (
                frustration < 0.20
                and mood_label in ("upbeat", "calm")
                and pleasure >= 0.28
                and (sit is None or sit.flow_state in (UserFlowState.IDLE_PRESENT, UserFlowState.TASK_BREAKPOINT, UserFlowState.RETURNED_FROM_AWAY))
            )
        ):
            return TonePreset.PLAYFUL_SARCASTIC

        return TonePreset.WARM_COMPANION

    def evaluate(
        self,
        sit: Optional[SituationSnapshot] = None,
        affect: Optional[AffectiveState] = None,
        cog_state: Optional[Any] = None,
        *,
        now: Optional[float] = None,
    ) -> ToneProfile:
        """Compute the active `ToneProfile`, applying hysteresis to avoid rapid whiplashing."""
        curr = time.time() if now is None else float(now)
        with self._lock:
            if self._override_preset is not None and curr >= self._override_until_ts:
                self._override_preset = None
                self._override_until_ts = 0.0

            candidate = self._select_candidate(sit, affect, cog_state, curr)
            if candidate != self._current.preset:
                elapsed = curr - self._last_change_ts
                if candidate in _IMMEDIATE_PRESETS or self._last_change_ts == 0.0 or elapsed >= self.hold_window_s:
                    self._current = TONE_PROFILES[candidate]
                    self._last_change_ts = curr

            return self._current

    def format_system_instruction_block(self) -> str:
        """Initial vocal persona & emotional adaptation rules for `LiveConnectConfig`."""
        prof = self.get_current_profile()
        return (
            "## Vocal Tone & Emotional Delivery\n"
            "You are speaking in a real-time native audio session. Express genuine human emotion "
            "through your vocal prosody, pacing, warmth, and wit — never sound robotic or flat.\n"
            f"- Current vocal mode: {prof.preset.value} (pace={prof.pace}, warmth={prof.warmth:.2f}, "
            f"playful_sarcasm={prof.humor_sarcasm:.2f})\n"
            f"- Delivery style: {prof.voice_directive}\n"
            "- Sarcasm rule: Only use dry, affectionate sarcasm when the user is relaxed or joking. "
            "If the user sounds stressed, frustrated, tired, or in a serious situation, immediately drop "
            "all sarcasm and respond with calm empathy."
        )

    @staticmethod
    def format_live_shift_directive(profile: ToneProfile) -> str:
        """Compact silent context note sent via `send_client_content(..., turn_complete=False)`."""
        return (
            f"[Tone Shift -> {profile.preset.value} | pace={profile.pace} | "
            f"warmth={profile.warmth:.2f} | sarcasm={profile.humor_sarcasm:.2f}]: "
            f"{profile.voice_directive}"
        )


__all__ = ["ToneEngine"]

