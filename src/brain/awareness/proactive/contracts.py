"""
src/brain/awareness/proactive/contracts.py
═══════════════════════════════════════════════════════════════════════════════
Canonical schemas and data contracts for the Proactive Awareness Subsystem.
Shared across hooks, POV producers, SituationEngine, SocialPolicyEngine,
CompanionPhrasing, and src/core/situation.py.
"""

from __future__ import annotations

import enum
import time
import uuid
from dataclasses import dataclass, field
from typing import Any


class ProactivePOV(str, enum.Enum):
    """Multi-dimensional origins of proactive signals."""

    COGNITIVE = "cognitive"
    SENSORY = "sensory"
    COMMUNICATION = "communication"
    MEMORY = "memory"
    SYSTEM = "system"
    ENVIRONMENTAL = "environmental"
    TEMPORAL = "temporal"


class UserFlowState(str, enum.Enum):
    """Real-time human intervenability & attention state."""

    HARD_VETO = "HARD_VETO"                      # Active call, screen share, OS DND, password input
    SPEAKING_OR_LISTENING = "SPEAKING_OR_LISTENING"  # VAD speech active, AI speaking, or echo tail
    DEEP_FLOW = "DEEP_FLOW"                      # Sustained focused typing/coding without breaks
    ACTIVE_TASK = "ACTIVE_TASK"                  # Active interaction/typing mid-action
    TASK_BREAKPOINT = "TASK_BREAKPOINT"          # Window transition or perceptual visual diff + pause
    RETURNED_FROM_AWAY = "RETURNED_FROM_AWAY"    # Idle > 5 min dropped back to active
    IDLE_PRESENT = "IDLE_PRESENT"                # Seated & idle at desk (12s..300s)
    AWAY = "AWAY"                                # Unattended (> 300s idle)


class ModalityTier(enum.IntEnum):
    """Graduated silence-first delivery ladder matching EscalationManager."""

    SILENT_RECORD = 0           # Log to memory/telemetry only
    ORB_AURA_PULSE = 1          # Subtle Holo Orb WebGL shader pulse (0 sound, 0 text)
    HUD_WHISPER = 2             # Non-blocking dashboard pill / chat drawer card
    SOFT_VOICE_NUDGE = 3        # Conversational check-in at TASK_BREAKPOINT / IDLE_PRESENT
    URGENT_VOICE_INTERRUPT = 4  # Immediate spoken interruption for critical events only


def resolve_max_tier(setting_key: str, default_max: ModalityTier) -> ModalityTier:
    """Promote `default_max` to Tier 3 (`SOFT_VOICE_NUDGE`) when `proactive.<setting_key>` is enabled."""
    if default_max >= ModalityTier.SOFT_VOICE_NUDGE:
        return default_max
    try:
        from core.settings import get_setting

        if bool(get_setting("proactive", setting_key, False)):
            return ModalityTier.SOFT_VOICE_NUDGE
    except Exception:
        pass
    return default_max


@dataclass
class ProactiveEvent:
    """Typed trigger emitted by any POV producer onto the proactive bus."""

    pov: ProactivePOV
    event_type: str
    title: str
    message: str
    severity: float = 0.40          # 0.0..1.0 impact severity
    urgency: float = 0.40           # 0.0..1.0 time sensitivity
    confidence: float = 0.80        # 0.0..1.0 trigger confidence
    dedup_key: str = ""
    topic: str = ""
    ttl_s: float = 1800.0
    requires_breakpoint: bool = True
    allow_coalesce: bool = True
    min_tier: ModalityTier = ModalityTier.SILENT_RECORD
    max_tier: ModalityTier = ModalityTier.SOFT_VOICE_NUDGE
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)
    event_id: str = field(default_factory=lambda: f"pev_{uuid.uuid4().hex[:10]}")

    def __post_init__(self) -> None:
        if not self.dedup_key:
            self.dedup_key = f"{self.pov.value}:{self.event_type}:{self.topic or self.title[:40]}".lower()
        if not self.topic:
            self.topic = self.event_type.lower()

    def is_expired(self, now: float | None = None) -> bool:
        curr = time.time() if now is None else now
        return (curr - self.created_at) > max(1.0, self.ttl_s)

    def decayed_priority(self, now: float | None = None) -> float:
        curr = time.time() if now is None else now
        age = max(0.0, curr - self.created_at)
        half_life = max(60.0, self.ttl_s * 0.5)
        decay = 0.5 ** (age / half_life)
        w_sev, w_urg, w_conf, aff = 0.45, 0.35, 0.20, 1.0
        try:
            from core.weights import get_weight

            w_sev = get_weight("proactive_event_score", "severity_weight", 0.45)
            w_urg = get_weight("proactive_event_score", "urgency_weight", 0.35)
            w_conf = get_weight("proactive_event_score", "confidence_weight", 0.20)
            aff = get_weight("proactive_category_affinity", self.event_type, 1.0)
        except Exception:
            pass
        base = w_sev * self.severity + w_urg * self.urgency + w_conf * self.confidence
        return float(min(1.0, max(0.0, base * aff * (0.35 + 0.65 * decay))))


