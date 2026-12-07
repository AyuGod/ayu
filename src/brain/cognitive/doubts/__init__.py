"""
src/brain/cognitive/doubts/__init__.py
═══════════════════════════════════════════════════════════════════════════════
A.Y.U. Universal Cognitive Doubts & Pre-Flight Grounding Subsystem.
Detects ambiguity before execution (across paths, apps, devices, contacts,
tools, symbols, and intents) and asks the user before proceeding.
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Sequence
from typing import Any

from brain.cognitive.doubts.doubt_clarifier import (
    ClarificationPrompt,
    DoubtClarifier,
    EntityVocab,
    LocalePack,
    LocaleRegistry,
    clean_acoustic_name,
    detect_locale,
    join_natural_list,
)
from brain.cognitive.doubts.grounding_resolver import (
    AppGroundingProvider,
    ContactGroundingProvider,
    DeviceGroundingProvider,
    GroundingDecision,
    GroundingProvider,
    GroundingResolver,
    GroundingResult,
    PathGroundingProvider,
    compute_similarity,
    normalize_slug,
)
from helpers.ai.learning.mistake_vault import MistakeVault

logger = logging.getLogger("AYU.Cognitive.Doubts")


class DoubtEngine:
    """Unified Facade for A.Y.U. Pre-Flight Grounding & Universal Spoken Doubt Clarification."""

    _instance: DoubtEngine | None = None
    _lock = threading.RLock()

    def __init__(self, vault: MistakeVault | None = None):
        self.vault = vault or MistakeVault()
        self.grounding = GroundingResolver(self.vault)
        self.clarifier = DoubtClarifier(self.vault)
        logger.info("[DoubtEngine] Initialized universal cognitive doubts engine.")

    @classmethod
    def get_instance(cls, vault: MistakeVault | None = None) -> DoubtEngine:
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls(vault)
            return cls._instance

    def ground_target(
        self,
        raw_target: str,
        entity_type: str | None = None,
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

    def clarify_any(
        self,
        raw_target: str,
        entity_type: str = "GENERAL",
        candidates: Sequence[tuple[str, float] | str | dict[str, Any]] | None = None,
        context_hint: str = "",
        language: str | None = None,
    ) -> ClarificationPrompt:
        """Generates spoken clarification for any entity type (tool, symbol, intent, setting, etc.)."""
        return self.clarifier.clarify_any(
            raw_target=raw_target,
            entity_type=entity_type,
            candidates=candidates,
            context_hint=context_hint,
            language=language,
        )

    def clarify_tool_choice(
        self,
        user_query: str,
        candidate_tools: Sequence[str | tuple[str, float] | dict[str, Any]],
        language: str | None = None,
    ) -> ClarificationPrompt:
        """Generates spoken clarification when multiple candidate tools overlap."""
        return self.clarifier.clarify_tool_choice(
            user_query=user_query,
            candidate_tools=candidate_tools,
            language=language,
        )

    def should_ask(self, key: str, ttl_s: float = 120.0) -> bool:
        """Anti-nag cooldown check to avoid repeatedly asking about the same ambiguity."""
        return self.clarifier.should_ask(key, ttl_s=ttl_s)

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


__all__ = [
    "AppGroundingProvider",
    "ClarificationPrompt",
    "ContactGroundingProvider",
    "DeviceGroundingProvider",
    "DoubtClarifier",
    "DoubtEngine",
    "EntityVocab",
    "GroundingDecision",
    "GroundingProvider",
    "GroundingResolver",
    "GroundingResult",
    "LocalePack",
    "LocaleRegistry",
    "PathGroundingProvider",
    "clean_acoustic_name",
    "compute_similarity",
    "detect_locale",
    "join_natural_list",
    "normalize_slug",
]
