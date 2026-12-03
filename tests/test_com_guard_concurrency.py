"""
Concurrency & regression tests for Windows COM / comtypes initialization guard.
"""

from __future__ import annotations

import sys
import threading
import unittest
from pathlib import Path

_TEST_DIR = Path(__file__).resolve().parent
_PROJECT_ROOT = _TEST_DIR.parent
_SRC = _PROJECT_ROOT / "src"
for _p in (_SRC, _PROJECT_ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))


class TestComGuardConcurrency(unittest.TestCase):
    def test_concurrent_detect_headphone_and_call_window_poll(self):
        """
        Stress-tests concurrent main/background calls to detect_headphone_in_use()
        and CallWatcher._poll_active_call_windows() without COM access violations.
        """
        from actions.call_assistant import CallWatcher
        from speech.audio_devices import detect_headphone_in_use

        watcher = CallWatcher()
        errors = []
        barrier = threading.Barrier(4)

        def _audio_worker():
            try:
                barrier.wait(timeout=5)
                for _ in range(3):
                    detect_headphone_in_use()
            except Exception as exc:
                errors.append(exc)

        def _watcher_worker():
            try:
                barrier.wait(timeout=5)
                for _ in range(3):
                    watcher._poll_active_call_windows()
            except Exception as exc:
                errors.append(exc)

        threads = [
            threading.Thread(target=_audio_worker),
            threading.Thread(target=_audio_worker),
            threading.Thread(target=_watcher_worker),
            threading.Thread(target=_watcher_worker),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=20)
            self.assertFalse(t.is_alive(), "Worker thread timed out")

        self.assertEqual(errors, [])

    def test_com_initialized_reentrant_lock(self):
        from core.com_guard import com_initialized

        with com_initialized():
            with com_initialized():
                pass


if __name__ == "__main__":
    unittest.main()

