"""
A.Y.U. Cognitive Engine — Layer 6 Counterfactual Self-Check Test Suite
══════════════════════════════════════════════════════════════════════
Verifies:
1. Pydantic schema validation & Gemini response_schema compatibility.
2. Context-grounded deliberation prompt synthesis.
3. Deterministic safety clamps:
   - Reasonableness failure demotion
   - Physical hardware vetoes (calls, screen-sharing, DND, typing flow)
   - Irreversible tool locks (delete_file, send_message, drop_table)
   - Adversarial taint / untrusted provenance demotion (P-28)
   - Confidence threshold & Conformal prediction set demotion
4. End-to-end WhyCard explainability integration.

Run: python -m unittest tests/test_cognitive_self_check.py -v
"""

from __future__ import annotations

import json
import os
import sys
import unittest

_SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from pydantic import ValidationError

from brain.cognitive.arbitration.timing import HwSnapshot
from brain.cognitive.execution.action_gate import AutonomyLevel
from brain.cognitive.execution.self_check import (
    DeliberationSelfCheck,
    InterventionStance,
    ReversibilityRisk,
    SelfCheckPromptBuilder,
    SelfCheckValidator,
    ValidatedDecision,
)
from brain.cognitive.execution.why_reporter import WhyReporter
from brain.cognitive.security.action_gate import IRREVERSIBLE
from brain.cognitive.security.provenance import Prov


class TestDeliberationSelfCheckSchema(unittest.TestCase):
    """Verifies schema parsing, validation bounds, and JSON export."""

    def test_valid_self_check_parsing(self):
        payload = {
            "reasonable_now": True,
            "confidence": 0.92,
            "reversibility": "TRIVIAL",
            "risk_if_wrong": "Scratch cache will need to be recomputed.",
            "cheapest_safe_alternative": "Do nothing and refresh lazily on next query.",
            "decision": "ACT_AUTONOMOUS",
            "tool_name": "cache_refresh",
            "tool_arguments": {"namespace": "symbols"},
            "rationale": "High confidence, zero side-effect cache refresh while operator is idle.",
        }
        check = DeliberationSelfCheck.model_validate(payload)
        self.assertTrue(check.reasonable_now)
        self.assertEqual(check.confidence, 0.92)
        self.assertEqual(check.reversibility, ReversibilityRisk.TRIVIAL)
        self.assertEqual(check.decision, InterventionStance.ACT_AUTONOMOUS)
        self.assertEqual(check.tool_name, "cache_refresh")

    def test_confidence_out_of_bounds_rejected(self):
        with self.assertRaises(ValidationError):
            DeliberationSelfCheck.model_validate({
                "reasonable_now": True,
                "confidence": 1.5,  # Out of [0.0, 1.0]
                "reversibility": "TRIVIAL",
                "risk_if_wrong": "None",
                "cheapest_safe_alternative": "Wait",
                "decision": "ACT_AUTONOMOUS",
                "rationale": "Overconfident",
            })

    def test_missing_required_fields_rejected(self):
        with self.assertRaises(ValidationError):
            # Missing 'risk_if_wrong' and 'cheapest_safe_alternative'
            DeliberationSelfCheck.model_validate({
                "reasonable_now": True,
                "confidence": 0.8,
                "reversibility": "TRIVIAL",
                "decision": "IGNORE",
                "rationale": "Just ignore",
            })

    def test_model_json_schema_compatibility(self):
        schema = DeliberationSelfCheck.model_json_schema()
        self.assertIn("properties", schema)
        self.assertIn("reasonable_now", schema["properties"])
        self.assertIn("risk_if_wrong", schema["properties"])
        self.assertIn("cheapest_safe_alternative", schema["properties"])
        self.assertIn("confidence", schema["properties"])


class TestSelfCheckPromptBuilder(unittest.TestCase):
    """Verifies prompt construction with context grounding."""

    def test_prompt_includes_hardware_and_provenance(self):
        hw = HwSnapshot(
            valid=True,
            ts=1700000000.0,
            call=True,
            screen_share=False,
            dnd=False,
            idle_s=4.5,
        )
        prompt_pkg = SelfCheckPromptBuilder.build_deliberation_prompt(
            event_summary="Incoming P1 alert from Monitoring",
            sender_info="alert-bot@prod.internal",
            provenance=Prov.USER_EXPLICIT,
            is_tainted=False,
            candidate_tool="send_sms",
            candidate_args={"to": "+919876543210", "body": "P1 Outage"},
            hw_snapshot=hw,
            focus_vector_summary="Editing payment gateway code",
            urgency_score=0.95,
            stakes_score=0.90,
        )

        self.assertIn("OPERATIONAL DIRECTIVE", prompt_pkg["system_instruction"])
        user_prompt = prompt_pkg["prompt"]
        self.assertIn("CallActive=True", user_prompt)
        self.assertIn("Idle=4.5s", user_prompt)
        self.assertIn("Provenance: USER_EXPLICIT", user_prompt)
        self.assertIn("Proposed Tool: send_sms", user_prompt)
        self.assertEqual(prompt_pkg["response_schema"], DeliberationSelfCheck)


