"""
src/helpers/ai/learning/__init__.py
═══════════════════════════════════════════════════════════════════════════════
A.Y.U. Unified Experiential Learning Subsystem.
Located in src/helpers/ai/learning/.

Co-located with interceptor, locator, and micro_reflection to form the
complete AI execution, observation, and self-correcting toolchain.
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Dict, List, Optional, Tuple

from helpers.ai.learning.db import LearningDBManager, LEARNING_DB_PATH
from helpers.ai.learning.doubt_clarifier import (
    ClarificationPrompt,
    DoubtClarifier,
    EntityVocab,
    LocalePack,
    LocaleRegistry,
)
from helpers.ai.learning.grounding_resolver import (
    GroundingDecision,
    GroundingResolver,
    GroundingResult,
    compute_similarity,
    normalize_slug,
)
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
    """Unified Facade for the A.Y.U. Learning & Mistake Immunity Subsystem."""

    _instance: Optional["LearningEngine"] = None
    _lock = threading.RLock()

    def __init__(self, db_manager: Optional[LearningDBManager] = None):
        self.db = db_manager or LearningDBManager.get_instance()
        self.vault = MistakeVault(self.db)
        self.grounding = GroundingResolver(self.vault)
        self.clarifier = DoubtClarifier(self.vault)
        self.reflexion = ReflexionEngine(self.vault)
        logger.info("[LearningEngine] Initialized unified learning engine under helpers.ai.learning.")

    @classmethod
    def get_instance(cls, db_manager: Optional[LearningDBManager] = None) -> "LearningEngine":
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls(db_manager)
            return cls._instance

    # ── High-Level Public API ─────────────────────────────────────────────────

    def ground_target(
        self,
        raw_target: str,
        entity_type: Optional[str] = None,
    ) -> GroundingResult:
        """Grounds an unverified target before tool execution."""
        return self.grounding.resolve(raw_target, entity_type=entity_type)

    def clarify_doubt(
        self,
        grounding_result: GroundingResult,
        language: str = "hi-en",
    ) -> ClarificationPrompt:
        """Generates spoken clarification text when grounding_result.decision == DOUBT."""
        return self.clarifier.generate_prompt(grounding_result, language=language)

    def resolve_doubt(
        self,
        raw_alias: str,
        confirmed_target: str,
        entity_type: str = "DIRECTORY",
    ) -> str:
        """Saves user's spoken confirmation permanently into learning.db."""
        return self.clarifier.resolve_with_user_answer(
            raw_alias=raw_alias,
            confirmed_target=confirmed_target,
            entity_type=entity_type,
        )

    def learn_from_mistake(
        self,
        faulty_target: str,
        actual_target: str,
        entity_type: str = "DIRECTORY",
        trigger_intent: str = "manual_correction",
        user_feedback: str = "",
    ) -> PostMortemSummary:
        """Runs post-mortem RCA and immunizes the agent against repeating the mistake."""
        return self.reflexion.process_correction(
            faulty_target=faulty_target,
            actual_target=actual_target,
            entity_type=entity_type,
            trigger_intent=trigger_intent,
            user_feedback=user_feedback,
        )

    def lookup_immunity(
        self,
        raw_alias: str,
        entity_type: Optional[str] = None,
    ) -> Optional[ResolvedEntity]:
        """Checks if a target has a vaccinated alias in learning.db."""
        return self.vault.lookup_alias(raw_alias, entity_type=entity_type)


__all__ = [
    "LearningEngine",
    "GroundingDecision",
    "GroundingResult",
    "ClarificationPrompt",
    "PostMortemSummary",
    "ResolvedEntity",
    "FailureIncident",
    "FeedbackDetectionResult",
    "DetectionMethod",
    "MistakeVault",
    "GroundingResolver",
    "DoubtClarifier",
    "ReflexionEngine",
    "LearningDBManager",
    "LocalePack",
    "LocaleRegistry",
    "EntityVocab",
    "compute_similarity",
    "normalize_slug",
]

