"""
src/brain/awareness/proactive/__init__.py
═══════════════════════════════════════════════════════════════════════════════
Next-Level Multi-Dimensional Proactive Awareness Architecture for A.Y.U.
"""

from .adapter import ProactiveAdapter
from .contracts import (
    CompanionTurn,
    ModalityTier,
    ProactiveEvent,
    ProactivePOV,
    ScreenContext,
    SituationSnapshot,
    SocialDecision,
    UserFlowState,
)
from .coordinator import ProactiveCoordinator
from .emotion import AffectiveState, AffectiveStateEngine, CareStance
from .reasoning import PreSpeechReasoner, ReasoningTrace
from .situation import SituationEngine
from .social_policy import SocialPolicyEngine
from .startup import StartupContext, StartupGreeter, build_startup_greeting_prompt

__all__ = [
    "AffectiveState",
    "AffectiveStateEngine",
    "CareStance",
    "CompanionTurn",
    "ModalityTier",
    "PreSpeechReasoner",
    "ProactiveAdapter",
    "ProactiveCoordinator",
    "ProactiveEvent",
    "ProactivePOV",
    "ReasoningTrace",
    "ScreenContext",
    "SituationEngine",
    "SituationSnapshot",
    "SocialDecision",
    "SocialPolicyEngine",
    "StartupContext",
    "StartupGreeter",
    "UserFlowState",
    "build_startup_greeting_prompt",
]
