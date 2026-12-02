"""
A.Y.U. Cognitive Engine v3.0 — Attention Arbitration Subpackage
═══════════════════════════════════════════════════════════════
Exports:
- Proposal, AttentionWorkspace
- TimingArbiter, TimingDecision
- EscalationManager, NotificationChannel, EscalationRecord
"""

from brain.cognitive.arbitration.workspace import AttentionWorkspace, Proposal
from brain.cognitive.arbitration.timing import TimingArbiter, TimingDecision
from brain.cognitive.arbitration.escalation import (
    EscalationManager,
    NotificationChannel,
    EscalationRecord,
)

__all__ = [
    "AttentionWorkspace",
    "Proposal",
    "TimingArbiter",
    "TimingDecision",
    "EscalationManager",
    "NotificationChannel",
    "EscalationRecord",
]

