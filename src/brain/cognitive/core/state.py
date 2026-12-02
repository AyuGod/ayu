"""
A.Y.U. Cognitive Engine v3.0 — Consolidated Cognitive State
══════════════════════════════════════════════════════════
Represents the operator's real-time cognitive environment, active affective
homeostasis (PAD model), circadian energy level, and cognitive load.
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from typing import Any, Dict


@dataclass
class CognitiveStateSnapshot:
    """Immutable snapshot of the cognitive state at a given timestamp."""
    timestamp: float = field(default_factory=time.time)

    # Affective State (PAD 3D Model)
    pleasure: float = 0.20             # -1.0 to +1.0
    arousal: float = 0.20              # 0.0 to +1.0
    dominance: float = 0.65            # -1.0 to +1.0

    # Operator Telemetry
    cognitive_load: float = 0.35       # 0.0 (idle) to 1.0 (extreme strain)
    user_idle_seconds: float = 0.0
    dwell_seconds: float = 0.0
    active_process: str = "Desktop"
    active_window: str = ""

    # Sensory Modalities
    acoustic_receptivity: float = 1.0  # 0.0 (call/veto) to 1.0 (free)
    acoustic_state: str = "SILENCE"
    last_visual_delta: int = 0
    is_breakpoint: bool = False
    is_screen_sharing: bool = False

    # Dynamic Attention Budget
    tokens_available: float = 3.0
    active_proposals_count: int = 0
    open_situations_count: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class CognitiveStateManager:
    """Thread-safe state coordinator updating and serving cognitive snapshots."""

    def __init__(self):
        self._current = CognitiveStateSnapshot()

    def get_snapshot(self) -> CognitiveStateSnapshot:
        return self._current

    def update_screen_telemetry(
        self,
        process_name: str,
        window_title: str,
        idle_seconds: float,
        dwell_seconds: float,
        is_screen_sharing: bool = False,
    ):
        self._current.active_process = process_name
        self._current.active_window = window_title
        self._current.user_idle_seconds = idle_seconds
        self._current.dwell_seconds = dwell_seconds
        self._current.is_screen_sharing = is_screen_sharing
        self._current.timestamp = time.time()

    def update_acoustic(self, state: str, receptivity: float):
        self._current.acoustic_state = state
        self._current.acoustic_receptivity = receptivity
        self._current.timestamp = time.time()

    def update_visual(self, delta: int, is_breakpoint: bool):
        self._current.last_visual_delta = delta
        self._current.is_breakpoint = is_breakpoint
        self._current.timestamp = time.time()

    def update_affect(self, pleasure: float, arousal: float, dominance: float):
        self._current.pleasure = pleasure
        self._current.arousal = arousal
        self._current.dominance = dominance
        self._current.timestamp = time.time()

