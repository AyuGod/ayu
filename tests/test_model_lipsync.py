"""
Unit tests for ModelLipSync Engine (Mark-LVI model lipsync logic applied to model.glb).
"""

import time
import unittest
import numpy as np

from face.lypsyn.lipsync import (
    ModelLipSync,
    _TAU_OPEN,
    _TAU_SHUT,
    _TAU_REST,
    _CLOSE_FRAC,
    _rate,
)


class TestModelLipSync(unittest.TestCase):
    def setUp(self):
        self.engine = ModelLipSync()

    def test_target_names(self):
        expected_targets = [
            "eyeBlinkLeft",
            "eyeBlinkRight",
            "eyeBlink",
            "jawOpen",
            "viseme_aa",
            "viseme_O",
            "viseme_I",
            "browLift",
        ]
        self.assertEqual(self.engine.TARGET_NAMES, expected_targets)

    def test_initial_morph_weights(self):
        weights = self.engine.get_morph_weights()
        for target in self.engine.TARGET_NAMES:
            self.assertIn(target, weights)
            self.assertEqual(weights[target], 0.0)

    def test_step_idle_returns_zero_mouth(self):
        weights = self.engine.step(dt=0.05, amp=0.0, speaking=False)
        self.assertEqual(weights["jawOpen"], 0.0)
        self.assertEqual(weights["viseme_aa"], 0.0)
        self.assertEqual(weights["viseme_I"], 0.0)
        self.assertEqual(weights["viseme_O"], 0.0)

    def test_step_speaking_drives_jaw_and_visemes(self):
        # Feed speech text and step with audio level
        self.engine.feed_text("Hello")
        weights = self.engine.step(
            dt=0.05,
            amp=0.8,
            speaking=True,
            v_open=0.9,
            v_wide=0.5,
            v_level=0.75
        )
        self.assertGreater(weights["jawOpen"], 0.0)
        self.assertGreater(weights["viseme_aa"], 0.0)
        self.assertGreater(weights["viseme_I"], 0.0)  # Positive width -> spread lip (I)
        self.assertEqual(weights["viseme_O"], 0.0)

    def test_rounded_vowel_drives_viseme_o(self):
        # Round vowel has negative width
        weights = self.engine.step(
            dt=0.05,
            amp=0.8,
            speaking=True,
            v_open=0.8,
            v_wide=-0.7,
            v_level=0.8
        )
        self.assertGreater(weights["viseme_O"], 0.0)  # Negative width -> rounded lip (O)
        self.assertEqual(weights["viseme_I"], 0.0)

    def test_stop_consonant_closure(self):
        # Stop consonant: v_level drops significantly below reference peak
        # Simulate high peak first
        self.engine.step(dt=0.02, amp=0.9, speaking=True, v_open=0.9, v_wide=0.0, v_level=0.9)
        # Drop level below _CLOSE_FRAC * ref
        weights = self.engine.step(dt=0.02, amp=0.01, speaking=True, v_open=0.0, v_wide=0.0, v_level=0.01)
        # Jaw should quickly shut towards zero
        self.assertLess(weights["viseme_aa"], 0.1)

    def test_asymmetric_time_constants(self):
        # Opening rate should be fast (~22ms)
        dt = 0.02
        rate_open = _rate(dt, _TAU_OPEN)
        rate_shut = _rate(dt, _TAU_SHUT)
        rate_rest = _rate(dt, _TAU_REST)

        # Consonant shut is fastest, then open, then rest
        self.assertGreater(rate_shut, rate_open)
        self.assertGreater(rate_open, rate_rest)

    def test_continuous_schedule_push_and_substepping(self):
        frames = [
            (0.5, 0.7, 0.2),
            (0.6, 0.8, 0.3),
            (0.7, 0.9, 0.4),
        ]
        now = time.time()
        self.engine.push_visemes(frames, hop=0.02, at=now)

        # Append next batch
        frames_next = [
            (0.8, 0.9, 0.2),
            (0.6, 0.7, 0.1),
        ]
        self.engine.push_visemes(frames_next, hop=0.02, at=now + 0.06)

        # Step should consume frames smoothly
        weights = self.engine.step(dt=0.04, speaking=True)
        self.assertGreater(weights["jawOpen"], 0.0)

    def test_speech_blend_transition(self):
        # Cyber eye blend starts at 0.0
        self.assertEqual(self.engine.speech_blend, 0.0)
        # Step speaking
        for _ in range(10):
            self.engine.step(dt=0.02, speaking=True)
        self.assertGreater(self.engine.speech_blend, 0.5)

        # Step idle
        for _ in range(30):
            self.engine.step(dt=0.02, speaking=False)
        self.assertLess(self.engine.speech_blend, 0.1)

    def test_update_mouth_interface(self):
        self.engine.update_mouth(0.8, 0.3)
        weights = self.engine.get_morph_weights()
        self.assertGreater(weights["jawOpen"], 0.0)

    def test_active_schedule_keeps_speaking_alive_until_finished(self):
        """Simulates external state transitioning to False while audio schedule is still playing."""
        frames = [(0.8, 0.8, 0.2)] * 10  # 10 frames * 0.02 = 200 ms
        now = time.time()
        t = now
        self.engine.push_visemes(frames, hop=0.02, at=t)

        # External caller passes speaking=False early while schedule is at 0.02s
        t += 0.02
        weights = self.engine.step(dt=0.02, speaking=False, now=t)
        self.assertTrue(self.engine.is_speaking)
        self.assertGreater(weights["jawOpen"], 0.0)

        # Step through past the end of the 200ms schedule
        for _ in range(15):
            t += 0.02
            self.engine.step(dt=0.02, speaking=False, now=t)

        # Once schedule is fully spent, speech state should drop to False
        self.assertFalse(self.engine.is_speaking)

    def test_multi_chunk_cursor_schedule_appends_without_truncation(self):
        """Simulates Mark-LVI playback cursor appending 5 batches in rapid succession."""
        now = time.time()
        cursor = now + 0.043
        hop = 0.02
        total_pushed = 0

        for chunk_idx in range(5):
            chunk_frames = [(0.7, 0.8, 0.1)] * 5  # 5 frames per chunk (100 ms)
            self.engine.push_visemes(chunk_frames, hop=hop, at=cursor)
            cursor += len(chunk_frames) * hop
            total_pushed += len(chunk_frames)

        # All 25 frames should be present in the continuous timeline without early truncation
        sched = self.engine._visemes
        self.assertIsNotNone(sched)
        self.assertEqual(len(sched[0]), total_pushed)

    def test_vowel_morphs_decay_smoothly_with_jaw(self):
        """Ensures vowel blendshapes (viseme_aa) do not snap to 0 immediately on speech ending."""
        # Open mouth wide during speech
        self.engine.step(dt=0.04, amp=0.9, speaking=True, v_open=0.9, v_wide=0.0, v_level=0.9)
        w_active = self.engine.get_morph_weights()
        self.assertGreater(w_active["viseme_aa"], 0.3)
        self.assertGreater(w_active["jawOpen"], 0.3)

        # End speech externally
        self.engine.step(dt=0.02, amp=0.0, speaking=False)
        w_decaying = self.engine.get_morph_weights()

        # Vowel shape should decay along with the jaw aperture, NOT abruptly zero out
        self.assertGreater(w_decaying["jawOpen"], 0.0)
        self.assertGreater(w_decaying["viseme_aa"], 0.0)

    def test_hindi_stream_and_no_permanent_mbp_freeze(self):
        """Verifies that Hindi speech and low v_open frames never permanently trap the engine in MBP closure."""
        # Feed Hindi text into viseme queue
        self.engine.feed_text("स्केपिंग कर सकता हूँ क्या आप किसी विशिष्ट कार्य")
        self.assertGreater(self.engine._viseme_stream.pending, 0)

        # Simulate audio stream with momentary low v_open dip (e.g. consonant or low formant)
        # then followed by active vocal energy
        now = time.time()
        audio_stream = [
            (0.5, 0.4, 0.1),
            (0.45, 0.02, 0.0),   # momentary low v_open dip
            (0.5, 0.6, 0.2),     # recovery / continued speech
            (0.48, 0.5, -0.1),
        ]
        self.engine.push_visemes(audio_stream, hop=0.02, at=now)

        # Step through all frames
        t = now
        for _ in range(4):
            t += 0.02
            w = self.engine.step(dt=0.02, speaking=True, now=t)

        # Confirm mouth is open and articulating, not frozen shut in MBP closure
        w_final = self.engine.get_morph_weights()
        self.assertGreater(w_final["jawOpen"], 0.10, "Mouth must not freeze closed during speech stream")
        self.assertLess(w_final["mouthClose"], 0.50, "Mouth must not be clamped shut")


if __name__ == "__main__":
    unittest.main()
