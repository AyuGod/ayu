"""
A.Y.U. Cognitive Engine — Attention Layer Subpackage
════════════════════════════════════════════════════
Bounded trust-gated salience, anchored situations, and active resolution engine.
"""

from brain.cognitive.attention.expectation_monitor import (
    ExpectationMonitor,
    OverdueExpectationAlert,
    SessionStartRecord,
)
from brain.cognitive.attention.resolution import (
    ResolutionEngine,
)
from brain.cognitive.attention.salience import (
    BoundedTrustSalienceEngine,
)
from brain.cognitive.attention.situations import (
    EvidenceItem,
    Situation,
    SituationTracker,
)

__all__ = [
    "BoundedTrustSalienceEngine",
    "Situation",
    "SituationTracker",
    "EvidenceItem",
    "ResolutionEngine",
    "ExpectationMonitor",
    "OverdueExpectationAlert",
    "SessionStartRecord",
]
