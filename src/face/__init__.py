"""
A.Y.U. 3D Face Avatar & Model Lip-Synchronization System.
Powered by real-time multimodal lip-synchronization logic and high-performance 3D shaders.
"""

from face.face_server import FaceServer, get_face_server
from face.face_widget import Face3DWidget
from face.lypsyn.viseme import (
    VISEMES,
    VisemeStream,
    calculate_pcm_loudness,
    calculate_phonetic_coverage,
    convert_text_to_visemes,
    extract_spectral_formant_visemes,
    normalize_to_latin,
)
from face.lypsyn.lipsync import ModelLipSync

__all__ = [
    "ModelLipSync",
    "VisemeStream",
    "Face3DWidget",
    "FaceServer",
    "get_face_server",
    "convert_text_to_visemes",
    "extract_spectral_formant_visemes",
    "calculate_pcm_loudness",
    "normalize_to_latin",
    "calculate_phonetic_coverage",
    "VISEMES",
]
