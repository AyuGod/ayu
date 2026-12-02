"""Tests for DailyRoutineStore, TemporalRhythmSignals sleep guard, and deep UserMoodEngine."""

from __future__ import annotations

import datetime
import time
from pathlib import Path
from types import SimpleNamespace

from brain.awareness.proactive.contracts import ScreenContext, SituationSnapshot, UserFlowState
from brain.awareness.proactive.sensory.user_mood import UserMoodEngine
from brain.awareness.proactive.situation import SituationEngine
from brain.awareness.proactive.temporal.rhythm_signals import TemporalRhythmSignals
from brain.cognitive.arbitration.timing import HwSnapshot
from brain.cognitive.core.state import CognitiveStateManager
from brain.memory.routine.daily_routine import DailyRoutineStore


def test_daily_routine_sources_and_ics(tmp_path: Path) -> None:
    routine_path = tmp_path / "daily_routine.json"
    store = DailyRoutineStore(routine_file=routine_path)
    assert routine_path.is_file()

    # Fixed timestamp: 2026-12-01 23:45 local
    now_dt = datetime.datetime(2026, 12, 1, 23, 45)
    now_ts = now_dt.timestamp()
    tomorrow_str = "2026-12-02"

    # Manual entry should not be overwritten by auto-synced entry at same (time, title)
    assert store.upsert_item(tomorrow_str, "07:30", "DTU Lab", source="manual", priority=0.9, now=now_ts)
    assert not store.upsert_item(tomorrow_str, "07:30", "DTU Lab", source="commitment", priority=0.5, now=now_ts)

    # Voice/text natural language upsert
    parsed = store.upsert_from_text("I have an 8:15 AM Team Standup tomorrow", now=now_ts)
    assert parsed is not None
    assert parsed.time_str == "08:15"

    # Local .ics import
    ics_file = tmp_path / "cal.ics"
    ics_file.write_text(
        "BEGIN:VCALENDAR\nBEGIN:VEVENT\nDTSTART:20261202T064500\nSUMMARY:Morning Run\nEND:VEVENT\nEND:VCALENDAR\n",
        encoding="utf-8",
    )
    assert store.import_ics(ics_file, now=now_ts) == 1

    anchor = store.get_tomorrow_early_anchor(now=now_ts)
    assert anchor is not None
    assert anchor.title == "Morning Run"
    assert anchor.time_str == "06:45"
    assert anchor.sleep_hours_if_now < anchor.min_sleep_hours


def test_temporal_late_night_sleep_nudge_with_routine(tmp_path: Path) -> None:
    routine_path = tmp_path / "daily_routine.json"
    store = DailyRoutineStore(routine_file=routine_path)
    now_dt = datetime.datetime(2026, 12, 1, 23, 50)
    now_ts = now_dt.timestamp()
    store.upsert_item("2026-12-02", "07:30", "DTU Morning Class", source="manual", priority=0.9, now=now_ts)

    temporal = TemporalRhythmSignals(routine_store=store)
    sit = SituationSnapshot(
        timestamp=now_ts,
        flow_state=UserFlowState.ACTIVE_TASK,
        veto_class="NONE",
        r_soft=0.5,
        r_effective=0.5,
        intervenability=0.45,
        timing_action="ACT_NOW",
        recommended_delay_s=0.0,
        idle_s=1.0,
        vad_prob=0.0,
        in_call=False,
        screen_share=False,
        dnd=False,
        password_focus=False,
        ai_speaking=False,
        focus_mode=False,
        continuous_work_s=2400.0,
    )
    events = temporal.poll(sit, now=now_ts)
    late_events = [e for e in events if e.event_type == "LATE_NIGHT_CARE"]
    assert len(late_events) == 1
    assert "DTU Morning Class" in late_events[0].message
    assert "07:30" in late_events[0].message
    assert "sleep now" in late_events[0].message.lower()


