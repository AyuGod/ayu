"""
src/brain/cognitive/doubts/doubt_clarifier.py
═══════════════════════════════════════════════════════════════════════════════
Universal Multilingual Spoken Doubt & Disambiguation Engine for A.Y.U.
Translates technical ambiguity into context-aware spoken questions in ANY language.

Architecture:
- Pluggable LocalePack Registry (supports English, Hinglish, Hindi, Spanish, French, German + custom).
- Extensible via register_locale() without altering core logic.
- Dynamic entity vocabulary (including tool, symbol, intent, setting) and acoustic path sanitization.
- Auto locale detection via detect_locale() and anti-nag cooldown via should_ask().
- Clean fallback chain: Requested Locale -> Configured Default -> English.
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import functools
import logging
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from brain.cognitive.doubts.grounding_resolver import GroundingDecision, GroundingResult
from helpers.ai.learning.mistake_vault import MistakeVault

logger = logging.getLogger("AYU.Cognitive.Doubts.Clarifier")

_LINGUA_DETECTOR: Any = None
_LINGUA_LOCK = threading.Lock()


def _get_lingua_detector() -> Any:
    global _LINGUA_DETECTOR
    if _LINGUA_DETECTOR is not None:
        return _LINGUA_DETECTOR
    with _LINGUA_LOCK:
        if _LINGUA_DETECTOR is not None:
            return _LINGUA_DETECTOR
        try:
            from lingua import LanguageDetectorBuilder

            _LINGUA_DETECTOR = LanguageDetectorBuilder.from_all_languages().build()
        except Exception:
            _LINGUA_DETECTOR = False
    return _LINGUA_DETECTOR


@functools.lru_cache(maxsize=256)
def detect_locale(text: str, default: str = "en") -> str:
    """Zero-regex multilingual locale detection backed by `lingua` (75+ languages)."""
    clean = (text or "").strip()
    if not clean:
        return default

    detector = _get_lingua_detector()
    if detector:
        try:
            lang = detector.detect_language_of(clean)
            if lang is not None:
                return str(lang.iso_code_639_1.name).lower()
        except Exception:
            pass

    return default


@dataclass
class EntityVocab:
    noun: str
    noun_plural: str
    verb: str
    pronoun: str = "which"


@dataclass
class LocalePack:
    code: str
    name: str
    single_suggestion: str
    multiple_choices: str
    conjunction: str
    vocabulary: dict[str, EntityVocab] = field(default_factory=dict)
    open_clarification: str = "Could you please clarify what you mean by '{orig}'?"

    def get_vocab(self, entity_type: str) -> EntityVocab:
        clean = (entity_type or "").lower().strip()
        if clean in self.vocabulary:
            return self.vocabulary[clean]

        derived_noun = clean.replace("_", " ").split()[-1] if clean else "item"
        return EntityVocab(
            noun=derived_noun,
            noun_plural=f"{derived_noun}s",
            verb="use",
            pronoun="which",
        )


@dataclass
class ClarificationPrompt:
    spoken_text: str
    original_target: str
    suggested_target: str
    candidates: list[tuple[str, float]]
    entity_type: str
    language: str


# ── Acoustic Cleaners ─────────────────────────────────────────────────────────

def clean_acoustic_name(raw_name: str) -> str:
    """Strips path prefixes, URLs, and executables into natural spoken names."""
    if not raw_name:
        return ""
    text = raw_name.strip()
    if "/" in text or "\\" in text:
        text = Path(text).name or text
    if text.lower().endswith((".exe", ".bat", ".cmd", ".sh")):
        text = text.rsplit(".", 1)[0]
    return text.strip()


def join_natural_list(items: list[str], conjunction: str = "and") -> str:
    """Joins candidate names with the locale's natural conjunction."""
    clean_items = [f"'{clean_acoustic_name(x)}'" for x in items if x]
    if not clean_items:
        return ""
    if len(clean_items) == 1:
        return clean_items[0]
    if len(clean_items) == 2:
        return f"{clean_items[0]} {conjunction} {clean_items[1]}"
    return f"{', '.join(clean_items[:-1])}, {conjunction} {clean_items[-1]}"


