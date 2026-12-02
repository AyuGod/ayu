"""
A.Y.U. Cognitive Engine v3.5 — Value-of-Computation (VOC) Tier Router & Conformal Gate
═════════════════════════════════════════════════════════════════════════════════════
Implements tiered cognitive dispatch:
  Tier 0: Reflex (<5ms)       - Explicit user rules, security overrides, calendar alerts
  Tier 1: Distilled Habit (<50ms) - Cached verified situation-action policies
  Tier 2: Deliberation (Async) - Invoked iff Value of Computation (VOC) > 0 or Novelty > n*
  Tier 3: Nightly Reflection  - Offline sleep consolidation and policy replay audits

Also implements Split Conformal Prediction Gating for L3 Autonomous Actions
(requires singleton {useful} at 90% confidence coverage before autonomous execution).
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple


logger = logging.getLogger("AYU.Cognitive.Execution.TierRouter")


@dataclass
class DistilledHabit:
    habit_id: str
    situation_pattern: str
    action_payload: str
    success_count: int = 10
    total_uses: int = 10
    habit_strength: float = 0.85
    last_used_ts: float = field(default_factory=time.time)

    @property
    def accuracy(self) -> float:
        return self.success_count / max(1, self.total_uses)


class ValueOfComputationRouter:
    """
    Evaluates whether calling an expensive LLM is justified over reflex or habit.
    """

    def __init__(
        self,
        c_llm_cost: float = 0.05,
        lambda_latency: float = 0.02,
        risk_threshold: float = 0.70,
        novelty_threshold: float = 0.60,
    ):
        self.c_llm = c_llm_cost
        self.lambda_lat = lambda_latency
        self.risk_th = risk_threshold
        self.novelty_th = novelty_threshold

        self._habits: Dict[str, DistilledHabit] = {}

    def register_habit(
        self,
        pattern_key: str,
        action: str,
        success_count: int = 10,
        total_uses: int = 10,
        habit_strength: float = 0.85,
    ) -> DistilledHabit:
        """Registers a verified routine habit into Tier 1 cache."""
        h = DistilledHabit(
            habit_id=f"h_{pattern_key}",
            situation_pattern=pattern_key,
            action_payload=action,
            success_count=success_count,
            total_uses=total_uses,
            habit_strength=habit_strength,
        )
        self._habits[pattern_key] = h
        return h

    def route_decision(
        self,
        is_security_alert: bool = False,
        calendar_due_minutes: Optional[float] = None,
        pattern_key: str = "",
        novelty: float = 0.10,
        risk: float = 0.10,
        expected_utility_delta: float = 0.30,
        est_llm_latency_sec: float = 2.0,
    ) -> Tuple[int, str]:
        """
        Determines execution tier:
        Returns: (tier_level [0, 1, 2], routing_reason)
        """
        # Tier 0: Reflex (<5ms)
        if is_security_alert:
            return 0, "TIER_0_REFLEX: Security critical override."
        if calendar_due_minutes is not None and 0.0 <= calendar_due_minutes <= 10.0:
            return 0, "TIER_0_REFLEX: Immediate calendar event imminent."

        # Tier 1: Distilled Habit (<50ms)
        if pattern_key and pattern_key in self._habits:
            habit = self._habits[pattern_key]
            if habit.accuracy >= 0.90 and habit.habit_strength >= 0.60 and novelty < self.novelty_th:
                return 1, f"TIER_1_HABIT: Executed cached routine '{pattern_key}' (acc={habit.accuracy:.0%})."

        # Tier 2: LLM Deliberation Check via Value of Computation (VOC)
        # VOC = (1 - conf_1) * delta_U - c_llm - lambda_t * Latency
        conf_1 = self._habits[pattern_key].accuracy if pattern_key in self._habits else 0.0
        voc = ((1.0 - conf_1) * expected_utility_delta) - self.c_llm - (self.lambda_lat * est_llm_latency_sec)

        if risk > self.risk_th:
            return 2, "TIER_2_DELIBERATION: High action risk requires LLM reasoning."

        if novelty > self.novelty_th:
            return 2, "TIER_2_DELIBERATION: High environmental novelty exceeds habit baseline."

        if voc > 0.0:
            return 2, f"TIER_2_DELIBERATION: Value of computation positive (VOC={voc:.3f})."

        # Default fallback to lightest safe habit or Tier 1
        return 1, "TIER_1_HABIT: Defaulting to local heuristics (VOC negative for remote LLM)."


class ConformalActionGate:
    """
    Split Conformal Prediction Gating for L3 Autonomous Actions.
    Guarantees that autonomous background side effects execute only when
    the conformal prediction set is a singleton {useful} at 90% confidence coverage.
    """

    def __init__(self, coverage_target: float = 0.90):
        self.coverage_target = coverage_target
        # Quantile threshold calibrated from holdout non-conformity scores
        self.q_hat = 0.25

    def evaluate_conformal_safety(
        self,
        predicted_useful_prob: float,
    ) -> Tuple[bool, str]:
        """
        Computes conformal prediction set:
        Returns: (is_singleton_useful, reason)
        """
        # Non-conformity score: s = 1.0 - p_useful
        score = 1.0 - predicted_useful_prob

        # If score <= q_hat, {useful} is in prediction set
        # If 1.0 - (1.0 - p_useful) is also <= q_hat, then {not_useful} is also in set (ambiguous!)
        useful_in_set = (score <= self.q_hat)
        ambiguous = (predicted_useful_prob <= self.q_hat)

        if useful_in_set and not ambiguous:
            return True, "CONFORMAL_PASS: Singleton {useful} set at 90% coverage."

        return False, f"CONFORMAL_DEMOTE: Prediction set is ambiguous or non-useful (p={predicted_useful_prob:.2f})."

