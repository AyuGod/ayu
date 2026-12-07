"""
src/helpers/ai/learning/__init__.py
═══════════════════════════════════════════════════════════════════════════════
A.Y.U. Experiential Mistake Learning & Immunity Subsystem.
Owns `learning.db`, `MistakeVault`, and `ReflexionEngine` — catches AI mistakes
(automatically or via user correction) and prevents repeating them.
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import logging
import threading
from typing import Any

from helpers.ai.learning.db import LEARNING_DB_PATH, LearningDBManager
from helpers.ai.learning.mistake_vault import (
    FailureIncident,
    MistakeVault,
    ResolvedEntity,
)
from helpers.ai.learning.reflexion_engine import (
    DetectionMethod,
    FeedbackDetectionResult,
    PostMortemSummary,
    ReflexionEngine,
)

logger = logging.getLogger("AYU.Helpers.AI.Learning")


class LearningEngine:
    """Unified Facade for A.Y.U. Mistake Learning & Immunity."""

    _instance: LearningEngine | None = None
    _lock = threading.RLock()

    def __init__(self, db_manager: LearningDBManager | None = None):
        self.db = db_manager or LearningDBManager.get_instance()
        self.vault = MistakeVault(self.db)
        self.reflexion = ReflexionEngine(self.vault)
        logger.info("[LearningEngine] Initialized experiential mistake-learning engine.")

    @classmethod
    def get_instance(cls, db_manager: LearningDBManager | None = None) -> LearningEngine:
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls(db_manager)
            return cls._instance

    def learn_from_mistake(
        self,
        faulty_target: str,
        actual_target: str,
        entity_type: str = "DIRECTORY",
        trigger_intent: str = "tool_failure",
        user_feedback: str = "",
    ) -> PostMortemSummary:
        """Executes post-mortem RCA and permanently vaccinates the mistake."""
        return self.reflexion.process_correction(
            faulty_target=faulty_target,
            actual_target=actual_target,
            entity_type=entity_type,
            trigger_intent=trigger_intent,
            user_feedback=user_feedback,
        )

    def lookup_immunity(self, raw_alias: str, entity_type: str | None = None) -> ResolvedEntity | None:
        """Instant sub-millisecond check against learned mistake aliases."""
        return self.vault.lookup_alias(raw_alias, entity_type=entity_type)

    def detect_user_correction(
        self,
        utterance: str,
        prior_action_failed: bool = False,
        context: dict[str, Any] | None = None,
    ) -> FeedbackDetectionResult:
        """Evaluates if user utterance indicates the AI made a mistake."""
        return self.reflexion.detect_feedback(
            text=utterance,
            prior_action_failed=prior_action_failed,
            context=context,
        )

    def post_mortem_and_learn(
        self,
        faulty_target: str,
        actual_target: str,
        entity_type: str = "DIRECTORY",
        trigger_intent: str = "auto_reflection",
        user_feedback: str = "",
    ) -> PostMortemSummary:
        """Alias for learn_from_mistake()."""
        return self.learn_from_mistake(
            faulty_target=faulty_target,
            actual_target=actual_target,
            entity_type=entity_type,
            trigger_intent=trigger_intent,
            user_feedback=user_feedback,
        )


__all__ = [
    "DetectionMethod",
    "FailureIncident",
    "FeedbackDetectionResult",
    "LEARNING_DB_PATH",
    "LearningDBManager",
    "LearningEngine",
    "MistakeVault",
    "PostMortemSummary",
    "ReflexionEngine",
    "ResolvedEntity",
]
