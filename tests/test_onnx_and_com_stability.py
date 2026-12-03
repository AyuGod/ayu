"""Regression tests for COM/pycaw initialization safety, ONNX concurrency, and Overseer attribution."""

from __future__ import annotations

import platform
import sys
import threading
import unittest
from pathlib import Path

import numpy as np

_TEST_DIR = Path(__file__).resolve().parent
_PROJECT_ROOT = _TEST_DIR.parent
_SRC = _PROJECT_ROOT / "src"
for _p in (_SRC, _PROJECT_ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))


class TestOnnxAndComStability(unittest.TestCase):
    def test_speaker_verifier_concurrent_and_edge_inputs(self):
        from speech.filters.speaker_verifier import SpeakerVerifier

        sv = SpeakerVerifier(profiles_dir=_TEST_DIR / "_nonexistent_voiceprints_tmp")
        rng = np.random.default_rng(42)

        # Edge cases: 400 samples, silence, non-contiguous strided slice, normal 1.5s clip
        samples_list = [
            np.zeros(400, dtype=np.float32),
            rng.standard_normal(400, dtype=np.float32) * 0.05,
            (rng.standard_normal(3200, dtype=np.float32) * 0.2)[::2],
            rng.standard_normal(24000, dtype=np.float32) * 0.15,
        ]

        errors: list[Exception] = []
        barrier = threading.Barrier(4)

        def _worker():
            try:
                barrier.wait(timeout=5)
                for _ in range(3):
                    for s in samples_list:
                        emb = sv._extract_embedding(s, sample_rate=16000)
                        self.assertGreater(len(emb), 0)
                        self.assertTrue(np.all(np.isfinite(emb)))
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=_worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=20)
            self.assertFalse(t.is_alive(), "SpeakerVerifier worker timed out")

        self.assertEqual(errors, [])

    def test_silero_vad_concurrent_and_close_safety(self):
        from speech.vad import SileroVADFilter

        vad = SileroVADFilter()
        chunk = np.zeros(1024, dtype=np.int16)
        raw = chunk.tobytes()

        errors: list[Exception] = []
        barrier = threading.Barrier(3)

        def _worker():
            try:
                barrier.wait(timeout=5)
                for _ in range(5):
                    is_sp, conf, chunks = vad.process_chunk(chunk, raw)
                    self.assertIsInstance(is_sp, bool)
                    self.assertIsInstance(conf, float)
                    self.assertIsInstance(chunks, list)
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=_worker) for _ in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=15)
            self.assertFalse(t.is_alive(), "SileroVAD worker timed out")

        vad.close()
        self.assertFalse(vad.is_available)
        is_sp, conf, chunks = vad.process_chunk(chunk, raw)
        self.assertTrue(is_sp)
        self.assertEqual(conf, 1.0)
        self.assertEqual(chunks, [raw])
        self.assertEqual(errors, [])

    @unittest.skipUnless(platform.system() == "Windows", "Windows COM test")
    def test_concurrent_pycaw_speakers_with_com_guard(self):
        from core.com_guard import com_initialized
        from pycaw.pycaw import AudioUtilities
        from speech.audio_devices import detect_headphone_in_use

        errors: list[Exception] = []
        barrier = threading.Barrier(4)

        def _hotplug_sim():
            try:
                barrier.wait(timeout=5)
                for _ in range(4):
                    with com_initialized():
                        spk = AudioUtilities.GetSpeakers()
                        if spk is not None:
                            _ = getattr(spk, "id", None)
                        spk = None
                    detect_headphone_in_use()
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=_hotplug_sim) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=20)
            self.assertFalse(t.is_alive(), "COM audio worker timed out")

        self.assertEqual(errors, [])

    def test_overseer_crash_thread_attribution_and_rpc_code(self):
        import importlib.util

        ca_path = _SRC / "dashboard.ts" / ".overseer" / "crash_analyzer.py"
        spec = importlib.util.spec_from_file_location("overseer_crash_analyzer", ca_path)
        self.assertIsNotNone(spec)
        mod = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        spec.loader.exec_module(mod)

        self.assertIn(0x80010108, mod.EXCEPTION_CODES_MAP)
        self.assertEqual(mod.EXCEPTION_CODES_MAP[0x80010108][0], "RPC_E_DISCONNECTED")

        current_native = threading.current_thread().native_id
        stacks = mod.CrashAnalyzer.dump_python_thread_stacks(crashing_thread_id=current_native)
        matched = [s for s in stacks if s.get("is_current")]
        self.assertEqual(len(matched), 1)
        self.assertEqual(matched[0]["native_thread_id"], current_native)


if __name__ == "__main__":
    unittest.main()