def test_user_mood_engine_multi_signal_and_cognitive_sync() -> None:
    eng = UserMoodEngine()
    t0 = 1_800_000_000.0
    screen_err = ScreenContext(process_name="code.exe", window_title="Traceback: ValueError in main.py")

    # 1. Sustained error dwell + negative text + ping-pong
    eng.ingest_user_text("wtf why is this broken!!", now=t0)
    for idx, proc in enumerate(("code.exe", "wt.exe", "code.exe", "wt.exe")):
        eng.record_window(proc, now=t0 + idx * 5)

    snap_early = eng.evaluate(t0 + 20, switches_60s=4, screen=screen_err, continuous_work_s=1200.0)
    snap_stuck = eng.evaluate(t0 + 180, switches_60s=4, screen=screen_err, continuous_work_s=1360.0)
    assert snap_stuck.frustration_score > snap_early.frustration_score
    assert snap_stuck.frustration_score >= 0.55
    assert snap_stuck.pleasure < 0.0
    assert snap_stuck.mood_label in ("frustrated", "stressed")

    # 2. Normal multitasking without error/agitation stays calm
    eng_calm = UserMoodEngine()
    for idx, proc in enumerate(("chrome.exe", "notion.exe", "slack.exe", "spotify.exe")):
        eng_calm.record_window(proc, now=t0 + idx * 8)
    calm = eng_calm.evaluate(
        t0 + 35,
        switches_60s=4,
        screen=ScreenContext(process_name="notion.exe", window_title="Project Notes"),
        continuous_work_s=900.0,
    )
    assert calm.frustration_score < 0.25
    assert calm.mood_label in ("calm", "focused")

    # 3. Sensitive window ignores input_agitation
    sit_eng = SituationEngine()
    cog_state = CognitiveStateManager()
    sit_eng.bind_cognitive_state(cog_state)
    sit_eng.notify_user_text("so exhausted and tired", now=t0)
    hw = HwSnapshot(valid=True, ts=t0, call=False, screen_share=False, dnd=False, password=False, idle_s=1.0, vad=0.0, vis=1.0)
    sit_snap = sit_eng.evaluate(
        hw_override=hw,
        window_override={"process_name": "code.exe", "title": "editor", "category": "DEVELOPMENT"},
        study_override={"active": False},
        now=t0,
    )
    assert cog_state.get_snapshot().pleasure == sit_snap.pad_affect[0]
    assert sit_snap.pad_affect[0] < 0.20


