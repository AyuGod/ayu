"""
Phonetic Viseme Extraction and Multimodal Lip-Synchronization.

Maps natural language text sequences to facial visemes and blends them with
real-time spectral audio formant metrics. Provides language-agnostic orthographic
normalization (Latin base decomposition, Greek and Cyrillic transliteration),
coarticulation duration weighting, and adaptive speech rate tracking.
"""
from __future__ import annotations

import collections
import unicodedata
from typing import Deque, Iterator, List, Optional, Set, Tuple

# Viseme facial shape coordinates: (mouth_openness [0.0..1.0], mouth_width [-1.0..+1.0], lip_closure [0.0..1.0])
VISEMES: dict[str, tuple[float, float, float]] = {
    "REST": (0.00, 0.00, 0.00),
    "AA": (0.92, -0.05, 0.00),
    "E":  (0.52, 0.42, 0.00),
    "I":  (0.20, 0.62, 0.00),
    "O":  (0.55, -0.52, 0.00),
    "U":  (0.26, -0.74, 0.00),
    "MBP": (0.00, 0.00, 1.00),
    "FV": (0.10, 0.22, 0.55),
    "S":  (0.16, 0.42, 0.00),
    "L":  (0.36, 0.18, 0.00),
    "TD": (0.28, 0.12, 0.00),
    "K":  (0.30, -0.04, 0.00),
    "R":  (0.28, -0.16, 0.00),
}

_DUR: dict[str, float] = {
    "REST": 1.0, "AA": 1.15, "E": 1.05, "I": 1.0, "O": 1.1, "U": 1.05,
    "MBP": 0.5, "FV": 0.8, "S": 0.9, "L": 0.65, "TD": 0.5, "K": 0.55,
    "R": 0.55,
}

_LETTER_MAP: dict[str, str] = {
    "a": "AA", "e": "E", "i": "I", "y": "I", "o": "O", "u": "U", "w": "U",
    "b": "MBP", "p": "MBP", "m": "MBP", "f": "FV", "v": "FV",
    "s": "S", "z": "S", "c": "S", "j": "S", "x": "S",
    "l": "L", "t": "TD", "d": "TD", "n": "TD",
    "k": "K", "g": "K", "h": "K", "q": "K", "r": "R",
}

_SPECIAL_CHAR_MAP: dict[str, str] = {
    "ı": "i", "ø": "o", "đ": "d", "ħ": "h", "ŀ": "l", "ŧ": "t",
    "ß": "s", "æ": "a", "œ": "o", "þ": "t", "ð": "d", "ŋ": "n", "ł": "l",
    # Cyrillic alphabet transliteration
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "j", "з": "z", "и": "i", "й": "i", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "s", "ч": "s", "ш": "s", "щ": "s", "ъ": "",
    "ы": "i", "ь": "", "э": "e", "ю": "u", "я": "a", "і": "i", "ї": "i",
    "є": "e", "ґ": "g", "ў": "u",
    # Greek alphabet transliteration
    "α": "a", "β": "v", "γ": "g", "δ": "d", "ε": "e", "ζ": "z", "η": "i",
    "θ": "t", "ι": "i", "κ": "k", "λ": "l", "μ": "m", "ν": "n", "ξ": "s",
    "ο": "o", "π": "p", "ρ": "r", "σ": "s", "ς": "s", "τ": "t", "υ": "i",
    "φ": "f", "χ": "h", "ψ": "s", "ω": "o",
    # Devanagari (Hindi, Sanskrit, Marathi) transliteration
    "अ": "a", "आ": "a", "इ": "i", "ई": "i", "उ": "u", "ऊ": "u", "ऋ": "r", "ॠ": "r", "ऌ": "l", "ॡ": "l",
    "ए": "e", "ऐ": "e", "ओ": "o", "औ": "o", "ॲ": "a", "ऑ": "o",
    "ा": "a", "ि": "i", "ी": "i", "ु": "u", "ू": "u", "ृ": "r", "ॄ": "r", "ॢ": "l", "ॣ": "l",
    "े": "e", "ै": "e", "ो": "o", "ौ": "o", "ॅ": "e", "ॉ": "o",
    "ं": "m", "ँ": "m", "ः": "h", "्": "", "़": "", "ऽ": "a",
    "क": "k", "ख": "k", "ग": "g", "घ": "g", "ङ": "n",
    "च": "c", "छ": "c", "ज": "j", "झ": "j", "ञ": "n",
    "ट": "t", "ठ": "t", "ड": "d", "ढ": "d", "ण": "n",
    "त": "t", "थ": "t", "द": "d", "ध": "d", "न": "n",
    "प": "p", "फ": "f", "ब": "b", "भ": "b", "म": "m",
    "य": "y", "र": "r", "ल": "l", "ळ": "l", "व": "v",
    "श": "s", "ष": "s", "स": "s", "ह": "h",
    "क़": "k", "ख़": "k", "ग़": "g", "ज़": "z", "ड़": "d", "ढ़": "d", "फ़": "f", "य़": "y",
}

