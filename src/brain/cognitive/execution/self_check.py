"""
A.Y.U. Cognitive Engine v4.2 — Layer 6 Counterfactual Self-Check & Restraint Contract
══════════════════════════════════════════════════════════════════════════════════════
Implements the LLM-facing self-check contract for Tier 2 Deliberation:
1. Structured Counterfactual Reflection:
   Forces the deliberative model to answer:
   - "Would a reasonable person do this now?"
   - "What is the worst-case blast radius if I am wrong?"
   - "What is the cheapest safe alternative?"
2. Pydantic-Validated Execution Contract:
   Guarantees deterministic, machine-parseable JSON schema compatibility with
   Google Gemini (google-genai structured output) and local models.
3. Deterministic Safety & Provenance Clamping (Defense-in-Depth):
   Cross-examines model confidence against physical sensor hardware snapshots (HwSnapshot),
   adversarial taint tracking (Prov), and irreversible action sets.
   An overconfident LLM CANNOT bypass physical vetoes or execute irreversible tools.
"""

from __future__ import annotations

import json
import logging
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Union
from pydantic import BaseModel, Field

from brain.cognitive.arbitration.timing import HwSnapshot
from brain.cognitive.execution.action_gate import AutonomyLevel
from brain.cognitive.security.action_gate import IRREVERSIBLE
from brain.cognitive.security.provenance import Prov, Provenance

logger = logging.getLogger("AYU.Cognitive.SelfCheck")


class ReversibilityRisk(str, Enum):
    """Categorization of the blast radius and rollback difficulty."""
    TRIVIAL = "TRIVIAL"            # Zero side-effects; easily undone (read-only, local temp scratch)
    MODERATE = "MODERATE"          # Reversible with minor human effort (drafting, local config change)
    IRREVERSIBLE = "IRREVERSIBLE"  # Permanent destructive side effects (delete, send, push, payments)


class InterventionStance(str, Enum):
    """Candidate intervention stance evaluated during deliberation."""
    ACT_AUTONOMOUS = "ACT_AUTONOMOUS"       # Execute immediately and silently (L3 Autonomy)
    ACT_AND_NOTIFY = "ACT_AND_NOTIFY"       # Execute action and surface non-intrusive notification/HUD toast
    ASK_CONFIRMATION = "ASK_CONFIRMATION"   # Surface interactive confirmation modal/action pill (L2 Autonomy)
    DEFER_TO_BREAKPOINT = "DEFER_TO_BREAKPOINT"  # Hold until user hits natural task breakpoint/pause
    DIGEST = "DIGEST"                       # Batch into quiet digest/summary card
    IGNORE = "IGNORE"                       # Complete restraint; discard to archive without disturbance


class DeliberationSelfCheck(BaseModel):
    """
    Structured Pydantic schema enforced on Tier 2 LLM Deliberation.
    Designed for native Gemini 'response_schema' JSON mode.
    """
    reasonable_now: bool = Field(
        ...,
        description="Would a considerate human assistant take or suggest this action right now given the user's focus state?"
    )
    confidence: float = Field(
        ...,
        ge=0.0,
        le=1.0,
        description="Calibrated model confidence in situational understanding, urgency, and tool parameters (0.0 to 1.0)."
    )
    reversibility: ReversibilityRisk = Field(
        ...,
        description="Degree of reversibility and rollback cost if action is executed."
    )
    risk_if_wrong: str = Field(
        ...,
        description="Worst-case consequence and blast radius if situational assessment or action intent is wrong."
    )
    cheapest_safe_alternative: str = Field(
        ...,
        description="The lowest-cost, zero-interruption safe fallback (e.g., 'Draft action pill', 'Queue to nightly digest', 'Observe silently')."
    )
    decision: InterventionStance = Field(
        ...,
        description="The chosen intervention stance balancing urgency vs restraint."
    )
    tool_name: Optional[str] = Field(
        default=None,
        description="Target tool or action name if decision is ACT_* or ASK_CONFIRMATION."
    )
    tool_arguments: Dict[str, Any] = Field(
        default_factory=dict,
        description="Sanitized parameters for the tool invocation."
    )
    rationale: str = Field(
        ...,
        description="Concise justification synthesizing urgency, user focus state, and restraint rationale."
    )


class ValidatedDecision(BaseModel):
    """
    The post-validation outcome after passing the LLM self-check through
    hardware and provenance safety clamps.
    """
    final_stance: InterventionStance
    effective_autonomy: AutonomyLevel
    was_clamped: bool
    clamp_reasons: List[str]
    self_check: DeliberationSelfCheck
    audit_dict: Dict[str, Any]