@dataclass
class ScreenContext:
    """Lightweight privacy-safe view of what the user is working on right now."""

    process_name: str = ""
    window_title: str = ""
    category: str = "GENERAL"
    active_document: str = ""
    app_confidence: float = 0.0
    is_dev: bool = False
    is_comm: bool = False
    is_browser: bool = False
    is_sensitive: bool = False
    visual_diff_delta: int = 0
    visual_breakpoint: bool = False
    ui_context_preview: str = ""
    context_confidence: float = 0.0
    context_tier: str = "fallback"
    app_hint: str = ""


@dataclass
class SituationSnapshot:
    """Comprehensive live awareness state computed by SituationEngine."""

    timestamp: float
    flow_state: UserFlowState
    veto_class: str                     # ABSOLUTE | HARD | UNKNOWN | NONE
    r_soft: float                       # Unvetoed mathematical receptivity [0, 1]
    r_effective: float                  # Veto-gated receptivity [0, 1]
    intervenability: float              # Final situation intervenability score [0, 1]
    timing_action: str                  # ACT_NOW | DEFER | DIGEST
    recommended_delay_s: float
    idle_s: float
    vad_prob: float
    in_call: bool
    screen_share: bool
    dnd: bool
    password_focus: bool
    ai_speaking: bool
    focus_mode: bool
    window_switches_60s: int = 0
    frustration_score: float = 0.0      # Multi-signal real-world frustration [0, 1]
    frustration_driver: str = "none"    # error_loop | ping_pong | vocal_stress | input_agitation | negative_text | fatigue_strain
    mood_label: str = "calm"            # calm | focused | upbeat | frustrated | stressed | exhausted
    pad_affect: tuple[float, float, float] = (0.20, 0.20, 0.65)
    continuous_work_s: float = 0.0
    away_duration_s: float = 0.0
    dwell_s: float = 0.0
    unresponsive_hold: bool = False
    just_returned_from_hold: bool = False
    seconds_since_last_ai_turn: float = 999.0
    study_active: bool = False
    cross_device_state: str = "PC_ACTIVE"
    phone_app: str = ""
    active_error_signature: str = ""
    screen: ScreenContext = field(default_factory=ScreenContext)
    recent_event_summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": round(self.timestamp, 3),
            "flow_state": self.flow_state.value,
            "veto_class": self.veto_class,
            "r_soft": round(self.r_soft, 3),
            "r_effective": round(self.r_effective, 3),
            "intervenability": round(self.intervenability, 3),
            "timing_action": self.timing_action,
            "recommended_delay_s": round(self.recommended_delay_s, 1),
            "idle_s": round(self.idle_s, 2),
            "vad_prob": round(self.vad_prob, 3),
            "in_call": self.in_call,
            "screen_share": self.screen_share,
            "dnd": self.dnd,
            "password_focus": self.password_focus,
            "ai_speaking": self.ai_speaking,
            "focus_mode": self.focus_mode,
            "window_switches_60s": self.window_switches_60s,
            "frustration_score": round(self.frustration_score, 3),
            "frustration_driver": self.frustration_driver,
            "mood_label": self.mood_label,
            "pad_affect": [round(x, 3) for x in self.pad_affect],
            "continuous_work_s": round(self.continuous_work_s, 1),
            "dwell_s": round(self.dwell_s, 1),
            "unresponsive_hold": self.unresponsive_hold,
            "just_returned_from_hold": self.just_returned_from_hold,
            "study_active": self.study_active,
            "cross_device_state": self.cross_device_state,
            "phone_app": self.phone_app,
            "active_error_signature": self.active_error_signature,
            "recent_event_summary": self.recent_event_summary,
            "screen": {
                "process_name": self.screen.process_name,
                "category": self.screen.category,
                "active_document": self.screen.active_document,
                "is_sensitive": self.screen.is_sensitive,
                "visual_breakpoint": self.screen.visual_breakpoint,
                "ui_context_preview": self.screen.ui_context_preview,
                "context_confidence": round(self.screen.context_confidence, 3),
                "context_tier": self.screen.context_tier,
                "app_hint": self.screen.app_hint,
            },
        }


@dataclass
class SocialDecision:
    """Result of SocialPolicyEngine filtering an event or batch against SituationSnapshot."""

    action: str                     # DELIVER | DEFER | DROP | DIGEST
    tier: ModalityTier
    events: list[ProactiveEvent]
    reason: str
    coalesced: bool = False
    score: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class CompanionTurn:
    """Final human-phrased proactive intervention ready for DashUI / LiveSessionEngine."""

    turn_id: str
    tier: ModalityTier
    channel_name: str               # AURA_PULSE | HUD_NOTICE | VOICE_INTERRUPT | CRITICAL_ALERT
    spoken_prompt: str              # Prompt / phrasing for LiveSessionEngine.send_text_turn
    display_title: str
    display_body: str
    flow_state: UserFlowState
    events: list[ProactiveEvent]
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)
