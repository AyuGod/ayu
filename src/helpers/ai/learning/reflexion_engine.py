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
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from helpers.ai.learning.mistake_vault import MistakeVault

logger = logging.getLogger("AYU.Helpers.AI.Learning.Reflexion")


class DetectionMethod(enum.Enum):
    NEURAL_SEMANTIC = "NEURAL_SEMANTIC"
    CONTEXTUAL_TRIANGULATION = "CONTEXTUAL_TRIANGULATION"
    NEURAL_NLI_LOCAL = "NEURAL_NLI_LOCAL"
    NONE = "NONE"


@dataclass
class FeedbackDetectionResult:
    is_corrective: bool
    confidence: float
    method: DetectionMethod
    reason: str
    extracted_target: str | None = None


@dataclass
class PostMortemSummary:
    faulty_target: str
    actual_target: str
    root_cause: str
    rule_generated: str
    alias_recorded: bool


# ── Tier 3: Zero-Regex Multilingual Local NLI Classifier ─────────────────────

_CORRECTIVE_HYPOTHESES: tuple[str, ...] = (
    "Something is wrong or mistaken.",
    "The user is correcting or disagreeing with the previous result.",
    "The user wants to try again or look somewhere else.",
    "The user is asking where the assistant is searching or questioning the target.",
)
_NON_CORRECTIVE_HYPOTHESIS = "Everything is fine and the user is giving a normal request."

_CORRECTIVE_PROTOTYPES: tuple[str, ...] = (
    "That was wrong, you made a mistake, check again.",
    "I meant the other one, not this.",
    "Tumne galti ki, ye galat hai, fir se dekho.",
    "No, that is incorrect, use the other folder.",
    "Where are you searching? Tell me the full folder name.",
    "Folder ka full name batao, ye galat folder hai.",
)
_NORMAL_PROTOTYPES: tuple[str, ...] = (
    "Open WhatsApp please.",
    "Good morning, check my phone.",
    "List the files in this directory.",
    "Thank you, that worked great, that is all.",
    "Tell me a joke or a fun story.",
    "What is the weather like today?",
)
_DELIM_TRANS = str.maketrans("", "", "-_ \t\r\n")
_E5_MATRICES: tuple[Any, Any, Any] | None = None


def _get_reflexion_e5_matrices() -> tuple[Any, Any, Any] | None:
    global _E5_MATRICES
    if _E5_MATRICES is not None:
        return _E5_MATRICES
    try:
        from brain.cognitive.memory.embedder import EmbedderSpec, create_embedder
        from core.config import SEMANTIC_EMBEDDER_DIR

        if not SEMANTIC_EMBEDDER_DIR.is_dir():
            return None
        emb = create_embedder(EmbedderSpec.from_dir(SEMANTIC_EMBEDDER_DIR))
        c_mat = emb.embed_batch(list(_CORRECTIVE_PROTOTYPES))
        n_mat = emb.embed_batch(list(_NORMAL_PROTOTYPES))
        _E5_MATRICES = (emb, c_mat, n_mat)
        return _E5_MATRICES
    except Exception:
        return None


# ── Smart Neural Classifier Adapter ───────────────────────────────────────────

SmartClassifierFn = Callable[[str, dict[str, Any]], dict[str, Any] | None]


def _default_smart_classifier(text: str, context: dict[str, Any]) -> dict[str, Any] | None:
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
        vault: MistakeVault | None = None,
        smart_classifier: SmartClassifierFn | None = None,
        custom_hypotheses: list[str] | None = None,
    ):
        self.vault = vault or MistakeVault()
        self.smart_classifier = smart_classifier
        self._target_attempt_history: dict[str, int] = {}
        self._hypotheses: list[str] = list(_CORRECTIVE_HYPOTHESES)
        if custom_hypotheses:
            self._hypotheses.extend(h for h in custom_hypotheses if h and h.strip())

    def register_corrective_hypothesis(self, hypothesis: str) -> None:
        """Dynamically registers a natural-language corrective intent hypothesis for NLI."""
        clean = (hypothesis or "").strip()
        if clean and clean not in self._hypotheses:
            self._hypotheses.append(clean)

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
        context: dict[str, Any] | None = None,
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

        # ── Tier 3: Multilingual Local ONNX NLI + e5-small Centroids (100+ languages, zero regex) ──
        detected_res: FeedbackDetectionResult | None = None
        nli_margin = 0.0
        p_corr = 0.0
        e5_margin = 0.0

        try:
            from brain.cognitive.memory.nli_classifier import get_nli_classifier

            nli = get_nli_classifier()
            if nli is not None:
                scores = nli.score_hypotheses(
                    clean_text,
                    [*self._hypotheses, _NON_CORRECTIVE_HYPOTHESIS],
                )
                if len(scores) >= 2:
                    p_corr = max(scores[:-1])
                    p_ok = scores[-1]
                    nli_margin = p_corr - p_ok
        except Exception as nli_err:
            logger.debug("[Reflexion] Local NLI pass notice: %s", nli_err)

        e5_bundle = _get_reflexion_e5_matrices()
        if e5_bundle is not None:
            try:
                emb, c_mat, n_mat = e5_bundle
                qv = emb.embed(clean_text)
                max_c = float((c_mat @ qv).max())
                max_n = float((n_mat @ qv).max())
                e5_margin = max_c - max_n
            except Exception as e5_err:
                logger.debug("[Reflexion] Local e5 pass notice: %s", e5_err)

        is_corr_signal = (
            (e5_margin >= 0.015)
            or (p_corr >= 0.35 and nli_margin >= 0.15 and e5_margin > -0.02)
        )
        if is_corr_signal:
            conf = round(min(0.95, 0.68 + max(nli_margin, 0.0) * 0.4 + max(e5_margin, 0.0) * 2.0), 3)
            detected_res = FeedbackDetectionResult(
                is_corrective=True,
                confidence=conf,
                method=DetectionMethod.NEURAL_NLI_LOCAL,
                reason=f"Multilingual neural corrective signal (nli_p={p_corr:.2f}, e5_margin={e5_margin:+.3f}).",
            )

        if not detected_res:
            detected_res = FeedbackDetectionResult(
                is_corrective=False,
                confidence=0.90,
                method=DetectionMethod.NEURAL_NLI_LOCAL,
                reason="No corrective indicators detected in utterance.",
            )

        # ── Negative Feedback Revocation Loop (Auto-Antibody Revocation) ────────
        last_alias = MistakeVault.get_last_applied_alias()
        if detected_res.is_corrective and last_alias:
            logger.info(
                "[Reflexion:RevocationLoop] Corrective feedback detected ('%s') following application of alias '%s' -> '%s'. Auto-revoking poisoned alias.",
                clean_text,
                last_alias.raw_alias,
                last_alias.canonical_value,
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
        context: dict[str, Any] | None = None,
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

        f_norm = f.lower().translate(_DELIM_TRANS)
        a_norm = a.lower().translate(_DELIM_TRANS)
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
            faulty_target,
            actual_target,
            root_cause,
        )

        return PostMortemSummary(
            faulty_target=faulty_target,
            actual_target=actual_target,
            root_cause=root_cause,
            rule_generated=rule_desc,
            alias_recorded=True,
        )


__all__ = [
    "DetectionMethod",
    "FeedbackDetectionResult",
    "PostMortemSummary",
    "ReflexionEngine",
]