_DIGRAPHS: dict[str, str] = {
    "sh": "S", "ch": "S", "ts": "S", "th": "TD", "ck": "K", "ng": "K",
    "gh": "K", "ph": "FV", "oo": "U", "ou": "O", "ow": "O", "wh": "U",
    "ee": "I", "ea": "I", "ie": "I", "qu": "K",
}

_PAUSE_CHARS: Set[str] = {".", ",", ";", ":", "!", "?", "…", "\n"}
_MIN_COVERAGE: float = 0.55


def normalize_to_latin(text: str) -> str:
    """Normalize input character or text to base Latin phonetic equivalent."""
    if not text:
        return ""
    result = []
    for char in text:
        lowered = char.lower()
        if "a" <= lowered <= "z":
            result.append(lowered)
        elif lowered in _SPECIAL_CHAR_MAP:
            result.append(_SPECIAL_CHAR_MAP[lowered])
        else:
            normalized = unicodedata.normalize("NFD", lowered)
            stripped = "".join(ch for ch in normalized if not unicodedata.combining(ch))
            if stripped and "a" <= stripped[0] <= "z":
                result.append(stripped[0])
    return "".join(result)


def calculate_phonetic_coverage(text: str) -> float:
    """Calculate phonetic conversion ratio across alphabetical characters in text."""
    alpha_chars = [ch for ch in (text or "") if ch.isalpha()]
    if not alpha_chars:
        return 0.0
    convertible_count = sum(1 for ch in alpha_chars if normalize_to_latin(ch))
    return float(convertible_count) / float(len(alpha_chars))


def convert_text_to_visemes(text: str) -> list[tuple[str, float]]:
    """Convert input text string into a sequence of (viseme_code, duration_weight)."""
    raw_str = (text or "").lower()
    if calculate_phonetic_coverage(raw_str) < _MIN_COVERAGE:
        return []

    result_sequence: list[tuple[str, float]] = []
    text_len = len(raw_str)
    cursor = 0

    while cursor < text_len:
        curr_char = raw_str[cursor]

        if curr_char in _PAUSE_CHARS:
            result_sequence.append(("REST", 1.4))
            cursor += 1
            continue

        if curr_char.isspace():
            if result_sequence and result_sequence[-1][0] != "REST":
                result_sequence.append((result_sequence[-1][0], 0.35))
            cursor += 1
            continue

        c1 = normalize_to_latin(curr_char)
        c2 = normalize_to_latin(raw_str[cursor + 1]) if (cursor + 1 < text_len) else ""
        digraph_candidate = c1 + c2

        if len(digraph_candidate) == 2 and digraph_candidate in _DIGRAPHS:
            viseme_tag = _DIGRAPHS[digraph_candidate]
            cursor += 2
        else:
            cursor += 1
            if not c1:
                continue
            viseme_tag = _LETTER_MAP.get(c1)
            if viseme_tag is None:
                continue

        if result_sequence and result_sequence[-1][0] == viseme_tag:
            continue

        result_sequence.append((viseme_tag, _DUR[viseme_tag]))

    return result_sequence