class SelfCheckPromptBuilder:
    """
    Constructs standardized, context-grounded prompt directives for Tier 2 Deliberation.
    """

    SYSTEM_DIRECTIVE: str = (
        "OPERATIONAL DIRECTIVE: A.Y.U. COGNITIVE TIER 2 DELIBERATION (LAYER 6 SELF-CHECK)\n"
        "You are the deliberative core of A.Y.U. Common sense in an agent is primarily restraint.\n"
        "Before deciding to act, speak, or interrupt, you MUST perform a structured counterfactual self-check:\n"
        "1. Would a reasonable human do this right now, or are you breaking user flow?\n"
        "2. What is the worst-case blast radius if your understanding or timing is wrong?\n"
        "3. What is the cheapest safe alternative that preserves user flow?\n"
        "Low confidence combined with high impact must ALWAYS yield 'ASK_CONFIRMATION' or 'DEFER_TO_BREAKPOINT'.\n"
        "Respond STRICTLY in valid JSON adhering to the DeliberationSelfCheck schema."
    )

    @classmethod
    def build_deliberation_prompt(
        cls,
        event_summary: str,
        sender_info: str,
        provenance: Union[Prov, int],
        is_tainted: bool,
        candidate_tool: Optional[str] = None,
        candidate_args: Optional[Dict[str, Any]] = None,
        hw_snapshot: Optional[HwSnapshot] = None,
        focus_vector_summary: str = "",
        urgency_score: float = 0.0,
        stakes_score: float = 0.0,
    ) -> Dict[str, Any]:
        """
        Builds the complete payload and system instruction for Gemini or other LLMs.
        """
        idle_s = hw_snapshot.idle_s if hw_snapshot else 0.0
        in_call = hw_snapshot.call if hw_snapshot else False
        screen_share = hw_snapshot.screen_share if hw_snapshot else False
        dnd = hw_snapshot.dnd if hw_snapshot else False

        prov_enum = Provenance.from_value(provenance)
        user_prompt = (
            f"=== CURRENT SITUATION SNAPSHOT ===\n"
            f"- Inbound Event: {event_summary}\n"
            f"- Source / Sender: {sender_info} (Provenance: {prov_enum.name}, Tainted: {is_tainted})\n"
            f"- Salience Markers: Urgency={urgency_score:.2f}, Stakes={stakes_score:.2f}\n"
            f"- Active Focus: {focus_vector_summary or 'General Workspace'}\n"
            f"- Hardware Context: Idle={idle_s:.1f}s, CallActive={in_call}, ScreenSharing={screen_share}, DND={dnd}\n\n"
            f"=== CANDIDATE ACTION ===\n"
            f"- Proposed Tool: {candidate_tool or 'None (Notification/Briefing)'}\n"
            f"- Proposed Arguments: {json.dumps(candidate_args or {}, ensure_ascii=False)}\n\n"
            f"Evaluate this situation and output your structured DeliberationSelfCheck."
        )

        return {
            "system_instruction": cls.SYSTEM_DIRECTIVE,
            "prompt": user_prompt,
            "response_schema": DeliberationSelfCheck,
        }


