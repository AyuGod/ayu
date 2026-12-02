"""
A.Y.U. Cognitive Engine v3.0 — Structured Propensity Logger
══════════════════════════════════════════════════════════
Records frozen decision snapshots with action propensities P(A=a|X)
enabling unbiased Inverse Propensity Scoring (IPS) and off-policy evaluation.
"""

from __future__ import annotations

import collections
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Deque, Dict, List, Optional

logger = logging.getLogger("AYU.Cognitive.PropensityLog")


@dataclass
class PropensityRecord:
    decision_id: str
    timestamp: float
    chosen_action: str
    propensity: float
    context_vector: List[float]
    available_actions: List[str]
    observed_reward: Optional[float] = None
    reward_timestamp: Optional[float] = None
    metadata: Dict[str, Any] = field(default_factory=dict)


class PropensityLogger:
    """
    Logs and maintains decision eligibility records for bandit calibration.
    """

    def __init__(self, capacity: int = 500):
        self.capacity = capacity
        self._records: Dict[str, PropensityRecord] = {}
        self._history: Deque[str] = collections.deque(maxlen=capacity)

    def log_decision(
        self,
        decision_id: str,
        chosen_action: str,
        propensity: float,
        context_vector: List[float],
        available_actions: List[str],
        now: Optional[float] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> PropensityRecord:
        """Records a new decision with its behavioral policy propensity."""
        rec = PropensityRecord(
            decision_id=decision_id,
            timestamp=now if now is not None else time.time(),
            chosen_action=chosen_action,
            propensity=max(0.001, min(1.0, propensity)),
            context_vector=list(context_vector),
            available_actions=list(available_actions),
            metadata=metadata or {},
        )

        if len(self._history) >= self.capacity:
            oldest_id = self._history.popleft()
            self._records.pop(oldest_id, None)

        self._records[decision_id] = rec
        self._history.append(decision_id)
        return rec

    def record_reward(self, decision_id: str, reward: float, now: Optional[float] = None) -> bool:
        """Associates delayed user reward with the corresponding decision snapshot."""
        rec = self._records.get(decision_id)
        if not rec:
            return False

        rec.observed_reward = reward
        rec.reward_timestamp = now if now is not None else time.time()
        logger.debug("[PropensityLog] Recorded reward=%.2f for decision %s", reward, decision_id)
        return True

    def get_record(self, decision_id: str) -> Optional[PropensityRecord]:
        return self._records.get(decision_id)

    def compute_ips_expected_value(self, target_policy_fn: Callable[[List[float], str], float]) -> float:
        """
        Computes standard Inverse Propensity Scoring (IPS) policy evaluation:
          V_IPS = (1 / N) * sum_i (pi_target(A_i | X_i) / pi_behavior(A_i | X_i)) * R_i
        """
        evaluated = [r for r in self._records.values() if r.observed_reward is not None]
        if not evaluated:
            return 0.0

        weighted_rewards = []
        for rec in evaluated:
            target_prob = target_policy_fn(rec.context_vector, rec.chosen_action)
            weight = target_prob / rec.propensity
            # Clipped IPS to avoid extreme variance
            weight = min(weight, 10.0)
            reward = rec.observed_reward if rec.observed_reward is not None else 0.0
            weighted_rewards.append(weight * reward)

        return sum(weighted_rewards) / len(weighted_rewards)

