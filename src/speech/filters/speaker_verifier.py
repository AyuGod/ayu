"""
src/speech/filters/speaker_verifier.py
═══════════════════════════════════════════════════════════════════════════════
Multi-Voice Biometric Voiceprint Enrollment & Speaker Verification for A.Y.U.

V2 Upgrade — Multi-Voice ID Architecture:
- Registers and verifies MULTIPLE speakers by unique voice_id.
- Each voice stored as an independent .npz profile in .voiceprints/{voice_id}.npz.
- verify_speaker() checks against ALL enrolled voices, returns best match + matched ID.
- ONNX neural speaker encoder hook (ECAPA-TDNN / TitaNet-Small) with CMN fallback.
- Adaptive EMA per-voice drift correction on verified interactions.
- Thread-safe with per-operation locking.
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import logging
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

    # 1. Silero VAD speech-frame isolation (eliminates long silence in fixed 2.5s-3s clips)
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
            # Pad +/- 2 windows (64ms) around detected speech for onset/offset consonants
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
        return samples
    active_idx = np.flatnonzero(frame_rms >= max(peak_rms * 0.14, 1e-4))
    if len(active_idx) < max(4, num_frames // 10):
        return samples
    # Concatenate active non-overlapping hop segments so middle silence gaps are dropped too
    segs = [samples[int(idx) * hop_len : int(idx) * hop_len + hop_len] for idx in active_idx]
    trimmed = np.concatenate(segs)
    return trimmed if len(trimmed) >= window_len * 2 else samples


def _compute_fbank_80(
    samples: np.ndarray,
    sample_rate: int = _DEFAULT_SAMPLE_RATE,
    num_filters: int = 80,
    window_len: int = 400,
    hop_len: int = 160,
) -> np.ndarray:
    """
    Computes 80-bin Kaldi-compatible log-mel filterbank feature frames (T, 80)
    with per-frequency CMN for CAM++ / VoxCeleb ONNX speaker encoders ([B, T, 80]).
    Uses kaldi_native_fbank when installed, with a pre-emphasized Povey fallback.
    """
    audio = np.asarray(samples, dtype=np.float32)
    audio = _trim_silence_frames(audio, window_len=window_len, hop_len=hop_len)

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
    # Pre-emphasis (0.97) + Povey window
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
    and silent-bin bias, providing strong cross-speaker discrimination.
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

    # Cepstral Mean Normalization (CMN) — eliminates silent-bin bias
    log_energies = log_energies - np.mean(log_energies, axis=-1, keepdims=True)

    mean_vec = np.mean(log_energies, axis=0)
    std_vec = np.std(log_energies, axis=0)
    feat_vec = np.concatenate([mean_vec, std_vec])

    norm = np.linalg.norm(feat_vec)
    if norm > 0:
        feat_vec = feat_vec / norm
    return feat_vec


class SpeakerVerifier:
    """
    Production Multi-Voice Biometrics & Verification Engine.

    Supports enrolling multiple speakers by unique voice_id. Each voice is
    stored as a separate .npz file. verify_speaker() checks against ALL
    enrolled voices and returns the best match with its voice_id.
    """

    def __init__(
        self,
        profiles_dir: Path | None = None,
        threshold: float = _DEFAULT_SIMILARITY_THRESHOLD,
        onnx_model_path: Path | None = None,
        # Legacy compat: accept profile_path and treat its parent as profiles_dir
        profile_path: Path | None = None,
    ):
        if profiles_dir is not None:
            self.profiles_dir = Path(profiles_dir)
        elif profile_path is not None:
            self.profiles_dir = Path(profile_path).parent
        else:
            self.profiles_dir = _DEFAULT_STORAGE_DIR

        self.threshold = float(threshold)
        if onnx_model_path is not None:
            self.onnx_model_path = Path(onnx_model_path)
        elif _DEFAULT_ONNX_MODEL_PATH.is_file():
            self.onnx_model_path = _DEFAULT_ONNX_MODEL_PATH
        else:
            self.onnx_model_path = None
        self._lock = threading.Lock()
        self._onnx_lock = threading.Lock()

        # voice_id -> {"embedding": np.ndarray, "samples_count": int}
        self._voices: dict[str, dict[str, Any]] = {}
        self._onnx_session: Any | None = None
        self._thread_local = threading.local()

        self._init_onnx_backend()
        self._load_all_profiles()

    # ── ONNX Neural Backend ───────────────────────────────────────────────────

    def _init_onnx_backend(self) -> None:
        """Initializes optional ONNX neural speaker encoder (ECAPA-TDNN / TitaNet-Small)."""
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
                # Pre-warm session to compile graph and eliminate first-turn cold start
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

    def _extract_embedding(self, audio_arr: np.ndarray, sample_rate: int) -> np.ndarray:
        """Extracts acoustic embedding via ONNX neural encoder or CMN filterbanks."""
        if self._onnx_session is not None:
            try:
                with self._onnx_lock:
                    inp_meta = self._onnx_session.get_inputs()[0]
                    if len(inp_meta.shape) == 3 and inp_meta.shape[-1] == 80:
                        feats = _compute_fbank_80(audio_arr, sample_rate=sample_rate)
                        if feats.ndim != 2 or feats.shape[0] < 4:
                            return _compute_spectral_filterbanks(audio_arr, sample_rate=sample_rate)
                        tensor = np.ascontiguousarray(feats[np.newaxis, :], dtype=np.float32)
                    else:
                        if len(audio_arr) == 0:
                            return _compute_spectral_filterbanks(audio_arr, sample_rate=sample_rate)
                        tensor = np.ascontiguousarray(audio_arr[np.newaxis, :], dtype=np.float32)
                    emb = self._onnx_session.run(None, {inp_meta.name: tensor})[0].squeeze()
                norm = np.linalg.norm(emb)
                return emb / norm if norm > 0 else emb
            except Exception as e:
                logger.debug("ONNX extraction failed (%s), using CMN filterbanks", e)
        return _compute_spectral_filterbanks(audio_arr, sample_rate=sample_rate)

    # ── Profile Persistence (Multi-Voice) ─────────────────────────────────────

    def _profile_path_for(self, voice_id: str) -> Path:
        """Returns the .npz storage path for a given voice_id."""
        safe_id = "".join(c if c.isalnum() or c in ("_", "-") else "_" for c in voice_id)
        if not safe_id:
            safe_id = "unnamed"
        return self.profiles_dir / f"{safe_id}.npz"

    def _load_all_profiles(self) -> None:
        """Loads all enrolled voiceprint profiles from disk."""
        if not self.profiles_dir.is_dir():
            # Legacy compat: check for old single-file format
            legacy = self.profiles_dir / "user_voiceprint.npz"
            if legacy.is_file():
                try:
                    data = np.load(legacy)
                    if "embedding" in data:
                        voice_id = str(data.get("user_name", "primary"))
                        self._voices[voice_id] = {
                            "embedding": data["embedding"],
                            "samples_count": int(data.get("samples_count", 1)),
                        }
                        logger.info("Migrated legacy voiceprint to voice_id='%s'", voice_id)
                except Exception as e:
                    logger.warning("Could not load legacy voiceprint: %s", e)
            return

        for npz_file in self.profiles_dir.glob("*.npz"):
            try:
                with np.load(npz_file) as data:
                    if "embedding" not in data:
                        continue
                    voice_id = str(data.get("voice_id", npz_file.stem))
                    threshold_val = float(data["threshold"]) if "threshold" in data else self.threshold
                    sample_embs = np.array(data["sample_embeddings"], dtype=np.float32) if "sample_embeddings" in data else None
                    emb_arr = np.array(data["embedding"], dtype=np.float32)
                    anchor_arr = np.array(data["anchor_embedding"], dtype=np.float32) if "anchor_embedding" in data else emb_arr.copy()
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
                    self._voices[voice_id]["samples_count"],
                    len(sample_embs) if sample_embs is not None else 1,
                    threshold_val,
                )
            except Exception as e:
                logger.warning("Could not load voiceprint from %s: %s", npz_file, e)

    def _save_profile(self, voice_id: str) -> bool:
        """Persists a single voice profile to disk."""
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
        """Returns True if at least one voice is enrolled."""
        with self._lock:
            return len(self._voices) > 0

    def list_voices(self) -> list[str]:
        """Returns all enrolled voice IDs."""
        with self._lock:
            return list(self._voices.keys())

    def get_voice_info(self, voice_id: str) -> dict[str, Any] | None:
        """Returns metadata for a specific enrolled voice."""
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
        """Returns the dynamic threshold for a specific enrolled voice, or global default."""
        with self._lock:
            if voice_id and voice_id in self._voices:
                return float(self._voices[voice_id].get("threshold", self.threshold))
            return self.threshold

    def update_voice_threshold(self, voice_id: str, new_threshold: float) -> bool:
        """Updates and persists the dynamic biometric threshold for a specific enrolled voice."""
        clamped = round(max(0.24, min(0.75, float(new_threshold))), 3)
        with self._lock:
            profile = self._voices.get(voice_id)
            if profile is None:
                return False
            profile["threshold"] = clamped
        logger.info("Calibrated voice '%s' biometric threshold -> %.3f", voice_id, clamped)
        return self._save_profile(voice_id)

    def get_last_verification_details(self) -> dict[str, Any]:
        """Returns thread-local metadata from the most recent verify_speaker call."""
        details = getattr(self._thread_local, "last_details", None)
        return dict(details) if isinstance(details, dict) else {}

    def _audio_to_array(self, samples: np.ndarray | bytes) -> np.ndarray:
        """Converts raw PCM bytes or ndarray to float32 audio array in [-1, 1] range.

        Handles three input paths consistently:
          - bytes/bytearray: little-endian int16 PCM → divide by 32768
          - np.int16 ndarray: live microphone chunks → divide by 32768
          - np.float32 ndarray: enrollment GUI audio (already normalised)
        """
        if isinstance(samples, (bytes, bytearray, memoryview)):
            return np.frombuffer(samples, dtype="<i2").astype(np.float32) / 32768.0
        arr = np.asarray(samples)
        if arr.dtype == np.int16 or arr.dtype == np.int32:
            return arr.astype(np.float32) / 32768.0
        return arr.astype(np.float32)

    def enroll_voice(
        self,
        samples: np.ndarray | bytes | Sequence[np.ndarray | bytes],
        sample_rate: int = _DEFAULT_SAMPLE_RATE,
        voice_id: str = "primary",
        # Legacy compat aliases
        user_name: str | None = None,
    ) -> bool:
        """
        Enrolls a voice from one or multiple audio utterances under a unique voice_id.

        Args:
            samples: Single audio array/bytes, or list of 3-5 utterances (recommended).
            sample_rate: Audio sampling rate (default 16000 Hz).
            voice_id: Unique identifier for this voice (e.g. "ayush", "mom", "roommate").
            user_name: Legacy alias for voice_id (backward compatibility).

        Returns:
            True if enrollment succeeded, False otherwise.
        """
        vid = user_name or voice_id  # Legacy compat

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
            emb = self._extract_embedding(audio_arr, sample_rate=sample_rate)
            extracted_embs.append(emb)

            # Also extract 0.65s voiced sub-window prototypes so short commands
            # (e.g. "Hello") match localized acoustic segments instead of only a
            # multi-sentence centroid.
            voiced_arr = _trim_silence_frames(audio_arr)
            if len(voiced_arr) >= sub_win_samples:
                starts = list(range(0, len(voiced_arr) - sub_win_samples + 1, sub_hop_samples))
                # Pick up to 2 well-spaced voiced slices per enrollment utterance
                if len(starts) > 2:
                    starts = [starts[0], starts[-1]]
                elif not starts:
                    starts = [0]
                for start in starts:
                    chunk = voiced_arr[start : start + sub_win_samples]
                    if len(chunk) >= sub_win_samples and float(np.max(np.abs(chunk))) > 1e-4:
                        sub_proto_embs.append(self._extract_embedding(chunk, sample_rate=sample_rate))

        if not extracted_embs:
            logger.error("No valid enrollment audio for voice_id='%s' (each sample must be >= 1.0s).", vid)
            return False

        # Average full-utterance embeddings and re-normalize to unit sphere
        mean_emb = np.mean(extracted_embs, axis=0)
        norm = np.linalg.norm(mean_emb)
        composite_emb = mean_emb / norm if norm > 0 else mean_emb

        # Build bounded multi-scale prototype bank (full clips + voiced sub-windows, max 32)
        all_protos = list(extracted_embs)
        remaining_slots = max(0, 32 - len(all_protos))
        if sub_proto_embs and remaining_slots > 0:
            if len(sub_proto_embs) > remaining_slots:
                pick_idx = np.linspace(0, len(sub_proto_embs) - 1, remaining_slots, dtype=int)
                all_protos.extend(sub_proto_embs[i] for i in pick_idx)
            else:
                all_protos.extend(sub_proto_embs)
        proto_matrix = np.asarray(all_protos, dtype=np.float32)

        # Dynamically compute self-similarity threshold from leave-one-out variance
        # (including short 0.65s sub-window variance so live short commands aren't
        # thresholded against long clean read prompts alone).
        is_onnx = self._onnx_session is not None
        min_floor = 0.37 if is_onnx else 0.20
        max_ceil = 0.46 if is_onnx else 0.75
        margin = 0.19 if is_onnx else 0.08
        if len(extracted_embs) > 1:
            loo_sims: list[float] = []
            for idx, emb in enumerate(extracted_embs):
                others = np.mean([e for j, e in enumerate(extracted_embs) if j != idx], axis=0)
                onorm = float(np.linalg.norm(others))
                if onorm > 0:
                    others = others / onorm
                loo_sims.append(float(np.dot(emb, others)))
            min_sim = min(loo_sims)
            if sub_proto_embs:
                sub_to_cen = [float(np.dot(se, composite_emb)) for se in sub_proto_embs]
                sub_q25 = float(np.percentile(sub_to_cen, 25))
                min_sim = 0.25 * min_sim + 0.75 * sub_q25
            dynamic_th = max(min_floor, min(max_ceil, min_sim - margin))
            dynamic_th = round(dynamic_th, 3)
        else:
            dynamic_th = min(0.46, max(0.42, self.threshold)) if is_onnx else self.threshold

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

    # Legacy aliases
    enroll_user_voice = enroll_voice

    def update_enrollment(
        self,
        samples: np.ndarray | bytes,
        sample_rate: int = _DEFAULT_SAMPLE_RATE,
        voice_id: str = "primary",
        alpha: float = 0.08,
        bg_voice_detected: bool = False,
    ) -> bool:
        """
        Incrementally adapts a voiceprint using verified clean interactions (EMA).
        Prevents voice drift while accounting for day-to-day vocal tract variations.
        """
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

        new_emb = self._extract_embedding(audio_arr, sample_rate=sample_rate)

        with self._lock:
            profile = self._voices[voice_id]
            current_emb = profile["embedding"]
            anchor_emb = profile.get("anchor_embedding", current_emb)
            v_th = float(profile.get("threshold", self.threshold))
            # Quality & drift guard: only adapt from clean, high-similarity speech
            # anchored tightly to the original enrollment voiceprint.
            sim_to_current = float(np.dot(current_emb, new_emb))
            sim_to_anchor = float(np.dot(anchor_emb, new_emb))
            min_adapt_sim = min(0.80, max(0.55, v_th + 0.12))
            min_anchor_sim = min(0.75, max(0.50, v_th + 0.08))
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
            updated = (1.0 - safe_alpha) * current_emb + safe_alpha * new_emb
            norm = np.linalg.norm(updated)
            candidate = updated / norm if norm > 0 else updated
            anchor_sim = float(np.dot(anchor_emb, candidate))
            if anchor_sim < 0.82:
                # Re-pull gently toward original enrolled anchor to prevent drift
                reanchored = 0.80 * candidate + 0.20 * anchor_emb
                rnorm = np.linalg.norm(reanchored)
                candidate = reanchored / rnorm if rnorm > 0 else candidate

            profile["embedding"] = candidate
            profile["anchor_embedding"] = anchor_emb
            profile["samples_count"] += 1

        return self._save_profile(voice_id)

    def analyze_speaker_purity(
        self,
        samples: np.ndarray | bytes,
        voice_id: str,
        sample_rate: int = _DEFAULT_SAMPLE_RATE,
    ) -> tuple[bool, dict[str, Any]]:
        """
        Checks sliding sub-windows of an utterance for extra background / second-person
        voices speaking concurrently or alternating mid-turn.

        Returns:
            (bg_voice_detected, details_dict)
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
            emb = self._extract_embedding(chunk, sample_rate=sample_rate)
            if len(target_emb) != len(emb):
                return False, {"checked": False, "reason": "embedding_dim_mismatch"}
            sim_curr = float(np.dot(target_emb, emb))
            sim_anc = (
                float(np.dot(anchor_emb, emb)) * 0.96
                if len(anchor_emb) == len(emb)
                else -1.0
            )
            sim_cen = max(sim_curr, sim_anc)
            if (
                proto_mat is not None
                and getattr(proto_mat, "ndim", 0) == 2
                and proto_mat.shape[0] > 0
                and proto_mat.shape[1] == len(emb)
            ):
                proto_dots = proto_mat @ emb
                k = min(2, int(proto_dots.shape[0]))
                top2_proto = float(np.mean(np.sort(proto_dots)[-k:]))
                sim_raw = max(sim_cen * 0.98, 0.35 * sim_cen + 0.65 * top2_proto)
            else:
                sim_raw = sim_cen
            sim = max(0.0, min(1.0, sim_raw))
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

        # A second/third person chimed in or overlapped if one segment matches clearly
        # while another voiced segment drops into non-owner territory or diverges sharply.
        mismatch_drop = (max_win_sim >= v_threshold) and (
            min_win_sim < min(0.24, max(0.10, v_threshold - 0.14))
        )
        sharp_divergence = (max_win_sim - min_win_sim >= 0.32) and (min_inter_sim < 0.36)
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

    def verify_speaker_detailed(
        self,
        samples: np.ndarray | bytes,
        sample_rate: int = _DEFAULT_SAMPLE_RATE,
        check_background: bool = True,
    ) -> dict[str, Any]:
        """
        Verifies incoming audio against ALL enrolled voiceprints and optionally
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

        Returns:
            (is_match, best_similarity, matched_voice_id)
            - is_match: True if best similarity exceeds threshold.
            - best_similarity: Cosine similarity to the best-matching voice.
            - matched_voice_id: ID of the matched voice, or None if no match.

        If no voices are enrolled, passes through as match with score=1.0.
        """
        # Fast check: bail early if no voices enrolled (lock-free read is safe
        # here because the worst case is a benign stale False on a concurrent
        # enroll, which the next call will pick up).
        with self._lock:
            if not self._voices:
                self._thread_local.last_details = {
                    "best_candidate_voice_id": None,
                    "is_enrolled": False,
                }
                return True, 1.0, None  # No enrollment: open pass-through

        # Heavy embedding extraction runs outside the lock to avoid blocking
        # enrollments and other verifications during ONNX/CMN inference.
        audio_arr = self._audio_to_array(samples)

        # Minimum audio length for acoustic frame extraction (400 samples = 25ms at 16kHz).
        # Any genuine vocal token (e.g. 'Hey', 'Hi') has at least 150-300ms (2400-4800 samples)
        # which CAM++ extracts cleanly.
        min_samples = 400
        if len(audio_arr) < min_samples:
            logger.debug(
                "Audio insufficient for speaker verification (%d samples < %d).",
                len(audio_arr), min_samples,
            )
            with self._lock:
                if not self._voices:
                    return True, 1.0, None
            self._thread_local.last_details = {
                "best_candidate_voice_id": None,
                "is_enrolled": True,
                "insufficient_audio": True,
            }
            # Voices enrolled: missing or empty audio CANNOT be verified as an authorized speaker
            return False, 0.0, None

        cand_embedding = self._extract_embedding(audio_arr, sample_rate=sample_rate)
        voiced_duration = len(_trim_silence_frames(audio_arr)) / float(max(1, sample_rate))

        # Only hold the lock for the lightweight comparison loop.
        with self._lock:
            best_similarity = -1.0
            best_centroid_sim = -1.0
            best_proto_sim = -1.0
            best_voice_id: str | None = None
            matched_voice_id: str | None = None
            best_margin = -999.0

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

                # Duration-adaptive Multi-Scale Prototype Bank fusion (top-2 similarity)
                proto_mat = profile.get("sample_embeddings")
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
                    proto_weight = 0.65 if voiced_duration < 1.2 else 0.45
                    fused = (1.0 - proto_weight) * sim_cen + proto_weight * top2_proto
                    fused_sim = max(sim_cen * 0.98, fused)
                else:
                    fused_sim = sim_cen

                similarity = max(0.0, min(1.0, fused_sim))
                v_threshold = float(profile.get("threshold", self.threshold))
                margin = similarity - v_threshold

                if similarity > best_similarity:
                    best_similarity = similarity
                    best_centroid_sim = sim_cen
                    best_proto_sim = top2_proto
                    best_voice_id = vid

                # Voice matches its own dynamically calibrated threshold
                if similarity >= v_threshold and margin > best_margin:
                    best_margin = margin
                    matched_voice_id = vid

            is_match = matched_voice_id is not None
            final_matched = matched_voice_id if is_match else None
            self._thread_local.last_details = {
                "best_candidate_voice_id": best_voice_id,
                "best_similarity": round(best_similarity, 3),
                "raw_centroid_sim": round(max(0.0, best_centroid_sim), 3),
                "proto_sim": round(max(0.0, best_proto_sim), 3),
                "voiced_duration_s": round(voiced_duration, 2),
                "matched_voice_id": final_matched,
                "is_enrolled": True,
            }

            return is_match, round(best_similarity, 3), final_matched

    def remove_voice(self, voice_id: str) -> bool:
        """Removes a specific enrolled voice by ID."""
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
        """Removes ALL enrolled voiceprints (returns to open pass-through mode)."""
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

    # Legacy compat: single-file profile_path property
    @property
    def profile_path(self) -> Path:
        return self.profiles_dir / "user_voiceprint.npz"


__all__ = ["SpeakerVerifier", "_compute_spectral_filterbanks", "_compute_fbank_80"]
