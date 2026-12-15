from __future__ import annotations

from collections import deque
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from speech.filters import SpeechAddresseePipeline
from speech.frontend_engine import LiveSessionEngine


def _make_mock_engine(enrolled: bool = True) -> LiveSessionEngine:
    eng = LiveSessionEngine.__new__(LiveSessionEngine)
    sv = SimpleNamespace(
        is_enrolled=enrolled,
        verify_speaker=lambda samples, sample_rate=16000: (False, 0.12, None),
    )
    eng._addressee_pipeline = SimpleNamespace(speaker_verifier=sv)
    eng._authorized_voice_id = None
    return eng


def test_frontend_engine_biometric_toggle_true_vs_false():
    eng = _make_mock_engine(enrolled=True)
    buf = deque([np.ones(8000, dtype=np.int16)])

    with patch("core.settings.get_setting", side_effect=lambda sec, key, default=None: True):
        assert eng._is_biometric_verification_active() is True
        assert eng._is_gate1_preroll_active() is True
        # Enrolled & enabled -> non-owner rejected on barge-in
        assert eng._verify_barge_in_speaker(buf) is False

    with patch(
        "core.settings.get_setting",
        side_effect=lambda sec, key, default=None: False if key == "speaker_verification_enabled" else True,
    ):
        assert eng._is_biometric_verification_active() is False
        assert eng._is_gate1_preroll_active() is False
        # Disabled in settings.json -> responds to any voice immediately
        assert eng._verify_barge_in_speaker(buf) is True


def test_speech_addressee_pipeline_respects_biometric_toggle(tmp_path):
    pipe = SpeechAddresseePipeline(
        voiceprint_path=tmp_path / "vp",
        telemetry_path=tmp_path / "tel.jsonl",
        adaptive_learning=False,
        semantic_mode=False,
    )
    # Force enrolled verifier that rejects unknown audio
    pipe.speaker_verifier = SimpleNamespace(
        is_enrolled=True,
        verify_speaker=lambda samples, sample_rate=16000: (False, 0.10, None),
    )
    audio = np.ones(1600, dtype=np.int16)

    # When True -> wake word from non-owner is rejected
    with patch("core.settings.get_setting", return_value=True):
        res_on = pipe.evaluate(
            transcript="Hey Jarvis what time is it",
            samples=audio,
            wake_word_detected=True,
            vad_confirmed=True,
        )
        assert res_on.decision.name == "SILENCE"
        assert res_on.telemetry_payload["reason"] == "SPEAKER_MISMATCH"

    # When False -> wake word from any voice is accepted
    with patch("core.settings.get_setting", return_value=False):
        res_off = pipe.evaluate(
            transcript="Hey Jarvis what time is it",
            samples=audio,
            wake_word_detected=True,
            vad_confirmed=True,
        )
        assert res_off.decision.name == "RESPOND"

        # Non-vocal sounds (vad_confirmed=False) are STILL dropped by VAD Gate 0B
        res_noise = pipe.evaluate(
            transcript="keyboard click",
            samples=audio,
            wake_word_detected=False,
            vad_confirmed=False,
        )
        assert res_noise.decision.name == "SILENCE"
        assert res_noise.telemetry_payload["reason"] == "VAD_REJECTED"

