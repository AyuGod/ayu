"""
Audio formatting, sample rate normalization, and stream conversions.

Provides utilities for reconciling audio streams across disparate capture and playback
endpoints (e.g. 16 kHz capture for real-time speech ingestion, 24 kHz high-fidelity playback),
resampling via linear interpolation, channel downmixing, and WAV container serialization.
"""
from __future__ import annotations

import io
import struct
from typing import Iterator, Union, Sequence
import wave
import numpy as np

MIC_RATE = 16_000
SPEAKER_RATE = 24_000
SAMPLE_WIDTH = 2
CHANNELS = 1

_FLOAT32_NORM = 32768.0
_INT16_MAX = 32767.0


def convert_pcm16_to_float32(pcm: bytes) -> np.ndarray:
    """Convert raw 16-bit signed integer PCM byte stream to normalized float32 array in [-1.0, 1.0]."""
    if not pcm:
        return np.empty(0, dtype=np.float32)

    byte_count = len(pcm) - (len(pcm) % SAMPLE_WIDTH)
    if byte_count == 0:
        return np.empty(0, dtype=np.float32)

    raw_samples = np.frombuffer(pcm[:byte_count], dtype="<i2")
    return raw_samples.astype(np.float32) * (1.0 / _FLOAT32_NORM)


def convert_float32_to_pcm16(samples: Union[np.ndarray, Sequence[float]]) -> bytes:
    """Convert normalized float samples in range [-1.0, 1.0] to 16-bit signed little-endian PCM bytes."""
    data = np.asarray(samples, dtype=np.float32)
    if data.size == 0:
        return b""
    clamped = np.clip(data, -1.0, 1.0)
    int_samples = (clamped * _INT16_MAX).astype("<i2")
    return int_samples.tobytes()


def resample_pcm_audio(pcm: bytes, source_rate: int, target_rate: int) -> bytes:
    """Resample 16-bit PCM bytes between arbitrary sampling rates using linear interpolation."""
    if not pcm or source_rate == target_rate:
        return pcm

    audio_signal = convert_pcm16_to_float32(pcm)
    sample_count = audio_signal.size
    if sample_count == 0:
        return b""

    target_count = int(round(sample_count * (float(target_rate) / float(source_rate))))
    if target_count <= 0:
        return b""

    source_timeline = np.arange(sample_count, dtype=np.float64)
    target_timeline = np.linspace(0.0, float(sample_count), num=target_count, endpoint=False, dtype=np.float64)
    resampled_signal = np.interp(target_timeline, source_timeline, audio_signal)
    return convert_float32_to_pcm16(resampled_signal)


