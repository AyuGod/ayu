"""
src/speech/tone/sync.py
═══════════════════════════════════════════════════════════════════════════════
Synchronizes `ToneEngine` with Proactive Awareness (`SituationEngine`,
`AffectiveStateEngine`) and Cognitive (`CognitiveStateManager`) state, pushing
non-interrupting tone directives into `LiveSessionEngine`.
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Optional

from .engine import ToneEngine
from .profiles import TonePreset, ToneProfile

logger = logging.getLogger("AYU.Speech.ToneSync")


class ToneSyncBridge:
    """Continuously aligns live vocal tone with proactive & cognitive state."""

    def __init__(
        self,
        tone_engine: Optional[ToneEngine] = None,
        *,
        proactive_adapter: Optional[Any] = None,
        cognitive_state_mgr: Optional[Any] = None,
        speech_engine: Optional[Any] = None,
    ) -> None:
        self._lock = threading.RLock()
        self.tone_engine = tone_engine or ToneEngine()
        self._proactive = proactive_adapter
        self._cog_state_mgr = cognitive_state_mgr
        self._speech_engine = speech_engine
        self._last_pushed_preset: Optional[TonePreset] = None

    def bind(
        self,
        *,
        proactive_adapter: Optional[Any] = None,
        cognitive_state_mgr: Optional[Any] = None,
        speech_engine: Optional[Any] = None,
    ) -> "ToneSyncBridge":
        with self._lock:
            if proactive_adapter is not None:
                self._proactive = proactive_adapter
            if cognitive_state_mgr is not None:
                self._cog_state_mgr = cognitive_state_mgr
            if speech_engine is not None:
                self._speech_engine = speech_engine
        return self

    def evaluate_current(self, *, now: Optional[float] = None) -> ToneProfile:
        """Pull latest proactive + cognitive snapshots and return the active `ToneProfile`."""
        sit = None
        affect = None
        cog_state = None

        if self._proactive is not None:
            coord = getattr(self._proactive, "coordinator", None)
            if coord is not None:
                sit_eng = getattr(coord, "situation", None)
                emo_eng = getattr(coord, "emotion", None)
                if sit_eng is not None and hasattr(sit_eng, "get_latest_snapshot"):
                    try:
                        sit = sit_eng.get_latest_snapshot()
                    except Exception:
                        sit = None
                if emo_eng is not None and hasattr(emo_eng, "get_latest"):
                    try:
                        affect = emo_eng.get_latest()
                    except Exception:
                        affect = None

        if self._cog_state_mgr is not None and hasattr(self._cog_state_mgr, "get_snapshot"):
            try:
                cog_state = self._cog_state_mgr.get_snapshot()
            except Exception:
                cog_state = None

        return self.tone_engine.evaluate(sit=sit, affect=affect, cog_state=cog_state, now=now)

    def on_tick(self, *, now: Optional[float] = None, force: bool = False) -> Optional[ToneProfile]:
        """
        Evaluate tone and, if the preset shifted, send a silent mid-session update
        to `LiveSessionEngine` (never interrupting active speech).
        """
        profile = self.evaluate_current(now=now)
        with self._lock:
            if not force and profile.preset == self._last_pushed_preset:
                return None

            eng = self._speech_engine
            if eng is None:
                return None
            if getattr(eng, "session", None) is None or not getattr(eng, "_awake", True):
                return None
            if getattr(eng, "is_speaking", False):
                return None

            apply_fn = getattr(eng, "apply_tone_directive", None)
            sched_fn = getattr(eng, "_schedule", None)
            if not callable(apply_fn):
                return None

            directive = self.tone_engine.format_live_shift_directive(profile)
            try:
                if callable(sched_fn):
                    sched_fn(lambda d=directive: apply_fn(d), name="tone-shift")
                else:
                    apply_fn(directive)
                self._last_pushed_preset = profile.preset
                return profile
            except Exception as exc:
                logger.debug("[ToneSyncBridge] Could not push tone shift: %s", exc)
                return None


__all__ = ["ToneSyncBridge"]

