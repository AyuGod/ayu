"""
src/speech/filters/confirmation_arbiter.py
═══════════════════════════════════════════════════════════════════════════════
Three-Way Confirmation Arbiter Engine for A.Y.U.

Eliminates the dangerous binary trap (Interruption vs Ignored) by introducing
a non-intrusive "Cheap Confirmation" fallback in ambiguous zones:

Decisions:
1. RESPOND (Score >= high_threshold, default 0.75):
   Full execution and natural spoken audio response.
2. OFFER_CONFIRMATION (low_threshold <= Score < high_threshold, default 0.45 - 0.75):
   EMIT ZERO AUDIO (no spoken interruption).
   Triggers a silent visual pulse on the dashboard orb ("hot" / amber pulse)
   or shows a quiet non-intrusive prompt: "Respond? [Space]".
3. SILENCE (Score < low_threshold, default 0.45):
   Complete turn abstention. AI does nothing and remains in IDLE.
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import enum
import logging
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger("AYU.Speech.Filters.Arbiter")


class ArbiterDecisionType(enum.Enum):
    RESPOND = "RESPOND"
    OFFER_CONFIRMATION = "OFFER_CONFIRMATION"
    SILENCE = "SILENCE"


@dataclass
class ArbiterResult:
    decision: ArbiterDecisionType
    final_confidence: float
    emit_audio: bool
    trigger_visual_pulse: bool
    suggested_prompt: str | None
    explanation: str
    telemetry_payload: dict[str, Any]


class ConfirmationArbiter:
    """Three-Way Decision Arbiter combining intent scores, biometrics, and soft cues."""

    def __init__(
        self,
        high_threshold: float | None = None,
        low_threshold: float | None = None,
    ):
        try:
            from core.thresholds import get_threshold

            def_high = float(get_threshold("speech_filters", "arbiter_high_threshold", 0.75))
            def_low = float(get_threshold("speech_filters", "arbiter_low_threshold", 0.45))
        except Exception:
            def_high, def_low = 0.75, 0.45
        self.high_threshold = def_high if high_threshold is None else float(high_threshold)
        self.low_threshold = def_low if low_threshold is None else float(low_threshold)

    def arbitrate(
        self,
        intent_score: float,
        speaker_similarity: float,
        soft_adjustment: float,
        transcript: str,
        is_speaker_verified: bool | None = None,
        is_enrolled: bool = True,
        dynamic_threshold: float | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> ArbiterResult:
        """
        Combines biometric verification, content intent, and soft cues
        to make a safe, calibrated 3-way decision dynamically for any enrolled voice.

        When is_enrolled is False (no voice enrolled yet):
        - Biometric gate does not reject anyone (open pass-through).
        - Confidence rebalances to Intent (85%) + Soft Cues (15%), preventing
          strangers from receiving an unearned +0.15 biometric similarity bonus.
        """
        meta = metadata or {}
        try:
            from core.thresholds import get_threshold

            def_sim = float(get_threshold("speech_filters", "default_speaker_similarity_threshold", 0.28))
        except Exception:
            def_sim = 0.28
        th_ref = float(
            dynamic_threshold
            if dynamic_threshold is not None
            else meta.get("dynamic_threshold", def_sim)
        )

        # ── Priority 1: Enrolled Voice Ownership & Anti-Stranger Guard ───────
        # Unenrolled strangers / room voices are strictly silenced in enrolled mode.
        if is_enrolled and not is_speaker_verified:
            return ArbiterResult(
                decision=ArbiterDecisionType.SILENCE,
                final_confidence=0.0,
                emit_audio=False,
                trigger_visual_pulse=False,
                suggested_prompt=None,
                explanation=f"Suppressed: Speaker mismatch (similarity={speaker_similarity:.2f} < dynamic_threshold={th_ref:.2f}, verified=False).",
                telemetry_payload={
                    "speaker_similarity": speaker_similarity,
                    "dynamic_threshold": th_ref,
                    "best_candidate_voice_id": meta.get("best_candidate_voice_id"),
                    "is_speaker_verified": False,
                    "is_enrolled": True,
                    "reason": "SPEAKER_MISMATCH",
                },
            )

        # ── Priority 2: User-First Peer/Third-Person Discrimination ───────────
        # Suppress on peer vocatives or third-person narrative when intent/context
        # does NOT clearly indicate the verified user is directing a request to AI.
        peer_penalty = float(meta.get("peer_penalty", 0.0))
        third_person_directed = bool(meta.get("third_person_directed", False))
        has_peer_vocative = peer_penalty >= 0.25 or third_person_directed
        is_name_detected = bool(meta.get("name_detected", False))
        is_device_directed = bool(meta.get("is_device_directed", False))
        is_lease_active = bool(meta.get("lease_active", False))
        bg_voice_detected = bool(meta.get("bg_voice_detected", False))
        soft_details = meta.get("soft_cues_details") or {}
        interlocutor_active = float(soft_details.get("interlocutor_active", 0.0)) < 0.0
        clean_registered_voice = bool(meta.get("clean_registered_voice", False))
        strong_ai_override = bool(
            is_speaker_verified
            and (
                is_name_detected
                or (is_device_directed and intent_score >= 0.60 and not bg_voice_detected)
                or (is_lease_active and intent_score >= 0.60 and not bg_voice_detected and not interlocutor_active)
            )
        )

        if has_peer_vocative and not strong_ai_override:
            return ArbiterResult(
                decision=ArbiterDecisionType.SILENCE,
                final_confidence=0.10,
                emit_audio=False,
                trigger_visual_pulse=False,
                suggested_prompt=None,
                explanation=f"Suppressed: Addressed to third person (peer_vocative detected, penalty={peer_penalty:.2f}).",
                telemetry_payload={
                    "speaker_similarity": speaker_similarity,
                    "peer_penalty": peer_penalty,
                    "third_person_directed": third_person_directed,
                    "bg_voice_detected": bg_voice_detected,
                    "reason": "PEER_VOCATIVE",
                },
            )

        # ── Priority 3: Background / Extra-Speaker Contamination Guard ────────
        if is_enrolled and (bg_voice_detected or interlocutor_active) and not strong_ai_override:
            return ArbiterResult(
                decision=ArbiterDecisionType.SILENCE,
                final_confidence=0.20,
                emit_audio=False,
                trigger_visual_pulse=False,
                suggested_prompt=None,
                explanation=(
                    f"Suppressed: Extra background or second-person voice detected "
                    f"(bg_voice={bg_voice_detected}, interlocutor={interlocutor_active})."
                ),
                telemetry_payload={
                    "speaker_similarity": speaker_similarity,
                    "bg_voice_detected": bg_voice_detected,
                    "interlocutor_active": interlocutor_active,
                    "reason": "BG_VOICE_CONTAMINATION",
                },
            )

        # Composite Confidence Formula (Normalized weights summing exactly to 1.00)
        if is_enrolled:
            # Dynamically normalize verified biometrics relative to the voice's dynamic threshold
            bio_span = max(0.05, 1.0 - th_ref)
            bio_norm = min(1.0, max(0.60, 0.60 + (speaker_similarity - th_ref) / bio_span * 0.40))
            # Option A (Smart Filter for Clean Registered Voice):
            # Clean single registered voice with no background voices and no third-person cues
            # responds immediately without falling into OFFER_CONFIRMATION/SILENCE traps.
            if clean_registered_voice and peer_penalty < 0.20 and not third_person_directed and soft_adjustment >= -0.05:
                raw_composite = max(
                    self.high_threshold,
                    0.78,
                    (bio_norm * 0.65) + (intent_score * 0.25) + (max(0.0, soft_adjustment) * 0.10),
                )
            elif peer_penalty >= 0.20 and not strong_ai_override:
                raw_composite = (intent_score * 0.55) + (bio_norm * 0.30) + (soft_adjustment * 0.15)
            elif is_name_detected and soft_adjustment >= 0.0:
                raw_composite = max(0.76, (bio_norm * 0.50) + (intent_score * 0.30) + (soft_adjustment * 0.20))
            elif is_lease_active and not bg_voice_detected and not interlocutor_active and intent_score >= 0.40:
                raw_composite = max(0.76, (bio_norm * 0.50) + (intent_score * 0.35) + (soft_adjustment * 0.15))
            elif intent_score < 0.20:
                raw_composite = (intent_score * 0.55) + (bio_norm * 0.30) + (soft_adjustment * 0.15)
            elif intent_score < 0.55:
                raw_composite = (bio_norm * 0.50) + (intent_score * 0.40) + (soft_adjustment * 0.10)
            else:
                raw_composite = max(0.76, (bio_norm * 0.55) + (intent_score * 0.35) + (soft_adjustment * 0.10))
        else:
            # Open/Unenrolled mode: Intent 85%, Soft cues 15% (no arbitrary 0.15 bonus)
            raw_composite = (intent_score * 0.85) + (soft_adjustment * 0.15)

        confidence = max(0.0, min(1.0, raw_composite))

        telemetry = {
            "intent_score": intent_score,
            "speaker_similarity": speaker_similarity if is_enrolled else 0.0,
            "dynamic_threshold": th_ref,
            "soft_adjustment": soft_adjustment,
            "is_enrolled": is_enrolled,
            "final_confidence": round(confidence, 3),
            "transcript": transcript,
            **meta,
        }

        # ── Three-Way Decision Boundary ───────────────────────────────────────
        if confidence >= self.high_threshold:
            matched_voice = meta.get("matched_voice_id")
            voice_label = f"registered user '{matched_voice}'" if matched_voice else "device-directed intent"
            return ArbiterResult(
                decision=ArbiterDecisionType.RESPOND,
                final_confidence=round(confidence, 3),
                emit_audio=True,
                trigger_visual_pulse=False,
                suggested_prompt=None,
                explanation=f"High confidence ({confidence:.2f} >= {self.high_threshold:.2f}): {voice_label} confirmed.",
                telemetry_payload=telemetry,
            )
        elif self.low_threshold <= confidence < self.high_threshold:
            return ArbiterResult(
                decision=ArbiterDecisionType.OFFER_CONFIRMATION,
                final_confidence=round(confidence, 3),
                emit_audio=False,
                trigger_visual_pulse=True,
                suggested_prompt=f"Heard: '{transcript}' (Tap Space or say 'Yes' to respond)",
                explanation=f"Ambiguous grey-zone ({self.low_threshold:.2f} <= {confidence:.2f} < {self.high_threshold:.2f}): Confirmation offered.",
                telemetry_payload=telemetry,
            )
        else:
            return ArbiterResult(
                decision=ArbiterDecisionType.SILENCE,
                final_confidence=round(confidence, 3),
                emit_audio=False,
                trigger_visual_pulse=False,
                suggested_prompt=None,
                explanation=f"Low confidence ({confidence:.2f} < {self.low_threshold:.2f}): Addressed to third person or casual chatter.",
                telemetry_payload=telemetry,
            )


__all__ = ["ConfirmationArbiter", "ArbiterDecisionType", "ArbiterResult"]