def downmix_audio_to_mono(pcm: bytes, channels: int) -> bytes:
    """Downmix multi-channel interleaved 16-bit PCM to single-channel mono."""
    if channels <= 1 or not pcm:
        return pcm

    audio_signal = convert_pcm16_to_float32(pcm)
    aligned_length = (audio_signal.size // channels) * channels
    if aligned_length == 0:
        return b""

    multi_channel_matrix = audio_signal[:aligned_length].reshape(-1, channels)
    mono_signal = np.mean(multi_channel_matrix, axis=1)
    return convert_float32_to_pcm16(mono_signal)


def decode_nonstandard_bitdepth(raw_data: bytes, bit_width: int) -> bytes:
    """Convert 8-bit unsigned, 24-bit packed, or 32-bit signed PCM to standard 16-bit PCM."""
    if bit_width == 1:
        signal = (np.frombuffer(raw_data, dtype=np.uint8).astype(np.float32) - 128.0) * (1.0 / 128.0)
        return convert_float32_to_pcm16(signal)

    if bit_width == 3:
        raw_bytes = np.frombuffer(raw_data, dtype=np.uint8)
        complete_samples = (raw_bytes.size // 3) * 3
        if complete_samples == 0:
            return b""
        triplets = raw_bytes[:complete_samples].reshape(-1, 3).astype(np.int32)
        integers = triplets[:, 0] | (triplets[:, 1] << 8) | (triplets[:, 2] << 16)
        integers = np.where(integers & 0x800000, integers - 0x1000000, integers)
        signal = integers.astype(np.float32) * (1.0 / 8388608.0)
        return convert_float32_to_pcm16(signal)

    if bit_width == 4:
        raw_int32 = np.frombuffer(raw_data, dtype="<i4")
        signal = raw_int32.astype(np.float32) * (1.0 / 2147483648.0)
        return convert_float32_to_pcm16(signal)

    return raw_data


def salvage_riff_payload(data: bytes, want_rate: int) -> bytes:
    """Recover audio payload from damaged or truncated RIFF streams."""
    data_marker = data.find(b"data")
    if data_marker < 0 or len(data) < 28:
        return b""

    sample_rate = want_rate
    channels = 1
    fmt_marker = data.find(b"fmt ")
    if fmt_marker >= 0 and fmt_marker + 16 <= len(data):
        try:
            channels = struct.unpack_from("<H", data, fmt_marker + 10)[0]
            sample_rate = struct.unpack_from("<I", data, fmt_marker + 12)[0]
        except struct.error:
            pass

    payload = data[data_marker + 8:]
    mono_payload = downmix_audio_to_mono(payload, channels)
    return resample_pcm_audio(mono_payload, sample_rate, want_rate)


def extract_pcm_from_wav(data: bytes, want_rate: int = SPEAKER_RATE) -> bytes:
    """Parse RIFF WAV binary container into mono 16-bit PCM at the desired sample rate."""
    if not data:
        return b""

    try:
        with wave.open(io.BytesIO(data), "rb") as wav_file:
            channels = wav_file.getnchannels()
            sample_width = wav_file.getsampwidth()
            source_rate = wav_file.getframerate()
            raw_frames = wav_file.readframes(wav_file.getnframes())
    except Exception:
        return salvage_riff_payload(data, want_rate)

    if sample_width != SAMPLE_WIDTH:
        raw_frames = decode_nonstandard_bitdepth(raw_frames, sample_width)

    mono_frames = downmix_audio_to_mono(raw_frames, channels)
    return resample_pcm_audio(mono_frames, source_rate, want_rate)


def chunk_pcm_stream(pcm: bytes, ms: int = 50, rate: int = SPEAKER_RATE) -> Iterator[bytes]:
    """Partition a continuous 16-bit PCM stream into time-bounded chunk buffers."""
    bytes_per_millisecond = (rate * SAMPLE_WIDTH) / 1000.0
    chunk_byte_size = max(SAMPLE_WIDTH, int(bytes_per_millisecond * ms))
    chunk_byte_size -= chunk_byte_size % SAMPLE_WIDTH

    for offset in range(0, len(pcm), chunk_byte_size):
        slice_buffer = pcm[offset : offset + chunk_byte_size]
        if slice_buffer:
            yield slice_buffer


def package_pcm_into_wav(pcm: bytes, rate: int = MIC_RATE, channels: int = CHANNELS) -> bytes:
    """Serialize raw 16-bit PCM samples into an in-memory RIFF/WAV binary stream."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav_writer:
        wav_writer.setnchannels(channels)
        wav_writer.setsampwidth(SAMPLE_WIDTH)
        wav_writer.setframerate(rate)
        wav_writer.writeframes(pcm)
    return buffer.getvalue()


def calculate_pcm_duration_seconds(pcm: bytes, rate: int = MIC_RATE) -> float:
    """Calculate playback duration in seconds for given PCM byte buffer."""
    if not rate:
        return 0.0
    bytes_per_second = rate * SAMPLE_WIDTH * CHANNELS
    return len(pcm) / float(bytes_per_second)


__all__ = [
    "convert_pcm16_to_float32",
    "convert_float32_to_pcm16",
    "resample_pcm_audio",
    "downmix_audio_to_mono",
    "decode_nonstandard_bitdepth",
    "salvage_riff_payload",
    "extract_pcm_from_wav",
    "chunk_pcm_stream",
    "package_pcm_into_wav",
    "calculate_pcm_duration_seconds",
    "MIC_RATE",
    "SPEAKER_RATE",
    "CHANNELS",
    "SAMPLE_WIDTH",
]
