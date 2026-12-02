"""
src/brain/awareness/proactive/hooks/cognitive_hooks.py
═══════════════════════════════════════════════════════════════════════════════
Verified dynamic hooks into existing `src/brain/cognitive/` subsystems.
Imports high-level HW & veto maths, escalation ladder, EventSpine, screen diff,
acoustic coherence, Hawkes absence, and split-head / dual-ascent learners.
"""

from __future__ import annotations

import logging
from typing import Any, Dict

logger = logging.getLogger("AYU.Proactive.Hooks.Cognitive")

# High-level HW & Veto Mathematics (P-25, P-26, P-27)
from brain.cognitive.arbitration.timing import (  # noqa: E402
    HwSnapshot,
    SharedHwState,
    SlotForecast,
    TimingDecision,
    clamp,
    critical_channel,
    forecast_slots,
    plan_timing,
    receptivity,
    veto_class,
)

# Multi-Modal Escalation Ladder (AURA_PULSE -> HUD_NOTICE -> VOICE_INTERRUPT -> CRITICAL_ALERT)
from brain.cognitive.arbitration.escalation import (  # noqa: E402
    EscalationManager,
    NotificationChannel,
)

# High-Throughput In-Memory Event Spine
from brain.cognitive.sensory.bus import (  # noqa: E402
    EventSpine,
    SensorEvent,
    get_event_spine,
)

# Perceptual Screen Diff & Breakpoint Detector (Pure NumPy 2D-DCT pHash)
from brain.cognitive.sensory.screen_diff import (  # noqa: E402
    PerceptualScreenDiffDetector,
)

# Acoustic Coherence & Energy VAD
from brain.cognitive.sensory.vad_worker import (  # noqa: E402
    AcousticCoherenceAnalyzer,
    AcousticStateSnapshot,
    LightweightEnergyVAD,
)

# Diurnal Hawkes Absence & FDR Model
from brain.cognitive.sensory.hawkes import (  # noqa: E402
    DiurnalHawkesAbsenceDetector,
)

# Online Calibration & Receptivity-Conditioned Feedback
from brain.cognitive.learning.dual_ascent import (  # noqa: E402
    DualController,
)
from brain.cognitive.learning.feedback_router import (  # noqa: E402
    Labels,
    SplitHeadLearner,
    route_feedback,
)

# Expectation SLA & Attention Workspace
from brain.cognitive.attention.expectation_monitor import (  # noqa: E402
    ExpectationMonitor,
    OverdueExpectationAlert,
)


def probe_cognitive_hooks_health() -> Dict[str, Any]:
    """Verify all cognitive hook symbols are live and callable."""
    return {
        "timing_math": all(callable(fn) for fn in (veto_class, receptivity, forecast_slots, plan_timing)),
        "escalation": EscalationManager is not None and NotificationChannel is not None,
        "event_spine": callable(get_event_spine),
        "screen_diff": PerceptualScreenDiffDetector is not None,
        "acoustic_vad": AcousticCoherenceAnalyzer is not None and LightweightEnergyVAD is not None,
        "hawkes": DiurnalHawkesAbsenceDetector is not None,
        "learners": callable(route_feedback) and DualController is not None,
        "expectation_monitor": ExpectationMonitor is not None,
    }


__all__ = [
    "HwSnapshot",
    "SharedHwState",
    "SlotForecast",
    "TimingDecision",
    "clamp",
    "critical_channel",
    "forecast_slots",
    "plan_timing",
    "receptivity",
    "veto_class",
    "EscalationManager",
    "NotificationChannel",
    "EventSpine",
    "SensorEvent",
    "get_event_spine",
    "PerceptualScreenDiffDetector",
    "AcousticCoherenceAnalyzer",
    "AcousticStateSnapshot",
    "LightweightEnergyVAD",
    "DiurnalHawkesAbsenceDetector",
    "DualController",
    "Labels",
    "SplitHeadLearner",
    "route_feedback",
    "ExpectationMonitor",
    "OverdueExpectationAlert",
    "probe_cognitive_hooks_health",
]
