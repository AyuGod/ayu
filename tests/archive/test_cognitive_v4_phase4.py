"""
A.Y.U. Cognitive Engine v4.0 — Phase 4 Verification Suite
═════════════════════════════════════════════════════════
Verifies:
  1. Knob-Driven Parameter Compiler (UserKnobs -> CompiledParams, §7, FIX-10)
  2. Gazetteer-First Reversible Pseudonymizer (Luhn, OTP, API Key, Gazetteer, §8.4)
  3. Fail-Closed 150ms Async NER Egress Barrier (Timeout, Local Fallback, Defanging, §8.4)
  4. Certainty-Equivalent Receding-Horizon Timing (16 slots, Backward Induction, Expiry Guard, §12.2)
  5. Provenance-Gated Action Gate (L0-L3 Caps, Taint Demotion, Rate Limiting, §13)
  6. End-to-End Master Cognitive Engine v3.5/v4.0 Phase 4 Integration
"""

import asyncio
import math
import pytest
from typing import List

from brain.cognitive.core.knobs import UserKnobs, CompiledParams, clamp
from brain.cognitive.security.pseudonymizer import (
    ContactGazetteer,
    ContactProfile,
    Pseudonymizer,
    luhn_verify,
    jaro_winkler_similarity,
)
from brain.cognitive.security.egress_guard import (
    EgressGuard,
    EgressResult,
    OutputSanitizer,
)
from brain.cognitive.security.provenance import Provenance
from brain.cognitive.security.action_gate import (
    ProvenanceActionGate,
    evaluate_provenance_action_gate,
    IRREVERSIBLE_ACTIONS,
)
from brain.cognitive.arbitration.timing import TimingArbiter, TimingDecision
from brain.cognitive.core.engine import CognitiveEngineV3


# ==============================================================================
# 1. KNOB-DRIVEN PARAMETER COMPILER (FIX-10, §7)
# ==============================================================================
class TestKnobCompiler:
    def test_default_knobs_compilation(self):
        knobs = UserKnobs()
        assert knobs.focus_strictness == 0.60
        assert knobs.hourly_budget_max == 3
        assert knobs.privacy_mode == "HYBRID"

        # Math checks
        assert knobs.theta_base == pytest.approx(0.45 + 0.35 * 0.60)  # 0.66
        assert knobs.c0_interruption == pytest.approx(0.25 + 0.50 * 0.60)  # 0.55
        assert knobs.topic_switch_guard == pytest.approx(0.15 + 0.25 * 0.60)  # 0.30
        assert knobs.target_annoyance == pytest.approx(0.10 - 0.06 * 0.60)  # 0.064
        assert knobs.tau_a == 2.0  # Unified single source of truth

    def test_extreme_knobs_and_clamping(self):
        # Ultra relaxed focus (0.0)
        knobs_low = UserKnobs(focus_strictness=-0.5, hourly_budget_max=0, privacy_mode="invalid_mode")
        assert knobs_low.focus_strictness == 0.0
        assert knobs_low.hourly_budget_max == 1
        assert knobs_low.privacy_mode == "HYBRID"
        assert knobs_low.theta_base == pytest.approx(0.45)
        assert knobs_low.c0_interruption == pytest.approx(0.25)
        assert knobs_low.target_annoyance == pytest.approx(0.10)

        # Deep focus (1.0)
        knobs_high = UserKnobs(focus_strictness=1.5, hourly_budget_max=12, privacy_mode="strict_local")
        assert knobs_high.focus_strictness == 1.0
        assert knobs_high.hourly_budget_max == 8
        assert knobs_high.privacy_mode == "STRICT_LOCAL"
        assert knobs_high.theta_base == pytest.approx(0.80)
        assert knobs_high.c0_interruption == pytest.approx(0.75)
        # For focus_strictness >= 0.80, annoyance is capped at 0.05
        assert knobs_high.target_annoyance <= 0.05

        compiled = knobs_high.compile_params()
        assert isinstance(compiled, CompiledParams)
        assert compiled.theta_base == pytest.approx(0.80)
        assert compiled.tau_a_hours == 2.0


