"""
A.Y.U. Cognitive Engine — Sensory Layer Subpackage
══════════════════════════════════════════════════
Sensory bus, VAD acoustic analysis, screen diff hashing, pseudonymization,
and diurnal-weekend Hawkes absence detection.
"""

from brain.cognitive.sensory.activity_timeline import ActivityTimeline, TimelineEntry
from brain.cognitive.sensory.bus import (
    EventSpine,
    SensorEvent,
    get_event_spine,
)
from brain.cognitive.sensory.coverage import (
    ChannelCoverageRecord,
    ChannelStatus,
    SensorCoverageMonitor,
)
from brain.cognitive.sensory.hawkes import ContactArrivalHistory, DiurnalHawkesAbsenceDetector
from brain.cognitive.sensory.local_ocr import LocalOcrReader, extract_active_window_text_ocr, ocr_backend_name
from brain.cognitive.sensory.privacy_gate import (
    PrivacyVerdict,
    check_extracted_text_privacy,
    evaluate_privacy_gate,
)
from connections.phone.phone_bridge import (
    MobileNotificationEnvelope,
    PhoneBridge,
)
from brain.cognitive.sensory.pseudonymizer import ReversiblePseudonymizer
from brain.cognitive.sensory.screen_diff import PerceptualScreenDiffDetector
from brain.cognitive.sensory.screen_glimpse import GlimpseResult, ScreenGlimpseReader
from brain.cognitive.sensory.vad_worker import AcousticCoherenceAnalyzer

__all__ = [
    "ActivityTimeline",
    "TimelineEntry",
    "SensorEvent",
    "EventSpine",
    "get_event_spine",
    "PerceptualScreenDiffDetector",
    "ScreenGlimpseReader",
    "GlimpseResult",
    "LocalOcrReader",
    "extract_active_window_text_ocr",
    "ocr_backend_name",
    "PrivacyVerdict",
    "evaluate_privacy_gate",
    "check_extracted_text_privacy",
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
