"""
A.Y.U. Cognitive Engine — Core Orchestration Subpackage
═══════════════════════════════════════════════════════
Consolidated cognitive state, rules engine, and master coordinator.
"""

from brain.cognitive.core.config import (
    CognitiveConfig,
    EmbedderSpec,
    get_cognitive_config,
    set_cognitive_config,
)
from brain.cognitive.core.rules import (
    ExplicitUserRules,
    RuleEvaluationResult,
)
from brain.cognitive.core.state import (
    CognitiveStateManager,
    CognitiveStateSnapshot,
)

_ENGINE_EXPORTS = {
    "AyuEngine",
    "CognitiveEngineV3",
    "CognitiveEngineV35",
    "EngineDecision",
    "get_cognitive_engine",
}


def __getattr__(name: str):
    if name in _ENGINE_EXPORTS:
        from brain.cognitive.core import engine as _engine
        return getattr(_engine, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

__all__ = [
    "CognitiveConfig",
    "EmbedderSpec",
    "get_cognitive_config",
    "set_cognitive_config",
    "CognitiveStateSnapshot",
    "CognitiveStateManager",
    "ExplicitUserRules",
    "RuleEvaluationResult",
    "AyuEngine",
    "CognitiveEngineV3",
    "CognitiveEngineV35",
    "EngineDecision",
    "get_cognitive_engine",
]