# ==============================================================================
# 2. GAZETTEER-FIRST PSEUDONYMIZER (FIX-03, §8.4)
# ==============================================================================
class TestPseudonymizer:
    def test_luhn_algorithm_verification(self):
        # Valid test card (Luhn mod 10 compliant)
        valid_card = "4532015112830366"
        assert luhn_verify(valid_card) is True

        # Invalid card (fails mod 10)
        invalid_card = "4532015112830367"
        assert luhn_verify(invalid_card) is False

        # Too short / too long
        assert luhn_verify("123456789") is False

    def test_hard_secret_scrubbing(self):
        pseudonymizer = Pseudonymizer()

        text = (
            "Pay with card 4532-0151-1283-0366 and OTP is 849201. "
            "Use API key sk-abcdef1234567890abcdef1234567890 to deploy."
        )
        scrubbed = pseudonymizer.scrub_hard_secrets(text)

        assert "4532-0151-1283-0366" not in scrubbed
        assert "[SECRET_CARD]" in scrubbed
        assert "849201" not in scrubbed
        assert "[SECRET_OTP]" in scrubbed
        assert "sk-abcdef" not in scrubbed
        assert "[SECRET_KEY]" in scrubbed

    def test_contact_gazetteer_indic_matching_and_reversibility(self):
        gazetteer = ContactGazetteer(similarity_threshold=0.92)
        gazetteer.register_contact("c_rahul", "Rahul Sharma", ["Rahul", "Rahul bhai", "R. Sharma"])
        gazetteer.register_contact("c_ananya", "Ananya Sen", ["Ananya", "Sen sir"])

        pseudonymizer = Pseudonymizer(gazetteer=gazetteer)

        text = "Please check with Rahul bhai and Ananya regarding the budget."
        scrubbed, vault = pseudonymizer.scrub_and_pseudonymize(text)

        assert "Rahul bhai" not in scrubbed
        assert "Ananya" not in scrubbed
        assert "[PERSON_1]" in scrubbed
        assert "[PERSON_2]" in scrubbed

        # Bidirectional reversal
        restored = pseudonymizer.detokenize(scrubbed, vault)
        assert "Rahul Sharma" in restored or "Rahul bhai" in restored
        assert "Ananya" in restored or "Ananya Sen" in restored


# ==============================================================================
# 3. FAIL-CLOSED 150ms ASYNC NER EGRESS BARRIER (§8.4)
# ==============================================================================
class TestEgressGuard:
    @pytest.mark.anyio
    async def test_strict_local_privacy_blocks_remote_egress(self):
        guard = EgressGuard()
        prompt = "Summarize the project status for Rahul with card 4532015112830366."

        res = await guard.guard_egress(prompt, privacy_mode="STRICT_LOCAL")
        assert res.egress_permitted is False
        assert res.fallback_to_local is True
        assert "[SECRET_CARD]" in res.sanitized_prompt
        assert "STRICT_LOCAL" in res.reason

    @pytest.mark.anyio
    async def test_async_ner_within_150ms_permits_egress(self):
        gazetteer = ContactGazetteer()
        gazetteer.register_contact("c1", "Rahul Sharma", ["Rahul"])
        pseudonymizer = Pseudonymizer(gazetteer=gazetteer)
        guard = EgressGuard(pseudonymizer=pseudonymizer)

        prompt = "Email Rahul regarding Project Falcon."

        async def fast_ner():
            await asyncio.sleep(0.02)  # 20ms completes well within 150ms
            return ["Project Falcon"]

        res = await guard.guard_egress(prompt, privacy_mode="PSEUDONYMIZED_CLOUD", async_ner_task=fast_ner())
        assert res.egress_permitted is True
        assert res.fallback_to_local is False
        assert "[PERSON_1]" in res.sanitized_prompt
        assert "[ENTITY_2]" in res.sanitized_prompt
        assert res.execution_time_ms < 150.0

    @pytest.mark.anyio
    async def test_async_ner_timeout_fails_closed(self):
        guard = EgressGuard(ner_timeout_s=0.08)  # 80ms timeout for test speed

        prompt = "Confidential prompt with complex entities."

        async def slow_ner():
            await asyncio.sleep(0.20)  # 200ms exceeds 80ms timeout
            return ["Confidential Entity"]

        res = await guard.guard_egress(prompt, privacy_mode="PSEUDONYMIZED_CLOUD", async_ner_task=slow_ner())
        # MUST FAIL CLOSED!
        assert res.egress_permitted is False
        assert res.fallback_to_local is True
        assert "timeout" in res.reason.lower()

    def test_output_sanitizer_defangs_dangerous_urls(self):
        sanitizer = OutputSanitizer()
        unsafe_text = (
            "Visit our site at javascript:alert(document.cookie) or download "
            "data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg== or check http://192.168.1.50/admin"
        )
        cleaned = sanitizer.sanitize_output(unsafe_text)
        assert "javascript:" not in cleaned
        assert "data:text/html" not in cleaned
        assert "192.168.1.50" not in cleaned
        assert "[DEFANGED_URL]" in cleaned