def test_cognitive_and_proactive_bugfix_regressions(tmp_path: Path) -> None:
    import numpy as np
    from brain.awareness.proactive.adapter import ProactiveAdapter
    from brain.awareness.proactive.contracts import ModalityTier, ProactiveEvent, ProactivePOV
    from brain.awareness.proactive.memory.cognitive_signals import MemoryCognitiveSignals
    from brain.cognitive.adapter import CognitiveAdapter, CognitiveConfig
    from brain.cognitive.arbitration.workspace import Proposal

    # 1. CognitiveAdapter.get_digest_briefing() handles Proposal objects without AttributeError
    cog = CognitiveAdapter(CognitiveConfig(data_dir=tmp_path, db_path=tmp_path / "cog.db"))
    try:
        prop = Proposal("p_dig_1", np.zeros(8), 0.7, 1.0, "ROUTINE", payload={"title": "Check PR", "body": "Ready"})
        cog.engine.digest.add(prop, now=time.time())
        briefing = cog.get_digest_briefing()
        assert "Check PR" in briefing

        # 2. AyuEngine.tick() forwards ROUTINE deliveries with 'preview' to ProactiveAdapter
        received: list[dict] = []
        cog.engine.proactive_adapter = SimpleNamespace(ingest_delivery=lambda d: received.append(d) or True)
        t_tick = 1_800_000_500.0
        cog.engine.pending.append(
            Proposal("p_rout_1", np.zeros(8), 0.9, 0.5, "ROUTINE", trusted=True, payload={"title": "Review Notes"})
        )
        cog.engine.tick(t_tick, HwSnapshot(valid=True, ts=t_tick, idle_s=15.0))
        assert any(d.get("pid") == "p_rout_1" and d.get("preview") == "Review Notes" for d in received)
    finally:
        cog.close()

    # 3. PreSpeechReasoner suppression (in_call -> PROTECTIVE_SILENCE) keeps event staged (no burned cooldown)
    pro = ProactiveAdapter.auto(persist_telemetry=False, subscribe_spine=False)
    ev = ProactiveEvent(
        pov=ProactivePOV.TEMPORAL,
        event_type="LATE_NIGHT_CARE",
        title="Time to sleep",
        message="Boss, you should sleep now.",
        severity=0.68,
        urgency=0.58,
        confidence=0.92,
        requires_breakpoint=False,
        min_tier=ModalityTier.HUD_WHISPER,
        max_tier=ModalityTier.SOFT_VOICE_NUDGE,
        created_at=1_800_000_000.0,
    )
    pro.coordinator.emit_event(ev, now=1_800_000_000.0)
    turns_call = pro.coordinator.step(
        now=1_800_000_005.0,
        hw_override=HwSnapshot(valid=True, ts=1_800_000_005.0, call=True, idle_s=2.0),
        window_override={"process_name": "code.exe", "title": "main.py", "category": "DEVELOPMENT"},
        study_override={"active": False},
    )
    assert turns_call == []
    assert pro.coordinator.policy.get_staging_count() == 1

    # Next golden opening (IDLE_PRESENT) without call promotes LATE_NIGHT_CARE to SOFT_VOICE_NUDGE (tier 3)
    turns_bp = pro.coordinator.step(
        now=1_800_000_065.0,
        hw_override=HwSnapshot(valid=True, ts=1_800_000_065.0, call=False, idle_s=15.0),
        window_override={"process_name": "code.exe", "title": "main.py", "category": "DEVELOPMENT"},
        study_override={"active": False},
    )
    assert len(turns_bp) == 1
    assert turns_bp[0].tier >= ModalityTier.SOFT_VOICE_NUDGE

    # 4. Raw numeric @lid counterparty IDs are sanitized to 'a contact'
    fake_cog = SimpleNamespace(
        engine=SimpleNamespace(book=None),
        expectation_monitor=SimpleNamespace(
            check_overdue_expectations=lambda now=None: [
                SimpleNamespace(
                    commitment_id="c_123",
                    counterparty="45423607730293",
                    title="To 45423607730293: Send report",
                    is_overdue=True,
                    slack_hours=-1.0,
                )
            ]
        ),
    )
    mem_sig = MemoryCognitiveSignals(cognitive_adapter=fake_cog)
    sit = SituationSnapshot(
        timestamp=1_800_000_000.0,
        flow_state=UserFlowState.IDLE_PRESENT,
        veto_class="NONE",
        r_soft=0.8,
        r_effective=0.8,
        intervenability=0.8,
        timing_action="ACT_NOW",
        recommended_delay_s=0.0,
        idle_s=20.0,
        vad_prob=0.0,
        in_call=False,
        screen_share=False,
        dnd=False,
        password_focus=False,
        ai_speaking=False,
        focus_mode=False,
    )
    mem_events = mem_sig.poll(sit, now=1_800_000_000.0)
    assert len(mem_events) == 1
    assert "45423607730293" not in mem_events[0].title
    assert "a contact" in mem_events[0].title


