"""
Consolidated ActionGate Re-Export
═══════════════════════════════
Canonical implementation resides in `brain.cognitive.security.action_gate`.
"""

from brain.cognitive.security.action_gate import (
    ActionGate,
    ActionGateDecision,
    AutonomyLevel,
    ConfirmationAuthority,
    GateDecision,
    IRREVERSIBLE,
    IRREVERSIBLE_ACTIONS,
    ProvenanceActionGate,
    RateTokenBucket,
    SplitConformal,
    action_cap,
    evaluate_provenance_action_gate,
)

__all__ = [
    "ActionGate",
    "ActionGateDecision",
    "AutonomyLevel",
    "ConfirmationAuthority",
    "GateDecision",
    "IRREVERSIBLE",
    "IRREVERSIBLE_ACTIONS",
    "ProvenanceActionGate",
    "RateTokenBucket",
    "SplitConformal",
    "action_cap",
    "evaluate_provenance_action_gate",
]
