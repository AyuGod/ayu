"""
Acoustic Echo Suppression and Near-End Speech Discrimination.

Differentiates speaker audio feedback (acoustic echo) from near-end user speech
during simultaneous playback and recording. Analyzes sub-band energy projections
between recent output audio history and incoming microphone buffers, adapting
a baseline acoustic model to the environment in real time.
"""
from __future__ import annotations

import collections
import time
from typing import Deque, Tuple
import numpy as np

# Logarithmically spaced speech frequency band boundaries in Hz
_BAND_EDGES = (200, 400, 700, 1100, 1700, 2600, 3800, 5200, 7000)

_HISTORY_S = 1.5           # Output history correlation window (seconds)
_MIN_LEVEL = 0.06          # Noise floor threshold below which signal is ambient silence
_MIN_USER = 0.15           # Minimum residual ratio required to qualify as near-end speech
_HEAD_Q = 97               # High-percentile tracking for observed echo peaks
_HEAD_MULT = 1.15          # Headroom multiplier for speech classification threshold
_UNRELIABLE_FLOOR = 0.22   # Threshold above which room reverberation degrades single-turn detection
_BLOCKS_NORMAL = 5         # Sustained speech blocks under quiet conditions
_BLOCKS_NOISY = 12         # Sustained speech blocks under reverberant conditions
_FLOOR_WINDOW = 60         # Window length for environmental acoustic modeling
_FLOOR_Q = 35              # Percentile representing nominal ambient echo floor
_WARMUP = 16               # Blocks required for initial room calibration
_RELEARN_RUN = 28          # Consecutive speech blocks threshold indicating acoustic shift


def extract_subband_energies(pcm, sr: int) -> np.ndarray:
    """Compute spectral power distributed across standard vocal sub-bands."""
    if isinstance(pcm, (bytes, bytearray)):
        samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    else:
        samples = np.asarray(pcm, dtype=np.float32)

    num_bands = len(_BAND_EDGES) - 1
    if samples.size < 64:
        return np.zeros(num_bands, dtype=np.float32)

    zero_mean = samples - np.mean(samples)
    fft_size = 1 << (int(zero_mean.size) - 1).bit_length()
    window = np.hanning(zero_mean.size)
    spectrum = np.abs(np.fft.rfft(zero_mean * window, n=fft_size))
    frequencies = np.fft.rfftfreq(fft_size, d=1.0 / sr)

    energies = np.empty(num_bands, dtype=np.float32)
    for band_idx in range(num_bands):
        low_hz = _BAND_EDGES[band_idx]
        high_hz = _BAND_EDGES[band_idx + 1]
        mask = (frequencies >= low_hz) & (frequencies < high_hz)
        energies[band_idx] = float(np.sum(spectrum[mask]))
    return energies


