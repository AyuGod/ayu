"""
Shared mathematical and text normalization utilities for `src/brain/cognitive`.
Consolidates previously duplicated helpers (`clamp`, `unit`, `unit_vec`, `sigmoid`, `norm`).
"""

from __future__ import annotations

import math

import numpy as np


def clamp(x: float, lo: float, hi: float) -> float:
    """Clamps a floating point number between lo and hi."""
    return lo if x < lo else hi if x > hi else x


def sigmoid(z: float) -> float:
    """Numerically stable logistic sigmoid."""
    z = clamp(z, -30.0, 30.0)
    if z >= 0:
        return 1.0 / (1.0 + math.exp(-z))
    ez = math.exp(z)
    return ez / (1.0 + ez)


def unit(v: np.ndarray) -> np.ndarray:
    """L2-normalizes a numpy vector; returns input unchanged if norm <= 1e-9."""
    n = float(np.linalg.norm(v))
    return v / n if n > 1e-9 else v


def unit_vec(v: np.ndarray) -> np.ndarray:
    """L2-normalizes a numpy vector as float32; returns float32 array unchanged if norm <= 1e-9."""
    arr = np.asarray(v, dtype=np.float32)
    n = float(np.linalg.norm(arr))
    return (arr / n).astype(np.float32) if n > 1e-9 else arr


def norm(text: str) -> str:
    """Normalizes smart quotes, lowercases, and strips whitespace."""
    return (
        text.replace("\u2019", "'")
        .replace("\u2018", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
        .lower()
        .strip()
    )


__all__ = ["clamp", "sigmoid", "unit", "unit_vec", "norm"]

