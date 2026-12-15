from __future__ import annotations

import time

from brain.awareness.proactive.contracts import (
    ModalityTier,
    ProactiveEvent,
    ProactivePOV,
    ScreenContext,
    SituationSnapshot,
    SocialDecision,
    UserFlowState,
)
from brain.awareness.proactive.delivery.companion_phrasing import CompanionPhrasing
from brain.awareness.proactive.emotion import AffectiveState, CareStance
from brain.awareness.proactive.memory.speculative_prep import SpeculativePrepEngine
from brain.cognitive.memory.person_context import PersonContextTracker
from brain.cognitive.memory.schema import init_database
from brain.cognitive.sensory.screen_glimpse import ScreenGlimpseReader
from core.cognitive_bridge import AyuCognitiveBridge


def _make_sit(flow: UserFlowState, *, now: float, dwell_s: float = 0.0, frustration: float = 0.0) -> SituationSnapshot:
    return SituationSnapshot(
        timestamp=now,
        flow_state=flow,
        veto_class="NONE",
        r_soft=0.9,
        r_effective=0.9,
        intervenability=0.85,
        timing_action="ACT_NOW",
        recommended_delay_s=0.0,
        idle_s=5.0,
        vad_prob=0.0,
        in_call=False,
        screen_share=False,
        dnd=False,
        password_focus=False,
        ai_speaking=False,
        focus_mode=False,
        dwell_s=dwell_s,
        frustration_score=frustration,
        screen=ScreenContext(process_name="code.exe", active_document="daemon.py", is_sensitive=False),
    )


def test_speculative_prep_engine_away_to_return():
    conn = init_database(":memory:")
    tracker = PersonContextTracker(conn)
    now = time.time()
    away_t = now - 600.0
    tracker.observe_message(
        platform="whatsapp",
        sender_id="rahul_wa",
        sender_name="Rahul",
        text="Can you send the updated invoice today?",
        direction="incoming",
        ts=away_t + 60.0,
    )

    class _FakeCog:
        def __init__(self, c):
            self.conn = c
            self.expectation_monitor = None

    prep = SpeculativePrepEngine(cognitive_adapter=_FakeCog(conn))
    # 1. While away -> no events, marks away start
    assert prep.poll(_make_sit(UserFlowState.AWAY, now=away_t), now=away_t) == []
    # 2. On return -> emits SPECULATIVE_PREP_READY with L1_DRAFT
    evs = prep.poll(_make_sit(UserFlowState.RETURNED_FROM_AWAY, now=now), now=now)
    assert len(evs) == 1
    assert evs[0].event_type == "SPECULATIVE_PREP_READY"
    assert evs[0].metadata["action_level"] == "L1_DRAFT"
    assert "Rahul" in evs[0].metadata["draft_reply"]


def test_screen_glimpse_reader_privacy_and_error_repeat():
    reader = ScreenGlimpseReader(
        reader_fn=lambda proc: "Traceback (most recent call last):\nTimeoutError: ADB timed out on :5555",
        min_dwell_s=60.0,
        cooldown_s=10.0,
    )
    now = time.time()
    # Sensitive window is strictly blocked
    assert reader.maybe_glimpse(
        process_name="1password.exe",
        is_sensitive=True,
        dwell_s=120.0,
        frustration_score=0.9,
        now=now,
    ) is None

    # Low dwell + low frustration -> skipped
    assert reader.maybe_glimpse(
        process_name="code.exe",
        is_sensitive=False,
        dwell_s=10.0,
        frustration_score=0.1,
        now=now,
    ) is None

    # High dwell -> captures TimeoutError signature
    res1 = reader.maybe_glimpse(
        process_name="code.exe",
        is_sensitive=False,
        dwell_s=75.0,
        frustration_score=0.2,
        now=now,
    )
    assert res1 is not None
    assert "TimeoutError" in res1.error_signature
    assert res1.repeat_count == 1

    # After cooldown -> increments repeat count
    res2 = reader.maybe_glimpse(
        process_name="code.exe",
        is_sensitive=False,
        dwell_s=95.0,
        frustration_score=0.2,
        now=now + 15.0,
    )
    assert res2 is not None
    assert res2.repeat_count == 2


def test_companion_phrasing_injects_soul_and_draft_hint():
    now = time.time()
    sit = _make_sit(UserFlowState.RETURNED_FROM_AWAY, now=now)
    ev = ProactiveEvent(
        pov=ProactivePOV.MEMORY,
        event_type="SPECULATIVE_PREP_READY",
        title="Prepared while you were away",
        message="While you were away, 1 update queued.",
        severity=0.52,
        urgency=0.45,
        confidence=0.86,
        min_tier=ModalityTier.HUD_WHISPER,
        max_tier=ModalityTier.SOFT_VOICE_NUDGE,
        metadata={"draft_reply": "Hey Rahul, checking now."},
    )
    dec = SocialDecision(
        action="DELIVER",
        tier=ModalityTier.SOFT_VOICE_NUDGE,
        events=[ev],
        score=0.7,
        reason="return",
    )
    affect = AffectiveState(
        timestamp=now,
        valence=0.4,
        arousal=0.3,
        stress_load=0.1,
        social_warmth=0.8,
        care_stance=CareStance.CURIOUS_COMPANION,
        emotional_summary="curious",
    )
    turn = CompanionPhrasing.render(dec, sit, user_name="Boss", affect=affect)
    assert "zero filler" in turn.spoken_prompt.lower()
    assert "pre-drafted reply" in turn.spoken_prompt.lower()


def test_addressee_gate_and_open_loops(tmp_path):
    bridge = AyuCognitiveBridge(workspace_root=tmp_path, in_memory=True, offline_scan=True)
    try:
        bridge.proactive.policy.record_user_engagement(False)
        bridge.proactive.policy.record_user_engagement(False)
        assert bridge.proactive.policy._consecutive_ignores == 2
        bridge.notify_addressee_gate("RESPOND")
        assert bridge.proactive.policy._consecutive_ignores == 0
        assert isinstance(bridge.restore_open_loops(limit=2), int)
    finally:
        bridge.cognitive.close()