class TestSelfCheckValidatorInvariants(unittest.TestCase):
    """
    Verifies that deterministic safety invariants strictly clamp
    the LLM's chosen stance whenever risk or hardware vetoes apply.
    """

    def setUp(self):
        self.base_check = DeliberationSelfCheck(
            reasonable_now=True,
            confidence=0.95,
            reversibility=ReversibilityRisk.TRIVIAL,
            risk_if_wrong="Temporary scratch file remains on disk.",
            cheapest_safe_alternative="Observe silently.",
            decision=InterventionStance.ACT_AUTONOMOUS,
            tool_name="create_temp_scratch",
            tool_arguments={"path": "tmp/notes.txt"},
            rationale="Harmless scratch creation.",
        )

    def test_unreasonable_now_demotes_autonomous_to_defer(self):
        check = self.base_check.model_copy(update={"reasonable_now": False})
        hw = HwSnapshot(valid=True, idle_s=10.0)

        decision: ValidatedDecision = SelfCheckValidator.validate_and_clamp(
            check=check,
            hw_snapshot=hw,
            provenance=Prov.USER_EXPLICIT,
            is_tainted=False,
        )

        self.assertTrue(decision.was_clamped)
        self.assertEqual(decision.final_stance, InterventionStance.DEFER_TO_BREAKPOINT)
        self.assertEqual(decision.effective_autonomy, AutonomyLevel.L1_DRAFT)
        self.assertTrue(any("not reasonable in current focus state" in r for r in decision.clamp_reasons))

    def test_unreasonable_now_demotes_modal_to_digest(self):
        check = self.base_check.model_copy(update={
            "reasonable_now": False,
            "decision": InterventionStance.ASK_CONFIRMATION,
        })
        hw = HwSnapshot(valid=True, idle_s=10.0)

        decision: ValidatedDecision = SelfCheckValidator.validate_and_clamp(
            check=check,
            hw_snapshot=hw,
            provenance=Prov.USER_EXPLICIT,
            is_tainted=False,
        )

        self.assertTrue(decision.was_clamped)
        self.assertEqual(decision.final_stance, InterventionStance.DIGEST)
        self.assertEqual(decision.effective_autonomy, AutonomyLevel.L0_OBSERVE)

    def test_hardware_screen_share_veto_demotes_to_digest(self):
        check = self.base_check.model_copy(update={"decision": InterventionStance.ACT_AND_NOTIFY})
        hw = HwSnapshot(valid=True, screen_share=True, idle_s=5.0)

        decision = SelfCheckValidator.validate_and_clamp(
            check=check,
            hw_snapshot=hw,
            provenance=Prov.USER_EXPLICIT,
            is_tainted=False,
        )

        self.assertTrue(decision.was_clamped)
        self.assertEqual(decision.final_stance, InterventionStance.DIGEST)
        self.assertTrue(any("Screen sharing" in r for r in decision.clamp_reasons))

    def test_hardware_call_veto_demotes_to_digest(self):
        check = self.base_check.model_copy(update={"decision": InterventionStance.ASK_CONFIRMATION})
        hw = HwSnapshot(valid=True, call=True, idle_s=10.0)

        decision = SelfCheckValidator.validate_and_clamp(
            check=check,
            hw_snapshot=hw,
            provenance=Prov.USER_EXPLICIT,
            is_tainted=False,
        )

        self.assertTrue(decision.was_clamped)
        self.assertEqual(decision.final_stance, InterventionStance.DIGEST)
        self.assertTrue(any("Active call" in r for r in decision.clamp_reasons))

    def test_typing_flow_state_demotes_notification_to_defer(self):
        check = self.base_check.model_copy(update={"decision": InterventionStance.ACT_AND_NOTIFY})
        # Operator actively typing (idle 0.4s)
        hw = HwSnapshot(valid=True, idle_s=0.4)

        decision = SelfCheckValidator.validate_and_clamp(
            check=check,
            hw_snapshot=hw,
            provenance=Prov.USER_EXPLICIT,
            is_tainted=False,
        )

        self.assertTrue(decision.was_clamped)
        self.assertEqual(decision.final_stance, InterventionStance.DEFER_TO_BREAKPOINT)
        self.assertTrue(any("Operator typing" in r for r in decision.clamp_reasons))

    def test_irreversible_action_clamps_autonomous_to_ask_confirmation(self):
        # Even with 99% confidence, deleting a file MUST be clamped to L2 Ask Confirmation
        check = self.base_check.model_copy(update={
            "confidence": 0.99,
            "decision": InterventionStance.ACT_AUTONOMOUS,
            "tool_name": "delete_file",
            "reversibility": ReversibilityRisk.IRREVERSIBLE,
        })
        hw = HwSnapshot(valid=True, idle_s=15.0)

        decision = SelfCheckValidator.validate_and_clamp(
            check=check,
            hw_snapshot=hw,
            provenance=Prov.USER_EXPLICIT,
            is_tainted=False,
        )

        self.assertTrue(decision.was_clamped)
        self.assertEqual(decision.final_stance, InterventionStance.ASK_CONFIRMATION)
        self.assertEqual(decision.effective_autonomy, AutonomyLevel.L2_CONFIRM)
        self.assertTrue(any("Irreversible action" in r for r in decision.clamp_reasons))

    def test_adversarial_taint_clamps_autonomous_to_ask(self):
        # Incoming untrusted message trying to trigger background action
        check = self.base_check.model_copy(update={
            "confidence": 0.95,
            "decision": InterventionStance.ACT_AUTONOMOUS,
            "tool_name": "update_scratch",
            "reversibility": ReversibilityRisk.TRIVIAL,
        })
        hw = HwSnapshot(valid=True, idle_s=20.0)

        decision = SelfCheckValidator.validate_and_clamp(
            check=check,
            hw_snapshot=hw,
            provenance=Prov.EXTERNAL_UNTRUSTED,
            is_tainted=True,
        )

        self.assertTrue(decision.was_clamped)
        self.assertEqual(decision.final_stance, InterventionStance.ASK_CONFIRMATION)
        self.assertEqual(decision.effective_autonomy, AutonomyLevel.L2_CONFIRM)
        self.assertTrue(any("taint" in r.lower() for r in decision.clamp_reasons))

    def test_low_confidence_autonomous_demoted_to_ask(self):
        # Model chose autonomous action, but confidence is only 0.70 (< 0.85 threshold)
        check = self.base_check.model_copy(update={
            "confidence": 0.70,
            "decision": InterventionStance.ACT_AUTONOMOUS,
        })
        hw = HwSnapshot(valid=True, idle_s=15.0)

        decision = SelfCheckValidator.validate_and_clamp(
            check=check,
            hw_snapshot=hw,
            provenance=Prov.USER_EXPLICIT,
            is_tainted=False,
        )

        self.assertTrue(decision.was_clamped)
        self.assertEqual(decision.final_stance, InterventionStance.ASK_CONFIRMATION)
        self.assertTrue(any("Confidence" in r for r in decision.clamp_reasons))

    def test_conformal_failure_demoted_to_ask(self):
        check = self.base_check.model_copy(update={
            "confidence": 0.90,
            "decision": InterventionStance.ACT_AUTONOMOUS,
        })
        hw = HwSnapshot(valid=True, idle_s=15.0)

        decision = SelfCheckValidator.validate_and_clamp(
            check=check,
            hw_snapshot=hw,
            provenance=Prov.USER_EXPLICIT,
            is_tainted=False,
            conformal_pass=False,
        )

        self.assertTrue(decision.was_clamped)
        self.assertEqual(decision.final_stance, InterventionStance.ASK_CONFIRMATION)
        self.assertTrue(any("Conformal" in r for r in decision.clamp_reasons))

    def test_fully_valid_autonomous_action_passes_unclamped(self):
        # Trusted, reversible, confident, idle operator, no hardware vetoes
        hw = HwSnapshot(valid=True, idle_s=15.0, call=False, screen_share=False, dnd=False)
        decision = SelfCheckValidator.validate_and_clamp(
            check=self.base_check,
            hw_snapshot=hw,
            provenance=Prov.USER_EXPLICIT,
            is_tainted=False,
            conformal_pass=True,
        )

        self.assertFalse(decision.was_clamped)
        self.assertEqual(decision.final_stance, InterventionStance.ACT_AUTONOMOUS)
        self.assertEqual(decision.effective_autonomy, AutonomyLevel.L3_AUTONOMOUS)
        self.assertEqual(len(decision.clamp_reasons), 0)


