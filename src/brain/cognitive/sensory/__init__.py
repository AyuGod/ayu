"""
A.Y.U. Cognitive Engine — Sensory Layer Subpackage
══════════════════════════════════════════════════
Sensory bus, VAD acoustic analysis, screen diff hashing, pseudonymization,
and diurnal-weekend Hawkes absence detection.
"""

from brain.cognitive.sensory.bus import (
    SensorEvent,
    EventSpine,
    get_event_spine,
)
from brain.cognitive.sensory.screen_diff import PerceptualScreenDiffDetector
from brain.cognitive.sensory.vad_worker import AcousticCoherenceAnalyzer
from brain.cognitive.sensory.pseudonymizer import ReversiblePseudonymizer
from brain.cognitive.sensory.hawkes import DiurnalHawkesAbsenceDetector, ContactArrivalHistory

from brain.cognitive.sensory.coverage import (
    SensorCoverageMonitor,
    ChannelStatus,
    ChannelCoverageRecord,
)
from brain.cognitive.sensory.phone_bridge import (
    PhoneBridge,
    MobileNotificationEnvelope,
)

__all__ = [
    "SensorEvent",
    "EventSpine",
    "get_event_spine",
    "PerceptualScreenDiffDetector",
    "AcousticCoherenceAnalyzer",
    "ReversiblePseudonymizer",
    "DiurnalHawkesAbsenceDetector",
    "ContactArrivalHistory",
    "SensorCoverageMonitor",
    "ChannelStatus",
    "ChannelCoverageRecord",
    "PhoneBridge",
    "MobileNotificationEnvelope",
]