# ── Default English Pack & Dynamic Locale Registry ───────────────────────────

def _english_default_pack() -> LocalePack:
    """Clean English fallback pack; all other languages use dynamic LLM-native directives or register_locale()."""
    return LocalePack(
        code="en",
        name="English",
        single_suggestion="I couldn't find '{orig}', but I found '{sugg}'. Did you mean this {noun}?",
        multiple_choices="I found {count} matching {noun_plural}: {options}. Which one would you like to {verb}?",
        conjunction="and",
        open_clarification="Could you please clarify what you mean by '{orig}'?",
        vocabulary={
            "directory": EntityVocab(noun="folder", noun_plural="folders", verb="search in", pronoun="which one"),
            "file": EntityVocab(noun="file", noun_plural="files", verb="open", pronoun="which one"),
            "app": EntityVocab(noun="application", noun_plural="applications", verb="launch", pronoun="which one"),
            "contact": EntityVocab(noun="contact", noun_plural="contacts", verb="contact", pronoun="who"),
            "device": EntityVocab(noun="device", noun_plural="devices", verb="switch to", pronoun="which one"),
            "command": EntityVocab(noun="command", noun_plural="commands", verb="run", pronoun="which one"),
            "tool": EntityVocab(noun="tool", noun_plural="tools", verb="use", pronoun="which one"),
            "symbol": EntityVocab(noun="symbol", noun_plural="symbols", verb="inspect", pronoun="which one"),
            "intent": EntityVocab(noun="intent", noun_plural="intents", verb="choose", pronoun="which one"),
            "setting": EntityVocab(noun="setting", noun_plural="settings", verb="update", pronoun="which one"),
        },
    )


class LocaleRegistry:
    """Manages custom registered locale packs with English default fallback."""

    def __init__(self):
        self._locales: dict[str, LocalePack] = {"en": _english_default_pack()}

    def register_locale(self, code: str, pack: LocalePack) -> None:
        """Dynamically registers or updates a language pack."""
        self._locales[code.lower().strip()] = pack

    def has_pack(self, code: str) -> bool:
        c = (code or "").lower().strip()
        if c in self._locales:
            return True
        prefix = c.split("-")[0].split("_")[0]
        return prefix in self._locales

    def resolve(self, code: str) -> LocalePack:
        """Resolves a registered locale pack, falling back to English."""
        c = (code or "en").lower().strip()
        if c in self._locales:
            return self._locales[c]
        prefix = c.split("-")[0].split("_")[0]
        if prefix in self._locales:
            return self._locales[prefix]
        return self._locales["en"]


# ── Universal Doubt Clarifier Engine ──────────────────────────────────────────

