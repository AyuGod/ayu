"""
A.Y.U. Cognitive Engine v4.0 — 2-Minute Daily Uplift Review (FIX-06)
═════════════════════════════════════════════════════════════════════
Selects up to 5 daily borderline suppressed candidates (0.85 * theta_eff <= pi < theta_eff)
to present in the 2-Minute End-of-Day Review.
Prevents shadow-mode label starvation and solves selection bias without intrusive real-time pings.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List


@dataclass
class UpliftReviewCard:
    item_id: str
    title: str
    content: str
    salience: float
    sender: str
    source: str
    timestamp: float
    reasons: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)


def select_daily_uplift_review_cards(
    suppressed_candidates: List[Dict[str, Any]],
    theta_eff: float,
    max_cards: int = 5,
) -> List[UpliftReviewCard]:
    """
    Selects near-miss borderline suppressed candidates for the 2-Minute Daily Review.
    Eligible range: 0.85 * theta_eff <= salience < theta_eff.
    """
    lo_threshold = 0.85 * theta_eff
    eligible = []

    for c in suppressed_candidates:
        sal = float(c.get("salience", 0.0))
        if lo_threshold <= sal < theta_eff:
            eligible.append(c)

    # Sort by descending salience (closest to threshold first)
    eligible.sort(key=lambda x: -float(x.get("salience", 0.0)))
    selected = eligible[:max_cards]

    return [
        UpliftReviewCard(
            item_id=c.get("id", ""),
            title=c.get("title", ""),
            content=c.get("content", ""),
            salience=float(c.get("salience", 0.0)),
            sender=c.get("sender", ""),
            source=c.get("source", ""),
            timestamp=float(c.get("timestamp", 0.0)),
            reasons=c.get("reasons", ["Borderline salience near attention threshold."]),
            metadata=c.get("metadata", {}),
        )
        for c in selected
    ]
