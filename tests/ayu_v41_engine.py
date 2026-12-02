"""
A.Y.U. v4.1 — Hardened Chief of Staff Modular Integration Gateway
═════════════════════════════════════════════════════════════════
Exposes the hardened, modular v4.1 cognitive subsystems from src/brain/cognitive:
  - Memory: ColdArchive, HotIndex, CommitmentLedger, ExposureTracker, SessionBaseline
  - Security: Provenance, Pseudonymizer, ConfirmationAuthority, BridgeValidator
  - Attention: SalienceEngine, PlattCalibrator, QuarantineGate, SituationStore
  - Arbitration: AttentionWorkspace, TimingArbiter, TokenBucket, DigestStore
  - Learning: DualController, SplitHeadLearner, Causal Uplift Review
  - Orchestration: AyuEngine, CognitiveEngineV3
"""

from __future__ import annotations

import os
import struct
import sys

# Ensure src is on sys.path
_SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "src"))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

# 1. Config & Knobs
from brain.cognitive.core.knobs import (
    Params,
    CompiledParams,
    compile_knobs,
    clamp,
)

# 2. Security, Provenance & AddressBook
from brain.cognitive.security.provenance import (
    Prov,
    Provenance,
    derive_provenance as meet,
)
from brain.cognitive.security.pseudonymizer import (
    Identity,
    AddressBook,
    Pseudonymizer,
    luhn_ok,
    luhn_verify,
    verhoeff_ok,
    verhoeff_check_digit,
    jaro_winkler,
    jaro_winkler_similarity,
    scrub_secrets,
)
from brain.cognitive.security.action_gate import (
    ConfirmationAuthority,
    ActionGate,
    GateDecision,
    action_cap,
    SplitConformal,
    IRREVERSIBLE,
    evaluate_provenance_action_gate,
)

# 3. Sensory & Coverage
from brain.cognitive.sensory.coverage import (
    CoverageMonitor,
    SensorCoverageMonitor,
    ONLINE,
    DEGRADED,
    OFFLINE,
    MDM_BLOCKED,
    UNSUPPORTED,
)
from brain.cognitive.sensory.phone_bridge import (
    PhoneBridge,
    BridgeValidator,
    BridgeError,
)

# 4. Attention & Salience
from brain.cognitive.attention.salience import (
    SalienceEngine,
    BoundedTrustSalienceEngine,
    SalienceResult,
    PlattCalibrator,
    urgency_calibrator_default,
    QuarantineGate,
    SenderStats,
    sender_trust,
    TokenBucket,
    sigmoid,
)
from brain.cognitive.attention.situations import (
    SituationStore,
    SituationTracker,
    Situation,
    EvidenceItem,
    FireDecision,
)

# 5. Commitments
from brain.cognitive.memory.commitment_engine import (
    CommitmentLedger,
    SplitStateCommitmentEngine,
    Commitment,
    DurableJournal,
    Label,
    analyze_outgoing,
    parse_deadline,
)

# 6. Theory of Mind
from brain.cognitive.memory.tom import (
    ExposureTracker,
    TheoryOfMindModel,
)

# 7. Episodic Archive & Embedding
from brain.cognitive.memory.episodic import (
    ColdArchive,
    HotIndex,
    HashingEmbedder,
    quantize_int8,
    dequantize,
    dequantize_int8,
)
from brain.cognitive.memory.session_baseline import SessionBaseline
from brain.cognitive.memory.schema import (
    open_db,
    init_database,
    SCHEMA_SQL,
)

# 8. Arbitration & Timing
from brain.cognitive.arbitration.workspace import (
    AttentionWorkspace,
    Proposal,
    DigestStore,
    arbitrate,
    knapsack_exact,
)
from brain.cognitive.arbitration.timing import (
    SharedHwState,
    HwSnapshot,
    TimingArbiter,
    veto_class,
    receptivity,
    critical_channel,
    forecast_slots,
    plan_timing,
    SlotForecast,
    TimingDecision,
)

