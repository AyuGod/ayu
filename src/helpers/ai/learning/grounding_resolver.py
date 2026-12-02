"""
src/helpers/ai/learning/grounding_resolver.py
═══════════════════════════════════════════════════════════════════════════════
Dynamic, Multi-Domain Grounding Engine for A.Y.U.
Resolves and verifies entities across Filesystem, Applications, Contacts, and Commands.

Guarantees:
- Never executes blind unverified assumptions.
- Differentiates "Container Missing" from "File Missing".
- High Confidence (>= 0.88) -> Auto-Correct.
- Doubt Band (0.45 <= C < 0.88) or Multiple Matches -> Triggers Spoken Clarification.
- Low Confidence (< 0.45) -> Honest Not-Found reporting.
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import difflib
import enum
import logging
import os
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Protocol, Set, Tuple

from helpers.ai.learning.mistake_vault import MistakeVault, ResolvedEntity

logger = logging.getLogger("AYU.Helpers.AI.Learning.Grounding")


class GroundingDecision(enum.Enum):
    EXACT_MATCH = "EXACT_MATCH"
    AUTO_CORRECT = "AUTO_CORRECT"
    DOUBT = "DOUBT"
    NOT_FOUND = "NOT_FOUND"


class GroundingResult:
    decision: GroundingDecision
    original_target: str
    resolved_target: str
    confidence: float
    entity_type: str
    candidates: List[Tuple[str, float]]
    explanation: str

    def __init__(
        self,
        decision: GroundingDecision,
        original_target: str,
        resolved_target: str,
        confidence: float,
        entity_type: str,
        candidates: Optional[List[Tuple[str, float]]] = None,
        explanation: str = "",
    ):
        self.decision = decision
        self.original_target = original_target
        self.resolved_target = resolved_target
        self.confidence = confidence
        self.entity_type = entity_type
        self.candidates = candidates or []
        self.explanation = explanation

    def __repr__(self) -> str:
        return (
            f"<GroundingResult decision={self.decision.value} "
            f"original='{self.original_target}' resolved='{self.resolved_target}' "
            f"conf={self.confidence:.2f} candidates={len(self.candidates)}>"
        )


def normalize_slug(text: str) -> str:
    """Strips hyphens, underscores, spaces, dots, and lowercases for exact structural match."""
    return re.sub(r"[-_\s\.]+", "", (text or "")).lower()


def compute_similarity(s1: str, s2: str) -> float:
    """
    Computes a composite dynamic similarity score between two strings:
    - Exact character case-insensitive match: 1.0
    - Exact normalized slug match (delimiters differ): 0.95
    - Dotted acronym vs bare word (e.g. 'A.Y.U' vs 'ayu'): 0.82 (DOUBT band, avoids blind auto-rewrite)
    - Token sort match: up to 0.95
    - Levenshtein ratio: 0.0 - 1.0
    """
    c1 = (s1 or "").strip()
    c2 = (s2 or "").strip()
    if not c1 or not c2:
        return 0.0

    if c1.lower() == c2.lower():
        return 1.0

    n1 = normalize_slug(c1)
    n2 = normalize_slug(c2)
    if n1 == n2:
        # Check if one is a dotted acronym and the other is a bare word (e.g. 'A.Y.U' vs 'ayu')
        if ("." in c1) != ("." in c2) and len(n1) <= 4 and (c1.count(".") >= 2 or c2.count(".") >= 2):
            return 0.82  # In DOUBT band (0.45 <= C < 0.88), avoids silent hijacking of acronyms
        return 1.0

    # Token sort comparison (e.g. "youtube video" vs "video_youtube")
    tokens1 = sorted(re.split(r"[-_\s\.]+", c1.lower()))
    tokens2 = sorted(re.split(r"[-_\s\.]+", c2.lower()))
    if tokens1 == tokens2:
        return 0.95

    # Levenshtein sequence matcher ratio
    seq_ratio = difflib.SequenceMatcher(None, n1, n2).ratio()
    return round(seq_ratio, 3)


# ── Pluggable Domain Grounding Providers ──────────────────────────────────────

class GroundingProvider(Protocol):
    def can_ground(self, target: str, entity_type: Optional[str] = None) -> bool: ...
    def ground(self, target: str, entity_type: Optional[str] = None) -> GroundingResult: ...


class PathGroundingProvider:
    """Dynamic Filesystem and Directory Grounding Provider."""

    def can_ground(self, target: str, entity_type: Optional[str] = None) -> bool:
        if entity_type in ("DIRECTORY", "FILE", "PATH"):
            return True
        clean = (target or "").strip()
        if re.match(r"^[A-Za-z]:[\\/]", clean) or "/" in clean or "\\" in clean:
            return True
        return False

    def ground(self, target: str, entity_type: Optional[str] = None) -> GroundingResult:
        raw_target = (target or "").strip()
        raw_path = Path(raw_target)

        # 1. Exact physical check (respecting requested entity type)
        if raw_path.exists():
            if entity_type == "DIRECTORY" and not raw_path.is_dir():
                # A file exists with this name, but a directory was specifically requested!
                parent = raw_path.parent
                missing_parts = [raw_path.name]
            elif entity_type == "FILE" and not raw_path.is_file():
                # A directory exists with this name, but a file was requested!
                parent = raw_path.parent
                missing_parts = [raw_path.name]
            else:
                return GroundingResult(
                    decision=GroundingDecision.EXACT_MATCH,
                    original_target=raw_target,
                    resolved_target=str(raw_path.resolve()),
                    confidence=1.0,
                    entity_type="DIRECTORY" if raw_path.is_dir() else "FILE",
                    explanation="Physical path verified on filesystem.",
                )
        else:
            # 2. Dynamic Ancestor Walking: Find nearest valid parent directory
            parent = raw_path.parent
            missing_parts = [raw_path.name]
            while not parent.exists() and parent != parent.parent:
                missing_parts.insert(0, parent.name)
                parent = parent.parent

        if not parent.exists():
            return GroundingResult(
                decision=GroundingDecision.NOT_FOUND,
                original_target=raw_target,
                resolved_target=raw_target,
                confidence=0.0,
                entity_type="PATH",
                explanation=f"Ancestor path '{parent}' does not exist on this drive.",
            )

        # 3. Step through missing parts from existing parent
        current_dir = parent
        accumulated_confidence = 1.0
        final_candidates: List[Tuple[str, float]] = []

        for part in missing_parts:
            try:
                all_entries = list(current_dir.iterdir())
                if entity_type == "DIRECTORY":
                    candidates = [p.name for p in all_entries if p.is_dir()]
                    if not candidates:
                        candidates = [p.name for p in all_entries]
                elif entity_type == "FILE":
                    candidates = [p.name for p in all_entries if p.is_file()]
                    if not candidates:
                        candidates = [p.name for p in all_entries]
                else:
                    candidates = [p.name for p in all_entries]
            except Exception as e:
                return GroundingResult(
                    decision=GroundingDecision.NOT_FOUND,
                    original_target=raw_target,
                    resolved_target=str(current_dir),
                    confidence=0.0,
                    entity_type="PATH",
                    explanation=f"Cannot read directory contents of '{current_dir}': {e}",
                )

            if not candidates:
                return GroundingResult(
                    decision=GroundingDecision.NOT_FOUND,
                    original_target=raw_target,
                    resolved_target=str(current_dir),
                    confidence=0.0,
                    entity_type="PATH",
                    explanation=f"Directory '{current_dir}' is completely empty.",
                )

            # Score each candidate dynamically
            scored = [(c, compute_similarity(part, c)) for c in candidates]
            scored.sort(key=lambda x: x[1], reverse=True)
            best_cand, best_score = scored[0]
            final_candidates = [(str(current_dir / c), s) for c, s in scored[:5]]

            # Content Liveness Probe: Check if candidate is an empty directory husk
            cand_path = current_dir / best_cand
            is_empty_husk = False
            if cand_path.is_dir():
                try:
                    with os.scandir(cand_path) as it:
                        item_count = sum(1 for e in it if not e.name.startswith("."))
                    if item_count == 0:
                        is_empty_husk = True
                except OSError:
                    pass

            # If best candidate is an empty husk and is only a fuzzy / divergent match (not an exact normalized slug),
            # drop to DOUBT to avoid silently auto-correcting to a dead placeholder folder!
            if is_empty_husk and best_score >= 0.88 and (normalize_slug(part) != normalize_slug(best_cand) or best_score < 0.95):
                best_score = 0.82

            if best_score >= 0.88:
                current_dir = current_dir / best_cand
                accumulated_confidence = min(accumulated_confidence, best_score)
            elif 0.45 <= best_score < 0.88:
                return GroundingResult(
                    decision=GroundingDecision.DOUBT,
                    original_target=raw_target,
                    resolved_target=str(current_dir / best_cand),
                    confidence=best_score,
                    entity_type="DIRECTORY" if (current_dir / best_cand).is_dir() else "FILE",
                    candidates=final_candidates,
                    explanation=f"Found close matches for '{part}' in '{current_dir}' (note: target is empty husk)." if is_empty_husk else f"Found close matches for '{part}' in '{current_dir}'.",
                )
            else:
                return GroundingResult(
                    decision=GroundingDecision.NOT_FOUND,
                    original_target=raw_target,
                    resolved_target=str(current_dir),
                    confidence=best_score,
                    entity_type="PATH",
                    candidates=final_candidates,
                    explanation=f"No matching entry found for '{part}' in '{current_dir}'.",
                )

        resolved_str = str(current_dir.resolve())
        return GroundingResult(
            decision=GroundingDecision.AUTO_CORRECT,
            original_target=raw_target,
            resolved_target=resolved_str,
            confidence=accumulated_confidence,
            entity_type="DIRECTORY" if current_dir.is_dir() else "FILE",
            candidates=final_candidates,
            explanation=f"Auto-grounded to '{resolved_str}' based on structural match.",
        )


class AppGroundingProvider:
    """Dynamic Application, Process, and Executable Grounding Provider."""

    def can_ground(self, target: str, entity_type: Optional[str] = None) -> bool:
        if entity_type in ("APP", "PROCESS", "EXECUTABLE"):
            return True
        clean = (target or "").strip().lower()
        if "/" not in clean and "\\" not in clean and (clean.endswith(".exe") or len(clean.split()) <= 3):
            return True
        return False

    def ground(self, target: str, entity_type: Optional[str] = None) -> GroundingResult:
        raw_target = (target or "").strip()
        clean = raw_target.lower()
        if clean.endswith(".exe"):
            clean = clean[:-4]

        known_apps = {
            "code": "Code.exe",
            "vscode": "Code.exe",
            "visual studio code": "Code.exe",
            "chrome": "chrome.exe",
            "google chrome": "chrome.exe",
            "spotify": "Spotify.exe",
            "notepad": "notepad.exe",
            "calc": "calc.exe",
            "calculator": "calc.exe",
            "terminal": "wt.exe",
            "powershell": "powershell.exe",
            "cmd": "cmd.exe",
        }

        if clean in known_apps:
            return GroundingResult(
                decision=GroundingDecision.AUTO_CORRECT,
                original_target=raw_target,
                resolved_target=known_apps[clean],
                confidence=1.0,
                entity_type="APP",
                explanation=f"Resolved known application '{raw_target}' to '{known_apps[clean]}'.",
            )

        scored = [(app_name, exe, compute_similarity(clean, app_name)) for app_name, exe in known_apps.items()]
        scored.sort(key=lambda x: x[2], reverse=True)
        best_name, best_exe, best_score = scored[0]

        candidates = [(exe, score) for _, exe, score in scored[:3]]

        if best_score >= 0.88:
            return GroundingResult(
                decision=GroundingDecision.AUTO_CORRECT,
                original_target=raw_target,
                resolved_target=best_exe,
                confidence=best_score,
                entity_type="APP",
                candidates=candidates,
                explanation=f"Auto-grounded app '{raw_target}' to '{best_exe}'.",
            )
        elif 0.45 <= best_score < 0.88:
            return GroundingResult(
                decision=GroundingDecision.DOUBT,
                original_target=raw_target,
                resolved_target=best_exe,
                confidence=best_score,
                entity_type="APP",
                candidates=candidates,
                explanation=f"Ambiguous application match for '{raw_target}'.",
            )
        else:
            return GroundingResult(
                decision=GroundingDecision.NOT_FOUND,
                original_target=raw_target,
                resolved_target=raw_target,
                confidence=best_score,
                entity_type="APP",
                candidates=candidates,
                explanation=f"Could not find matching application for '{raw_target}'.",
            )


# ── Unified Grounding Resolver ────────────────────────────────────────────────

class GroundingResolver:
    """Master Grounding Coordinator with pluggable domain providers and vault cache."""

    def __init__(self, vault: Optional[MistakeVault] = None):
        self.vault = vault or MistakeVault()
        self.providers: List[GroundingProvider] = [
            PathGroundingProvider(),
            AppGroundingProvider(),
        ]

    def register_provider(self, provider: GroundingProvider) -> None:
        """Extends the resolver with new domain-specific providers."""
        self.providers.insert(0, provider)

    def resolve(
        self,
        raw_target: str,
        entity_type: Optional[str] = None,
    ) -> GroundingResult:
        """
        Main entry point for resolving any target entity:
        1. Fast check in MistakeVault for vaccinated/known aliases.
        2. Query registered GroundingProviders.
        3. Return GroundingResult with decision, confidence, and candidates.
        """
        clean_target = (raw_target or "").strip()
        if not clean_target:
            return GroundingResult(
                decision=GroundingDecision.NOT_FOUND,
                original_target="",
                resolved_target="",
                confidence=0.0,
                entity_type="UNKNOWN",
                explanation="Empty target provided.",
            )

        # 1. Vaccine Vault Lookup (< 1ms)
        cached = self.vault.lookup_alias(clean_target, entity_type=entity_type)
        if cached:
            return GroundingResult(
                decision=GroundingDecision.AUTO_CORRECT,
                original_target=clean_target,
                resolved_target=cached.canonical_value,
                confidence=cached.confidence,
                entity_type=cached.entity_type,
                explanation=f"Resolved via vaccinated alias in learning.db (source: {cached.source}, tier: {cached.trust_tier}).",
            )

        # 2. Delegate to appropriate Grounding Provider
        for provider in self.providers:
            if provider.can_ground(clean_target, entity_type=entity_type):
                result = provider.ground(clean_target, entity_type=entity_type)
                if result.decision == GroundingDecision.AUTO_CORRECT:
                    try:
                        self.vault.record_alias(
                            raw_alias=clean_target,
                            canonical_value=result.resolved_target,
                            entity_type=result.entity_type,
                            source="AUTONOMOUS_GROUNDING",
                            confidence=min(result.confidence, 0.80),
                            trust_tier="PROVISIONAL",
                        )
                    except Exception as e:
                        logger.debug("[GroundingResolver] Could not cache auto-grounded alias: %s", e)
                return result

        return GroundingResult(
            decision=GroundingDecision.NOT_FOUND,
            original_target=clean_target,
            resolved_target=clean_target,
            confidence=0.0,
            entity_type=entity_type or "GENERIC",
            explanation=f"No grounding provider available for target '{clean_target}'.",
        )

