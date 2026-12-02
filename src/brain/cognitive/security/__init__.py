"""
A.Y.U. Cognitive Engine Security Subsystem (v4.0)
════════════════════════════════════════════════
Provenance tracking, autonomy caps, gazetteer-first pseudonymizer, and fail-closed egress barriers.
"""

from brain.cognitive.security.provenance import (
    Provenance,
    derive_provenance,
    can_execute_autonomous,
    cap_autonomy_level,
)
from brain.cognitive.security.pseudonymizer import (
    ContactGazetteer,
    ContactProfile,
    Pseudonymizer,
    luhn_verify,
    jaro_winkler_similarity,
)
from brain.cognitive.security.egress_guard import (
    EgressGuard,
    EgressResult,
    OutputSanitizer,
)
from brain.cognitive.security.action_gate import (
    ProvenanceActionGate,
    evaluate_provenance_action_gate,
    IRREVERSIBLE_ACTIONS,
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