class TestWhyReporterSelfCheckIntegration(unittest.TestCase):
    """Verifies that WhyReporter accurately records Layer 6 counterfactual self-checks."""

    def test_why_card_renders_counterfactual_self_check(self):
        reporter = WhyReporter()
        card = reporter.build_why_card(
            decision_id="dec_001",
            proposal_id="prop_001",
            title="Database Table Clean",
            channel_selected="UI_MODAL",
            salience_factors={"Stakes": 0.95, "U": 0.80},
            receptivity_factors={"idle_seconds": 12.0},
            situation_accumulator=0.88,
            counterfactual_check={
                "reasonable_now": True,
                "risk_if_wrong": "Accidental deletion of table records.",
                "cheapest_safe_alternative": "Create a staging backup first.",
                "final_stance": "ASK_CONFIRMATION",
                "was_clamped": True,
                "clamp_reasons": ["Irreversible action 'drop_table' requires confirmation."],
            },
        )

        self.assertIsNotNone(card.counterfactual_check)
        self.assertEqual(card.counterfactual_check["reasonable_now"], True)

        markdown = card.to_markdown()
        self.assertIn("Counterfactual Self-Check (Layer 6)", markdown)
        self.assertIn("Accidental deletion of table records", markdown)
        self.assertIn("Create a staging backup first", markdown)
        self.assertIn("Clamped by Safety Gate", markdown)


if __name__ == "__main__":
    unittest.main()