class EchoGuard:
    """Adaptive Acoustic Echo Suppressor and Near-End Voice Discriminator."""

    def __init__(self) -> None:
        self._hist: list[tuple[float, np.ndarray, float]] = []
        self._gain: float = 0.6
        self._seen: int = 0
        self._last_sim: float = 0.0
        self._last_expected: float = 0.0
        self._residuals: list[float] = []
        self._floor: float = 0.10
        self._run: int = 0
        self._head: float = 0.13

    @property
    def gain(self) -> float:
        """Estimated acoustic transfer gain between speaker output and mic input."""
        return self._gain

    @property
    def calibrated(self) -> bool:
        """Indicates whether sufficient data has been processed to establish environmental baseline."""
        return self._seen >= 8

    @property
    def floor(self) -> float:
        """Baseline acoustic residual floor of the current environment."""
        return self._floor

    @property
    def reliable(self) -> bool:
        """Whether current acoustics permit reliable near-end speech discrimination."""
        return self._floor < _UNRELIABLE_FLOOR

    @property
    def threshold(self) -> float:
        """Required residual ratio for classifying microphone input as genuine speech."""
        return min(0.55, max(_MIN_USER, self._head * _HEAD_MULT))

    @property
    def required_blocks(self) -> int:
        """Consecutive speech blocks required to confirm an interruption."""
        return _BLOCKS_NORMAL if self.reliable else _BLOCKS_NOISY

    @property
    def last_similarity(self) -> float:
        """Normalized similarity of last evaluated block to recent playback history (0.0 to 1.0)."""
        return self._last_sim

    def reset_echo_state(self) -> None:
        """Clear playback history buffer while preserving learned room acoustic parameters."""
        self._hist.clear()
        self._last_sim = 0.0

    def record_speaker_reference(self, pcm, sr: int, level: float, when: float | None = None) -> None:
        """Record an outgoing speaker audio frame into recent playback history."""
        try:
            timestamp = time.monotonic() if when is None else when
            subband_vec = extract_subband_energies(pcm, sr)
            self._hist.append((timestamp, subband_vec, float(level)))

            cutoff_time = timestamp - _HISTORY_S
            if len(self._hist) > 8:
                self._hist = [entry for entry in self._hist if entry[0] >= cutoff_time]
        except Exception:
            pass

    def detect_user_speech(self, pcm, sr: int, level: float,
                           when: float | None = None) -> bool:
        """Evaluate incoming microphone buffer and determine if it represents genuine near-end speech."""
        try:
            if level < _MIN_LEVEL:
                if self._hist and max((entry[2] for entry in self._hist), default=0.0) > 0.15:
                    self.update_environmental_calibration(0.0)
                self._run = 0
                return False

            if not self._hist:
                return True

            eval_time = time.monotonic() if when is None else when
            mic_bands = extract_subband_energies(pcm, sr)
            total_mic_energy = float(np.sum(mic_bands))
            if total_mic_energy <= 1e-9:
                return False

            # Project microphone subband vector onto historical output vectors
            best_residual_ratio, best_ref_level = self.calculate_optimal_echo_projection(
                mic_bands, total_mic_energy, eval_time
            )
            self._last_sim = 1.0 - best_residual_ratio

            if best_ref_level <= 0.0:
                return True

            is_warming = len(self._residuals) < _WARMUP
            # During warmup, strong unprojected energy (>= 0.50) is genuine speech, not echo
            if is_warming and best_residual_ratio >= 0.50:
                is_speech = True
            else:
                is_speech = best_residual_ratio >= self.threshold

            if is_speech:
                self._run += 1
                if self._run > _RELEARN_RUN:
                    self._residuals.clear()
                    self._run = 0
                    return False
                return True

            self._run = 0
            self.update_environmental_calibration(best_residual_ratio)

            if is_warming:
                return False

            if best_residual_ratio <= self._floor * 1.15 and best_ref_level > 0.05:
                observed_gain = level / max(best_ref_level, 1e-6)
                self._gain += (min(observed_gain, 3.0) - self._gain) * 0.08
                self._seen = min(self._seen + 1, 999)

            return False
        except Exception:
            return False

    def calculate_optimal_echo_projection(self, mic_bands: np.ndarray, total_energy: float, eval_time: float) -> tuple[float, float]:
        """Find the playback frame that best cancels the microphone input via orthogonal projection."""
        min_residual_ratio = 1.0
        matched_level = 0.0

        for ts, ref_bands, ref_level in self._hist:
            if ts > eval_time or (eval_time - ts) > _HISTORY_S:
                continue

            ref_norm_sq = float(np.dot(ref_bands, ref_bands))
            if ref_norm_sq < 1e-12:
                continue

            projection_scalar = max(0.0, float(np.dot(mic_bands, ref_bands)) / ref_norm_sq)
            residual_bands = np.maximum(mic_bands - projection_scalar * ref_bands, 0.0)
            residual_ratio = float(np.sum(residual_bands)) / total_energy

            if residual_ratio < min_residual_ratio:
                min_residual_ratio = residual_ratio
                matched_level = ref_level

        return min_residual_ratio, matched_level

    def update_environmental_calibration(self, residual_val: float) -> None:
        """Append observed echo residual and recalculate environment percentiles."""
        # Cap incoming residual at 0.60 so near-end speech never inflates the echo floor
        clamped = min(float(residual_val), 0.60)
        self._residuals.append(clamped)
        if len(self._residuals) > _FLOOR_WINDOW:
            del self._residuals[:-_FLOOR_WINDOW]
        if len(self._residuals) >= _WARMUP:
            self._floor = float(np.percentile(self._residuals, _FLOOR_Q))
            self._head = float(np.percentile(self._residuals, _HEAD_Q))

    # Backward-compatible method aliases
    note_output = record_speaker_reference
    is_user_speech = detect_user_speech
    reset = reset_echo_state


# Functional alias for spectral band energy projection
band_energies = extract_subband_energies

__all__ = [
    "EchoGuard",
    "extract_subband_energies",
    "band_energies",
]
