"""
A.Y.U. Cognitive Engine v3.5 — Subsystem M1: Working Focus Vector & Sensory Buffer
═════════════════════════════════════════════════════════════════════════════════
Implements Baddeley's working memory model and human immediate attentional focus:
1. Ring buffer with canonical SHA256 deduplication (60s window).
2. Working Focus Vector F_t: exponentially decayed centroid of recent user engagement.
3. Novelty computation N(e) = 1 - max_j cos(v_e, v_j).
4. Topic-Switch Protection: prevents derailing deep focus on non-critical topics.
"""

from __future__ import annotations

import collections
import hashlib
import logging
import math
import time
from dataclasses import dataclass, field
from typing import Any, Deque, Dict, List, Optional, Tuple

import numpy as np

logger = logging.getLogger("AYU.Cognitive.Memory.Focus")


@dataclass
class WorkingMemoryItem:
    id: str
    source: str
    actor: str
    content: str
    vector: np.ndarray              # 384-d normalized unit vector
    timestamp: float
    is_user_authored: bool = False
    occurrence_count: int = 1
    metadata: Dict[str, Any] = field(default_factory=dict)


class WorkingFocusManager:
    """
    Subsystem M1: Manages immediate working memory window and working focus centroid.
    """

    def __init__(
        self,
        capacity: int = 200,
        tau_focus_seconds: float = 600.0,       # 10 minutes focus decay
        dedup_window_seconds: float = 60.0,
        dim: Optional[int] = None,
    ):
        self.capacity = capacity
        self.tau_F = tau_focus_seconds
        self.dedup_window = dedup_window_seconds
        if dim is None:
            try:
                from brain.cognitive.core.config import get_cognitive_config
                dim = get_cognitive_config().embedder.dim
            except Exception:
                dim = 384
        self.dim = int(dim)

        self._window: Deque[WorkingMemoryItem] = collections.deque(maxlen=capacity)
        self._fingerprint_index: Dict[str, Tuple[str, float]] = {}  # hash -> (item_id, ts)

    def _compute_fingerprint(self, source: str, actor: str, content: str) -> str:
        canonical = f"{source.strip().lower()}|{actor.strip().lower()}|{content.strip().lower()}"
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def ingest_event(
        self,
        item_id: str,
        source: str,
        actor: str,
        content: str,
        vector: np.ndarray,
        is_user_authored: bool = False,
        now: Optional[float] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Tuple[WorkingMemoryItem, bool]:
        """
        Ingests an event into working memory with temporal deduplication.
        Returns: (item, is_duplicate)
        """
        curr_time = now if now is not None else time.time()
        fp = self._compute_fingerprint(source, actor, content)

        # Check deduplication within dedup_window
        if fp in self._fingerprint_index:
            prev_id, prev_ts = self._fingerprint_index[fp]
            if curr_time - prev_ts <= self.dedup_window:
                # Find item and increment occurrence
                for item in self._window:
                    if item.id == prev_id:
                        item.occurrence_count += 1
                        item.timestamp = curr_time
                        self._fingerprint_index[fp] = (prev_id, curr_time)
                        return item, True

        # Ensure vector is L2 normalized
        norm = np.linalg.norm(vector) or 1.0
        v_unit = (vector / norm).astype(np.float32)

        item = WorkingMemoryItem(
            id=item_id,
            source=source,
            actor=actor,
            content=content,
            vector=v_unit,
            timestamp=curr_time,
            is_user_authored=is_user_authored,
            metadata=metadata or {},
        )

        self._window.append(item)
        self._fingerprint_index[fp] = (item_id, curr_time)
        return item, False

    def compute_focus_vector(self, now: Optional[float] = None) -> np.ndarray:
        """
        Computes current working focus vector F_t:
          F_t = normalize( sum_i exp(-(t - t_i)/tau_F) * w_eng * v_i )
        """
        curr_time = now if now is not None else time.time()
        if not self._window:
            return np.zeros(self.dim, dtype=np.float32)

        acc = np.zeros(self._window[0].vector.shape[0], dtype=np.float32)
        total_weight = 0.0

        for item in self._window:
            dt = max(0.0, curr_time - item.timestamp)
            decay = math.exp(-dt / self.tau_F)
            w_eng = 1.0 if item.is_user_authored else 0.40
            w = decay * w_eng
            acc += w * item.vector
            total_weight += w

        norm = np.linalg.norm(acc)
        if norm < 1e-6:
            return np.zeros_like(acc)
        return (acc / norm).astype(np.float32)

    @property
    def focus_vector(self) -> np.ndarray:
        """Returns the current exponentially decayed working focus vector."""
        return self.compute_focus_vector()

    def compute_novelty(self, vector: np.ndarray) -> float:
        """
        Computes novelty against working memory window:
          N(e) = 1.0 - max_{j in W} cos(v_e, v_j)
        """
        if not self._window:
            return 1.0

        norm_e = np.linalg.norm(vector) or 1.0
        v_unit = vector / norm_e

        max_cos = 0.0
        for item in self._window:
            cos = float(np.dot(v_unit, item.vector))
            if cos > max_cos:
                max_cos = cos

        return float(np.clip(1.0 - max_cos, 0.0, 1.0))

    def evaluate_topic_switch_alignment(
        self,
        proposal_vector: np.ndarray,
        now: Optional[float] = None,
    ) -> Tuple[float, bool]:
        """
        Calculates context alignment with active train of thought:
        Returns: (cosine_with_focus, is_severe_topic_switch)
        """
        focus_vec = self.compute_focus_vector(now=now)
        norm_f = np.linalg.norm(focus_vec)
        if norm_f < 1e-6:
            return 1.0, False  # No strong active focus; open to new topics

        norm_p = np.linalg.norm(proposal_vector) or 1.0
        cos = float(np.dot(proposal_vector / norm_p, focus_vec))

        # If alignment < 0.25, it's a disruptive context switch
        is_severe_switch = (cos < 0.25)
        return cos, is_severe_switch

    @property
    def recent_items(self) -> List[WorkingMemoryItem]:
        return list(self._window)