class VisemeStream:
    """Multimodal Lip-Synchronization Stream combining text phonemes with audio formants."""

    _MIN_STEP = 0.045
    _MAX_STEP = 0.105

    def __init__(self) -> None:
        self._q: collections.deque[tuple[str, float]] = collections.deque()
        self._cur: tuple[str, float] = ("REST", 1.0)
        self._carry: float = 0.0

    def reset_viseme_queue(self) -> None:
        """Clear phoneme backlog and reset active viseme state to rest."""
        self._q.clear()
        self._cur = ("REST", 1.0)
        self._carry = 0.0

    def pop_next_viseme(self, max_items: int = 1) -> list[tuple[str, float]]:
        """Pop up to max_items from the queue."""
        res = []
        for _ in range(max_items):
            if self._q:
                res.append(self._q.popleft())
            else:
                break
        return res or [("REST", 1.0)]

    def enqueue_text_visemes(self, text: str) -> None:
        """Parse transcript text and enqueue resulting phonetic viseme targets."""
        for viseme_item in convert_text_to_visemes(text):
            self._q.append(viseme_item)
        while len(self._q) > 600:
            self._q.popleft()

    @property
    def pending(self) -> int:
        """Number of pending visemes remaining in buffer queue."""
        return len(self._q)

    def calculate_adaptive_step_interval(self) -> float:
        backlog_ratio = min(1.0, float(len(self._q)) / 45.0)
        return self._MAX_STEP - (self._MAX_STEP - self._MIN_STEP) * backlog_ratio

    def generate_blended_frames(self, audio, hop: float):
        """Blend sequence of audio spectral metrics [(level, openness, width)] with queued visemes."""
        output_frames = []
        step_duration = max(1e-3, self.calculate_adaptive_step_interval() * self._cur[1])

        for level, a_open, a_wide in audio:
            if level <= 0.0:
                output_frames.append((0.0, 0.0, 0.0))
                continue

            self._carry += hop / step_duration
            while self._carry >= 1.0 and self._q:
                self._cur = self._q.popleft()
                self._carry -= 1.0
                step_duration = max(1e-3, self.calculate_adaptive_step_interval() * self._cur[1])

            if self._carry >= 1.0:
                self._carry = 1.0

            t_open, t_wide, closure = VISEMES.get(self._cur[0], VISEMES["REST"])
            if self._q or self._cur[0] != "REST":
                blended_openness = 0.72 * t_open + 0.28 * a_open
                blended_width = 0.78 * t_wide + 0.22 * a_wide
            else:
                blended_openness = a_open
                blended_width = a_wide
                closure = 0.0

            final_openness = blended_openness * (1.0 - closure)
            clamped_openness = max(0.0, min(1.0, final_openness))
            clamped_width = max(-1.0, min(1.0, blended_width))
            output_frames.append((level, clamped_openness, clamped_width))

        return output_frames


# ── Spectral Audio Formant Extraction ─────────────────────────────────────────
_LEVEL_FLOOR = 18.0
_LEVEL_FULL = 2600.0
_VIS_WIN = 1024
_VIS_HOP = 480


def calculate_pcm_loudness(samples) -> float:
    """Map a block of int16 PCM samples to a 0.0-1.0 loudness level."""
    try:
        import numpy as np
        x = np.asarray(samples, dtype=np.float32)
        if x.size == 0:
            return 0.0
        rms = float(np.sqrt(np.mean(x * x)))
    except Exception:
        return 0.0
    if rms <= _LEVEL_FLOOR:
        return 0.0
    return min(1.0, (rms - _LEVEL_FLOOR) / (_LEVEL_FULL - _LEVEL_FLOOR))


def extract_spectral_formant_visemes(samples, sr: int = 24000) -> list[tuple[float, float, float]]:
    """Slice a PCM block into (level, openness, width) frames, one per 20 ms."""
    try:
        import numpy as np
        x = np.asarray(samples, dtype=np.float32)
        if x.size < _VIS_WIN:
            return []
        win = np.hanning(_VIS_WIN).astype(np.float32)
        freqs = np.fft.rfftfreq(_VIS_WIN, 1.0 / sr)
        b_f1_lo = (freqs >= 150) & (freqs < 450)
        b_f1_hi = (freqs >= 450) & (freqs < 1100)
        b_f2_bk = (freqs >= 600) & (freqs < 1300)
        b_f2_fr = (freqs >= 1700) & (freqs < 3200)
        b_hiss = (freqs >= 3800) & (freqs < 8000)

        out = []
        for start in range(0, x.size, _VIS_HOP):
            level = calculate_pcm_loudness(x[start:start + _VIS_HOP])
            seg = x[start:start + _VIS_WIN]
            if seg.size < _VIS_WIN:
                seg = np.concatenate([seg, np.zeros(_VIS_WIN - seg.size, dtype=np.float32)])
            if level <= 0.0:
                out.append((0.0, 0.0, 0.0))
                continue
            mag = np.abs(np.fft.rfft((seg - seg.mean()) * win))
            f1l, f1h = float(mag[b_f1_lo].sum()), float(mag[b_f1_hi].sum())
            f2b, f2f = float(mag[b_f2_bk].sum()), float(mag[b_f2_fr].sum())
            hiss = float(mag[b_hiss].sum())

            openness = f1h / (f1l + f1h + 1e-6)
            width = (f2f - f2b) / (f2f + f2b + 1e-6)
            width *= (1.0 - openness) ** 0.8
            h = hiss / (f1l + f1h + f2b + f2f + hiss + 1e-6)
            openness *= 1.0 - 0.65 * min(1.0, h * 2.5)
            out.append((
                level,
                float(min(1.0, max(0.0, openness))),
                float(min(1.0, max(-1.0, width)))
            ))
        return out
    except Exception:
        return []


__all__ = [
    "VisemeStream",
    "normalize_to_latin",
    "calculate_phonetic_coverage",
    "convert_text_to_visemes",
    "calculate_pcm_loudness",
    "extract_spectral_formant_visemes",
    "VISEMES",
]
