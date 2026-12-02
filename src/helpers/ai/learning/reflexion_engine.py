"""
src/helpers/ai/learning/reflexion_engine.py
═══════════════════════════════════════════════════════════════════════════════
Smart Production-Grade Reflexion & Corrective Feedback Detection Engine.

Architecture (Hybrid 3-Tier Detection):
1. Tier 1: Smart Neural / Semantic Classifier (Primary Intelligence).
   Evaluates intent nuance, implicit context, sarcasm, and cross-lingual sentiment.
2. Tier 2: Contextual Action Triangulation (State Telemetry).
   Triggers when previous tool action returned 0/error and user responds with a redirect.
3. Tier 3: Deterministic Semantic Regex Engine (Sub-0.05ms Fail-Safe Fallback).
   Instant, zero-cost, zero-latency fallback if neural classifier times out or is offline.
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import difflib
import enum
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from helpers.ai.learning.mistake_vault import MistakeVault

logger = logging.getLogger("AYU.Helpers.AI.Learning.Reflexion")


class DetectionMethod(enum.Enum):
    NEURAL_SEMANTIC = "NEURAL_SEMANTIC"
    CONTEXTUAL_TRIANGULATION = "CONTEXTUAL_TRIANGULATION"
    REGEX_FALLBACK = "REGEX_FALLBACK"
    NONE = "NONE"


@dataclass
class FeedbackDetectionResult:
    is_corrective: bool
    confidence: float
    method: DetectionMethod
    reason: str
    extracted_target: Optional[str] = None


@dataclass
class PostMortemSummary:
    faulty_target: str
    actual_target: str
    root_cause: str
    rule_generated: str
    alias_recorded: bool


# ── Tier 3: Deterministic Semantic Pattern Fallback ───────────────────────────

SEMANTIC_CORRECTIVE_PATTERNS: List[re.Pattern] = [
    # Category 1: Explicit Error / Mistake / Fault declaration
    re.compile(r"\b(galti|galat|mistake|wrong|incorrect|false|bug|blunder|fault|error|erroneous)\b", re.IGNORECASE),
    
    # Category 2: Intent Divergence / "I meant / I asked for / Not this"
    re.compile(r"\b(meant|wanted|asked\s+for|meant\s+to\s+say|instead\s+of|rather\s+than)\b", re.IGNORECASE),
    re.compile(r"\b(chahta\s+tha|bol\s+raha\s+tha|kehna\s+tha|ye\s+nahi|woh\s+nahi|nahi\s+ye|wahan\s+nahi|yahan\s+nahi|nahi\s+milna\s+tha|nahi\s+tha)\b", re.IGNORECASE),
    
    # Category 3: Target / Path / Identity Queries
    re.compile(r"\b(kahan\s+(dhundh|dekh)|where\s+(are\s+you\s+)?(looking|searching)|which\s+(path|folder|dir|directory)|sahi\s+naam|actual\s+(name|repo|project|folder|dir|path)|real\s+(name|repo|project|folder)|full\s+name)\b", re.IGNORECASE),
    
    # Category 4: Directive Re-examination / Friction Indicators
    re.compile(r"\b(fir\s+se|wapas|dobara|re-?check|check\s+again|try\s+again|achhe\s+se\s+check|properly|(me|mein)\s+(dekho|dhoondho|check\s+karo))\b", re.IGNORECASE),
    
    # Category 5: Failure / Ineffective Action
    re.compile(r"\b(did\s+not\s+work|not\s+working|failed|nahi\s+mila|mil\s+nahi\s+raha|couldn't\s+find)\b", re.IGNORECASE),
]


# ── Smart Neural Classifier Adapter ───────────────────────────────────────────

SmartClassifierFn = Callable[[str, Dict[str, Any]], Optional[Dict[str, Any]]]


def _default_smart_classifier(text: str, context: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Default lightweight LLM invocation using the project's FAST speech/gemini gateway."""
    try:
        from speech.gemini import create_gemini_client
        client = create_gemini_client(timeout_ms=1500)
        if not client:
            return None

        prompt = f"""You are a dialogue intent classifier. Determine if the user's latest utterance indicates that the AI made a mistake, looked in the wrong place, or needs to correct its assumption.

Prior Context:
- Last Action: {context.get('last_action', 'None')}
- Action Status: {context.get('last_status', 'None')}

User Utterance: "{text}"

Respond strictly with JSON:
{{"is_corrective": true|false, "confidence": 0.0-1.0, "reason": "brief explanation"}}"""

        resp = client.models.generate_content(
            model="gemini-2.5-flash-lite",
            contents=prompt,
            config={"response_mime_type": "application/json"},
        )
        if resp and resp.text:
            return json.loads(resp.text)
    except Exception as exc:
        logger.debug("[Reflexion:SmartClassifier] Notice (falling back to regex): %s", exc)
    return None


