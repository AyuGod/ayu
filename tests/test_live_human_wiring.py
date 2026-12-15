from __future__ import annotations

import time

from brain.awareness.proactive.contracts import (
    ModalityTier,
    ProactiveEvent,
    ProactivePOV,
    ScreenContext,
    SituationSnapshot,
    UserFlowState,
)
from brain.awareness.proactive.memory.curiosity_signals import CuriositySignalProducer
from brain.awareness.proactive.situation import SituationEngine
from brain.awareness.proactive.social_policy import SocialPolicyEngine
from connections.phone.phone_bridge import PhoneBridge
from core.cognitive_bridge import AyuCognitiveBridge


def test_curiosity_info_gap_emits_and_respects_cooldown():
    prod = CuriositySignalProducer(min_curiosity_gap_s=900.0)
    now = time.time()
    sit = SituationSnapshot(
        timestamp=now,
        flow_state=UserFlowState.IDLE_PRESENT,
        veto_class="NONE",
        r_soft=0.85,
        r_effective=0.85,
        intervenability=0.80,
        timing_action="ACT_NOW",
        recommended_delay_s=0.0,
        idle_s=15.0,
        vad_prob=0.0,
        in_call=False,
        screen_share=False,
        dnd=False,
        password_focus=False,
        ai_speaking=False,
        focus_mode=False,
        dwell_s=200.0,
        screen=ScreenContext(process_name="code.exe", active_document="person_context.py", is_sensitive=False),
    )
    evs1 = prod.poll(sit, now=now)
    assert len(evs1) == 1
    assert evs1[0].event_type == "CURIOSITY_INFO_GAP"

    # Immediate second poll should be suppressed by cooldown
    evs2 = prod.poll(sit, now=now + 10.0)
    assert evs2 == []


def test_cross_device_phone_break_and_media_state():
    pb = PhoneBridge()
    now = time.time()
    pb.update_phone_presence(
        screen_on=True,
        foreground_pkg="com.google.android.youtube",
        media_active=True,
        now=now,
    )
    sit_eng = SituationEngine()
    sit_eng.bind_phone_bridge(pb)
    snap = sit_eng.evaluate(now=now)
    assert snap.phone_app == "youtube" or "youtube" in snap.phone_app
    assert snap.cross_device_state in ("PHONE_MEDIA", "CROSS_DEVICE_MULTITASK")


def test_social_policy_reciprocity_backoff():
    policy = SocialPolicyEngine()
    now = time.time()
    sit = SituationSnapshot(
        timestamp=now,
        flow_state=UserFlowState.TASK_BREAKPOINT,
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
    )
    ev = ProactiveEvent(
        pov=ProactivePOV.MEMORY,
        event_type="TEST_NUDGE",
        title="Test",
        message="Hello",
        severity=0.5,
        urgency=0.5,
        confidence=0.9,
        min_tier=ModalityTier.HUD_WHISPER,
        max_tier=ModalityTier.SOFT_VOICE_NUDGE,
    )
    assert policy._select_tier(ev, sit, now) == ModalityTier.SOFT_VOICE_NUDGE
    policy.record_user_engagement(False)
    policy.record_user_engagement(False)
    assert policy._select_tier(ev, sit, now) == ModalityTier.HUD_WHISPER
    policy.record_user_engagement(True)
    assert policy._select_tier(ev, sit, now) == ModalityTier.SOFT_VOICE_NUDGE


def test_cognitive_bridge_wires_all_subsystems(tmp_path):
    bridge = AyuCognitiveBridge(workspace_root=tmp_path, in_memory=True, offline_scan=True)
    try:
        assert bridge.person_context is not None
        assert bridge.doubt_clarifier is not None
        assert bridge.vad_analyzer is not None
        assert hasattr(bridge.cognitive.engine, "session_baseline")
        assert bridge.situation._phone_bridge is not None
        assert bridge.situation._session_baseline is not None
    finally:
        bridge.cognitive.close()
