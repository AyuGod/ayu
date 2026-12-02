"""
A.Y.U. Cognitive Engine v3.0 — Structured Explainability & WhyCard Generator
═══════════════════════════════════════════════════════════════════════════
Generates human-readable, transparent decision justifications for every cognitive
action, briefing, or suppression. Backs the user-facing "Why?" button on HUD toasts.
"""

from __future__ import annotations

import logging
import time
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional

logger = logging.getLogger("AYU.Cognitive.WhyReporter")


@dataclass
class WhyCard:
    decision_id: str
    proposal_id: str
    title: str
    timestamp: float
    channel_selected: str
    top_reasons: List[str]
    receptivity_factors: Dict[str, Any]
    salience_factors: Dict[str, float]
    situation_accumulator: float
    bandit_propensity: float
    confidence_score: float
    counterfactual_check: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def to_markdown(self) -> str:
        lines = [
            f"### 💡 Why A.Y.U. Acted: {self.title}",
            f"- **Channel Selected**: `{self.channel_selected}` (Confidence: {self.confidence_score:.0%})",
            f"- **Bandit Propensity**: `{self.bandit_propensity:.3f}`",
            f"- **Situation Accumulator**: `{self.situation_accumulator:.2f}`",
            "",
            "#### Primary Triggers:",
        ]
        for r in self.top_reasons:
            lines.append(f"  1. {r}")

        lines.append("")
        lines.append("#### Receptivity Context:")
        for k, v in self.receptivity_factors.items():
            lines.append(f"  - `{k}`: {v}")

        if self.counterfactual_check:
            lines.append("")
            lines.append("#### Counterfactual Self-Check (Layer 6):")
            if "reasonable_now" in self.counterfactual_check:
                lines.append(f"  - **Reasonable Now**: `{self.counterfactual_check['reasonable_now']}`")
            if "risk_if_wrong" in self.counterfactual_check:
                lines.append(f"  - **Risk If Wrong**: {self.counterfactual_check['risk_if_wrong']}")
            if "cheapest_safe_alternative" in self.counterfactual_check:
                lines.append(f"  - **Cheapest Safe Alternative**: {self.counterfactual_check['cheapest_safe_alternative']}")
            if "final_stance" in self.counterfactual_check:
                lines.append(f"  - **Sanity Stance**: `{self.counterfactual_check['final_stance']}`")
            if self.counterfactual_check.get("was_clamped"):
                reasons = ", ".join(self.counterfactual_check.get("clamp_reasons", []))
                lines.append(f"  - ⚠️ **Clamped by Safety Gate**: {reasons}")

        return "\n".join(lines)


class WhyReporter:
    """
    Constructs and archives explainability cards for cognitive actions.
    """

    def __init__(self, history_capacity: int = 50):
        self.capacity = history_capacity
        self._history: Dict[str, WhyCard] = {}

    def build_why_card(
        self,
        decision_id: str,
        proposal_id: str,
        title: str,
        channel_selected: str,
        salience_factors: Optional[Dict[str, float]] = None,
        receptivity_factors: Optional[Dict[str, Any]] = None,
        situation_accumulator: float = 0.0,
        bandit_propensity: float = 1.0,
        is_critical: bool = False,
        now: Optional[float] = None,
        counterfactual_check: Optional[Dict[str, Any]] = None,
    ) -> WhyCard:
        """
        Synthesizes raw cognitive scores into intuitive top reasons.
        """
        sal = salience_factors or {}
        rec = receptivity_factors or {}
        top_reasons: List[str] = []

        # 1. Evaluate urgency & stakes
        stakes = sal.get("Stakes", 0.0)
        urgency = sal.get("U", 0.0)
        trust = sal.get("S", sal.get("source_trust", 0.5))

        if is_critical or stakes >= 0.85:
            top_reasons.append("Critical priority event (emergency stakes safety override).")
        elif urgency >= 0.70:
            top_reasons.append("High urgency markers detected in communication.")

        if trust >= 0.85:
            top_reasons.append("Verified high-trust source sender.")
        elif trust <= 0.20:
            top_reasons.append("Low-trust source: elevated verification and caution applied.")

        if situation_accumulator >= 0.70:
            top_reasons.append(f"Accumulated strong corroborating evidence (score: {situation_accumulator:.2f}).")

        # 2. Evaluate timing and user availability
        idle_s = rec.get("idle_seconds", 0.0)
        is_bp = rec.get("breakpoint", False)
        if is_bp or (2.0 <= idle_s <= 20.0):
            top_reasons.append(f"Natural task micro-pause detected (operator paused typing for {idle_s:.1f}s).")
        elif rec.get("vad") == "silence":
            top_reasons.append("Microphone & desktop audio silent (no active calls).")

        if not top_reasons:
            top_reasons.append("Routine scheduled update matched active attention criteria.")

        confidence = min(1.0, max(0.20, (sal.get("salience", 0.5) * 0.6) + (bandit_propensity * 0.4)))

        card = WhyCard(
            decision_id=decision_id,
            proposal_id=proposal_id,
            title=title,
            timestamp=now if now is not None else time.time(),
            channel_selected=channel_selected,
            top_reasons=top_reasons,
            receptivity_factors=rec,
            salience_factors=sal,
            situation_accumulator=situation_accumulator,
            bandit_propensity=bandit_propensity,
            confidence_score=confidence,
            counterfactual_check=counterfactual_check,
        )

        if len(self._history) >= self.capacity:
            oldest = next(iter(self._history))
            del self._history[oldest]

        self._history[decision_id] = card
        return card

    def get_card(self, decision_id: str) -> Optional[WhyCard]:
        return self._history.get(decision_id)