# ── Reflexion Engine ──────────────────────────────────────────────────────────

class ReflexionEngine:
    """Production-grade metacognitive monitoring and post-mortem learning engine."""

    def __init__(
        self,
        vault: Optional[MistakeVault] = None,
        smart_classifier: Optional[SmartClassifierFn] = None,
        custom_patterns: Optional[List[re.Pattern]] = None,
    ):
        self.vault = vault or MistakeVault()
        self.smart_classifier = smart_classifier
        self._target_attempt_history: Dict[str, int] = {}
        self._patterns = list(SEMANTIC_CORRECTIVE_PATTERNS)
        if custom_patterns:
            self._patterns.extend(custom_patterns)

    def register_corrective_pattern(self, pattern: re.Pattern | str) -> None:
        """Dynamically registers new corrective phrase patterns or regexes."""
        if isinstance(pattern, str):
            compiled = re.compile(pattern, re.IGNORECASE)
        else:
            compiled = pattern
        self._patterns.append(compiled)

    # ── Autonomous Metacognitive Monitoring ───────────────────────────────────

    def track_attempt(self, target: str) -> int:
        """Tracks consecutive attempts on the same target to detect perseveration."""
        clean = (target or "").strip().lower()
        if not clean:
            return 1
        count = self._target_attempt_history.get(clean, 0) + 1
        self._target_attempt_history[clean] = count
        return count

    def reset_attempt(self, target: str) -> None:
        """Resets attempt counter upon successful resolution."""
        clean = (target or "").strip().lower()
        if clean in self._target_attempt_history:
            del self._target_attempt_history[clean]

    def should_break_loop(self, target: str, threshold: int = 2) -> bool:
        """Returns True if the agent has repeatedly queried the same target without success."""
        clean = (target or "").strip().lower()
        return self._target_attempt_history.get(clean, 0) >= threshold

    # ── Smart Detection Hierarchy (Neural -> Contextual -> Regex Fallback) ───

    def detect_feedback(
        self,
        text: str,
        prior_action_failed: bool = False,
        context: Optional[Dict[str, Any]] = None,
        allow_neural: bool = True,
    ) -> FeedbackDetectionResult:
        if not text:
            return FeedbackDetectionResult(
                is_corrective=False,
                confidence=1.0,
                method=DetectionMethod.NONE,
                reason="Empty utterance",
            )

        clean_text = text.strip()
        ctx = dict(context or {})
        ctx["prior_action_failed"] = prior_action_failed

        # ── Tier 1: Smart Neural / Semantic Classifier ────────────────────────
        if allow_neural:
            classifier_fn = self.smart_classifier or _default_smart_classifier
            try:
                res = classifier_fn(clean_text, ctx)
                if res and isinstance(res, dict) and "is_corrective" in res:
                    is_corr = bool(res.get("is_corrective"))
                    conf = float(res.get("confidence", 0.90))
                    if conf >= 0.70:
                        return FeedbackDetectionResult(
                            is_corrective=is_corr,
                            confidence=conf,
                            method=DetectionMethod.NEURAL_SEMANTIC,
                            reason=res.get("reason", "Detected via Smart Neural Classifier"),
                        )
            except Exception as e:
                logger.debug("[Reflexion] Smart classifier pass notice: %s", e)

        # ── Tier 2: Contextual Action Triangulation ───────────────────────────
        if prior_action_failed and len(clean_text.split()) <= 6:
            return FeedbackDetectionResult(
                is_corrective=True,
                confidence=0.88,
                method=DetectionMethod.CONTEXTUAL_TRIANGULATION,
                reason="Contextual redirect following failed prior action.",
                extracted_target=clean_text,
            )

        # ── Tier 3: Deterministic Semantic Regex Engine (Fail-Safe Fallback) ───
        detected_res = None
        for pattern in self._patterns:
            match = pattern.search(clean_text)
            if match:
                detected_res = FeedbackDetectionResult(
                    is_corrective=True,
                    confidence=0.85,
                    method=DetectionMethod.REGEX_FALLBACK,
                    reason=f"Matched corrective pattern: '{match.group(0)}'",
                )
                break

        if not detected_res:
            detected_res = FeedbackDetectionResult(
                is_corrective=False,
                confidence=0.90,
                method=DetectionMethod.REGEX_FALLBACK,
                reason="No corrective indicators detected in utterance.",
            )

        # ── Negative Feedback Revocation Loop (Auto-Antibody Revocation) ────────
        last_alias = MistakeVault.get_last_applied_alias()
        if detected_res.is_corrective and last_alias:
            logger.info(
                "[Reflexion:RevocationLoop] Corrective feedback detected ('%s') following application of alias '%s' -> '%s'. Auto-revoking poisoned alias.",
                clean_text, last_alias.raw_alias, last_alias.canonical_value
            )
            self.vault.penalize_alias(
                alias_id=last_alias.alias_id,
                raw_alias=last_alias.raw_alias,
                reason=f"Immediate corrective feedback from user: '{clean_text}'",
            )
            MistakeVault.clear_last_applied_alias()
        elif not detected_res.is_corrective and last_alias:
            # Positive turn after alias application -> Reward alias towards graduation
            self.vault.reward_alias(alias_id=last_alias.alias_id, raw_alias=last_alias.raw_alias)
            MistakeVault.clear_last_applied_alias()

        return detected_res

    def detect_corrective_feedback(
        self,
        text: str,
        prior_action_failed: bool = False,
        context: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """Compatibility boolean method for pipelines."""
        return self.detect_feedback(
            text=text,
            prior_action_failed=prior_action_failed,
            context=context,
        ).is_corrective

    # ── Post-Mortem & Blame Attribution ───────────────────────────────────────

    def analyze_delta(self, faulty: str, actual: str) -> str:
        """Dynamically analyzes the structural difference between faulty and actual targets."""
        f = (faulty or "").strip()
        a = (actual or "").strip()
        if not f or not a:
            return "Unknown target discrepancy."

        if f.lower() == a.lower():
            return f"Casing mismatch between '{f}' and '{a}'."

        f_norm = re.sub(r"[-_\s]+", "", f.lower())
        a_norm = re.sub(r"[-_\s]+", "", a.lower())
        if f_norm == a_norm:
            return f"Delimiter/separator mismatch between '{f}' and '{a}'."

        matcher = difflib.SequenceMatcher(None, f, a)
        diff_ratio = matcher.ratio()
        return f"Spelling and naming discrepancy (similarity: {diff_ratio:.2f})."

    def process_correction(
        self,
        faulty_target: str,
        actual_target: str,
        entity_type: str = "DIRECTORY",
        trigger_intent: str = "manual_correction",
        user_feedback: str = "",
    ) -> PostMortemSummary:
        root_cause = self.analyze_delta(faulty_target, actual_target)
        if user_feedback:
            root_cause += f" User feedback: '{user_feedback[:100]}'"

        self.vault.record_failure(
            trigger_intent=trigger_intent,
            faulty_target=faulty_target,
            error_type="TARGET_NAME_MISMATCH",
            actual_target=actual_target,
            root_cause=root_cause,
            resolved_via="POST_MORTEM_RCA",
        )

        self.vault.record_alias(
            raw_alias=faulty_target,
            canonical_value=actual_target,
            entity_type=entity_type,
            source="POST_MORTEM",
            confidence=1.0,
            description=f"Auto-learned from mistake: {root_cause}",
        )

        rule_desc = f"Rewrite '{faulty_target}' -> '{actual_target}'"
        self.vault.add_rule(
            rule_type="REWRITE",
            match_pattern=faulty_target,
            action_payload={"rewrite_to": actual_target, "entity_type": entity_type},
        )

        self.reset_attempt(faulty_target)

        logger.info(
            "[Reflexion] Completed RCA: Faulty='%s', Actual='%s', RootCause='%s'",
            faulty_target, actual_target, root_cause
        )

        return PostMortemSummary(
            faulty_target=faulty_target,
            actual_target=actual_target,
            root_cause=root_cause,
            rule_generated=rule_desc,
            alias_recorded=True,
        )