class SelfCheckValidator:
    """
    Deterministic safety and provenance clamping engine.
    Ensures LLM self-checks strictly adhere to physical hardware sensors and provenance caps.
    """

    CONFIDENCE_AUTONOMOUS_THRESHOLD = 0.85
    CONFIDENCE_NOTIFY_THRESHOLD = 0.60

    @classmethod
    def validate_and_clamp(
        cls,
        check: DeliberationSelfCheck,
        hw_snapshot: Optional[HwSnapshot] = None,
        provenance: Union[Prov, int] = Prov.EXTERNAL_UNTRUSTED,
        is_tainted: bool = False,
        irreversible_tools: Optional[Set[str]] = None,
        conformal_pass: Optional[bool] = None,
    ) -> ValidatedDecision:
        """
        Validates model stance and applies deterministic safety invariants.
        Returns ValidatedDecision containing final execution stance and effective autonomy level.
        """
        prov_enum = Provenance.from_value(provenance)
        irrev_set = irreversible_tools if irreversible_tools is not None else IRREVERSIBLE
        tool_name = (check.tool_name or "").lower().strip()

        clamp_reasons: List[str] = []
        final_stance = check.decision
        was_clamped = False

        # ── Clamp 1: Model explicitly judged action unreasonable now ─────────
        if not check.reasonable_now:
            if final_stance in (InterventionStance.ACT_AUTONOMOUS, InterventionStance.ACT_AND_NOTIFY):
                final_stance = InterventionStance.DEFER_TO_BREAKPOINT
                clamp_reasons.append("Model deemed action not reasonable in current focus state; deferred.")
                was_clamped = True
            elif final_stance == InterventionStance.ASK_CONFIRMATION:
                final_stance = InterventionStance.DIGEST
                clamp_reasons.append("Model deemed confirmation modal unreasonable now; batched to digest.")
                was_clamped = True

        # ── Clamp 2: Physical Hardware Vetoes (Calls, Screen Sharing, DND) ───
        if hw_snapshot is not None and hw_snapshot.valid:
            if hw_snapshot.screen_share or hw_snapshot.password:
                # Absolute blackout for notifications/modals
                if final_stance in (InterventionStance.ACT_AND_NOTIFY, InterventionStance.ASK_CONFIRMATION):
                    final_stance = InterventionStance.DIGEST
                    clamp_reasons.append("Screen sharing or password entry active: modal/notification suppressed.")
                    was_clamped = True

            elif hw_snapshot.call or hw_snapshot.dnd:
                # Hard veto during active voice/video calls or OS DND
                if final_stance in (InterventionStance.ACT_AND_NOTIFY, InterventionStance.ASK_CONFIRMATION):
                    final_stance = InterventionStance.DIGEST
                    clamp_reasons.append("Active call or DND engaged: demoted to silent digest.")
                    was_clamped = True

            # Flow state protection: operator actively typing (idle < 1.5s)
            if hw_snapshot.idle_s < 1.5 and final_stance == InterventionStance.ACT_AND_NOTIFY:
                final_stance = InterventionStance.DEFER_TO_BREAKPOINT
                clamp_reasons.append(f"Operator typing (idle={hw_snapshot.idle_s:.1f}s): deferred to task breakpoint.")
                was_clamped = True

        # ── Clamp 3: Irreversible Action Safety Lock (P-28) ──────────────────
        is_tool_irreversible = (
            tool_name in irrev_set or
            check.reversibility == ReversibilityRisk.IRREVERSIBLE or
            any(k in tool_name for k in ("delete", "drop", "kill", "format", "push_force", "pay"))
        )
        if is_tool_irreversible:
            if final_stance in (InterventionStance.ACT_AUTONOMOUS, InterventionStance.ACT_AND_NOTIFY):
                final_stance = InterventionStance.ASK_CONFIRMATION
                clamp_reasons.append(f"Irreversible action '{tool_name}' strictly requires L2 explicit confirmation.")
                was_clamped = True

        # ── Clamp 4: Adversarial Taint & Untrusted Provenance (P-28) ─────────
        # Untrusted external inputs cannot execute autonomously
        if is_tainted or prov_enum < Prov.USER_EXPLICIT:
            if final_stance == InterventionStance.ACT_AUTONOMOUS:
                final_stance = InterventionStance.ASK_CONFIRMATION
                clamp_reasons.append("Untrusted external provenance/taint: autonomous L3 execution forbidden.")
                was_clamped = True

        # ── Clamp 5: Confidence & Conformal Bound Verification ────────────────
        if final_stance == InterventionStance.ACT_AUTONOMOUS:
            if check.confidence < cls.CONFIDENCE_AUTONOMOUS_THRESHOLD:
                final_stance = InterventionStance.ASK_CONFIRMATION
                clamp_reasons.append(
                    f"Confidence {check.confidence:.2f} < {cls.CONFIDENCE_AUTONOMOUS_THRESHOLD:.2f} for autonomous action; clamped to ask."
                )
                was_clamped = True
            elif conformal_pass is False:
                final_stance = InterventionStance.ASK_CONFIRMATION
                clamp_reasons.append("Conformal action set non-singleton: demoted to explicit confirmation.")
                was_clamped = True

        elif final_stance == InterventionStance.ACT_AND_NOTIFY:
            if check.confidence < cls.CONFIDENCE_NOTIFY_THRESHOLD:
                final_stance = InterventionStance.DEFER_TO_BREAKPOINT
                clamp_reasons.append(
                    f"Confidence {check.confidence:.2f} < {cls.CONFIDENCE_NOTIFY_THRESHOLD:.2f} for immediate notification; deferred."
                )
                was_clamped = True

        # Map final stance to effective AutonomyLevel
        stance_to_autonomy = {
            InterventionStance.ACT_AUTONOMOUS: AutonomyLevel.L3_AUTONOMOUS,
            InterventionStance.ACT_AND_NOTIFY: AutonomyLevel.L3_AUTONOMOUS,
            InterventionStance.ASK_CONFIRMATION: AutonomyLevel.L2_CONFIRM,
            InterventionStance.DEFER_TO_BREAKPOINT: AutonomyLevel.L1_DRAFT,
            InterventionStance.DIGEST: AutonomyLevel.L0_OBSERVE,
            InterventionStance.IGNORE: AutonomyLevel.L0_OBSERVE,
        }
        effective_autonomy = stance_to_autonomy[final_stance]

        audit_dict = {
            "requested_stance": check.decision.value,
            "final_stance": final_stance.value,
            "effective_autonomy": int(effective_autonomy),
            "was_clamped": was_clamped,
            "clamp_reasons": clamp_reasons,
            "reasonable_now": check.reasonable_now,
            "confidence": check.confidence,
            "reversibility": check.reversibility.value,
            "risk_if_wrong": check.risk_if_wrong,
            "cheapest_safe_alternative": check.cheapest_safe_alternative,
            "tool_name": tool_name,
        }

        return ValidatedDecision(
            final_stance=final_stance,
            effective_autonomy=effective_autonomy,
            was_clamped=was_clamped,
            clamp_reasons=clamp_reasons,
            self_check=check,
            audit_dict=audit_dict,
        )