def test_polluted_logic_patch_regressions(tmp_path):
    """Verify fixes for SelfCheckValidator clamping, CoverageMonitor SQLite wiring, 0.85 criticality, ActionGate callback, and Hawkes docstring."""
    import inspect
    from types import SimpleNamespace
    from brain.cognitive.adapter import CognitiveAdapter
    from brain.cognitive.arbitration.timing import HwSnapshot
    from brain.cognitive.core.config import CognitiveConfig
    from brain.cognitive.ports import CallbackConfirmationPort, DefaultLocalSensorPort
    from brain.cognitive.security import action_gate as ag_mod
    from brain.cognitive.sensory.hawkes import DiurnalHawkesAbsenceDetector
    from brain.awareness.proactive.emotion import AffectiveState, CareStance
    from brain.awareness.proactive.contracts import ModalityTier, ProactiveEvent, ProactivePOV, SituationSnapshot, SocialDecision, UserFlowState
    from brain.awareness.proactive.reasoning import PreSpeechReasoner

    # 1. SelfCheckValidator clamp suppresses confirmation modal during screen_share=True
    modal_calls = []

    class _ScreenShareSensor(DefaultLocalSensorPort):
        def read_hw_snapshot(self, now=None):
            return HwSnapshot(valid=True, ts=now or time.time(), screen_share=True, idle_s=5.0)

    cog = CognitiveAdapter(
        CognitiveConfig(data_dir=tmp_path, db_path=tmp_path / "cog_patch.db"),
        sensor=_ScreenShareSensor(),
        confirmation=CallbackConfirmationPort(lambda *a, **kw: modal_calls.append(a) or True),
    )
    try:
        auth = cog.authorize_tool(
            "send_message",
            {"recipient": "alice", "text": "hello"},
            context_provenance=3,
            arg_provenance=3,
            proposed_level=2,
        )
        assert auth.allowed is False
        assert auth.verdict == "CLAMPED_DIGEST"
        assert auth.requires_confirmation is False
        assert modal_calls == []

        # 2. CoverageMonitor is wired to AyuEngine's SQLite connection
        assert getattr(cog.engine.cov, "_conn", None) is cog.db_conn or getattr(cog.engine.cov, "conn", None) is cog.db_conn

        # 3. ActionGate decouples from proactive.system.runtime_signals and uses callback
        assert "brain.awareness.proactive" not in inspect.getsource(ag_mod)
        alerts = []
        cog.action_gate.set_security_alert_callback(lambda tool, reason, tainted=False: alerts.append((tool, reason, tainted)))
        cog.action_gate.decide("write_note", {}, 2, ag_mod.Prov.USER_EXPLICIT, ag_mod.Prov.USER_EXPLICIT, True, False, time.time())
        assert len(alerts) == 1
    finally:
        cog.close()

    # 4. PreSpeechReasoner aligns criticality threshold at 0.85 (matching 0.86 HOST_RESOURCE_CRITICAL)
    reasoner = PreSpeechReasoner()
    ev = ProactiveEvent(
        pov=ProactivePOV.SYSTEM,
        event_type="HOST_RESOURCE_CRITICAL",
        title="RAM high",
        message="RAM critical",
        severity=0.86,
        urgency=0.92,
        confidence=0.98,
    )
    sit = SituationSnapshot(
        timestamp=1_800_000_000.0,
        flow_state=UserFlowState.HARD_VETO,
        veto_class="HARD",
        r_soft=0.1,
        r_effective=0.1,
        intervenability=0.1,
        timing_action="DEFER",
        recommended_delay_s=60.0,
        idle_s=5.0,
        vad_prob=0.0,
        in_call=True,
        screen_share=False,
        dnd=False,
        password_focus=False,
        ai_speaking=False,
        focus_mode=False,
    )
    affect = AffectiveState(
        timestamp=1_800_000_000.0,
        valence=0.0,
        arousal=0.8,
        stress_load=0.5,
        social_warmth=0.7,
        care_stance=CareStance.CALM_ANCHOR,
        emotional_summary="critical",
    )
    trace = reasoner.deliberate(
        SocialDecision(action="DELIVER", tier=ModalityTier.URGENT_VOICE_INTERRUPT, events=[ev], reason="test", score=0.9),
        sit,
        affect,
    )
    assert "EMERGENCY_CALM_ANCHOR" in trace.reason_tags

    # 5. DiurnalHawkesAbsenceDetector.compute_intensity docstring is properly attached
    assert DiurnalHawkesAbsenceDetector.compute_intensity.__doc__ is not None
    assert "lambda_c" in DiurnalHawkesAbsenceDetector.compute_intensity.__doc__


def test_parse_deadline_after_days_and_weeks() -> None:
    from brain.cognitive.memory.commitment_engine import DAY, H, parse_deadline

    t0 = 1_800_000_000.0
    dl_days = parse_deadline("I will send you repository after 3 days", t0)
    assert abs((dl_days.due_ts - t0) - 3 * DAY) < 1e-6
    assert dl_days.conf == 0.85

    dl_hrs = parse_deadline("after 2 hours", t0)
    assert abs((dl_hrs.due_ts - t0) - 2 * H) < 1e-6

    dl_wks = parse_deadline("within 1 week", t0)
    assert abs((dl_wks.due_ts - t0) - 7 * DAY) < 1e-6