# ==============================================================================
# 4. RECEDING-HORIZON OPTIMAL STOPPING TIMING (§12.2)
# ==============================================================================
class TestRecedingHorizonTiming:
    def test_micropause_act_now_optimal_stopping(self):
        arbiter = TimingArbiter()
        # High probability event during a 5.0s micro-pause (R_idle=1.0)
        dec = arbiter.evaluate_receding_horizon(
            p_cal=0.90,
            benefit=1.0,
            stakes=0.50,
            user_idle_seconds=5.0,
            is_active_call=False,
            is_screen_sharing=False,
        )
        assert dec.act_now is True
        assert dec.receptivity >= 0.70
        assert dec.optimal_slot == 0
        assert dec.recommended_delay_sec == 0.0
        assert len(dec.expected_utilities) == 17  # k=0..16
        assert len(dec.waiting_values) == 17

    def test_active_typing_defers_to_future_slot(self):
        arbiter = TimingArbiter()
        # User is actively typing (idle=0.2s, R_idle=0.10)
        dec = arbiter.evaluate_receding_horizon(
            p_cal=0.50,
            benefit=0.80,
            stakes=0.30,
            user_idle_seconds=0.2,
            is_active_call=False,
            c_eff=0.75,
        )
        assert dec.act_now is False
        assert dec.optimal_slot >= 1
        assert dec.recommended_delay_sec > 0.0
        assert "DEFER_SLOT" in dec.decision_summary

    def test_hard_call_veto_forces_deferral(self):
        arbiter = TimingArbiter()
        # During conference call: hard veto
        dec = arbiter.evaluate_receding_horizon(
            p_cal=0.95,
            benefit=1.0,
            stakes=0.40,
            user_idle_seconds=10.0,
            is_active_call=True,
        )
        assert dec.receptivity == 0.0
        assert dec.is_hard_vetoed is True
        assert dec.act_now is False
        assert dec.optimal_slot >= 1
        assert "ACTIVE_CALL_VETO" in dec.veto_reason

    def test_expiry_guard_forces_act_now(self):
        arbiter = TimingArbiter()
        # Even with low receptivity, if remaining time <= 120s, act immediately!
        dec = arbiter.evaluate_receding_horizon(
            p_cal=0.80,
            benefit=1.0,
            stakes=0.40,
            user_idle_seconds=0.2,  # typing
            time_to_expiry_sec=90.0,  # 90s <= 120s
        )
        assert dec.act_now is True
        assert dec.optimal_slot == 0
        assert "EXPIRY_GUARD" in dec.decision_summary

    def test_critical_lane_bypass_overrides_hard_call_veto(self):
        arbiter = TimingArbiter()
        dec = arbiter.evaluate_receding_horizon(
            p_cal=0.99,
            benefit=1.0,
            stakes=0.95,  # emergency
            is_critical=True,
            is_active_call=True,
        )
        assert dec.act_now is True
        assert dec.optimal_slot == 0
        assert "CRITICAL_BYPASS" in dec.decision_summary


