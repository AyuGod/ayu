"""
A.Y.U. Cognitive Engine v3.0 — Perceptual Screen Diff & Breakpoint Detector
══════════════════════════════════════════════════════════════════════════
Detects natural task boundaries and user focus shifts using 64-bit DCT
Perceptual Hashing (pHash).

Guaranteed zero heavy dependencies: Uses pure NumPy 2D-DCT (no scipy/torch needed).
Zero interference fallback: If screen capture is unavailable, gracefully yields null diffs.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, Optional

import numpy as np

logger = logging.getLogger("AYU.Cognitive.ScreenDiff")


def _generate_dct_matrix(n: int = 32) -> np.ndarray:
    """Generates an N x N orthonormal 1D DCT-II projection matrix."""
    d = np.zeros((n, n), dtype=np.float64)
    for k in range(n):
        for i in range(n):
            if k == 0:
                d[k, i] = 1.0 / np.sqrt(n)
            else:
                d[k, i] = np.sqrt(2.0 / n) * np.cos((np.pi * (2 * i + 1) * k) / (2.0 * n))
    return d


# Precompute 32x32 DCT matrix at module load time (<0.1ms)
_DCT_32 = _generate_dct_matrix(32)


class PerceptualScreenDiffDetector:
    """
    Computes 64-bit DCT perceptual hashes on captured desktop frames
    to detect task boundaries and breakpoints without expensive OCR.
    """

    def __init__(
        self,
        hash_size: int = 8,
        change_threshold: int = 12,
        breakpoint_idle_min: float = 2.0,
        breakpoint_idle_max: float = 45.0,
    ):
        self.hash_size = hash_size
        self.change_threshold = change_threshold
        self.idle_min = breakpoint_idle_min
        self.idle_max = breakpoint_idle_max

        self._prev_hash: Optional[int] = None
        self._last_change_time: float = 0.0
        self._change_detected: bool = False
        self._last_delta: int = 0

    def compute_phash_from_pixels(self, grayscale_32x32: np.ndarray) -> int:
        """
        Computes 64-bit DCT perceptual hash from a 32x32 grayscale image array.
        Uses pure NumPy 2D DCT: DCT(M) = D @ M @ D.T
        """
        arr = np.asarray(grayscale_32x32, dtype=np.float64)
        if arr.shape != (32, 32):
            raise ValueError(f"Expected array of shape (32, 32), got {arr.shape}")

        # 2D DCT transformation
        dct_2d = _DCT_32 @ arr @ _DCT_32.T

        # Extract top-left 8x8 low-frequency block
        low_freq = dct_2d[: self.hash_size, : self.hash_size]

        # Compute median excluding the DC component at (0, 0)
        flat_ac = low_freq.flatten()[1:]
        median_val = float(np.median(flat_ac)) if len(flat_ac) > 0 else 0.0

        # Construct 64-bit hash
        bits = (low_freq.flatten() > median_val)
        hash_int = 0
        for b in bits:
            hash_int = (hash_int << 1) | int(b)

        return hash_int

    @staticmethod
    def hamming_distance(h1: int, h2: int) -> int:
        """Counts bitwise differences between two 64-bit integers."""
        return bin(h1 ^ h2).count("1")

    def process_frame_array(
        self,
        frame_grayscale_32x32: np.ndarray,
        user_idle_seconds: float,
        timestamp: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Processes a raw 32x32 grayscale frame and evaluates breakpoint conditions.
        """
        now = timestamp if timestamp is not None else time.time()
        current_hash = self.compute_phash_from_pixels(frame_grayscale_32x32)

        if self._prev_hash is None:
            self._prev_hash = current_hash
            return {
                "source": "visual",
                "kind": "screen_diff_init",
                "visual_delta": 0,
                "breakpoint": False,
                "phash": hex(current_hash),
                "timestamp": now,
            }

        delta = self.hamming_distance(current_hash, self._prev_hash)
        self._last_delta = delta
        self._prev_hash = current_hash

        # Shift detected if hamming distance exceeds threshold
        if delta >= self.change_threshold:
            self._change_detected = True
            self._last_change_time = now

        # Breakpoint condition:
        # 1. A significant visual change happened recently (< 15 seconds)
        # 2. Operator is currently in a micro-pause (idle_min <= idle <= idle_max)
        is_breakpoint = False
        time_since_change = now - self._last_change_time

        if (
            self._change_detected
            and time_since_change <= 15.0
            and self.idle_min <= user_idle_seconds <= self.idle_max
        ):
            is_breakpoint = True
            self._change_detected = False  # Reset armed state once breakpoint triggers

        return {
            "source": "visual",
            "kind": "screen_diff",
            "visual_delta": delta,
            "breakpoint": is_breakpoint,
            "phash": hex(current_hash),
            "timestamp": now,
        }

    def capture_and_process_desktop(self, user_idle_seconds: float) -> Dict[str, Any]:
        """
        Captures live desktop screen using PIL ImageGrab if available,
        resizes to 32x32, and processes. Returns safe fallback if unavailable.
        """
        try:
            from PIL import ImageGrab
            screenshot = ImageGrab.grab()
            # Downscale directly to 32x32 grayscale
            small = screenshot.convert("L").resize((32, 32))
            arr = np.array(small, dtype=np.float64)
            return self.process_frame_array(arr, user_idle_seconds=user_idle_seconds)
        except Exception as e:
            logger.debug("[ScreenDiff] Screen capture unavailable (%s), skipping.", e)
            return {
                "source": "visual",
                "kind": "screen_diff_unavailable",
                "visual_delta": 0,
                "breakpoint": False,
                "timestamp": time.time(),
            }

