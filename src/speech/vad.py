"""
Neural Voice Activity Detection (Silero VAD) Module for A.Y.U.

Provides high-accuracy on-device neural voice activity classification using
the Silero VAD v5 ONNX architecture. Differentiates genuine human speech
(vocal cord harmonics and formants) from ambient noise, fans, mechanical
keyboard typing, desk knocks, and non-vocal audio spikes.

Features:
- Sub-millisecond CPU inference via onnxruntime
- Circular pre-roll buffer (retains ~192ms preceding speech to preserve initial phonemes)
- Dynamic hangover / holdover frames (prevents cutting off speech during inter-word pauses)
- Thread-safe audio chunk processing for 16 kHz 16-bit PCM streams
"""

from __future__ import annotations

import collections
import logging
import threading
from pathlib import Path
from typing import Any

import numpy as np

from core.config import (
    SILERO_VAD_MODEL_PATH as _CANONICAL_MODEL_PATH,
)
from core.config import (
    SPEECH_LEGACY_VAD_MODEL_PATH as _LEGACY_MODEL_PATH,
)

logger = logging.getLogger("AYU.Speech.VAD")

_MODEL_PATH = _CANONICAL_MODEL_PATH if _CANONICAL_MODEL_PATH.is_file() else _LEGACY_MODEL_PATH
_SAMPLE_RATE = 16000
_WINDOW_SIZE_SAMPLES = 512
_CONTEXT_SIZE_SAMPLES = 64
_DEFAULT_THRESHOLD = 0.55
_PRE_ROLL_CHUNKS = 3     # 3 chunks @ 1024 samples = 192ms pre-speech buffer
_HANGOVER_CHUNKS = 3     # 3 chunks @ 1024 samples = 192ms holdover after speech drop