class DoubtClarifier:
    """Universal, multilingual spoken clarification question generator."""

    def __init__(
        self,
        vault: MistakeVault | None = None,
        registry: LocaleRegistry | None = None,
        cluster_delta: float = 0.12,
        max_spoken_options: int = 3,
    ):
        self.vault = vault or MistakeVault()
        self.registry = registry or LocaleRegistry()
        self.cluster_delta = cluster_delta
        self.max_spoken_options = max_spoken_options
        self._ask_lock = threading.RLock()
        self._asked_timestamps: dict[str, float] = {}

    def should_ask(self, key: str, ttl_s: float = 120.0) -> bool:
        """Anti-nag cooldown gate: returns True once per key within ttl_s seconds."""
        norm_key = (key or "").strip().lower()
        now = time.monotonic()
        with self._ask_lock:
            if ttl_s > 0:
                last_ts = self._asked_timestamps.get(norm_key)
                if last_ts is not None and (now - last_ts) < ttl_s:
                    return False
            self._asked_timestamps[norm_key] = now
            if len(self._asked_timestamps) > 512:
                cutoff = now - max(ttl_s, 300.0)
                self._asked_timestamps = {
                    k: v for k, v in self._asked_timestamps.items() if v >= cutoff
                }
            return True

    def reset_cooldown(self, key: str | None = None) -> None:
        """Clears anti-nag cooldown for a single key or all keys."""
        with self._ask_lock:
            if key is None:
                self._asked_timestamps.clear()
            else:
                self._asked_timestamps.pop((key or "").strip().lower(), None)

    @staticmethod
    def _normalize_candidates(
        candidates: Sequence[tuple[str, float] | str | dict[str, Any]] | None,
    ) -> list[tuple[str, float]]:
        if not candidates:
            return []
        norm: list[tuple[str, float]] = []
        for idx, item in enumerate(candidates):
            if isinstance(item, tuple) and len(item) >= 2:
                name = str(item[0]).strip()
                if name:
                    norm.append((name, float(item[1])))
            elif isinstance(item, dict):
                name = str(item.get("name") or item.get("tool_name") or item.get("target") or "").strip()
                score = float(item.get("score", round(0.85 - idx * 0.02, 3)))
                if name:
                    norm.append((name, score))
            else:
                name = str(item).strip()
                if name:
                    norm.append((name, round(0.85 - idx * 0.02, 3)))
        return norm

    def generate_prompt(
        self,
        grounding: GroundingResult,
        language: str = "hi-en",
    ) -> ClarificationPrompt:
        """Synthesizes a natural, grammatical spoken question in ANY language."""
        raw_lang = (language or "en").strip()
        has_native_pack = self.registry.has_pack(raw_lang)
        locale = self.registry.resolve(raw_lang)
        orig = grounding.original_target
        resolved = grounding.resolved_target
        etype = grounding.entity_type
        cands = grounding.candidates or []

        vocab = locale.get_vocab(etype)

        top_cluster: list[str] = []
        if cands:
            top_score = cands[0][1]
            for cand_path, score in cands[:self.max_spoken_options]:
                if abs(top_score - score) <= self.cluster_delta:
                    top_cluster.append(cand_path)

        if not has_native_pack:
            # Universal LLM-native directive for any language outside built-in packs (ar, ja, ko, zh, ru, ta, etc.)
            if len(top_cluster) >= 2:
                opts = ", ".join(clean_acoustic_name(c) for c in top_cluster)
                spoken = f"[Ask the user naturally in language '{raw_lang}': which {etype.lower()} did they mean among {opts}?]"
            elif not cands and (not resolved or clean_acoustic_name(resolved) == clean_acoustic_name(orig)):
                spoken = f"[Ask the user naturally in language '{raw_lang}': please clarify what they mean by '{clean_acoustic_name(orig) or orig}'.]"
            else:
                spoken = f"[Ask the user naturally in language '{raw_lang}': could not find '{clean_acoustic_name(orig)}', did they mean '{clean_acoustic_name(resolved)}'?]"
            return ClarificationPrompt(
                spoken_text=spoken,
                original_target=orig,
                suggested_target=resolved,
                candidates=cands,
                entity_type=etype,
                language=raw_lang,
            )

        if len(top_cluster) >= 2:
            options_text = join_natural_list(top_cluster, conjunction=locale.conjunction)
            spoken = locale.multiple_choices.format(
                count=len(top_cluster),
                noun=vocab.noun,
                noun_plural=vocab.noun_plural,
                options=options_text,
                verb=vocab.verb,
                pronoun=vocab.pronoun,
            )
        elif not cands and (not resolved or clean_acoustic_name(resolved) == clean_acoustic_name(orig)):
            orig_clean = clean_acoustic_name(orig) or orig
            spoken = locale.open_clarification.format(
                orig=orig_clean,
                noun=vocab.noun,
                verb=vocab.verb,
            )
        else:
            orig_clean = clean_acoustic_name(orig)
            sugg_clean = clean_acoustic_name(resolved)
            spoken = locale.single_suggestion.format(
                orig=orig_clean,
                sugg=sugg_clean,
                noun=vocab.noun,
                verb=vocab.verb,
            )

        return ClarificationPrompt(
            spoken_text=spoken,
            original_target=orig,
            suggested_target=resolved,
            candidates=cands,
            entity_type=etype,
            language=locale.code,
        )

    def clarify_any(
        self,
        raw_target: str,
        entity_type: str = "GENERAL",
        candidates: Sequence[tuple[str, float] | str | dict[str, Any]] | None = None,
        context_hint: str = "",
        language: str | None = None,
    ) -> ClarificationPrompt:
        """Universal entry point to generate spoken clarification for any entity type."""
        norm_cands = self._normalize_candidates(candidates)
        lang = language or detect_locale(f"{raw_target} {context_hint}".strip(), default="en")
        locale = self.registry.resolve(lang)

        if not norm_cands:
            orig_clean = clean_acoustic_name(raw_target) or raw_target
            if not self.registry.has_pack(lang):
                hint_part = f" ({context_hint.strip()})" if context_hint and context_hint.strip() else ""
                spoken = f"[Ask the user naturally in language '{lang}': please clarify what they mean by '{orig_clean}'{hint_part}.]"
                return ClarificationPrompt(
                    spoken_text=spoken,
                    original_target=raw_target,
                    suggested_target=raw_target,
                    candidates=[],
                    entity_type=entity_type,
                    language=lang,
                )
            vocab = locale.get_vocab(entity_type)
            if entity_type.upper().strip() == "INTENT" and context_hint:
                hint_clean = context_hint.strip()
                if locale.code == "en":
                    spoken = f"{hint_clean} — did you mean '{orig_clean}', or should I wait?"
                else:
                    spoken = f"{hint_clean}: " + locale.open_clarification.format(
                        orig=orig_clean, noun=vocab.noun, verb=vocab.verb
                    )
            else:
                spoken = locale.open_clarification.format(
                    orig=orig_clean,
                    noun=vocab.noun,
                    verb=vocab.verb,
                )
                if context_hint and context_hint.strip() not in spoken:
                    spoken = f"{spoken} ({context_hint.strip()})"
            return ClarificationPrompt(
                spoken_text=spoken,
                original_target=raw_target,
                suggested_target=raw_target,
                candidates=[],
                entity_type=entity_type,
                language=locale.code,
            )

        suggested = norm_cands[0][0]
        conf = norm_cands[0][1]
        synthetic_res = GroundingResult(
            decision=GroundingDecision.DOUBT,
            original_target=raw_target,
            resolved_target=suggested,
            confidence=conf,
            entity_type=entity_type,
            candidates=norm_cands,
            explanation=context_hint or f"Clarifying {entity_type}",
        )
        return self.generate_prompt(synthetic_res, language=lang)

    def clarify_tool_choice(
        self,
        user_query: str,
        candidate_tools: Sequence[str | tuple[str, float] | dict[str, Any]],
        language: str | None = None,
    ) -> ClarificationPrompt:
        """Generates a natural spoken disambiguation prompt between overlapping tools."""
        lang = language or detect_locale(user_query, default="hi-en")
        return self.clarify_any(
            raw_target=user_query,
            entity_type="TOOL",
            candidates=candidate_tools,
            context_hint=user_query,
            language=lang,
        )

    def resolve_with_user_answer(
        self,
        raw_alias: str,
        confirmed_target: str,
        entity_type: str,
        description: str = "Confirmed via universal spoken doubt clarification",
    ) -> str:
        """Promotes user confirmation into learning.db with 1.0 confidence."""
        self.vault.record_alias(
            raw_alias=raw_alias,
            canonical_value=confirmed_target,
            entity_type=entity_type,
            source="USER_CLARIFIED",
            confidence=1.0,
            description=description,
        )
        logger.info(
            "[DoubtClarifier] Confirmed alias dynamically vaccinated: '%s' -> '%s' (type=%s)",
            raw_alias,
            confirmed_target,
            entity_type,
        )
        return confirmed_target


__all__ = [
    "ClarificationPrompt",
    "DoubtClarifier",
    "EntityVocab",
    "LocalePack",
    "LocaleRegistry",
    "clean_acoustic_name",
    "detect_locale",
    "join_natural_list",
]