# ==============================================================================
# 5. PROVENANCE-GATED ACTION GATE (§13, §16)
# ==============================================================================
class TestProvenanceActionGate:
    def test_untrusted_provenance_capped_at_level1_pill(self):
        # External untrusted origin cannot even show an L2 confirmation modal
        level, decision = evaluate_provenance_action_gate(
            proposed_level=3,
            action_type="create_calendar_event",
            context_provenance=Provenance.EXTERNAL_UNTRUSTED,
            user_verified_rule=False,
        )
        assert level == 1
        assert decision == "SUGGEST_PILL_ONLY"

    def test_irreversible_action_capped_at_level2_confirmation(self):
        # Even with explicit provenance, irreversible actions require human approval
        level, decision = evaluate_provenance_action_gate(
            proposed_level=3,
            action_type="delete_file",
            context_provenance=Provenance.USER_EXPLICIT,
            user_verified_rule=True,
            user_confirmed=False,
        )
        assert level == 2
        assert decision == "CONFIRM_MODAL"

        # When user confirmed: executes level 2
        lvl_conf, dec_conf = evaluate_provenance_action_gate(
            proposed_level=3,
            action_type="delete_file",
            context_provenance=Provenance.USER_EXPLICIT,
            user_verified_rule=True,
            user_confirmed=True,
        )
        assert lvl_conf == 2
        assert dec_conf == "EXECUTE"

    def test_clean_autonomous_l3_execution_and_rate_limiting(self):
        gate = ProvenanceActionGate(token_capacity=2, refill_per_hour=0.0)

        # 1st execution: consumes token
        lvl1, dec1 = gate.evaluate(
            proposed_level=3,
            action_type="cache_refresh",
            provenance=Provenance.USER_EXPLICIT,
            user_verified_rule=True,
        )
        assert lvl1 == 3 and dec1 == "EXECUTE_L3"

        # 2nd execution: consumes token
        lvl2, dec2 = gate.evaluate(
            proposed_level=3,
            action_type="cache_refresh",
            provenance=Provenance.USER_EXPLICIT,
            user_verified_rule=True,
        )
        assert lvl2 == 3 and dec2 == "EXECUTE_L3"

        # 3rd execution: tokens exhausted -> demotes to L2 confirmation
        lvl3, dec3 = gate.evaluate(
            proposed_level=3,
            action_type="cache_refresh",
            provenance=Provenance.USER_EXPLICIT,
            user_verified_rule=True,
        )
        assert lvl3 == 2 and dec3 == "CONFIRM_MODAL"


# ==============================================================================
# 6. MASTER ENGINE INTEGRATION (END-TO-END)
# ==============================================================================
class TestMasterEnginePhase4Integration:
    @pytest.mark.anyio
    async def test_engine_knobs_and_phase4_apis(self):
        engine = CognitiveEngineV3(db_path=":memory:")

        # 1. Test Knob Configuration
        compiled = engine.configure_knobs(
            UserKnobs(focus_strictness=0.85, hourly_budget_max=6, privacy_mode="STRICT_LOCAL")
        )
        assert engine.knobs.focus_strictness == 0.85
        assert engine.calibrator.theta_base == pytest.approx(compiled.theta_base)
        assert engine.workspace.gamma_inhibition == pytest.approx(compiled.topic_switch_guard)

        # 2. Test Egress Guard integration
        egress_res = await engine.guard_egress("Confidential proposal for Rahul")
        assert egress_res.egress_permitted is False
        assert egress_res.fallback_to_local is True

        # 3. Test Receding-Horizon Timing integration
        timing_res = engine.evaluate_timing_receding_horizon(
            p_cal=0.90,
            benefit=1.0,
            user_idle_seconds=6.0,
        )
        assert isinstance(timing_res, TimingDecision)
        assert timing_res.act_now is True

        # 4. Test Provenance Action Gate integration
        lvl, dec = engine.evaluate_provenance_action(
            proposed_level=3,
            action_type="sync_telemetry",
            provenance=Provenance.USER_EXPLICIT,
            user_verified_rule=True,
        )
        assert lvl == 3 and dec == "EXECUTE_L3"

        engine.shutdown()
