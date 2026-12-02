"""
tests/test_speech_tone.py
Unit tests for `src/speech/tone/` and its integration with `LiveSessionEngine`,
Proactive Awareness, and Cognitive PAD state.
"""

from __future__ import annotations

import datetime
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from brain.awareness.proactive.contracts import (
    ScreenContext,
    SituationSnapshot,
    UserFlowState,
)
from brain.awareness.proactive.emotion import AffectiveState, CareStance
from speech.tone import ToneEngine, TonePreset, ToneSyncBridge


def _make_sit(
    *,
    frustration: float = 0.0,
    mood_label: str = "calm",
    flow_state: UserFlowState = UserFlowState.IDLE_PRESENT,
    in_call: bool = False,
    is_sensitive: bool = False,
    pad: tuple[float, float, float] = (0.35, 0.25, 0.65),
) -> SituationSnapshot:
    return SituationSnapshot(
        timestamp=1700000000.0,
        flow_state=flow_state,
        veto_class="HARD" if (in_call or is_sensitive) else "NONE",
        r_soft=0.8,
        r_effective=0.0 if (in_call or is_sensitive) else 0.8,
        intervenability=0.0 if (in_call or is_sensitive) else 0.7,
        timing_action="DEFER" if (in_call or is_sensitive) else "ACT_NOW",
        recommended_delay_s=0.0,
        idle_s=20.0,
        vad_prob=0.0,
        in_call=in_call,
        screen_share=False,
        dnd=False,
        password_focus=is_sensitive,
        ai_speaking=False,
        focus_mode=False,
        frustration_score=frustration,
        mood_label=mood_label,
        pad_affect=pad,
        screen=ScreenContext(is_sensitive=is_sensitive),
    )


def _make_affect(stance: CareStance, valence: float = 0.30) -> AffectiveState:
    return AffectiveState(
        timestamp=1700000000.0,
        valence=valence,
        arousal=0.40,
        stress_load=0.10,
        social_warmth=0.75,
        care_stance=stance,
        emotional_summary="steady",
    )


class TestToneEngine(unittest.TestCase):
    def test_sarcasm_allowed_when_relaxed_and_blocked_when_stressed_or_sensitive(self):
        engine = ToneEngine(hold_window_s=30.0)
        day_ts = datetime.datetime(2026, 12, 2, 14, 0).timestamp()

        # Relaxed/upbeat -> PLAYFUL_SARCASTIC
        prof_play = engine.evaluate(
            sit=_make_sit(frustration=0.05, mood_label="upbeat", pad=(0.40, 0.25, 0.70)),
            affect=_make_affect(CareStance.CURIOUS_COMPANION, valence=0.40),
            now=day_ts,
        )
        self.assertEqual(prof_play.preset, TonePreset.PLAYFUL_SARCASTIC)
        self.assertGreater(prof_play.humor_sarcasm, 0.5)

        # High frustration -> immediately shifts to GENTLE_EMPATHY (bypasses hysteresis) with 0 sarcasm
        prof_stress = engine.evaluate(
            sit=_make_sit(frustration=0.60, mood_label="frustrated"),
            affect=_make_affect(CareStance.GENTLE_EMPATHY, valence=-0.30),
            now=day_ts + 2.0,
        )
        self.assertEqual(prof_stress.preset, TonePreset.GENTLE_EMPATHY)
        self.assertEqual(prof_stress.humor_sarcasm, 0.0)

        # In call / sensitive -> DISCREET_WHISPER immediately
        prof_call = engine.evaluate(
            sit=_make_sit(in_call=True),
            affect=_make_affect(CareStance.WARM_PRESENCE),
            now=day_ts + 4.0,
        )
        self.assertEqual(prof_call.preset, TonePreset.DISCREET_WHISPER)
        self.assertEqual(prof_call.humor_sarcasm, 0.0)

    def test_late_night_and_energetic_pad_mapping(self):
        engine = ToneEngine(hold_window_s=10.0)
        night_ts = datetime.datetime(2026, 12, 2, 23, 30).timestamp()
        prof_night = engine.evaluate(
            sit=_make_sit(frustration=0.05, mood_label="calm", pad=(0.15, 0.15, 0.60)),
            affect=_make_affect(CareStance.WARM_PRESENCE),
            now=night_ts,
        )
        self.assertEqual(prof_night.preset, TonePreset.QUIET_LATE_NIGHT)

        day_ts = datetime.datetime(2026, 12, 3, 11, 0).timestamp()
        cog_state = SimpleNamespace(pleasure=0.60, arousal=0.55, dominance=0.70)
        prof_energy = engine.evaluate(
            sit=_make_sit(frustration=0.05, mood_label="upbeat"),
            affect=_make_affect(CareStance.ENCOURAGING_PARTNER, valence=0.55),
            cog_state=cog_state,
            now=day_ts + 20.0,
        )
        self.assertEqual(prof_energy.preset, TonePreset.ENERGETIC_PARTNER)

    def test_hysteresis_prevents_rapid_non_safety_flip(self):
        engine = ToneEngine(hold_window_s=45.0)
        t0 = datetime.datetime(2026, 12, 2, 15, 0).timestamp()
        p1 = engine.evaluate(
            sit=_make_sit(frustration=0.05, mood_label="upbeat", pad=(0.40, 0.25, 0.70)),
            affect=_make_affect(CareStance.CURIOUS_COMPANION),
            now=t0,
        )
        self.assertEqual(p1.preset, TonePreset.PLAYFUL_SARCASTIC)

        # Within hold window, switching to ENERGETIC_PARTNER is held back
        p2 = engine.evaluate(
            sit=_make_sit(frustration=0.05, mood_label="upbeat", pad=(0.60, 0.60, 0.70)),
            affect=_make_affect(CareStance.ENCOURAGING_PARTNER),
            now=t0 + 10.0,
        )
        self.assertEqual(p2.preset, TonePreset.PLAYFUL_SARCASTIC)

        # After hold window expires, switch happens
        p3 = engine.evaluate(
            sit=_make_sit(frustration=0.05, mood_label="upbeat", pad=(0.60, 0.60, 0.70)),
            affect=_make_affect(CareStance.ENCOURAGING_PARTNER),
            now=t0 + 50.0,
        )
        self.assertEqual(p3.preset, TonePreset.ENERGETIC_PARTNER)


