"""
src/speech/tone/__init__.py
═══════════════════════════════════════════════════════════════════════════════
Dynamic vocal tone, emotion & playful sarcasm package for A.Y.U.
"""

from .engine import ToneEngine
from .profiles import TONE_PROFILES, TonePreset, ToneProfile
from .sync import ToneSyncBridge

__all__ = [
    "TONE_PROFILES",
    "ToneEngine",
    "TonePreset",
    "ToneProfile",
    "ToneSyncBridge",
]

