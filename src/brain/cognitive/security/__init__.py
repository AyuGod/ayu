"""
A.Y.U. Cognitive Engine Security Subsystem (v4.0)
════════════════════════════════════════════════
Provenance tracking, autonomy caps, gazetteer-first pseudonymizer, and fail-closed egress barriers.
"""

from brain.cognitive.security.action_gate import (
    IRREVERSIBLE_ACTIONS,
    ProvenanceActionGate,
    evaluate_provenance_action_gate,
)
from brain.cognitive.security.egress_guard import (
    EgressGuard,
    EgressResult,
    OutputSanitizer,
)
from brain.cognitive.security.provenance import (
    Provenance,
    can_execute_autonomous,
    cap_autonomy_level,
    derive_provenance,
)
from brain.cognitive.security.pseudonymizer import (
    ContactGazetteer,
    ContactProfile,
    Pseudonymizer,
    jaro_winkler_similarity,
    luhn_verify,
)

__all__ = [
    "Provenance",
    "derive_provenance",
    "can_execute_autonomous",
    "cap_autonomy_level",
    "ContactGazetteer",
    "ContactProfile",
    "Pseudonymizer",
    "luhn_verify",
    "jaro_winkler_similarity",
    "EgressGuard",
    "EgressResult",
    "OutputSanitizer",
    "ProvenanceActionGate",
    "evaluate_provenance_action_gate",
    "IRREVERSIBLE_ACTIONS",
]