class TestToneSyncAndLiveSession(unittest.IsolatedAsyncioTestCase):
    async def test_tone_sync_bridge_pushes_non_interrupting_directive(self):
        day_ts = datetime.datetime(2026, 12, 2, 14, 0).timestamp()
        sit = _make_sit(frustration=0.05, mood_label="upbeat", pad=(0.40, 0.25, 0.70))
        affect = _make_affect(CareStance.CURIOUS_COMPANION)
        pro = SimpleNamespace(
            coordinator=SimpleNamespace(
                situation=SimpleNamespace(get_latest_snapshot=lambda: sit),
                emotion=SimpleNamespace(get_latest=lambda: affect),
            )
        )
        cog_mgr = SimpleNamespace(get_snapshot=lambda: SimpleNamespace(pleasure=0.40, arousal=0.25, dominance=0.70))

        from speech.live_session_main import LiveSessionEngine

        eng = LiveSessionEngine.__new__(LiveSessionEngine)
        eng._awake = True
        eng._is_speaking = False
        eng._speaking_lock = MagicMock()
        eng._speaking_lock.__enter__ = MagicMock(return_value=None)
        eng._speaking_lock.__exit__ = MagicMock(return_value=False)
        eng.session = MagicMock()
        eng._send = AsyncMock()

        called = []
        eng._schedule = lambda fn, name="": called.append(fn())

        bridge = ToneSyncBridge(
            proactive_adapter=pro,
            cognitive_state_mgr=cog_mgr,
            speech_engine=eng,
        )
        pushed = bridge.on_tick(now=day_ts)
        self.assertIsNotNone(pushed)
        self.assertEqual(pushed.preset, TonePreset.PLAYFUL_SARCASTIC)
        self.assertEqual(len(called), 1)
        await called[0]

        eng._send.assert_awaited_once()
        _, kwargs = eng._send.call_args
        self.assertFalse(kwargs["turn_complete"])
        self.assertIn("PLAYFUL_SARCASTIC", kwargs["turns"][0].parts[0].text)

    def test_build_live_connect_config_enables_affective_dialog_and_tone(self):
        from speech.live_session_main import LiveSessionEngine

        eng = LiveSessionEngine.__new__(LiveSessionEngine)
        eng._active_model = "gemini-3.8-live"
        eng._active_voice = "Puck"
        eng._memory = None
        eng._cognitive_bridge = None
        eng._resume_handle = None
        eng._resume_model = None
        eng._tone_engine = ToneEngine()

        with patch.dict("os.environ", {"GEMINI_LIVE_API_VERSION": "v1beta", "AYU_ENABLE_AFFECTIVE_DIALOG": "1"}):
            cfg_beta = eng.build_live_connect_config(allow_resume=False)
        self.assertIsNone(getattr(cfg_beta, "enable_affective_dialog", None))

        with patch.dict("os.environ", {"GEMINI_LIVE_API_VERSION": "v1alpha", "AYU_ENABLE_AFFECTIVE_DIALOG": "1"}):
            cfg = eng.build_live_connect_config(allow_resume=False)
        self.assertTrue(getattr(cfg, "enable_affective_dialog", False))
        sys_text = cfg.system_instruction.parts[0].text
        self.assertIn("Vocal Tone & Emotional Delivery", sys_text)


if __name__ == "__main__":
    unittest.main()
