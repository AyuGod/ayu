"""
A.Y.U. Cognitive Engine v3.0 — Shadow Mode & Counterfactual Evaluation Harness
═════════════════════════════════════════════════════════════════════════════
Runs the complete cognitive pipeline in a silent observer harness during
initial deployment (Week 1 / Cold Start) to validate safety and precision
without interrupting the user.
"""

from __future__ import annotations

import collections
import logging
import time
from dataclasses import dataclass
from typing import Any, Deque, Dict, List, Optional

logger = logging.getLogger("AYU.Cognitive.ShadowMode")


@dataclass
class ShadowDecision:
    timestamp: float
    decision_id: str
    proposal_title: str
    priority: float
    channel_suggested: str
    act_now: bool
    receptivity: float
    is_critical: bool
    reasons: List[str]
    operator_action_observed: Optional[str] = None
    was_useful_counterfactual: Optional[bool] = None


class ShadowEvaluationHarness:
    """
    Guards live output channels while benchmarking policy safety and precision.
    """

    def __init__(self, is_shadow_active: bool = False, max_history: int = 200):
        self.is_shadow_active = is_shadow_active
        self.history: Deque[ShadowDecision] = collections.deque(maxlen=max_history)

    def should_suppress_output(self) -> bool:
        """Returns True if the engine is running in silent shadow mode."""
        return self.is_shadow_active

    def record_shadow_decision(
        self,
        decision_id: str,
        proposal_title: str,
        priority: float,
        channel_suggested: str,
        act_now: bool,
        receptivity: float,
        is_critical: bool = False,
        reasons: Optional[List[str]] = None,
        now: Optional[float] = None,
    ) -> ShadowDecision:
        """Logs a counterfactual decision that would have been executed in live mode."""
        d = ShadowDecision(
            timestamp=now if now is not None else time.time(),
            decision_id=decision_id,
            proposal_title=proposal_title,
            priority=priority,
            channel_suggested=channel_suggested,
            act_now=act_now,
            receptivity=receptivity,
            is_critical=is_critical,
            reasons=reasons or [],
        )
        self.history.append(d)
        if self.is_shadow_active:
            logger.info("[ShadowMode] Silently intercepted action for '%s' (channel=%s, prio=%.2f, act=%s)",
                        proposal_title, channel_suggested, priority, act_now)
        return d

    def observe_operator_event(self, action_summary: str, timestamp: Optional[float] = None):
        """Correlates subsequent operator actions against recent shadow recommendations."""
        curr = timestamp if timestamp is not None else time.time()
        for d in reversed(self.history):
            if curr - d.timestamp <= 300.0 and d.operator_action_observed is None:
                d.operator_action_observed = action_summary
                d.was_useful_counterfactual = True
                break

    def compute_metrics(self) -> Dict[str, Any]:
        """Calculates counterfactual precision, intervention frequency, and critical coverage."""
        total = len(self.history)
        if total == 0:
            return {
                "total_decisions": 0,
                "shadow_mode_active": self.is_shadow_active,
                "precision": 0.0,
                "interventions_count": 0,
            }

        interventions = [d for d in self.history if d.act_now]
        useful = [d for d in interventions if d.was_useful_counterfactual is True]
        critical_count = sum(1 for d in self.history if d.is_critical)

        precision = (len(useful) / max(1, len(interventions))) if interventions else 1.0

        return {
            "total_decisions": total,
            "shadow_mode_active": self.is_shadow_active,
            "interventions_count": len(interventions),
            "counterfactual_useful_count": len(useful),
            "precision": float(precision),
            "critical_events_count": critical_count,
        }

