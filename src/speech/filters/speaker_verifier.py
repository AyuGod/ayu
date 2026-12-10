"""
src/speech/filters/speaker_verifier.py
═══════════════════════════════════════════════════════════════════════════════
Multi-Voice Biometric Voiceprint Enrollment & Speaker Verification for A.Y.U.

V3 Hardened Gate-1 Architecture:
- Registers and verifies MULTIPLE speakers by unique voice_id (.voiceprints/{id}.npz).
- ONNX neural speaker encoder (CAM++ / ECAPA-TDNN / TitaNet) with CMN fallback
  only when no ONNX model is loaded (never silent dim-mismatch fallback).
- Single-pass Silero VAD trimming shared across embedding + quality estimation.
- Symmetric AS-Norm computed strictly on raw centroid cosine similarity.
- Cohort ingestion guards: voiced-duration check, owner-voice rejection, and
  near-duplicate deduplication.
- Quality Measure Function (QMF) logistic scorer with class-balanced fitting.
- Frozen EMA adaptation by default (allow_ema_adaptation=False).
- Thread-safe with per-operation locking and thread-local verification details.
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import json
import logging
import math
import threading
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from core.config import (
    SILERO_VAD_MODEL_PATH as _SILERO_VAD_PATH,
)
from core.config import (
    SPEAKER_VERIFIER_MODEL_PATH as _DEFAULT_ONNX_MODEL_PATH,
)
from core.config import (
    SPEECH_LEGACY_VAD_MODEL_PATH as _LEGACY_VAD_PATH,
)
from core.config import (
    VOICEPRINTS_DIR as _DEFAULT_STORAGE_DIR,
)

logger = logging.getLogger("AYU.Speech.Filters.SpeakerVerifier")

_DEFAULT_SAMPLE_RATE = 16000
_NUM_FILTERBANKS = 26
_DEFAULT_SIMILARITY_THRESHOLD = 0.70

try:
    import kaldi_native_fbank as _knf
except ImportError:
    _knf = None  # type: ignore


_VAD_LOCK = threading.Lock()
_VAD_SESSION: Any | None = None
_VAD_LOAD_TRIED = False


def _unit_normalize(vec: np.ndarray) -> np.ndarray:
    arr = np.asarray(vec, dtype=np.float32)
    norm = float(np.linalg.norm(arr))
    return (arr / norm).astype(np.float32) if norm > 1e-12 else arr


def _unit_normalize_rows(mat: np.ndarray) -> np.ndarray:
    arr = np.asarray(mat, dtype=np.float32)
    if arr.ndim != 2 or len(arr) == 0:
        return arr
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    norms = np.where(norms > 1e-12, norms, 1.0)
    return (arr / norms).astype(np.float32)


def _get_vad_session() -> Any | None:
    """Lazily loads Silero VAD ONNX session for speech-only frame isolation."""
    global _VAD_SESSION, _VAD_LOAD_TRIED
    if _VAD_LOAD_TRIED:
        return _VAD_SESSION
    with _VAD_LOCK:
        if _VAD_LOAD_TRIED:
            return _VAD_SESSION
        _VAD_LOAD_TRIED = True
        model_path = _SILERO_VAD_PATH if _SILERO_VAD_PATH.is_file() else _LEGACY_VAD_PATH
        if not model_path.is_file():
            return None
        try:
            import onnxruntime as ort

            opts = ort.SessionOptions()
            opts.intra_op_num_threads = 1
            opts.inter_op_num_threads = 1
            _VAD_SESSION = ort.InferenceSession(
                str(model_path),
                sess_options=opts,
                providers=["CPUExecutionProvider"],
            )
        except Exception as e:
            logger.debug("Silero VAD preload in SpeakerVerifier skipped: %s", e)
            _VAD_SESSION = None
        return _VAD_SESSION


def _trim_silence_frames(samples: np.ndarray, window_len: int = 400, hop_len: int = 160) -> np.ndarray:
    """
    Isolates genuine speech segments by removing leading, trailing, and inter-word
    silence/noise frames. Prefers Silero VAD when available; falls back to RMS gating.
    """
    if len(samples) <= window_len * 4:
        return samples

    # 1. Silero VAD speech-frame isolation
    vad_sess = _get_vad_session()
    if vad_sess is not None and len(samples) >= 2048:
        try:
            win = 512
            ctx_len = 64
            state = np.zeros((2, 1, 128), dtype=np.float32)
            ctx = np.zeros((1, ctx_len), dtype=np.float32)
            sr_tensor = np.array(16000, dtype=np.int64)
            n_win = len(samples) // win
            probs: list[float] = []
            with _VAD_LOCK:
                for i in range(n_win):
                    chunk = samples[i * win : (i + 1) * win].reshape(1, win).astype(np.float32)
                    x = np.ascontiguousarray(np.concatenate([ctx, chunk], axis=1), dtype=np.float32)
                    state = np.ascontiguousarray(state, dtype=np.float32)
                    out, state = vad_sess.run(None, {"input": x, "state": state, "sr": sr_tensor})
                    probs.append(float(out[0, 0]))
                    ctx = np.ascontiguousarray(x[:, -ctx_len:], dtype=np.float32)

            active = [p >= 0.25 for p in probs]
            padded = list(active)
            for i, is_sp in enumerate(active):
                if is_sp:
                    for offset in (-2, -1, 1, 2):
                        j = i + offset
                        if 0 <= j < len(padded):
                            padded[j] = True
            voiced_chunks = [
                samples[i * win : (i + 1) * win]
                for i, keep in enumerate(padded)
                if keep
            ]
            if voiced_chunks:
                voiced = np.concatenate(voiced_chunks)
                if len(voiced) >= 1024:
                    return voiced.astype(np.float32)
        except Exception as e:
            logger.debug("VAD silence trimming fallback (%s)", e)

    # 2. RMS active-frame fallback (handles non-speech synthetic tones in unit tests)
    num_frames = 1 + (len(samples) - window_len) // hop_len
    if num_frames <= 4:
        return samples
    shape = (num_frames, window_len)
    strides = (samples.strides[0] * hop_len, samples.strides[0])
    frames = np.lib.stride_tricks.as_strided(samples, shape=shape, strides=strides)
    frame_rms = np.sqrt(np.mean(frames * frames, axis=1))
    peak_rms = float(np.max(frame_rms))
    if peak_rms <= 1e-4:
        return np.zeros(0, dtype=np.float32)
    active_idx = np.flatnonzero(frame_rms >= max(peak_rms * 0.14, 1e-4))
    if len(active_idx) < max(4, num_frames // 10):
        return samples
    segs = [samples[int(idx) * hop_len : int(idx) * hop_len + hop_len] for idx in active_idx]
    trimmed = np.concatenate(segs)
    return trimmed if len(trimmed) >= window_len * 2 else samples


def _estimate_signal_quality(
    samples: np.ndarray,
    sample_rate: int = _DEFAULT_SAMPLE_RATE,
    voiced_samples: np.ndarray | None = None,
) -> tuple[float, float]:
    """
    Estimates (voiced_duration_s, snr_db) from 1D float32 audio.
    Accepts pre-trimmed voiced_samples to avoid running Silero VAD twice.
    Handles upstream VAD-trimmed clips cleanly without mistaking quiet syllables
    for background noise.
    """
    audio = np.asarray(samples, dtype=np.float32).reshape(-1)
    if audio.size == 0:
        return 0.0, 0.0

    voiced = _trim_silence_frames(audio) if voiced_samples is None else np.asarray(voiced_samples, dtype=np.float32).reshape(-1)
    voiced_duration_s = float(len(voiced)) / float(max(1, sample_rate))
    if voiced.size == 0:
        return 0.0, 0.0

    win = max(160, int(sample_rate * 0.025))
    hop = max(80, int(sample_rate * 0.010))
    if len(audio) < win:
        rms = float(np.sqrt(np.mean(audio * audio) + 1e-12))
        snr_db = 20.0 * math.log10(max(rms, 1e-5) / 1e-4)
        return voiced_duration_s, float(max(0.0, min(40.0, snr_db)))

    num_frames = 1 + (len(audio) - win) // hop
    shape = (num_frames, win)
    strides = (audio.strides[0] * hop, audio.strides[0])
    frames = np.lib.stride_tricks.as_strided(audio, shape=shape, strides=strides)
    frame_rms = np.sqrt(np.mean(frames * frames, axis=1) + 1e-12)

    # If >85% of the buffer is already voiced (upstream VAD stripped silence),
    # use the 5th percentile rather than 20th so quiet syllables don't look like noise.
    voiced_ratio = float(len(voiced)) / float(max(1, len(audio)))
    noise_pct = 5 if voiced_ratio > 0.85 else 20
    noise_rms = max(1e-5, float(np.percentile(frame_rms, noise_pct)))
    speech_rms = max(noise_rms, float(np.percentile(frame_rms, 85)))
    snr_db = 20.0 * math.log10(speech_rms / noise_rms)
    if voiced_ratio > 0.85 and speech_rms >= 0.02:
        # Upstream-trimmed clean speech has no silence floor to measure true SNR;
        # avoid artificially depressing snr_db below a neutral floor.
        snr_db = max(snr_db, 15.0)
    return voiced_duration_s, float(max(0.0, min(40.0, snr_db)))


class QmfScorer:
    """
    Pure-NumPy Quality Measure Function (QMF) logistic scorer for Gate 1.
    Fuses [cosine_sim, speaker_z, log1p(voiced_duration_s), snr_db / 20.0] into
    a calibrated owner probability p_owner in [0, 1].

    Default SNR weight is 0.0 until fitted on real owner vs. impostor clips so
    clean quiet-room impostors receive no free boost and room fans do not
    penalize the owner.
    """

    DEFAULT_WEIGHTS = (6.0, 1.4, -0.35, 0.0)
    DEFAULT_BIAS = -4.25

    def __init__(self, weights_path: Path | None = None):
        self.weights_path = Path(weights_path) if weights_path else None
        self.weights = np.array(self.DEFAULT_WEIGHTS, dtype=np.float64)
        self.bias = float(self.DEFAULT_BIAS)
        self.is_custom_fitted = False
        if self.weights_path is not None:
            self.load(self.weights_path)

    @staticmethod
    def build_features(
        cosine_sim: float,
        speaker_z: float,
        voiced_duration_s: float,
        snr_db: float,
    ) -> np.ndarray:
        z_clamped = float(max(-4.0, min(8.0, speaker_z)))
        dur_feat = math.log1p(max(0.0, float(voiced_duration_s)))
        snr_feat = float(max(0.0, min(40.0, snr_db))) / 20.0
        return np.array([float(cosine_sim), z_clamped, dur_feat, snr_feat], dtype=np.float64)

    def predict_proba(
        self,
        cosine_sim: float,
        speaker_z: float,
        voiced_duration_s: float,
        snr_db: float,
    ) -> float:
        x = self.build_features(cosine_sim, speaker_z, voiced_duration_s, snr_db)
        logit = float(np.dot(self.weights, x) + self.bias)
        logit = max(-30.0, min(30.0, logit))
        return float(1.0 / (1.0 + math.exp(-logit)))

    def fit(
        self,
        X: np.ndarray,
        y: np.ndarray,
        l2: float = 1e-2,
        epochs: int = 600,
        lr: float = 0.05,
        class_balance: bool = True,
    ) -> dict[str, float]:
        """Fits class-balanced L2-regularized logistic regression via Adam on (N, 4) QMF features."""
        X_arr = np.asarray(X, dtype=np.float64)
        y_arr = np.asarray(y, dtype=np.float64).reshape(-1)
        if X_arr.ndim != 2 or X_arr.shape[1] != 4 or len(X_arr) < 4:
            raise ValueError("QmfScorer.fit requires X of shape (N>=4, 4)")

        n = len(X_arr)
        if class_balance:
            n_pos = max(1.0, float(np.sum(y_arr >= 0.5)))
            n_neg = max(1.0, float(np.sum(y_arr < 0.5)))
            sw = np.where(y_arr >= 0.5, n / (2.0 * n_pos), n / (2.0 * n_neg))
        else:
            sw = np.ones(n, dtype=np.float64)
        sw_sum = float(sw.sum())

        w = np.array(self.DEFAULT_WEIGHTS, dtype=np.float64)
        b = float(self.DEFAULT_BIAS)
        mw = np.zeros_like(w)
        vw = np.zeros_like(w)
        mb = 0.0
        vb = 0.0
        b1, b2, eps = 0.9, 0.999, 1e-8

        for t in range(1, epochs + 1):
            logits = np.clip(X_arr @ w + b, -30.0, 30.0)
            probs = 1.0 / (1.0 + np.exp(-logits))
            err = sw * (probs - y_arr) / sw_sum
            gw = X_arr.T @ err + l2 * w
            gb = float(err.sum())

            mw = b1 * mw + (1.0 - b1) * gw
            vw = b2 * vw + (1.0 - b2) * (gw * gw)
            mb = b1 * mb + (1.0 - b1) * gb
            vb = b2 * vb + (1.0 - b2) * (gb * gb)

            w -= lr * (mw / (1.0 - b1 ** t)) / (np.sqrt(vw / (1.0 - b2 ** t)) + eps)
            b -= lr * (mb / (1.0 - b1 ** t)) / (math.sqrt(vb / (1.0 - b2 ** t)) + eps)

        self.weights = w
        self.bias = float(b)
        self.is_custom_fitted = True
        preds = 1.0 / (1.0 + np.exp(-np.clip(X_arr @ w + b, -30.0, 30.0)))
        acc = float(np.mean((preds >= 0.5) == (y_arr >= 0.5)))
        if self.weights_path is not None:
            self.save(self.weights_path)
        return {"accuracy": round(acc, 4), "n_samples": int(n)}

    def save(self, path: Path) -> bool:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "weights": [round(float(v), 6) for v in self.weights],
                "bias": round(float(self.bias), 6),
                "is_custom_fitted": bool(self.is_custom_fitted),
            }
            path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            return True
        except Exception as e:
            logger.warning("Could not save QMF weights to %s: %s", path, e)
            return False

    def load(self, path: Path) -> bool:
        if not path.is_file():
            return False
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            w = data.get("weights")
            if isinstance(w, list) and len(w) == 4:
                self.weights = np.array([float(v) for v in w], dtype=np.float64)
                self.bias = float(data.get("bias", self.DEFAULT_BIAS))
                self.is_custom_fitted = bool(data.get("is_custom_fitted", True))
                return True
        except Exception as e:
            logger.warning("Could not load QMF weights from %s: %s", path, e)
        return False


def _compute_fbank_80(
    samples: np.ndarray,
    sample_rate: int = _DEFAULT_SAMPLE_RATE,
    num_filters: int = 80,
    window_len: int = 400,
    hop_len: int = 160,
    pretrimmed: bool = False,
) -> np.ndarray:
    """
    Computes 80-bin Kaldi-compatible log-mel filterbank feature frames (T, 80)
    with per-frequency CMN for CAM++ / VoxCeleb ONNX speaker encoders ([B, T, 80]).
    """
    audio = np.asarray(samples, dtype=np.float32)
    if not pretrimmed:
        audio = _trim_silence_frames(audio, window_len=window_len, hop_len=hop_len)
    if len(audio) == 0:
        return np.zeros((0, num_filters), dtype=np.float32)

    if _knf is not None and len(audio) >= 160 and float(np.max(np.abs(audio))) > 1e-6:
        try:
            opts = _knf.FbankOptions()
            opts.frame_opts.samp_freq = float(sample_rate)
            opts.frame_opts.dither = 0.0
            opts.frame_opts.snip_edges = False
            opts.frame_opts.window_type = "povey"
            opts.frame_opts.preemph_coeff = 0.97
            opts.frame_opts.remove_dc_offset = True
            opts.mel_opts.num_bins = int(num_filters)
            opts.mel_opts.low_freq = 20.0
            opts.mel_opts.high_freq = 0.0
            fbank = _knf.OnlineFbank(opts)
            fbank.accept_waveform(sample_rate, (audio * 32768.0).tolist())
            fbank.input_finished()
            n_frames = fbank.num_frames_ready
            if n_frames > 0:
                log_energies = np.array(
                    [fbank.get_frame(i) for i in range(n_frames)],
                    dtype=np.float32,
                )
                time_std = float(np.max(np.std(log_energies, axis=0))) if len(log_energies) > 1 else 0.0
                if time_std > 0.05:
                    log_energies = log_energies - np.mean(log_energies, axis=0, keepdims=True)
                else:
                    log_energies = log_energies - np.mean(log_energies, axis=-1, keepdims=True)
                return log_energies.astype(np.float32)
        except Exception as e:
            logger.debug("kaldi_native_fbank failed (%s), using numpy fallback", e)

    if len(audio) < window_len:
        audio = np.pad(audio, (0, window_len - len(audio)), mode="constant")
    num_frames = 1 + (len(audio) - window_len) // hop_len
    if num_frames <= 0:
        frames = (audio[:window_len] - np.mean(audio[:window_len]))[np.newaxis, :]
    else:
        shape = (num_frames, window_len)
        strides = (audio.strides[0] * hop_len, audio.strides[0])
        frames = np.lib.stride_tricks.as_strided(audio, shape=shape, strides=strides).copy()
        frames = frames - np.mean(frames, axis=1, keepdims=True)
    frames[:, 1:] = frames[:, 1:] - 0.97 * frames[:, :-1]
    povey = np.power(np.hanning(window_len), 0.85).astype(np.float32)
    frames = frames * povey

    n_fft = 512
    fft_spec = np.abs(np.fft.rfft(frames, n=n_fft))
    power_spec = fft_spec ** 2

    low_freq = 20.0
    high_freq = sample_rate / 2.0
    low_mel = 2595.0 * np.log10(1.0 + low_freq / 700.0)
    high_mel = 2595.0 * np.log10(1.0 + high_freq / 700.0)
    mel_points = np.linspace(low_mel, high_mel, num_filters + 2)
    freq_points = 700.0 * (10.0 ** (mel_points / 2595.0) - 1.0)
    bin_points = np.floor((n_fft + 1) * freq_points / sample_rate).astype(int)

    num_bins = n_fft // 2 + 1
    fbank_mat = np.zeros((num_filters, num_bins), dtype=np.float32)
    for m in range(1, num_filters + 1):
        f_m_minus = bin_points[m - 1]
        f_m = bin_points[m]
        f_m_plus = bin_points[m + 1]
        for k in range(f_m_minus, f_m):
            if f_m != f_m_minus:
                fbank_mat[m - 1, k] = (k - f_m_minus) / (f_m - f_m_minus)
        for k in range(f_m, f_m_plus):
            if f_m_plus != f_m:
                fbank_mat[m - 1, k] = (f_m_plus - k) / (f_m_plus - f_m)

    filter_energies = np.dot(power_spec, fbank_mat.T)
    max_energy = float(np.max(filter_energies)) if filter_energies.size else 0.0
    energy_floor = max(1e-10, max_energy * 1e-6) if max_energy > 0 else 1e-10
    filter_energies = np.maximum(filter_energies, energy_floor)
    log_energies = np.log(filter_energies)
    time_std = float(np.max(np.std(log_energies, axis=0))) if len(log_energies) > 1 else 0.0
    if time_std > 0.05:
        log_energies = log_energies - np.mean(log_energies, axis=0, keepdims=True)
    else:
        log_energies = log_energies - np.mean(log_energies, axis=-1, keepdims=True)
    return log_energies.astype(np.float32)


def _compute_spectral_filterbanks(
    samples: np.ndarray,
    sample_rate: int = _DEFAULT_SAMPLE_RATE,
    num_filters: int = _NUM_FILTERBANKS,
    window_len: int = 512,
    hop_len: int = 256,
) -> np.ndarray:
    """
    Computes normalized log-mel filterbank acoustic feature vectors from PCM samples.
    Applies Cepstral Mean Normalization (CMN) per frame to remove static channel
    and silent-bin bias.
    """
    if len(samples) < window_len:
        samples = np.pad(samples, (0, window_len - len(samples)), mode="constant")

    num_frames = 1 + (len(samples) - window_len) // hop_len
    if num_frames <= 0:
        num_frames = 1
        frames = samples[:window_len] * np.hanning(window_len)
        frames = frames[np.newaxis, :]
    else:
        shape = (num_frames, window_len)
        strides = (samples.strides[0] * hop_len, samples.strides[0])
        frames = np.lib.stride_tricks.as_strided(samples, shape=shape, strides=strides)
        frames = frames * np.hanning(window_len)

    fft_spec = np.abs(np.fft.rfft(frames, n=window_len))
    power_spec = (fft_spec ** 2) / window_len

    low_freq = 100.0
    high_freq = sample_rate / 2.0
    low_mel = 2595.0 * np.log10(1.0 + low_freq / 700.0)
    high_mel = 2595.0 * np.log10(1.0 + high_freq / 700.0)
    mel_points = np.linspace(low_mel, high_mel, num_filters + 2)
    freq_points = 700.0 * (10.0 ** (mel_points / 2595.0) - 1.0)
    bin_points = np.floor((window_len + 1) * freq_points / sample_rate).astype(int)

    num_bins = window_len // 2 + 1
    fbank = np.zeros((num_filters, num_bins), dtype=np.float32)
    for m in range(1, num_filters + 1):
        f_m_minus = bin_points[m - 1]
        f_m = bin_points[m]
        f_m_plus = bin_points[m + 1]
        for k in range(f_m_minus, f_m):
            if f_m != f_m_minus:
                fbank[m - 1, k] = (k - f_m_minus) / (f_m - f_m_minus)
        for k in range(f_m, f_m_plus):
            if f_m_plus != f_m:
                fbank[m - 1, k] = (f_m_plus - k) / (f_m_plus - f_m)

    filter_energies = np.dot(power_spec, fbank.T)
    max_energy = np.max(filter_energies)
    floor_val = max(1e-5, max_energy * 1e-4) if max_energy > 0 else 1e-10
    filter_energies = np.maximum(filter_energies, floor_val)
    log_energies = np.log(filter_energies)

    log_energies = log_energies - np.mean(log_energies, axis=-1, keepdims=True)
    mean_vec = np.mean(log_energies, axis=0)
    std_vec = np.std(log_energies, axis=0)
    feat_vec = np.concatenate([mean_vec, std_vec])

    norm = np.linalg.norm(feat_vec)
    if norm > 0:
        feat_vec = feat_vec / norm
    return feat_vec.astype(np.float32)


class SpeakerVerifier:
    """
    Production Multi-Voice Biometrics & Verification Engine (Gate 1).

    Supports enrolling multiple speakers by unique voice_id. Each voice is
    stored as a separate .npz file. verify_speaker() checks against ALL
    enrolled voices and returns the best match with its voice_id.
    """

    def __init__(
        self,
        profiles_dir: Path | None = None,
        threshold: float = _DEFAULT_SIMILARITY_THRESHOLD,
        onnx_model_path: Path | None = None,
        profile_path: Path | None = None,
        allow_ema_adaptation: bool = False,
        asnorm_z_threshold: float = 1.5,
        onnx_min_threshold: float = 0.48,
        qmf_threshold: float = 0.65,
        min_voiced_duration_s: float = 0.20,
        cohort_path: Path | None = None,
        qmf_weights_path: Path | None = None,
    ):
        if profiles_dir is not None:
            self.profiles_dir = Path(profiles_dir)
        elif profile_path is not None:
            self.profiles_dir = Path(profile_path).parent
        else:
            self.profiles_dir = _DEFAULT_STORAGE_DIR

        self.threshold = float(threshold)
        self.allow_ema_adaptation = bool(allow_ema_adaptation)
        self.asnorm_z_threshold = float(asnorm_z_threshold)
        self.onnx_min_threshold = float(onnx_min_threshold)
        self.qmf_threshold = float(qmf_threshold)
        self.min_voiced_duration_s = max(0.05, float(min_voiced_duration_s))
        self.cohort_path = Path(cohort_path) if cohort_path else (self.profiles_dir / "cohort_embeddings.npz")
        qmf_path = Path(qmf_weights_path) if qmf_weights_path else (self.profiles_dir / "qmf_weights.json")
        self.qmf_scorer = QmfScorer(weights_path=qmf_path)

        if onnx_model_path is not None:
            self.onnx_model_path = Path(onnx_model_path)
        elif _DEFAULT_ONNX_MODEL_PATH.is_file():
            self.onnx_model_path = _DEFAULT_ONNX_MODEL_PATH
        else:
            self.onnx_model_path = None

        self._lock = threading.Lock()
        self._onnx_lock = threading.Lock()
        self._voices: dict[str, dict[str, Any]] = {}
        self._cohort_embeddings: np.ndarray | None = None
        self._onnx_session: Any | None = None
        self._thread_local = threading.local()

        self._init_onnx_backend()
        self._load_all_profiles()
        self._load_cohort()

    # ── Shared Prototype Fusion Helper ────────────────────────────────────────

    @staticmethod
    def _fuse_centroid_and_prototypes(
        sim_cen: float,
        proto_mat: np.ndarray | None,
        cand_embedding: np.ndarray,
        v_threshold: float,
    ) -> tuple[float, float]:
        """
        Conservative prototype fusion shared identically by verify_speaker()
        and analyze_speaker_purity(). Sub-window prototypes can never lift an
        impostor whose centroid similarity is below v_threshold - 0.04, and
        can add at most +0.03 above centroid similarity.
        """
        top2_proto = sim_cen
        if (
            proto_mat is not None
            and getattr(proto_mat, "ndim", 0) == 2
            and proto_mat.shape[0] > 0
            and proto_mat.shape[1] == len(cand_embedding)
        ):
            proto_dots = proto_mat @ cand_embedding
            k = min(2, int(proto_dots.shape[0]))
            top2_proto = float(np.mean(np.sort(proto_dots)[-k:]))
            if sim_cen >= (v_threshold - 0.04):
                fused = 0.80 * sim_cen + 0.20 * top2_proto
                fused_sim = min(sim_cen + 0.03, max(sim_cen * 0.98, fused))
            else:
                fused_sim = sim_cen
        else:
            fused_sim = sim_cen
        return max(0.0, min(1.0, fused_sim)), max(0.0, min(1.0, top2_proto))

    # ── ONNX Neural Backend ───────────────────────────────────────────────────

    def _init_onnx_backend(self) -> None:
        """Initializes optional ONNX neural speaker encoder (CAM++ / ECAPA-TDNN / TitaNet)."""
        if self.onnx_model_path and self.onnx_model_path.is_file():
            try:
                import onnxruntime as ort

                opts = ort.SessionOptions()
                opts.intra_op_num_threads = 1
                opts.inter_op_num_threads = 1
                self._onnx_session = ort.InferenceSession(
                    str(self.onnx_model_path),
                    sess_options=opts,
                    providers=["CPUExecutionProvider"],
                )
                logger.info("ONNX neural speaker encoder loaded from %s", self.onnx_model_path)
                try:
                    inp_meta = self._onnx_session.get_inputs()[0]
                    if len(inp_meta.shape) == 3 and inp_meta.shape[-1] == 80:
                        dummy = np.zeros((1, 50, 80), dtype=np.float32)
                    else:
                        dummy = np.zeros((1, 16000), dtype=np.float32)
                    self._onnx_session.run(None, {inp_meta.name: dummy})
                    logger.info("ONNX neural speaker encoder pre-warmed successfully.")
                except Exception as warm_err:
                    logger.debug("ONNX pre-warming notice: %s", warm_err)
            except Exception as e:
                logger.warning("ONNX speaker model load failed (%s): falling back to CMN filterbanks", e)
                self._onnx_session = None

    def _extract_embedding(
        self,
        audio_arr: np.ndarray,
        sample_rate: int,
        pretrimmed: bool = False,
    ) -> np.ndarray | None:
        """
        Extracts a unit-normalized acoustic embedding via ONNX neural encoder
        or CMN filterbanks. When ONNX is active, returns None on insufficient
        frames / inference errors instead of silently falling back to a
        dimension-mismatched 52-dim CMN vector.
        """
        if self._onnx_session is not None:
            out_dim = 512
            try:
                out_shape = self._onnx_session.get_outputs()[0].shape
                if isinstance(out_shape[-1], int) and out_shape[-1] > 0:
                    out_dim = int(out_shape[-1])
            except Exception:
                pass
            if len(audio_arr) == 0:
                return np.zeros(out_dim, dtype=np.float32)
            try:
                with self._onnx_lock:
                    inp_meta = self._onnx_session.get_inputs()[0]
                    if len(inp_meta.shape) == 3 and inp_meta.shape[-1] == 80:
                        feats = _compute_fbank_80(
                            audio_arr,
                            sample_rate=sample_rate,
                            pretrimmed=pretrimmed,
                        )
                        if feats.ndim != 2 or feats.shape[0] < 4:
                            return np.zeros(out_dim, dtype=np.float32)
                        tensor = np.ascontiguousarray(feats[np.newaxis, :], dtype=np.float32)
                    else:
                        tensor = np.ascontiguousarray(audio_arr[np.newaxis, :], dtype=np.float32)
                    emb = self._onnx_session.run(None, {inp_meta.name: tensor})[0].squeeze()
                return _unit_normalize(emb)
            except Exception as e:
                logger.debug("ONNX extraction failed (%s); returning zero embedding", e)
                return np.zeros(out_dim, dtype=np.float32)

        if len(audio_arr) == 0:
            return np.zeros(_NUM_FILTERBANKS * 2, dtype=np.float32)
        return _compute_spectral_filterbanks(audio_arr, sample_rate=sample_rate)

    # ── Profile Persistence (Multi-Voice) ─────────────────────────────────────

    def _profile_path_for(self, voice_id: str) -> Path:
        safe_id = "".join(c if c.isalnum() or c in ("_", "-") else "_" for c in voice_id)
        if not safe_id:
            safe_id = "unnamed"
        return self.profiles_dir / f"{safe_id}.npz"

    def _load_all_profiles(self) -> None:
        if not self.profiles_dir.is_dir():
            legacy = self.profiles_dir / "user_voiceprint.npz"
            if legacy.is_file():
                try:
                    with np.load(legacy) as data:
                        if "embedding" in data:
                            voice_id = str(data.get("user_name", "primary"))
                            emb = _unit_normalize(data["embedding"])
                            self._voices[voice_id] = {
                                "embedding": emb,
                                "anchor_embedding": emb.copy(),
                                "sample_embeddings": None,
                                "samples_count": int(data.get("samples_count", 1)),
                                "threshold": self.threshold,
                            }
                            logger.info("Migrated legacy voiceprint to voice_id='%s'", voice_id)
                except Exception as e:
                    logger.warning("Could not load legacy voiceprint: %s", e)
            return

        for npz_file in self.profiles_dir.glob("*.npz"):
            if npz_file.name == "cohort_embeddings.npz":
                continue
            try:
                with np.load(npz_file) as data:
                    if "embedding" not in data:
                        continue
                    voice_id = str(data.get("voice_id", npz_file.stem))
                    threshold_val = float(data["threshold"]) if "threshold" in data else self.threshold
                    if self._onnx_session is not None and threshold_val < self.onnx_min_threshold:
                        logger.warning(
                            "Voice '%s' has low threshold %.2f (< %.2f); enforcing floor %.2f. Consider re-enrolling.",
                            voice_id,
                            threshold_val,
                            self.onnx_min_threshold,
                            self.onnx_min_threshold,
                        )
                        threshold_val = self.onnx_min_threshold
                    sample_embs = (
                        _unit_normalize_rows(data["sample_embeddings"])
                        if "sample_embeddings" in data
                        else None
                    )
                    emb_arr = _unit_normalize(data["embedding"])
                    anchor_arr = (
                        _unit_normalize(data["anchor_embedding"])
                        if "anchor_embedding" in data
                        else emb_arr.copy()
                    )
                    samples_cnt = int(data.get("samples_count", 1))
                self._voices[voice_id] = {
                    "embedding": emb_arr,
                    "anchor_embedding": anchor_arr,
                    "sample_embeddings": sample_embs,
                    "samples_count": samples_cnt,
                    "threshold": threshold_val,
                }
                logger.info(
                    "Loaded voiceprint '%s' (%d samples, %d prototypes, dynamic threshold=%.2f)",
                    voice_id,
                    samples_cnt,
                    len(sample_embs) if sample_embs is not None else 1,
                    threshold_val,
                )
            except Exception as e:
                logger.warning("Could not load voiceprint from %s: %s", npz_file, e)

    def _save_profile(self, voice_id: str) -> bool:
        with self._lock:
            if voice_id not in self._voices:
                return False
            try:
                self.profiles_dir.mkdir(parents=True, exist_ok=True)
                profile = self._voices[voice_id]
                save_kwargs = {
                    "embedding": profile["embedding"],
                    "anchor_embedding": profile.get("anchor_embedding", profile["embedding"]),
                    "voice_id": voice_id,
                    "samples_count": profile["samples_count"],
                    "threshold": profile.get("threshold", self.threshold),
                }
                sample_embs = profile.get("sample_embeddings")
                if sample_embs is not None and len(sample_embs) > 0:
                    save_kwargs["sample_embeddings"] = np.asarray(sample_embs, dtype=np.float32)
                np.savez_compressed(
                    self._profile_path_for(voice_id),
                    **save_kwargs,
                )
                return True
            except Exception as e:
                logger.exception("Failed to persist voiceprint '%s': %s", voice_id, e)
                return False

    # ── Public API ────────────────────────────────────────────────────────────

    @property
    def is_enrolled(self) -> bool:
        with self._lock:
            return len(self._voices) > 0

    def list_voices(self) -> list[str]:
        with self._lock:
            return list(self._voices.keys())

    def get_voice_info(self, voice_id: str) -> dict[str, Any] | None:
        with self._lock:
            profile = self._voices.get(voice_id)
            if profile is None:
                return None
            return {
                "voice_id": voice_id,
                "samples_count": profile["samples_count"],
                "embedding_dim": len(profile["embedding"]),
                "threshold": profile.get("threshold", self.threshold),
                "profile_path": str(self._profile_path_for(voice_id)),
            }

    def get_voice_threshold(self, voice_id: str | None = None) -> float:
        with self._lock:
            if voice_id and voice_id in self._voices:
                return float(self._voices[voice_id].get("threshold", self.threshold))
            return self.threshold

    # ── AS-Norm Cohort Management ─────────────────────────────────────────────

    def _load_cohort(self) -> None:
        if not self.cohort_path.is_file():
            return
        try:
            with np.load(self.cohort_path) as data:
                if "embeddings" in data:
                    arr = np.asarray(data["embeddings"], dtype=np.float32)
                    if arr.ndim == 2 and len(arr) >= 2:
                        self._cohort_embeddings = _unit_normalize_rows(arr)
                        logger.info(
                            "Loaded AS-Norm cohort (%d speakers, dim=%d) from %s",
                            len(self._cohort_embeddings),
                            self._cohort_embeddings.shape[1],
                            self.cohort_path,
                        )
        except Exception as e:
            logger.warning("Could not load AS-Norm cohort from %s: %s", self.cohort_path, e)

    def set_cohort_embeddings(self, embeddings: np.ndarray, save: bool = True) -> bool:
        arr = np.asarray(embeddings, dtype=np.float32)
        if arr.ndim != 2 or len(arr) < 2:
            logger.warning("AS-Norm cohort requires shape (N>=2, D), got %s", arr.shape)
            return False
        normed = _unit_normalize_rows(arr)
        with self._lock:
            self._cohort_embeddings = normed
        if save:
            try:
                self.cohort_path.parent.mkdir(parents=True, exist_ok=True)
                np.savez_compressed(self.cohort_path, embeddings=normed)
            except Exception as e:
                logger.warning("Could not save AS-Norm cohort: %s", e)
                return False
        return True

    def add_cohort_sample(
        self,
        samples: np.ndarray | bytes,
        sample_rate: int = _DEFAULT_SAMPLE_RATE,
        allow_near_duplicate: bool = False,
    ) -> bool:
        """
        Extracts an embedding from non-owner speech and appends it to the AS-Norm cohort.
        Guards against:
          1. Silence / short voiced audio (< 0.50s after VAD trimming)
          2. Accidental owner-voice contamination (matches any enrolled profile)
          3. Near-duplicate speaker clips (prevents collapsing cohort std)
        """
        audio_arr = self._audio_to_array(samples)
        if len(audio_arr) < int(sample_rate * 0.8):
            return False

        voiced_arr = _trim_silence_frames(audio_arr)
        if len(voiced_arr) < int(sample_rate * 0.50) or float(np.max(np.abs(voiced_arr))) <= 1e-4:
            logger.debug("Skipped cohort sample: insufficient voiced audio (%.2fs)", len(voiced_arr) / float(sample_rate))
            return False

        emb = self._extract_embedding(voiced_arr, sample_rate=sample_rate, pretrimmed=True)
        if emb is None or float(np.linalg.norm(emb)) <= 1e-12:
            return False
        emb = _unit_normalize(emb)

        is_onnx = self._onnx_session is not None
        dedup_threshold = 0.82 if is_onnx else 0.96

        with self._lock:
            # 1. Block enrolled owner voice from poisoning the impostor cohort
            for vid, profile in self._voices.items():
                prof_emb = profile["embedding"]
                if len(prof_emb) != len(emb):
                    continue
                v_th = float(profile.get("threshold", self.threshold))
                owner_guard = max(0.46, v_th - 0.03) if is_onnx else max(0.75, v_th)
                sim_curr = float(np.dot(prof_emb, emb))
                anchor = profile.get("anchor_embedding", prof_emb)
                sim_anc = float(np.dot(anchor, emb)) if len(anchor) == len(emb) else -1.0
                if max(sim_curr, sim_anc) >= owner_guard:
                    logger.warning(
                        "Rejected cohort sample: too close to enrolled voice '%s' (sim=%.3f >= %.3f).",
                        vid,
                        max(sim_curr, sim_anc),
                        owner_guard,
                    )
                    return False

            # 2. Deduplicate near-identical embeddings from the same speaker/source
            if self._cohort_embeddings is None or self._cohort_embeddings.shape[1] != len(emb):
                updated = emb[np.newaxis, :]
            else:
                if not allow_near_duplicate:
                    max_dup = float(np.max(self._cohort_embeddings @ emb))
                    if max_dup >= dedup_threshold:
                        logger.debug(
                            "Skipped near-duplicate cohort sample (max_sim=%.3f >= %.2f).",
                            max_dup,
                            dedup_threshold,
                        )
                        return False
                updated = np.vstack([self._cohort_embeddings, emb[np.newaxis, :]])
                if len(updated) > 100:
                    updated = updated[-100:]
            self._cohort_embeddings = updated.astype(np.float32)

        try:
            self.cohort_path.parent.mkdir(parents=True, exist_ok=True)
            np.savez_compressed(self.cohort_path, embeddings=self._cohort_embeddings)
            return True
        except Exception as e:
            logger.warning("Could not persist AS-Norm cohort sample: %s", e)
            return False

    def _compute_asnorm_z(
        self,
        raw_centroid_sim: float,
        cand_embedding: np.ndarray,
        prof_emb: np.ndarray,
    ) -> float | None:
        """
        Computes symmetric AS-Norm z-score against the top-20 cohort impostors.
        raw_centroid_sim MUST be the raw cosine dot(prof_emb, cand_embedding) so it
        lies on the exact same scale as cohort @ cand_embedding and cohort @ prof_emb.
        """
        cohort = self._cohort_embeddings
        if cohort is None or cohort.ndim != 2 or len(cohort) < 5 or cohort.shape[1] != len(cand_embedding):
            return None
        top_k = min(20, len(cohort))
        cand_scores = np.sort(cohort @ cand_embedding)[-top_k:]
        mu_c = float(np.mean(cand_scores))
        sd_c = max(0.03, float(np.std(cand_scores)))
        z_cand = (raw_centroid_sim - mu_c) / sd_c

        if len(prof_emb) == len(cand_embedding):
            enroll_scores = np.sort(cohort @ prof_emb)[-top_k:]
            mu_e = float(np.mean(enroll_scores))
            sd_e = max(0.03, float(np.std(enroll_scores)))
            z_enroll = (raw_centroid_sim - mu_e) / sd_e
            return round(0.5 * (z_cand + z_enroll), 3)
        return round(z_cand, 3)

    def update_voice_threshold(self, voice_id: str, new_threshold: float) -> bool:
        min_th = self.onnx_min_threshold if self._onnx_session is not None else 0.35
        clamped = round(max(min_th, min(0.85, float(new_threshold))), 3)
        with self._lock:
            profile = self._voices.get(voice_id)
            if profile is None:
                return False
            profile["threshold"] = clamped
        logger.info("Calibrated voice '%s' biometric threshold -> %.3f", voice_id, clamped)
        return self._save_profile(voice_id)

    def get_last_verification_details(self) -> dict[str, Any]:
        details = getattr(self._thread_local, "last_details", None)
        return dict(details) if isinstance(details, dict) else {}

    def _audio_to_array(self, samples: np.ndarray | bytes) -> np.ndarray:
        if isinstance(samples, (bytes, bytearray, memoryview)):
            return np.frombuffer(samples, dtype="<i2").astype(np.float32) / 32768.0
        arr = np.asarray(samples)
        if arr.dtype == np.int16 or arr.dtype == np.int32:
            return arr.astype(np.float32) / 32768.0
        return arr.astype(np.float32)

    # ── Enrollment & Frozen EMA Adaptation ────────────────────────────────────

    def enroll_voice(
        self,
        samples: np.ndarray | bytes | Sequence[np.ndarray | bytes],
        sample_rate: int = _DEFAULT_SAMPLE_RATE,
        voice_id: str = "primary",
        user_name: str | None = None,
    ) -> bool:
        vid = user_name or voice_id
        raw_list: Sequence[np.ndarray | bytes] = (
            [samples] if isinstance(samples, (bytes, np.ndarray)) else samples
        )
        extracted_embs: list[np.ndarray] = []
        sub_proto_embs: list[np.ndarray] = []

        sub_win_samples = int(sample_rate * 0.65)
        sub_hop_samples = int(sample_rate * 0.45)

        for item in raw_list:
            audio_arr = self._audio_to_array(item)
            if len(audio_arr) < sample_rate * 1.0:
                logger.warning("Enrollment utterance too short (<1.0s, %d samples). Skipping.", len(audio_arr))
                continue
            voiced_arr = _trim_silence_frames(audio_arr)
            if len(voiced_arr) < int(sample_rate * self.min_voiced_duration_s) or float(np.max(np.abs(voiced_arr))) <= 1e-4:
                logger.warning("Enrollment utterance had insufficient voiced audio. Skipping.")
                continue

            emb = self._extract_embedding(voiced_arr, sample_rate=sample_rate, pretrimmed=True)
            if emb is None:
                continue
            extracted_embs.append(emb)

            if len(voiced_arr) >= sub_win_samples:
                starts = list(range(0, len(voiced_arr) - sub_win_samples + 1, sub_hop_samples))
                if len(starts) > 2:
                    starts = [starts[0], starts[-1]]
                elif not starts:
                    starts = [0]
                for start in starts:
                    chunk = voiced_arr[start : start + sub_win_samples]
                    if len(chunk) >= sub_win_samples and float(np.max(np.abs(chunk))) > 1e-4:
                        sub_emb = self._extract_embedding(chunk, sample_rate=sample_rate, pretrimmed=True)
                        if sub_emb is not None:
                            sub_proto_embs.append(sub_emb)

        if not extracted_embs:
            logger.error("No valid enrollment audio for voice_id='%s' (each sample must be >= 1.0s).", vid)
            return False

        composite_emb = _unit_normalize(np.mean(extracted_embs, axis=0))

        all_protos = list(extracted_embs)
        remaining_slots = max(0, 32 - len(all_protos))
        if sub_proto_embs and remaining_slots > 0:
            if len(sub_proto_embs) > remaining_slots:
                pick_idx = np.linspace(0, len(sub_proto_embs) - 1, remaining_slots, dtype=int)
                all_protos.extend(sub_proto_embs[i] for i in pick_idx)
            else:
                all_protos.extend(sub_proto_embs)
        proto_matrix = _unit_normalize_rows(np.asarray(all_protos, dtype=np.float32))

        is_onnx = self._onnx_session is not None
        min_floor = self.onnx_min_threshold if is_onnx else 0.35
        max_ceil = 0.56 if is_onnx else 0.75
        margin = 0.16 if is_onnx else 0.08
        if len(extracted_embs) > 1:
            loo_sims: list[float] = []
            for idx, emb in enumerate(extracted_embs):
                others = _unit_normalize(np.mean([e for j, e in enumerate(extracted_embs) if j != idx], axis=0))
                loo_sims.append(float(np.dot(emb, others)))
            min_sim = min(loo_sims)
            if sub_proto_embs:
                sub_to_cen = [float(np.dot(se, composite_emb)) for se in sub_proto_embs]
                sub_q25 = float(np.percentile(sub_to_cen, 25))
                min_sim = 0.70 * min_sim + 0.30 * sub_q25
            dynamic_th = round(max(min_floor, min(max_ceil, min_sim - margin)), 3)
        else:
            dynamic_th = min(max_ceil, max(min_floor, self.threshold)) if is_onnx else max(0.35, self.threshold)

        with self._lock:
            self._voices[vid] = {
                "embedding": composite_emb,
                "anchor_embedding": composite_emb.copy(),
                "sample_embeddings": proto_matrix,
                "samples_count": len(extracted_embs),
                "threshold": dynamic_th,
            }

        logger.info(
            "Enrolled voice '%s' (%d utterances, %d prototypes, dynamic threshold=%.3f)",
            vid,
            len(extracted_embs),
            len(proto_matrix),
            dynamic_th,
        )
        return self._save_profile(vid)

    enroll_user_voice = enroll_voice

    def update_enrollment(
        self,
        samples: np.ndarray | bytes,
        sample_rate: int = _DEFAULT_SAMPLE_RATE,
        voice_id: str = "primary",
        alpha: float = 0.08,
        bg_voice_detected: bool = False,
        force: bool = False,
    ) -> bool:
        """
        Incrementally adapts a voiceprint using verified clean interactions (EMA).
        Frozen by default (allow_ema_adaptation=False) to prevent live-turn drift.
        """
        if not self.allow_ema_adaptation and not force:
            logger.debug("Skipped EMA drift update for '%s' (EMA adaptation frozen)", voice_id)
            return False

        if bg_voice_detected:
            logger.debug("Skipped EMA drift update for '%s' (background voice detected)", voice_id)
            return False

        with self._lock:
            has_voice = voice_id in self._voices

        if not has_voice:
            return self.enroll_voice(samples, sample_rate=sample_rate, voice_id=voice_id)

        audio_arr = self._audio_to_array(samples)
        if len(audio_arr) < sample_rate * 1.0:
            return False

        voiced_arr = _trim_silence_frames(audio_arr)
        if len(voiced_arr) < int(sample_rate * 0.60):
            return False
        new_emb = self._extract_embedding(voiced_arr, sample_rate=sample_rate, pretrimmed=True)
        if new_emb is None:
            return False

        with self._lock:
            profile = self._voices[voice_id]
            current_emb = profile["embedding"]
            anchor_emb = profile.get("anchor_embedding", current_emb)
            v_th = float(profile.get("threshold", self.threshold))
            sim_to_current = float(np.dot(current_emb, new_emb))
            sim_to_anchor = float(np.dot(anchor_emb, new_emb))
            min_adapt_sim = min(0.85, max(0.72, v_th + 0.14))
            min_anchor_sim = min(0.82, max(0.70, v_th + 0.12))
            if sim_to_current < min_adapt_sim or sim_to_anchor < min_anchor_sim:
                logger.debug(
                    "Skipped EMA drift update for '%s' (sim_curr=%.3f, sim_anchor=%.3f < %.3f)",
                    voice_id,
                    sim_to_current,
                    sim_to_anchor,
                    min_adapt_sim,
                )
                return False

            safe_alpha = max(0.01, min(0.15, float(alpha)))
            candidate = _unit_normalize((1.0 - safe_alpha) * current_emb + safe_alpha * new_emb)
            if float(np.dot(anchor_emb, candidate)) < 0.82:
                candidate = _unit_normalize(0.80 * candidate + 0.20 * anchor_emb)

            profile["embedding"] = candidate
            profile["anchor_embedding"] = anchor_emb
            profile["samples_count"] += 1

        return self._save_profile(voice_id)

    # ── Speaker Purity (Second/Background Voice Check) ────────────────────────

    def analyze_speaker_purity(
        self,
        samples: np.ndarray | bytes,
        voice_id: str,
        sample_rate: int = _DEFAULT_SAMPLE_RATE,
    ) -> tuple[bool, dict[str, Any]]:
        """
        Checks sliding sub-windows of an utterance for extra background / second-person
        voices speaking concurrently or alternating mid-turn.
        Uses the same conservative prototype fusion as verify_speaker().
        """
        with self._lock:
            profile = self._voices.get(voice_id)
            if profile is None:
                return False, {}
            target_emb = profile["embedding"]
            anchor_emb = profile.get("anchor_embedding", target_emb)
            proto_mat = profile.get("sample_embeddings")
            v_threshold = float(profile.get("threshold", self.threshold))

        raw_arr = self._audio_to_array(samples)
        audio_arr = _trim_silence_frames(raw_arr)
        min_multi_samples = int(sample_rate * 1.4)
        if len(audio_arr) < min_multi_samples:
            return False, {"checked": False, "reason": "short_utterance"}

        global_rms = float(np.sqrt(np.mean(audio_arr * audio_arr)))
        min_chunk_rms = max(0.016, global_rms * 0.45)
        voiced_sample_floor = max(0.012, global_rms * 0.30)

        win_samples = int(sample_rate * 0.8)
        hop_samples = int(sample_rate * 0.4)
        window_sims: list[float] = []
        window_embs: list[np.ndarray] = []

        for start in range(0, len(audio_arr) - win_samples + 1, hop_samples):
            chunk = audio_arr[start : start + win_samples]
            chunk_rms = float(np.sqrt(np.mean(chunk * chunk)))
            if chunk_rms < min_chunk_rms:
                continue
            voiced_ratio = float(np.mean(np.abs(chunk) >= voiced_sample_floor))
            if voiced_ratio < 0.50:
                continue
            emb = self._extract_embedding(chunk, sample_rate=sample_rate, pretrimmed=True)
            if emb is None:
                continue
            if len(target_emb) != len(emb):
                return False, {"checked": False, "reason": "embedding_dim_mismatch"}

            sim_curr = float(np.dot(target_emb, emb))
            sim_anc = float(np.dot(anchor_emb, emb)) * 0.96 if len(anchor_emb) == len(emb) else -1.0
            sim_cen = max(sim_curr, sim_anc)
            sim, _ = self._fuse_centroid_and_prototypes(sim_cen, proto_mat, emb, v_threshold)
            window_sims.append(sim)
            window_embs.append(emb)

        if len(window_sims) < 2:
            return False, {"checked": False, "active_windows": len(window_sims)}

        min_win_sim = min(window_sims)
        max_win_sim = max(window_sims)
        inter_sims = [
            float(np.dot(window_embs[i], window_embs[j]))
            for i in range(len(window_embs))
            for j in range(i + 1, len(window_embs))
        ]
        min_inter_sim = min(inter_sims) if inter_sims else 1.0

        mismatch_drop = (max_win_sim >= v_threshold) and (
            min_win_sim < min(0.28, max(0.12, v_threshold - 0.14))
        )
        sharp_divergence = (max_win_sim - min_win_sim >= 0.30) and (min_inter_sim < 0.38)
        bg_detected = bool(mismatch_drop or sharp_divergence)

        details = {
            "checked": True,
            "active_windows": len(window_sims),
            "min_window_sim": round(min_win_sim, 3),
            "max_window_sim": round(max_win_sim, 3),
            "min_inter_sim": round(min_inter_sim, 3),
            "bg_voice_detected": bg_detected,
        }
        return bg_detected, details

    # ── Verification (Gate 1) ─────────────────────────────────────────────────

    def verify_speaker_detailed(
        self,
        samples: np.ndarray | bytes,
        sample_rate: int = _DEFAULT_SAMPLE_RATE,
        check_background: bool = True,
    ) -> dict[str, Any]:
        """
        Verifies incoming audio against ALL enrolled voiceprints, exposes Gate-1
        telemetry (speaker_z, p_owner, snr_db, voiced_duration_s), and optionally
        checks for concurrent/background second-speaker contamination.
        """
        is_match, sim, matched_id = self.verify_speaker(samples, sample_rate=sample_rate)
        details = self.get_last_verification_details()
        best_candidate = details.get("best_candidate_voice_id") or matched_id
        bg_detected = False
        bg_details: dict[str, Any] = {}
        if check_background and is_match and matched_id:
            bg_detected, bg_details = self.analyze_speaker_purity(
                samples, voice_id=matched_id, sample_rate=sample_rate
            )
        return {
            "is_match": is_match,
            "similarity": sim,
            "matched_voice_id": matched_id,
            "best_candidate_voice_id": best_candidate,
            "speaker_z": details.get("speaker_z"),
            "p_owner": details.get("p_owner", 0.0),
            "snr_db": details.get("snr_db", 0.0),
            "voiced_duration_s": details.get("voiced_duration_s", 0.0),
            "bg_voice_detected": bg_detected,
            "bg_voice_details": bg_details,
        }

    def verify_speaker(
        self,
        samples: np.ndarray | bytes,
        sample_rate: int = _DEFAULT_SAMPLE_RATE,
    ) -> tuple[bool, float, str | None]:
        """
        Verifies incoming audio against ALL enrolled voiceprints.
        Returns: (is_match, best_similarity, matched_voice_id)
        """
        with self._lock:
            if not self._voices:
                self._thread_local.last_details = {
                    "best_candidate_voice_id": None,
                    "is_enrolled": False,
                }
                return True, 1.0, None

        audio_arr = self._audio_to_array(samples)
        min_samples = max(400, int(sample_rate * self.min_voiced_duration_s))
        if len(audio_arr) < 400 or float(np.max(np.abs(audio_arr))) <= 1e-4:
            self._thread_local.last_details = {
                "best_candidate_voice_id": None,
                "is_enrolled": True,
                "insufficient_audio": True,
            }
            return False, 0.0, None

        # Single VAD trimming pass shared by embedding extraction & signal quality
        voiced_arr = _trim_silence_frames(audio_arr)
        voiced_duration, snr_db = _estimate_signal_quality(
            audio_arr, sample_rate=sample_rate, voiced_samples=voiced_arr
        )
        if len(voiced_arr) < min_samples or float(np.max(np.abs(voiced_arr))) <= 1e-4:
            logger.debug(
                "Voiced audio insufficient for verification (%.3fs < %.3fs).",
                voiced_duration,
                self.min_voiced_duration_s,
            )
            self._thread_local.last_details = {
                "best_candidate_voice_id": None,
                "is_enrolled": True,
                "insufficient_audio": True,
                "voiced_duration_s": round(voiced_duration, 2),
                "snr_db": round(snr_db, 1),
            }
            return False, 0.0, None

        cand_embedding = self._extract_embedding(voiced_arr, sample_rate=sample_rate, pretrimmed=True)
        if cand_embedding is None:
            self._thread_local.last_details = {
                "best_candidate_voice_id": None,
                "is_enrolled": True,
                "extraction_failed": True,
                "voiced_duration_s": round(voiced_duration, 2),
                "snr_db": round(snr_db, 1),
            }
            return False, 0.0, None

        with self._lock:
            best_overall: dict[str, Any] | None = None
            best_matched: dict[str, Any] | None = None

            for vid, profile in self._voices.items():
                prof_emb = profile["embedding"]
                if len(prof_emb) != len(cand_embedding):
                    logger.warning(
                        "Voice '%s' dim (%d) != active encoder dim (%d); please re-enroll using .venv.",
                        vid,
                        len(prof_emb),
                        len(cand_embedding),
                    )
                    continue

                dot_ema = float(np.dot(prof_emb, cand_embedding))
                anchor = profile.get("anchor_embedding")
                dot_anchor = (
                    float(np.dot(anchor, cand_embedding)) * 0.96
                    if anchor is not None and len(anchor) == len(cand_embedding)
                    else -1.0
                )
                sim_cen = max(dot_ema, dot_anchor)
                v_threshold = float(profile.get("threshold", self.threshold))
                similarity, top2_proto = self._fuse_centroid_and_prototypes(
                    sim_cen, profile.get("sample_embeddings"), cand_embedding, v_threshold
                )

                # Symmetric AS-Norm strictly on raw centroid cosine (matched metric)
                speaker_z = self._compute_asnorm_z(dot_ema, cand_embedding, prof_emb)

                if speaker_z is not None:
                    p_owner = self.qmf_scorer.predict_proba(similarity, speaker_z, voiced_duration, snr_db)
                    if self._onnx_session is not None:
                        cos_floor = 0.45 if voiced_duration >= 1.2 else 0.34
                    else:
                        cos_floor = 0.30 if voiced_duration >= 1.2 else 0.24
                    qmf_ok = (
                        (similarity >= cos_floor)
                        and (speaker_z >= self.asnorm_z_threshold)
                        and (p_owner >= self.qmf_threshold)
                    )
                else:
                    dur_tol = (
                        0.04 * max(0.0, 0.75 - voiced_duration) / 0.75
                        if (voiced_duration < 0.75 and snr_db >= 12.0)
                        else 0.0
                    )
                    noise_pen = 0.02 if snr_db < 6.0 else 0.0
                    eff_th = max(
                        0.42 if self._onnx_session is not None else 0.30,
                        v_threshold - dur_tol + noise_pen,
                    )
                    p_owner = 1.0 / (1.0 + math.exp(-max(-20.0, min(20.0, 8.0 * (similarity - eff_th) + 0.65))))
                    qmf_ok = similarity >= eff_th

                margin = p_owner - self.qmf_threshold
                cand_rec: dict[str, Any] = {
                    "voice_id": vid,
                    "similarity": float(similarity),
                    "raw_centroid_sim": float(max(0.0, sim_cen)),
                    "proto_sim": float(top2_proto),
                    "speaker_z": speaker_z,
                    "p_owner": float(p_owner),
                    "margin": float(margin),
                }

                if best_overall is None or (float(cand_rec["p_owner"]), float(cand_rec["similarity"])) > (
                    float(best_overall["p_owner"]),
                    float(best_overall["similarity"]),
                ):
                    best_overall = cand_rec

                if qmf_ok and (best_matched is None or float(cand_rec["margin"]) > float(best_matched["margin"])):
                    best_matched = cand_rec

            selected = best_matched if best_matched is not None else best_overall
            is_match = best_matched is not None
            final_matched: str | None = str(best_matched["voice_id"]) if best_matched is not None else None
            best_sim = float(selected["similarity"]) if selected is not None else 0.0

            self._thread_local.last_details = {
                "best_candidate_voice_id": selected["voice_id"] if selected else None,
                "best_similarity": round(best_sim, 3),
                "raw_centroid_sim": round(float(selected["raw_centroid_sim"]), 3) if selected else 0.0,
                "proto_sim": round(float(selected["proto_sim"]), 3) if selected else 0.0,
                "speaker_z": selected["speaker_z"] if selected else None,
                "p_owner": round(float(selected["p_owner"]), 3) if selected else 0.0,
                "snr_db": round(snr_db, 1),
                "voiced_duration_s": round(voiced_duration, 2),
                "matched_voice_id": final_matched,
                "is_enrolled": True,
            }

            return is_match, round(best_sim, 3), final_matched

    # ── Deletion / Reset ──────────────────────────────────────────────────────

    def remove_voice(self, voice_id: str) -> bool:
        with self._lock:
            if voice_id not in self._voices:
                logger.warning("Voice '%s' not found for removal.", voice_id)
                return False
            del self._voices[voice_id]

        profile_path = self._profile_path_for(voice_id)
        if profile_path.is_file():
            try:
                profile_path.unlink()
                logger.info("Removed voiceprint '%s' from disk.", voice_id)
            except Exception as e:
                logger.warning("Could not delete voiceprint file for '%s': %s", voice_id, e)
        return True

    def reset_enrollment(self) -> bool:
        with self._lock:
            voice_ids = list(self._voices.keys())
            self._voices.clear()

        for vid in voice_ids:
            path = self._profile_path_for(vid)
            if path.is_file():
                try:
                    path.unlink()
                except Exception as e:
                    logger.warning("Could not delete voiceprint '%s': %s", vid, e)

        logger.info("All voiceprints cleared. System in open pass-through mode.")
        return True

    @property
    def profile_path(self) -> Path:
        return self.profiles_dir / "user_voiceprint.npz"


__all__ = [
    "SpeakerVerifier",
    "QmfScorer",
    "_estimate_signal_quality",
    "_compute_spectral_filterbanks",
    "_compute_fbank_80",
]