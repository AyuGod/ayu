"""
src/speech/tone/voice.py
═══════════════════════════════════════════════════════════════════════════════
Streaming, chunk-continuous Ultron voice DSP ported from OpenUltron
(comb + 21 ms doubling + 260 Hz lowpass + 46 Hz ring mod).
Tune with ULTRON_FX (0 = clean, 1 = default, 2 = heavy).
"""

from __future__ import annotations

import math
import os
from typing import Any

import numpy as np

try:
    from scipy.signal import lfilter as _scipy_lfilter  # type: ignore[import-untyped]
except ImportError:
    _scipy_lfilter = None


class UltronVoiceDSP:
    """
    Stateful, chunk-continuous Ultron metallic voice processor for 24 kHz PCM.

    Implements the OpenUltron `fx()` recipe across streaming audio chunks:
      - ~118 Hz (8.5 ms) feedback comb filter (hollow metal-mask ring)
      - 21 ms delayed second voice (layered "many voices" doubling)
      - 2nd-order 260 Hz Butterworth lowpass (warmth/weight)
      - 46 Hz faint digital ring-modulation buzz
    """

    def __init__(
        self,
        sample_rate: int = 24000,
        intensity: float | None = None,
    ) -> None:
        self.sample_rate = max(8000, int(sample_rate))
        if intensity is None:
            try:
                intensity = float(os.environ.get("ULTRON_FX", "1.0"))
            except ValueError:
                intensity = 1.0
        self.intensity = float(max(0.0, intensity))

        # 1. ~118 Hz comb filter (8.5 ms delay, feedback = 0.5)
        self._comb_d = max(16, int(self.sample_rate * 0.0085))
        self._comb_g = 0.5
        self._comb_ring = np.zeros(self._comb_d, dtype=np.float32)

        # 2. 21 ms delayed voice ("many voices" doubling)
        self._late_d = max(16, int(self.sample_rate * 0.021))
        self._late_ring = np.zeros(self._late_d, dtype=np.float32)

        # 3. 2nd-order Butterworth lowpass @ 260 Hz (bilinear transform, zero scipy import)
        self._b0, self._b1, self._b2, self._a1, self._a2 = self._butter2_lp_coeffs(
            260.0, self.sample_rate
        )
        self._b = np.array([self._b0, self._b1, self._b2], dtype=np.float64)
        self._a = np.array([1.0, self._a1, self._a2], dtype=np.float64)
        self._lp_zi = np.zeros(2, dtype=np.float64)
        self._lp_z1: float = 0.0
        self._lp_z2: float = 0.0

        # 4. Continuous-phase 46 Hz ring modulation
        self._mod_phase: float = 0.0
        self._mod_freq: float = 46.0

    @staticmethod
    def _butter2_lp_coeffs(cutoff_hz: float, sr: int) -> tuple[float, float, float, float, float]:
        """Compute 2nd-order Butterworth lowpass biquad coefficients."""
        w0 = 2.0 * math.pi * cutoff_hz / float(sr)
        k = math.tan(w0 / 2.0)
        k2 = k * k
        sqrt2 = math.sqrt(2.0)
        norm = 1.0 / (1.0 + sqrt2 * k + k2)
        b0 = k2 * norm
        b1 = 2.0 * b0
        b2 = b0
        a1 = 2.0 * (k2 - 1.0) * norm
        a2 = (1.0 - sqrt2 * k + k2) * norm
        return b0, b1, b2, a1, a2

    def reset(self) -> None:
        """Clear delay lines, biquad state, and ring-modulator phase."""
        self._comb_ring.fill(0.0)
        self._late_ring.fill(0.0)
        self._lp_zi.fill(0.0)
        self._lp_z1 = 0.0
        self._lp_z2 = 0.0
        self._mod_phase = 0.0

    def _comb_block(self, x: np.ndarray) -> np.ndarray:
        """Block-vectorized feedback comb: y[n] = x[n] + 0.5 * y[n - d]."""
        n = x.size
        d = self._comb_d
        g = self._comb_g
        out = np.empty(n, dtype=np.float32)
        pos = 0
        prev = self._comb_ring
        while pos < n:
            step = min(d, n - pos)
            blk = x[pos : pos + step] + g * prev[:step]
            out[pos : pos + step] = blk
            if step == d:
                prev = blk
            else:
                prev = np.concatenate((prev[step:], blk))
            pos += step
        self._comb_ring[:] = prev[-d:]
        return out

    def _late_delay(self, x: np.ndarray) -> np.ndarray:
        """Continuous 21 ms delay line across chunks."""
        n = x.size
        d = self._late_d
        if n >= d:
            out = np.concatenate((self._late_ring, x[: n - d]))
            self._late_ring[:] = x[-d:]
        else:
            out = self._late_ring[:n].copy()
            self._late_ring[:-n] = self._late_ring[n:]
            self._late_ring[-n:] = x
        return out

    def _lowpass_260(self, x: np.ndarray) -> np.ndarray:
        """Direct Form II Transposed 2nd-order Butterworth lowpass @ 260 Hz."""
        if _scipy_lfilter is not None:
            y, zi = _scipy_lfilter(self._b, self._a, x.astype(np.float64, copy=False), zi=self._lp_zi)
            self._lp_zi = zi
            return y.astype(np.float32)
        y = np.empty_like(x, dtype=np.float32)
        b0, b1, b2, a1, a2 = self._b0, self._b1, self._b2, self._a1, self._a2
        z1, z2 = self._lp_z1, self._lp_z2
        for i in range(x.size):
            xi = float(x[i])
            yi = b0 * xi + z1
            z1 = b1 * xi - a1 * yi + z2
            z2 = b2 * xi - a2 * yi
            y[i] = yi
        self._lp_z1 = z1
        self._lp_z2 = z2
        return y

    def process(self, samples: Any) -> np.ndarray:
        """
        Process a mono PCM16-scale float32/int16 array and return float32 PCM
        clipped safely to [-32767.0, 32767.0].
        """
        arr = np.asarray(samples, dtype=np.float32).reshape(-1)
        k = self.intensity
        if arr.size == 0 or k <= 0.0:
            return arr

        x = arr / 32768.0
        n = x.size

        comb = self._comb_block(x)
        late = self._late_delay(x)
        low = self._lowpass_260(x)

        phase_inc = 2.0 * math.pi * self._mod_freq / float(self.sample_rate)
        phases = self._mod_phase + phase_inc * np.arange(n, dtype=np.float32)
        self._mod_phase = float((self._mod_phase + phase_inc * n) % (2.0 * math.pi))
        ring = x * np.sin(phases)

        y = x + k * (0.32 * comb + 0.28 * late + 0.55 * low + 0.12 * ring)

        # Preserve consistent conversational loudness without clipping
        gain = 1.0 / (1.0 + 0.65 * k)
        return np.clip(y * gain * 32768.0, -32767.0, 32767.0).astype(np.float32)


__all__ = ["UltronVoiceDSP"]
