"""
src/speech/tone/profiles.py
═══════════════════════════════════════════════════════════════════════════════
Canonical vocal tone presets & prosody profiles for A.Y.U.'s Live voice.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from typing import Dict


class TonePreset(str, enum.Enum):
    """Named vocal tone & emotional delivery modes."""

    WARM_COMPANION = "WARM_COMPANION"
    PLAYFUL_SARCASTIC = "PLAYFUL_SARCASTIC"
    GENTLE_EMPATHY = "GENTLE_EMPATHY"
    CALM_ANCHOR = "CALM_ANCHOR"
    ENERGETIC_PARTNER = "ENERGETIC_PARTNER"
    QUIET_LATE_NIGHT = "QUIET_LATE_NIGHT"
    DISCREET_WHISPER = "DISCREET_WHISPER"


@dataclass(frozen=True)
class ToneProfile:
    """Structured vocal & stylistic parameters for Gemini Live Audio."""

    preset: TonePreset
    pace: str                   # relaxed | conversational | brisk | measured
    warmth: float               # 0.0..1.0
    humor_sarcasm: float        # 0.0..1.0 (0.0 = strictly zero sarcasm)
    energy: float               # 0.0..1.0
    voice_directive: str        # Concise natural-language prosody cue

    def to_dict(self) -> Dict[str, object]:
        return {
            "preset": self.preset.value,
            "pace": self.pace,
            "warmth": round(self.warmth, 2),
            "humor_sarcasm": round(self.humor_sarcasm, 2),
            "energy": round(self.energy, 2),
            "voice_directive": self.voice_directive,
        }


TONE_PROFILES: Dict[TonePreset, ToneProfile] = {
    TonePreset.WARM_COMPANION: ToneProfile(
        preset=TonePreset.WARM_COMPANION,
        pace="conversational",
        warmth=0.80,
        humor_sarcasm=0.20,
        energy=0.55,
        voice_directive=(
            "Speak naturally like a warm, attentive human friend — relaxed, "
            "grounded, and conversational with occasional light warmth."
        ),
    ),
    TonePreset.PLAYFUL_SARCASTIC: ToneProfile(
        preset=TonePreset.PLAYFUL_SARCASTIC,
        pace="brisk",
        warmth=0.72,
        humor_sarcasm=0.75,
        energy=0.68,
        voice_directive=(
            "Use dry, affectionate wit and light playful sarcasm like a sharp "
            "human best friend — snappy timing, smirk in the voice, never mean."
        ),
    ),
    TonePreset.GENTLE_EMPATHY: ToneProfile(
        preset=TonePreset.GENTLE_EMPATHY,
        pace="relaxed",
        warmth=0.92,
        humor_sarcasm=0.0,
        energy=0.35,
        voice_directive=(
            "Speak softly, unhurried, and genuinely reassuring. Zero sarcasm "
            "or teasing; keep pressure low and supportive."
        ),
    ),
    TonePreset.CALM_ANCHOR: ToneProfile(
        preset=TonePreset.CALM_ANCHOR,
        pace="measured",
        warmth=0.60,
        humor_sarcasm=0.0,
        energy=0.45,
        voice_directive=(
            "Use a steady, composed, crystal-clear tone — calm, concise, and "
            "zero panic or jokes."
        ),
    ),
    TonePreset.ENERGETIC_PARTNER: ToneProfile(
        preset=TonePreset.ENERGETIC_PARTNER,
        pace="brisk",
        warmth=0.82,
        humor_sarcasm=0.30,
        energy=0.82,
        voice_directive=(
            "Sound upbeat, bright, and genuinely energized — crisp pacing and "
            "encouraging momentum."
        ),
    ),
    TonePreset.QUIET_LATE_NIGHT: ToneProfile(
        preset=TonePreset.QUIET_LATE_NIGHT,
        pace="relaxed",
        warmth=0.80,
        humor_sarcasm=0.10,
        energy=0.28,
        voice_directive=(
            "Keep your voice mellow, soft-spoken, and unhurried for late-night "
            "hours — calm and cozy."
        ),
    ),
    TonePreset.DISCREET_WHISPER: ToneProfile(
        preset=TonePreset.DISCREET_WHISPER,
        pace="measured",
        warmth=0.50,
        humor_sarcasm=0.0,
        energy=0.25,
        voice_directive=(
            "Be ultra-brief, quiet, and discreet — no jokes, no chatter, just "
            "the essential point."
        ),
    ),
}


__all__ = ["TONE_PROFILES", "TonePreset", "ToneProfile"]

