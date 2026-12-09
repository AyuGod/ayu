"""
Local Wake Word Detection for A.Y.U ("Hey Jarvis" / Custom Wake Word).

Provides offline, on-device wake-word detection using openwakeword.
Zero audio streaming while asleep: mic audio stays strictly local on-device
until the wake phrase triggers active listening.
"""
from __future__ import annotations

import queue
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path

WAKE_MODEL = "hey_ayu"
DEFAULT_THRESHOLD = 0.5
SAMPLE_RATE = 16000


def is_installed() -> bool:
    """True if openwakeword package is importable."""
    try:
        import importlib.util
        return importlib.util.find_spec("openwakeword") is not None
    except Exception:
        return False


def is_ready() -> bool:
    """True if openwakeword is installed and its model files are present on disk."""
    if not is_installed():
        return False
    try:
        import openwakeword  # type: ignore[import-not-found]
        models_dir = Path(openwakeword.__file__).resolve().parent / "resources" / "models"
        if not models_dir.is_dir():
            return False
        has_wake = (any(models_dir.glob(f"{WAKE_MODEL}*.onnx"))
                    or any(models_dir.glob(f"{WAKE_MODEL}*.tflite")))
        has_mel = (any(models_dir.glob("melspectrogram*.onnx"))
                   or any(models_dir.glob("melspectrogram*.tflite")))
        has_emb = (any(models_dir.glob("embedding_model*.onnx"))
                   or any(models_dir.glob("embedding_model*.tflite")))
        return bool(has_wake and has_mel and has_emb)
    except Exception:
        return False


def install_and_download(logger: Callable[[str], None] = print,
                         notify: Callable[[str], None] | None = None) -> tuple[bool, str]:
    """Downloads and prepares openwakeword model files."""
    _tell = notify or (lambda _msg: None)
    try:
        if not is_installed():
            logger("Wake word: installing openwakeword...")
            _tell("Wake word: installing openwakeword...")
            r = subprocess.run(
                [sys.executable, "-m", "pip", "install", "openwakeword"],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            if r.returncode != 0:
                tail = (r.stderr or r.stdout or "").strip().splitlines()[-1:] or [""]
                return False, f"pip install failed: {tail[0][:160]}"

        logger("Wake word: downloading models...")
        _tell("Wake word: downloading models...")
        try:
            import openwakeword.utils as _u  # type: ignore[import-not-found]
            try:
                _u.download_models([WAKE_MODEL])
            except TypeError:
                _u.download_models()
        except Exception as e:
            return False, f"model download failed: {e}"

        if not is_ready():
            return False, "installed, but model could not be loaded."
        logger("Wake word: ready.")
        return True, "Wake word installed and ready."
    except Exception as e:
        return False, f"setup error: {e}"


class WakeDetector:
    """
    Runs local wake-word model in a detached thread.
    Mic audio feeds frames; detection triggers on_detected / on_detect.
    """

    def __init__(self, on_detected: Callable[[], None] | None = None,
                 on_detect: Callable[[], None] | None = None,
                 threshold: float = DEFAULT_THRESHOLD,
                 logger: Callable[[str], None] = print,
                 notify: Callable[[str], None] | None = None):
        cb = on_detected or on_detect
        if cb is None:
            raise ValueError("WakeDetector requires on_detected or on_detect callback.")
        self._on_detect = cb
        self._threshold = threshold
        self._logger = logger
        self._notify = notify or (lambda _msg: None)
        self._queue: queue.Queue = queue.Queue(maxsize=50)
        self._thread: threading.Thread | None = None
        self._running = False
        self._model = None
        self._ready = False

        # Auto-start if ready
        if is_ready():
            self.start()

    def start(self) -> bool:
        """Loads ONNX model and starts inference thread."""
        if self._running:
            return True
        try:
            from core.settings import get_setting

            if not bool(get_setting("speech_filters", "wake_word_enabled", True)):
                return False
        except Exception:
            pass
        try:
            from openwakeword.model import Model  # type: ignore[import-not-found]
            self._model = Model(wakeword_models=[WAKE_MODEL], inference_framework="onnx")
        except Exception as e:
            self._logger(f"Wake word: could not load model — {e}")
            self._notify("Wake word unavailable.")
            self._model = None
            return False
        self._running = True
        self._ready = True
        self._thread = threading.Thread(target=self._loop, daemon=True, name="WakeWordThread")
        self._thread.start()
        self._logger("Wake word: listening for 'Hey Jarvis'.")
        return True

    def stop(self) -> None:
        self._running = False
        try:
            self._queue.put_nowait(None)
        except Exception:
            pass
        self._model = None
        self._ready = False

    @property
    def ready(self) -> bool:
        return self._ready

    def feed(self, frame_int16) -> None:
        """Pushes raw int16 mic chunk non-blockingly into detector queue."""
        if not self._running:
            return
        try:
            data = frame_int16[:, 0].copy() if getattr(frame_int16, "ndim", 1) > 1 else frame_int16.copy()
            self._queue.put_nowait(data)
        except queue.Full:
            pass
        except Exception:
            pass

    def _loop(self) -> None:
        import numpy as np
        while self._running:
            try:
                frame = self._queue.get()
                if frame is None or not self._running or self._model is None:
                    break
                scores = self._model.predict(np.asarray(frame, dtype=np.int16))
                score = 0.0
                if isinstance(scores, dict):
                    for k, v in scores.items():
                        if "jarvis" in k.lower():
                            score = max(score, float(v))
                    if score == 0.0 and scores:
                        score = max(float(v) for v in scores.values())
                if score >= self._threshold:
                    self._drain()
                    try:
                        self._on_detect()
                    except Exception as e:
                        self._logger(f"Wake word: on_detect error — {e}")
            except Exception as e:
                self._logger(f"Wake word: inference error — {e}")

    def _drain(self) -> None:
        try:
            while True:
                self._queue.get_nowait()
        except Exception:
            pass


WakeWordDetector = WakeDetector

__all__ = [
    "WakeDetector",
    "WakeWordDetector",
    "is_installed",
    "is_ready",
    "install_and_download",
]

