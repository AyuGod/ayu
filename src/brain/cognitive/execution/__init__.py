"""
A.Y.U. Cognitive Engine v3.5 — Execution & Explainability Subpackage
══════════════════════════════════════════════════════════════════
Exports:
- ActionGate, AutonomyLevel, ActionGateDecision
- DigestStore, DigestItem
- WhyReporter, WhyCard
- ValueOfComputationRouter, DistilledHabit, ConformalActionGate
"""

from brain.cognitive.execution.action_gate import (
    ActionGate,
    AutonomyLevel,
    ActionGateDecision,
)
from brain.cognitive.execution.digest import DigestStore, DigestItem
from brain.cognitive.execution.why_reporter import WhyReporter, WhyCard
from brain.cognitive.execution.tier_router import (
    ValueOfComputationRouter,
    DistilledHabit,
    ConformalActionGate,
)
from brain.cognitive.execution.self_check import (
    DeliberationSelfCheck,
    ReversibilityRisk,
    InterventionStance,
    SelfCheckValidator,
    SelfCheckPromptBuilder,
    ValidatedDecision,
)

__all__ = [
    "ActionGate",
    "AutonomyLevel",
    "ActionGateDecision",
    "DigestStore",
    "DigestItem",
    "WhyReporter",
    "WhyCard",
    "ValueOfComputationRouter",
    "DistilledHabit",
    "ConformalActionGate",
    "DeliberationSelfCheck",
    "ReversibilityRisk",
    "InterventionStance",
    "SelfCheckValidator",
    "SelfCheckPromptBuilder",
    "ValidatedDecision",
]