# 9. Learning & Dual Controller
from brain.cognitive.learning.dual_ascent import (
    DualController,
    DualAscentCalibrator,
)
from brain.cognitive.learning.feedback_router import (
    Labels,
    route_feedback,
    route_feedback_labels,
    delivery_propensity,
    select_uplift_cards,
    uplift_labels,
    FeatureSnapshot,
    SplitHeadLearner,
    required_n,
    net_value_lcb,
    wilson_upper,
)

# 10. Orchestrator & Self-Check Execution
from brain.cognitive.execution.self_check import (
    DeliberationSelfCheck,
    ReversibilityRisk,
    InterventionStance,
    SelfCheckValidator,
    SelfCheckPromptBuilder,
    ValidatedDecision,
)
from brain.cognitive.core.engine import (
    AyuEngine,
    CognitiveEngineV3,
    CognitiveEngineV35,
    Incoming,
    Outcome,
    Delivery,
    H,
    DAY,
    INF,
    IST,
    unit,
    logit,
)

__all__ = [
    "Params",
    "CompiledParams",
    "compile_knobs",
    "clamp",
    "Prov",
    "Provenance",
    "meet",
    "Identity",
    "AddressBook",
    "Pseudonymizer",
    "luhn_ok",
    "luhn_verify",
    "verhoeff_ok",
    "verhoeff_check_digit",
    "jaro_winkler",
    "jaro_winkler_similarity",
    "scrub_secrets",
    "ConfirmationAuthority",
    "ActionGate",
    "GateDecision",
    "action_cap",
    "evaluate_provenance_action_gate",
    "SplitConformal",
    "IRREVERSIBLE",
    "DeliberationSelfCheck",
    "ReversibilityRisk",
    "InterventionStance",
    "SelfCheckValidator",
    "SelfCheckPromptBuilder",
    "ValidatedDecision",
    "struct",
    "CoverageMonitor",
    "SensorCoverageMonitor",
    "ONLINE",
    "DEGRADED",
    "OFFLINE",
    "MDM_BLOCKED",
    "UNSUPPORTED",
    "PhoneBridge",
    "BridgeValidator",
    "BridgeError",
    "SalienceEngine",
    "BoundedTrustSalienceEngine",
    "SalienceResult",
    "PlattCalibrator",
    "urgency_calibrator_default",
    "QuarantineGate",
    "SenderStats",
    "sender_trust",
    "TokenBucket",
    "sigmoid",
    "SituationStore",
    "SituationTracker",
    "Situation",
    "EvidenceItem",
    "FireDecision",
    "CommitmentLedger",
    "SplitStateCommitmentEngine",
    "Commitment",
    "DurableJournal",
    "Label",
    "analyze_outgoing",
    "parse_deadline",
    "ExposureTracker",
    "TheoryOfMindModel",
    "ColdArchive",
    "HotIndex",
    "HashingEmbedder",
    "quantize_int8",
    "dequantize",
    "dequantize_int8",
    "SessionBaseline",
    "open_db",
    "init_database",
    "SCHEMA_SQL",
    "AttentionWorkspace",
    "Proposal",
    "DigestStore",
    "arbitrate",
    "knapsack_exact",
    "SharedHwState",
    "HwSnapshot",
    "TimingArbiter",
    "veto_class",
    "receptivity",
    "critical_channel",
    "forecast_slots",
    "plan_timing",
    "SlotForecast",
    "TimingDecision",
    "DualController",
    "DualAscentCalibrator",
    "Labels",
    "route_feedback",
    "route_feedback_labels",
    "delivery_propensity",
    "select_uplift_cards",
    "uplift_labels",
    "FeatureSnapshot",
    "SplitHeadLearner",
    "required_n",
    "net_value_lcb",
    "wilson_upper",
    "AyuEngine",
    "CognitiveEngineV3",
    "CognitiveEngineV35",
    "Incoming",
    "Outcome",
    "Delivery",
    "H",
    "DAY",
    "INF",
    "IST",
    "unit",
    "logit",
]