class SileroVADFilter:
    """
    Industrial-grade Neural VAD stream processor for real-time 16 kHz audio.
    """

    def __init__(
        self,
        model_path: Path | None = None,
        threshold: float = _DEFAULT_THRESHOLD,
        pre_roll_chunks: int = _PRE_ROLL_CHUNKS,
        hangover_chunks: int = _HANGOVER_CHUNKS,
    ) -> None:
        self.model_path = model_path or _MODEL_PATH
        self.threshold = float(threshold)
        self.pre_roll_chunks = max(1, pre_roll_chunks)
        self.hangover_chunks = max(0, hangover_chunks)

        self._lock = threading.Lock()
        self._session: Any | None = None
        self._state: np.ndarray = np.zeros((2, 1, 128), dtype=np.float32)
        self._context: np.ndarray = np.zeros((1, _CONTEXT_SIZE_SAMPLES), dtype=np.float32)
        self._sr_tensor: np.ndarray = np.array(_SAMPLE_RATE, dtype=np.int64)

        # Buffers for continuous streaming
        self._pre_roll_buffer: collections.deque[bytes] = collections.deque(maxlen=self.pre_roll_chunks)
        self._hangover_remaining: int = 0
        self._is_speech_active: bool = False
        self._available: bool = False
        self._closed: bool = False

        self._init_model()

    def _init_model(self) -> None:
        """Initializes the ONNX runtime inference session with CPU provider."""
        if not self.model_path.exists():
            logger.warning("Silero VAD model file not found at %s", self.model_path)
            self._available = False
            return

        try:
            import onnxruntime as ort

            opts = ort.SessionOptions()
            opts.intra_op_num_threads = 1
            opts.inter_op_num_threads = 1
            opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL

            self._session = ort.InferenceSession(
                str(self.model_path),
                sess_options=opts,
                providers=["CPUExecutionProvider"],
            )
            self._available = True
            logger.info("Silero VAD initialized successfully from %s", self.model_path)
        except Exception as e:
            logger.exception("Failed to initialize Silero VAD session: %s", e)
            self._available = False

    @property
    def is_available(self) -> bool:
        """Indicates whether the neural model is loaded and ready for inference."""
        return not self._closed and self._available and self._session is not None

    def close(self) -> None:
        """Marks the VAD filter closed and releases the ONNX session under lock."""
        with self._lock:
            self._closed = True
            self._available = False
            self._session = None

    def reset_state(self) -> None:
        """Resets recurrent state and internal audio buffers."""
        with self._lock:
            self._state = np.zeros((2, 1, 128), dtype=np.float32)
            self._context = np.zeros((1, _CONTEXT_SIZE_SAMPLES), dtype=np.float32)
            self._pre_roll_buffer.clear()
            self._hangover_remaining = 0
            self._is_speech_active = False

    def _infer_subchunk(self, subchunk_float: np.ndarray) -> float:
        """Runs inference on exactly 512 samples with 64 samples of recurrent context."""
        if self._closed or not self._session:
            return 0.0

        # Input shape: [1, 64 + 512] = [1, 576]
        x = np.ascontiguousarray(np.concatenate([self._context, subchunk_float], axis=1), dtype=np.float32)
        inputs = {
            "input": x,
            "state": np.ascontiguousarray(self._state, dtype=np.float32),
            "sr": self._sr_tensor,
        }
        outs = self._session.run(None, inputs)
        prob = float(outs[0][0, 0])
        self._state = np.ascontiguousarray(outs[1], dtype=np.float32)
        self._context = np.ascontiguousarray(x[:, -_CONTEXT_SIZE_SAMPLES:], dtype=np.float32)
        return prob

    def process_chunk(
        self,
        samples_int16: np.ndarray,
        raw_pcm: bytes,
    ) -> tuple[bool, float, list[bytes]]:
        """
        Processes a single input chunk (expected 1024 samples @ 16 kHz int16).

        Returns:
            Tuple of:
            - is_speech (bool): True if speech is active or within hangover window.
            - confidence (float): Peak speech probability across the chunk (0.0 to 1.0).
            - chunks_to_send (List[bytes]): List of raw PCM bytes to send upstream.
              If transitioning from silence to speech, includes pre-roll buffer chunks
              so that initial consonants/phonemes are not clipped.
        """
        with self._lock:
            if not self.is_available:
                # Fallback to passing audio if model unavailable
                return True, 1.0, [raw_pcm]

            # Normalize int16 (-32768 to 32767) to float32 (-1.0 to 1.0)
            audio_float = samples_int16.astype(np.float32) / 32768.0

            # Handle 1024 samples by running two 512-sample sub-chunks
            total_samples = len(audio_float)
            probs: list[float] = []

            for offset in range(0, total_samples, _WINDOW_SIZE_SAMPLES):
                sub = audio_float[offset : offset + _WINDOW_SIZE_SAMPLES]
                if len(sub) == _WINDOW_SIZE_SAMPLES:
                    sub_2d = sub.reshape(1, _WINDOW_SIZE_SAMPLES)
                    probs.append(self._infer_subchunk(sub_2d))

            peak_prob = max(probs) if probs else 0.0
            is_above_threshold = peak_prob >= self.threshold

            chunks_to_send: list[bytes] = []

            if is_above_threshold:
                # Active speech confirmed by neural vocal analysis
                self._hangover_remaining = self.hangover_chunks
                if not self._is_speech_active:
                    # Speech turn onset: flush pre-roll history so leading syllables are preserved
                    chunks_to_send.extend(self._pre_roll_buffer)
                    self._pre_roll_buffer.clear()
                    self._is_speech_active = True

                chunks_to_send.append(raw_pcm)
                return True, peak_prob, chunks_to_send

            # Below threshold: check if within hangover holdover
            if self._hangover_remaining > 0:
                self._hangover_remaining -= 1
                chunks_to_send.append(raw_pcm)
                return True, peak_prob, chunks_to_send

            # Inactive / background noise: store in pre-roll circular queue and discard
            self._is_speech_active = False
            self._pre_roll_buffer.append(raw_pcm)
            return False, peak_prob, []
