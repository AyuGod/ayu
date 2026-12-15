"""
End-to-end tests for A.Y.U. Next-Level Proactive Awareness Architecture
(`src/brain/awareness/proactive` + `src/core/situation.py` + `core.config` + `CognitiveBridge`).
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
for p in (str(ROOT), str(SRC)):
    if p not in sys.path:
        sys.path.insert(0, p)


def test_core_config_proactive_paths():
    from core import config as cfg

    assert cfg.AWARENESS_DIR == cfg.BRAIN_DIR / "awareness"
    assert cfg.PROACTIVE_DIR == cfg.AWARENESS_DIR / "proactive"
    assert cfg.PROACTIVE_HOOKS_DIR == cfg.PROACTIVE_DIR / "hooks"
    assert cfg.PROACTIVE_SENSORY_DIR == cfg.PROACTIVE_DIR / "sensory"
    assert cfg.PROACTIVE_COMMUNICATION_DIR == cfg.PROACTIVE_DIR / "communication"
    assert cfg.PROACTIVE_MEMORY_DIR == cfg.PROACTIVE_DIR / "memory"
    assert cfg.PROACTIVE_SYSTEM_DIR == cfg.PROACTIVE_DIR / "system"
    assert cfg.PROACTIVE_ENVIRONMENTAL_DIR == cfg.PROACTIVE_DIR / "environmental"
    assert cfg.PROACTIVE_TEMPORAL_DIR == cfg.PROACTIVE_DIR / "temporal"
    assert cfg.PROACTIVE_DELIVERY_DIR == cfg.PROACTIVE_DIR / "delivery"
    assert cfg.CORE_SITUATION_FILE == cfg.CORE_DIR / "situation.py"
    assert cfg.PROACTIVE_EVENTS_LOG == cfg.LOGS_DIR / "proactive_events.jsonl"
    assert cfg.PROACTIVE_STATE_FILE == cfg.STATE_DIR / "proactive_state.json"


def test_hooks_health_and_no_broken_call_assistant():
    from brain.awareness.proactive.hooks import probe_all_hooks_health

    health = probe_all_hooks_health()
    assert all(health["cognitive"].values())
    assert all(health["hardware"].values())
    assert all(health["user_focus"].values())
    assert all(health["globe_weather"].values())

    # Strictly ensure broken call_assistant.py was NOT imported
    assert "actions.call_assistant" not in sys.modules
    assert "src.actions.call_assistant" not in sys.modules


def test_globe_weather_hazard_proximity():
    from brain.awareness.proactive.hooks.globe_weather_hooks import (
        fetch_nearby_hazards,
        haversine_km,
    )

    assert round(haversine_km(28.6139, 77.2090, 28.6139, 77.2090), 2) == 0.0

    fake_data = {
        "ok": True,
        "earthquakes": [
            {"id": "eq1", "category": "earthquake", "title": "M5.2 Near Delhi", "mag": 5.2, "lat": 28.7, "lon": 77.3, "time_utc": "10:00"},
            {"id": "eq2", "category": "earthquake", "title": "M6.0 Pacific", "mag": 6.0, "lat": 0.0, "lon": -150.0, "time_utc": "10:00"},
        ],
        "wildfires": [],
        "cyclones": [],
        "volcanoes": [],
        "counts": {"earthquakes": 2, "wildfires": 0, "cyclones": 0, "volcanoes": 0},
    }

    class _FakeTracker:
        def get_all(self, kind: str = ""):
            return fake_data

    with patch("brain.awareness.proactive.hooks.globe_weather_hooks.get_hazard_tracker", return_value=_FakeTracker()):
        res = fetch_nearby_hazards(28.6139, 77.2090, radius_km=150.0)
        assert res["ok"] is True
        assert len(res["nearby"]) == 1
        assert res["nearby"][0]["id"] == "eq1"


def test_situation_flow_veto_and_privacy_masking():
    from brain.awareness.proactive.contracts import UserFlowState
    from brain.awareness.proactive.hooks.cognitive_hooks import HwSnapshot
    from brain.awareness.proactive.situation import SituationEngine

    eng = SituationEngine()
    t0 = 1_700_000_000.0

    # 1. Hard veto during active call
    s_call = eng.evaluate(
        hw_override=HwSnapshot(valid=True, ts=t0, call=True, idle_s=1.0),
        window_override={"process_name": "zoom.exe", "category": "COMMUNICATION", "title": "Weekly Sync"},
        study_override={"active": False},
        now=t0,
    )
    assert s_call.flow_state == UserFlowState.HARD_VETO
    assert s_call.veto_class == "HARD"
    assert s_call.intervenability == 0.0

    # 2. Password / SENSITIVE screen masking
    s_sens = eng.evaluate(
        hw_override=HwSnapshot(valid=True, ts=t0 + 2, password=True, idle_s=2.0),
        window_override={"process_name": "1password.exe", "category": "SENSITIVE", "title": "Master Vault Secret"},
        study_override={"active": False},
        now=t0 + 2,
    )
    assert s_sens.flow_state == UserFlowState.HARD_VETO
    assert s_sens.screen.window_title == "[SENSITIVE]"
    assert s_sens.screen.active_document == ""

    # 3. Task Breakpoint on window switch + brief idle pause
    eng.evaluate(
        hw_override=HwSnapshot(valid=True, ts=t0 + 10, idle_s=0.5),
        window_override={"process_name": "code.exe", "category": "DEVELOPMENT", "title": "main.py"},
        study_override={"active": False},
        now=t0 + 10,
    )
    s_bp = eng.evaluate(
        hw_override=HwSnapshot(valid=True, ts=t0 + 14, idle_s=4.0),
        window_override={"process_name": "msedge.exe", "category": "BROWSER", "title": "Docs"},
        study_override={"active": False},
        now=t0 + 14,
    )
    assert s_bp.flow_state == UserFlowState.TASK_BREAKPOINT
    assert s_bp.timing_action == "ACT_NOW"
    assert s_bp.intervenability > 0.5


def test_social_policy_staging_coalescing_and_anti_nag(tmp_path):
    import time
    from types import SimpleNamespace
    from brain.awareness.proactive.contracts import (
        ModalityTier,
        ProactiveEvent,
        ProactivePOV,
        UserFlowState,
    )
    from brain.awareness.proactive.coordinator import ProactiveCoordinator
    from brain.awareness.proactive.hooks.cognitive_hooks import HwSnapshot

    with patch("brain.awareness.proactive.system.runtime_signals.psutil.virtual_memory", return_value=SimpleNamespace(percent=50.0)):
        coord = ProactiveCoordinator(
            allow_network_env=False,
            persist_telemetry=True,
            state_file=tmp_path / "proactive_state.json",
            events_log=tmp_path / "proactive_events.jsonl",
        )
        t0 = 1_700_001_000.0

        # Stage 2 non-critical breakpoint events
        ev1 = ProactiveEvent(
            pov=ProactivePOV.COMMUNICATION,
            event_type="SOCIAL_MESSAGE_DELIVERY",
            title="Message from Alice",
            message="Did you push the build?",
            severity=0.72,
            urgency=0.75,
            confidence=0.9,
            requires_breakpoint=True,
            min_tier=ModalityTier.HUD_WHISPER,
            max_tier=ModalityTier.SOFT_VOICE_NUDGE,
            created_at=t0,
        )
        ev2 = ProactiveEvent(
            pov=ProactivePOV.SYSTEM,
            event_type="BACKGROUND_TASK_DONE",
            title="Test runner finished",
            message="All 42 unit tests passed.",
            severity=0.68,
            urgency=0.65,
            confidence=0.95,
            requires_breakpoint=True,
            min_tier=ModalityTier.HUD_WHISPER,
            max_tier=ModalityTier.SOFT_VOICE_NUDGE,
            created_at=t0,
        )
        assert coord.emit_event(ev1, now=t0) is True
        assert coord.emit_event(ev2, now=t0) is True

        # While on an active call (HARD_VETO), items are HELD silently in staging!
        held_turns = coord.step(
            now=t0 + 1,
            hw_override=HwSnapshot(valid=True, ts=t0 + 1, call=True, idle_s=1.0),
            window_override={"process_name": "teams.exe", "category": "COMMUNICATION", "title": "Meeting"},
            study_override={"active": False},
        )
        assert held_turns == []
        assert coord.policy.get_staging_count() == 2

        # As soon as user finishes and settles past the 10s post-call decompression window -> TASK_BREAKPOINT!
        coord.situation.evaluate(
            hw_override=HwSnapshot(valid=True, ts=t0 + 5, idle_s=0.5),
            window_override={"process_name": "teams.exe", "category": "COMMUNICATION", "title": "Meeting"},
            study_override={"active": False},
            now=t0 + 5,
        )
        turns = coord.step(
            now=t0 + 17,
            hw_override=HwSnapshot(valid=True, ts=t0 + 17, idle_s=6.0),
            window_override={"process_name": "explorer.exe", "category": "SYSTEM", "title": "Desktop"},
            study_override={"active": False},
        )
        assert len(turns) == 1
        assert turns[0].flow_state == UserFlowState.TASK_BREAKPOINT
        assert len(turns[0].events) == 2
        assert turns[0].metadata["coalesced"] is True
        assert (tmp_path / "proactive_events.jsonl").is_file()

        # Fast dismiss -> backoff cooldown activates
        coord.policy.record_user_feedback(ev1.dedup_key, "DISMISS_FAST", r_soft_at_delivery=0.30)
        assert coord.policy.stage_event(ev1, now=t0 + 15) is False


def test_core_situation_and_bridge_wiring(tmp_path):
    from core.cognitive_bridge import AyuCognitiveBridge, reset_cognitive_bridge
    from core.situation import evaluate_current_situation, get_proactive_coordinator, reset_situation_runtime

    reset_cognitive_bridge()
    reset_situation_runtime()
    try:
        bridge = AyuCognitiveBridge(workspace_root=tmp_path, in_memory=True, offline_scan=True)
        coord = get_proactive_coordinator()
        assert coord is bridge.proactive

        sit = evaluate_current_situation()
        assert sit.flow_state is not None
        status = bridge.get_status()
        assert "proactive" in status
        bridge.close()
    finally:
        reset_cognitive_bridge()
        reset_situation_runtime()


def test_standalone_plug_and_play_proactive_adapter(tmp_path):
    from brain.awareness.proactive import ModalityTier, ProactiveAdapter, ProactivePOV
    from brain.awareness.proactive.hooks.cognitive_hooks import HwSnapshot

    spoken = []
    ui_notices = []

    class _DummyEngine:
        is_speaking = False
        focus_mode = False
        ui = None
        session = object()
        service_hooks = {}

    pro = ProactiveAdapter.auto(
        allow_network=False,
        persist_telemetry=False,
        subscribe_spine=False,
        state_file=tmp_path / "s.json",
        events_log=tmp_path / "e.jsonl",
    )
    pro.mount(speak=spoken.append, notify_ui=ui_notices.append).attach(_DummyEngine())
    assert "evaluate_proactive_assistance" in _DummyEngine.service_hooks

    t0 = 1_700_005_000.0
    pro.emit(
        pov=ProactivePOV.SYSTEM,
        event_type="CUSTOM_JOB",
        title="Deployment Complete",
        message="Prod service healthy.",
        severity=0.75,
        urgency=0.80,
        requires_breakpoint=False,
        min_tier=ModalityTier.HUD_WHISPER,
        max_tier=ModalityTier.SOFT_VOICE_NUDGE,
        now=t0,
    )
    turns = pro.coordinator.step(
        now=t0 + 1,
        hw_override=HwSnapshot(valid=True, ts=t0 + 1, idle_s=20.0),
        window_override={"process_name": "explorer.exe", "category": "SYSTEM", "title": "Desktop"},
        study_override={"active": False},
    )
    assert len(turns) == 1
    assert len(spoken) == 1
    pro.close()


def test_emergency_bypasses_voice_gap_and_rough_call_stays_respectful(tmp_path):
    from brain.awareness.proactive import ModalityTier, ProactiveAdapter, ProactivePOV, UserFlowState
    from brain.awareness.proactive.hooks.cognitive_hooks import HwSnapshot

    spoken = []
    pro = ProactiveAdapter.auto(
        allow_network=False,
        persist_telemetry=False,
        subscribe_spine=False,
        state_file=tmp_path / "s2.json",
        events_log=tmp_path / "e2.jsonl",
    ).mount(speak=spoken.append)

    t0 = 1_700_010_000.0
    # 1. Simulate AI just spoke proactively 5 seconds ago (< min_voice_gap_s=45s)
    pro.coordinator.policy._last_voice_turn_ts = t0

    # Non-critical nudge within 45s is held/demoted (does NOT speak)
    pro.emit(
        pov=ProactivePOV.TEMPORAL,
        event_type="DEEP_WORK_BREAK_NUDGE",
        title="Break reminder",
        message="Take a stretch.",
        severity=0.45,
        urgency=0.40,
        requires_breakpoint=False,
        now=t0 + 5,
    )
    pro.coordinator.step(
        now=t0 + 5,
        hw_override=HwSnapshot(valid=True, ts=t0 + 5, idle_s=20.0),
        window_override={"process_name": "explorer.exe", "category": "SYSTEM", "title": "Desktop"},
        study_override={"active": False},
    )
    assert len(spoken) == 0

    # 2. Emergency (severity >= 0.88) fires right away EVEN 6s after last speech & under focus_mode!
    pro.sync_voice_state(focus_mode=True)
    pro.emit(
        pov=ProactivePOV.SYSTEM,
        event_type="LOW_BATTERY_WARNING",
        title="Battery critical 5%",
        message="Plug in immediately.",
        severity=0.92,
        urgency=0.95,
        requires_breakpoint=False,
        allow_coalesce=False,
        min_tier=ModalityTier.HUD_WHISPER,
        max_tier=ModalityTier.URGENT_VOICE_INTERRUPT,
        now=t0 + 6,
    )
    turns_crit = pro.coordinator.step(
        now=t0 + 6,
        hw_override=HwSnapshot(valid=True, ts=t0 + 6, dnd=True, idle_s=1.0),
        window_override={"process_name": "code.exe", "category": "DEVELOPMENT", "title": "app.py"},
        study_override={"active": False},
    )
    assert len(turns_crit) == 1
    assert turns_crit[0].tier == ModalityTier.URGENT_VOICE_INTERRUPT
    assert len(spoken) == 1

    # 3. Rough/stressful call ends -> user mood bad -> AI gives space (no upbeat POST_CALL_WRAPUP!)
    pro.sync_voice_state(focus_mode=False, user_mood_valence=-0.8)
    pro.coordinator.step(
        now=t0 + 100,
        hw_override=HwSnapshot(valid=True, ts=t0 + 100, call=True, idle_s=1.0),
        window_override={"process_name": "zoom.exe", "category": "COMMUNICATION", "title": "Tough Call"},
        study_override={"active": False},
    )
    # 12s after call ends, user is visibly stressed/in bad mood (mood_valence = -0.8)
    turns_after_rough = pro.coordinator.step(
        now=t0 + 175,
        hw_override=HwSnapshot(valid=True, ts=t0 + 175, call=False, idle_s=4.0),
        window_override={"process_name": "explorer.exe", "category": "SYSTEM", "title": "Desktop"},
        study_override={"active": False},
    )
    assert all(ev.event_type != "POST_CALL_WRAPUP" for t in turns_after_rough for ev in t.events)
    assert pro.coordinator.situation.get_latest_snapshot().flow_state != UserFlowState.TASK_BREAKPOINT
    pro.close()


def test_seqlock_breakpoint_passive_backoff_ui_emit_and_mcp_cwd(tmp_path):
    import importlib.util
    import sys

    from brain.awareness.proactive import ModalityTier, ProactiveEvent, ProactivePOV, UserFlowState
    from brain.awareness.proactive.hooks.cognitive_hooks import HwSnapshot, SharedHwState
    from brain.awareness.proactive.situation import SituationEngine
    from brain.awareness.proactive.social_policy import SocialPolicyEngine
    from core.cognitive_bridge import AyuCognitiveBridge, reset_cognitive_bridge
    from core.config import DASHBOARD_TS_DIR
    from core.situation import reset_situation_runtime
    from mgc import mgcfile
    from mgc.adapters import McpAdapter

    sw_spec = importlib.util.spec_from_file_location(
        "dashboard_ts_speech_worker", str(DASHBOARD_TS_DIR / "speech_worker.py")
    )
    assert sw_spec is not None and sw_spec.loader is not None
    sw_mod = importlib.util.module_from_spec(sw_spec)
    sys.modules["dashboard_ts_speech_worker"] = sw_mod
    sw_spec.loader.exec_module(sw_mod)
    DashboardSessionUI = getattr(sw_mod, "DashboardSessionUI")

    # 1. SharedHwState FLAG_BREAKPOINT propagates across process boundary into SituationEngine
    shm_state = SharedHwState()
    t0 = 1_700_020_000.0
    shm_state.write(ts=t0, flags=SharedHwState.FLAG_BREAKPOINT, idle_s=3.5, vad=0.0, vis=1.0)
    hw_read = shm_state.read(t0 + 0.5)
    assert hw_read.visual_breakpoint is True
    sit_eng = SituationEngine()
    snap = sit_eng.evaluate(
        hw_override=hw_read,
        window_override={"process_name": "code.exe", "category": "DEVELOPMENT", "title": "app.py"},
        study_override={"active": False},
        now=t0 + 0.5,
    )
    assert snap.screen.visual_breakpoint is True
    assert snap.flow_state == UserFlowState.TASK_BREAKPOINT

    # 2. Progressive passive-repeat backoff (300s -> 600s -> 1200s) and reset on ACTED
    pol = SocialPolicyEngine(base_cooldown_s=300.0)
    ev = ProactiveEvent(
        pov=ProactivePOV.MEMORY,
        event_type="COMMITMENT_OVERDUE",
        title="Promise for Alice",
        message="Send report",
        severity=0.78,
        urgency=0.82,
        dedup_key="mem:sla:c_test_1",
        requires_breakpoint=False,
        min_tier=ModalityTier.HUD_WHISPER,
        max_tier=ModalityTier.HUD_WHISPER,
        created_at=t0,
    )
    assert pol.stage_event(ev, now=t0) is True
    d1 = pol.evaluate_staging(snap, now=t0)
    assert len(d1) == 1
    assert pol.stage_event(ev, now=t0 + 200.0) is False
    assert pol.stage_event(ev, now=t0 + 301.0) is True  # 1x (300s)
    d2 = pol.evaluate_staging(snap, now=t0 + 301.0)
    assert len(d2) == 1
    # 2nd unacted repeat -> 2x (600s) cooldown
    assert pol.stage_event(ev, now=t0 + 700.0) is False
    assert pol.stage_event(ev, now=t0 + 902.0) is True
    pol.record_user_feedback(ev.dedup_key, "ACTED", r_soft_at_delivery=0.6)
    assert pol._dispatch_count[ev.dedup_key] == 0

    # 3. DashboardSessionUI._emit + AyuCognitiveBridge COMMITMENT_SLA deduplication
    emitted = []
    ui = DashboardSessionUI(lambda ev_type, payload: emitted.append((ev_type, payload)))
    reset_cognitive_bridge()
    reset_situation_runtime()
    try:
        bridge = AyuCognitiveBridge(workspace_root=tmp_path, in_memory=True, offline_scan=True)
        bridge.mount_ui(ui)
        bridge._handle_delivery({
            "pid": "c_dup_1",
            "lane": "COMMITMENT_SLA",
            "channel": "HUD_NOTICE",
            "sender": "Alice",
            "platform": "commitment",
            "preview": "Overdue promise",
        })
        assert bridge.proactive.policy.get_staging_count() == 0
        bridge.proactive_adapter.emit(
            pov=ProactivePOV.SYSTEM,
            event_type="BACKGROUND_TASK_DONE",
            title="Build ok",
            message="Compiled cleanly.",
            severity=0.6,
            urgency=0.6,
            requires_breakpoint=False,
            min_tier=ModalityTier.HUD_WHISPER,
            max_tier=ModalityTier.HUD_WHISPER,
            now=t0,
        )
        with patch("brain.awareness.proactive.system.runtime_signals.psutil.virtual_memory", return_value=__import__("types").SimpleNamespace(percent=50.0)):
            bridge.proactive.step(
                now=t0 + 1,
                hw_override=HwSnapshot(valid=True, ts=t0 + 1, idle_s=1.0),
                window_override={"process_name": "code.exe", "category": "DEVELOPMENT", "title": "main.py"},
                study_override={"active": False},
            )
        assert any(et == "cognitive_delivery" and "Build ok" in p["preview"] for et, p in emitted)
        bridge.close()
    finally:
        reset_cognitive_bridge()
        reset_situation_runtime()

    # 4. McpAdapter resolves project root (not .config) and sys.executable for python commands
    prev_mgc = mgcfile.MGC_DIR
    try:
        mgcfile.set_workspace(ROOT, ensure=False)
        src_obj = type("_Src", (), {"cp": {"connect": {"command": "python src/connections/instagram_mcp.py --mcp"}}})()
        # Use configparser-like get() interface
        import configparser
        cp = configparser.ConfigParser()
        cp.read_dict({"connect": {"command": "python src/connections/instagram_mcp.py --mcp"}})
        src_obj = type("_Src", (), {"cp": cp})()
        params = McpAdapter(None, src_obj)._build_params()
        assert Path(params.cwd).resolve() == ROOT.resolve()
        assert Path(params.command).resolve() == Path(sys.executable).resolve()
    finally:
        mgcfile.MGC_DIR = prev_mgc


def test_ram_warning_waits_for_breakpoint_and_95_speaks_immediately(tmp_path):
    import time
    from types import SimpleNamespace
    from brain.awareness.proactive import ModalityTier, ProactiveAdapter, UserFlowState
    from brain.awareness.proactive.hooks.cognitive_hooks import HwSnapshot

    spoken = []
    pro = ProactiveAdapter.auto(
        allow_network=False,
        persist_telemetry=False,
        subscribe_spine=False,
        state_file=tmp_path / "ram_s.json",
        events_log=tmp_path / "ram_e.jsonl",
    ).mount(speak=spoken.append)

    t0 = 1_700_030_000.0
    # 1. 94.5% RAM while ACTIVE_TASK -> held in staging (waits for TASK_BREAKPOINT / IDLE_PRESENT)
    with patch("brain.awareness.proactive.system.runtime_signals.psutil.virtual_memory", return_value=SimpleNamespace(percent=94.5)):
        turns_active = pro.coordinator.step(
            now=t0,
            hw_override=HwSnapshot(valid=True, ts=t0, idle_s=0.5),
            window_override={"process_name": "code.exe", "category": "DEVELOPMENT", "title": "main.py"},
            study_override={"active": False},
        )
    assert turns_active == []
    assert pro.coordinator.policy.get_staging_count() == 1

    # Switch to TASK_BREAKPOINT -> staged RAM warning releases and speaks
    with patch("brain.awareness.proactive.system.runtime_signals.psutil.virtual_memory", return_value=SimpleNamespace(percent=94.5)):
        turns_bp = pro.coordinator.step(
            now=t0 + 4,
            hw_override=HwSnapshot(valid=True, ts=t0 + 4, idle_s=3.5),
            window_override={"process_name": "explorer.exe", "category": "SYSTEM", "title": "Desktop"},
            study_override={"active": False},
        )
    assert len(turns_bp) == 1
    assert turns_bp[0].flow_state == UserFlowState.TASK_BREAKPOINT
    assert turns_bp[0].tier >= ModalityTier.SOFT_VOICE_NUDGE
    assert len(spoken) == 1

    # 2. 98.5% RAM sustained for 3 consecutive polls -> bypasses cooldown and speaks during ACTIVE_TASK
    with patch("brain.awareness.proactive.system.runtime_signals.psutil.virtual_memory", return_value=SimpleNamespace(percent=98.5)):
        pro.coordinator.step(
            now=t0 + 60,
            hw_override=HwSnapshot(valid=True, ts=t0 + 60, idle_s=0.5),
            window_override={"process_name": "code.exe", "category": "DEVELOPMENT", "title": "main.py"},
            study_override={"active": False},
        )
        pro.coordinator.step(
            now=t0 + 70,
            hw_override=HwSnapshot(valid=True, ts=t0 + 70, idle_s=0.5),
            window_override={"process_name": "code.exe", "category": "DEVELOPMENT", "title": "main.py"},
            study_override={"active": False},
        )
        turns_crit = pro.coordinator.step(
            now=t0 + 80,
            hw_override=HwSnapshot(valid=True, ts=t0 + 80, idle_s=0.5),
            window_override={"process_name": "code.exe", "category": "DEVELOPMENT", "title": "main.py"},
            study_override={"active": False},
        )
    assert len(turns_crit) == 1
    assert turns_crit[0].tier >= ModalityTier.SOFT_VOICE_NUDGE
    assert len(spoken) == 2
    pro.close()


def test_hawkes_silence_tom_dwell_live_mood_and_voice_first() -> None:
    """Verify Hawkes unusual silence, live ToM window dwell, user_text+RMS mood, and voice-first deferral."""
    import time
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    from brain.awareness.proactive.adapter import ProactiveAdapter
    from brain.awareness.proactive.contracts import ModalityTier, ProactiveEvent, ProactivePOV, SituationSnapshot, UserFlowState
    from brain.awareness.proactive.memory.cognitive_signals import MemoryCognitiveSignals
    from brain.cognitive.arbitration.timing import HwSnapshot
    from brain.cognitive.sensory.bus import SensorEvent, get_event_spine

    # 1. Hawkes unusual silence -> MemoryCognitiveSignals emits UNUSUAL_SILENCE_DETECTED
    fake_cog = SimpleNamespace(
        get_due_commitments=lambda **kw: [],
        get_anomalous_absences=lambda now=None: [("alice", 0.004)],
        observe_window_dwell=MagicMock(),
    )
    mem_sig = MemoryCognitiveSignals(cognitive_adapter=fake_cog)
    sit_bp = SimpleNamespace(
        flow_state=UserFlowState.TASK_BREAKPOINT,
        screen=SimpleNamespace(active_document="", is_sensitive=False),
    )
    hawkes_events = mem_sig.poll(sit_bp, now=1_700_020_000.0)
    assert any(e.event_type == "UNUSUAL_SILENCE_DETECTED" and "alice" in e.title.lower() for e in hawkes_events)

    # 2. EventSpine window_switch forwards previous_dwell_s into CognitiveAdapter.observe_window_dwell
    pro = ProactiveAdapter.auto(cognitive=fake_cog, allow_network=False, persist_telemetry=False, subscribe_spine=True)
    get_event_spine().publish(
        SensorEvent(
            source="os",
            kind="window_switch",
            content="Chrome",
            features={"dwell_s": 18.5},
            metadata={
                "process_name": "chrome.exe",
                "category": "BROWSER",
                "previous_app": "whatsapp.exe",
                "previous_title": "Alice",
                "previous_dwell_s": 18.5,
            },
        )
    )
    fake_cog.observe_window_dwell.assert_called_once()

    # 3. Live user text ("wtf") + vocal RMS energy raises UserMoodEngine.frustration_score
    pro.notify_user_text("wtf this keeps failing")
    pro.sync_voice_state(rms_energy=0.18, vad_prob=0.9)
    snap = pro.coordinator.situation.evaluate(
        now=time.time(),
        hw_override=HwSnapshot(valid=True, ts=time.time(), idle_s=1.0),
        window_override={"process_name": "code.exe", "category": "DEVELOPMENT", "title": "error.log"},
        study_override={"active": False},
    )
    assert snap.frustration_score > 0.25

    # 4. Voice-first: in ACTIVE_TASK with low priority (<0.45), non-critical item waits for TASK_BREAKPOINT and speaks
    spoken: list[Any] = []
    pro.mount(speak=spoken.append)
    t1 = 1_700_030_000.0
    pro.coordinator.policy._last_voice_turn_ts = t1 - 120.0
    pro.emit(
        pov=ProactivePOV.MEMORY,
        event_type="ASSOCIATIVE_TASK_RECALL",
        title="Note from earlier",
        message="Check the deployment checklist.",
        severity=0.42,
        urgency=0.35,
        requires_breakpoint=True,
        now=t1,
    )
    turns_active = pro.coordinator.step(
        now=t1 + 1,
        hw_override=HwSnapshot(valid=True, ts=t1 + 1, idle_s=0.1),
        window_override={"process_name": "code.exe", "category": "DEVELOPMENT", "title": "app.py"},
        study_override={"active": False},
    )
    assert len(turns_active) == 0
    assert pro.coordinator.policy.get_staging_count() >= 1

    # At TASK_BREAKPOINT, it releases and speaks (SOFT_VOICE_NUDGE)
    turns_ok = pro.coordinator.step(
        now=t1 + 5,
        hw_override=HwSnapshot(valid=True, ts=t1 + 5, idle_s=4.0),
        window_override={"process_name": "explorer.exe", "category": "SYSTEM", "title": "Desktop"},
        study_override={"active": False},
    )
    assert len(turns_ok) >= 1
    assert any(t.tier >= ModalityTier.SOFT_VOICE_NUDGE for t in turns_ok)
    assert len(spoken) >= 1
    pro.close()


def test_cross_source_mirror_dedup_and_content_hash(tmp_path) -> None:
    """Verify cross-source WhatsApp+Phone dedup, LID name caching, and content_hash dedup in SocialSignals."""
    import json
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    from brain.awareness.proactive.communication.social_signals import CommunicationSocialSignals
    from brain.awareness.proactive.contracts import UserFlowState
    from core.cognitive_bridge import AyuCognitiveBridge

    # 1. Cross-source mirror dedup & LID name caching on AyuCognitiveBridge._on_mgc_envelope
    bridge = AyuCognitiveBridge.__new__(AyuCognitiveBridge)
    bridge._lock = __import__("threading").RLock()
    bridge._lid_name_cache = {}
    bridge._recent_ingress_mirrors = {}
    bridge._detect_ambiguous_sender = lambda **kw: None
    bridge.cognitive = SimpleNamespace(on_message=MagicMock(return_value={"status": "ok"}))

    r1 = bridge._on_mgc_envelope({
        "platform": "whatsapp",
        "sender": {"id": "199548643356806", "name": "199548643356806"},
        "text": "Can we talk it's very urgent?",
        "direction": "incoming",
    })
    assert r1["status"] == "ok"
    assert bridge.cognitive.on_message.call_count == 1

    # Mirrored phone notification arrives within 30s -> dropped AND caches LID -> kiran💗
    r2 = bridge._on_mgc_envelope({
        "platform": "phone_whatsapp",
        "sender": {"id": "kiran💗", "name": "kiran💗"},
        "text": "[Phone Whatsapp notification] From 'kiran💗': Can we talk it's very urgent?",
        "direction": "incoming",
        "meta": {"is_phone_notification": True, "raw_sender_title": "kiran💗"},
    })
    assert r2.get("dropped") is True
    assert bridge.cognitive.on_message.call_count == 1
    assert bridge._lid_name_cache.get("199548643356806") == "kiran💗"

    # Next message from 199548643356806 resolves to kiran💗 automatically
    env3 = {
        "platform": "whatsapp",
        "sender": {"id": "199548643356806", "name": "199548643356806"},
        "text": "Call me when free",
        "direction": "incoming",
    }
    bridge._on_mgc_envelope(env3)
    assert env3["sender"]["name"] == "kiran💗"
    assert bridge.cognitive.on_message.call_count == 2

    # 2. Two different named senders both saying "ok" on WhatsApp are NOT dropped
    bridge._on_mgc_envelope({"platform": "whatsapp", "sender": {"id": "alice", "name": "Alice"}, "text": "ok", "direction": "incoming"})
    bridge._on_mgc_envelope({"platform": "whatsapp", "sender": {"id": "bob", "name": "Bob"}, "text": "ok", "direction": "incoming"})
    assert bridge.cognitive.on_message.call_count == 4

    # 3. CommunicationSocialSignals deduplicates by content_hash even with different LLM summaries
    log_file = tmp_path / "informative_detector.jsonl"
    sig = CommunicationSocialSignals(informative_log_path=log_file)
    now_ts = __import__("time").time()
    rows = [
        {"ts": now_ts, "is_informative": True, "category": "URGENT", "urgency": 0.9, "sender": "kiran💗", "summary": "Kiran needs to talk urgently.", "content_hash": "abc123def456"},
        {"ts": now_ts + 1, "is_informative": True, "category": "URGENT", "urgency": 0.9, "sender": "someone", "summary": "Someone wants an urgent call.", "content_hash": "abc123def456"},
    ]
    log_file.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    sit = SimpleNamespace(
        flow_state=UserFlowState.TASK_BREAKPOINT,
        veto_class="NONE",
        in_call=False,
        screen_share=False,
        dnd=False,
        password_focus=False,
        ai_speaking=False,
        idle_s=2.0,
    )
    evs = sig.poll(sit, now=now_ts + 2)
    inf_evs = [e for e in evs if e.event_type == "INFORMATIVE_MESSAGE_VOICE"]
    assert len(inf_evs) == 1
    assert inf_evs[0].dedup_key == "comm:inf:urgent:abc123def456"


def test_cross_device_tom_noise_filter_and_origin_tags(tmp_path) -> None:
    """Verify Android noise filtering, PC/Phone ToM suppression, cross-app delivery, and [PC]/[Phone] tags."""
    import json
    import time
    from types import SimpleNamespace
    from brain.awareness.proactive.communication.social_signals import CommunicationSocialSignals
    from brain.awareness.proactive.contracts import ModalityTier, ProactiveEvent, ProactivePOV, SocialDecision, UserFlowState
    from brain.awareness.proactive.delivery.companion_phrasing import CompanionPhrasing
    from connections.phone.daemon import parse_dumpsys_notifications_detailed
    from connections.phone.phone_bridge import PhoneBridge

    # 1. Android noise filter skips Chrome Incognito & WhatsApp backup, keeps real chat
    raw_dumpsys = (
        "NotificationRecord(0x1: pkg=com.android.chrome user=0 id=1 tag=null key=0|com.android.chrome|1|null|1):\n"
        "  android.title=String (Close all incognito tabs)\n"
        "  android.text=String (Incognito tabs)\n"
        "NotificationRecord(0x2: pkg=com.whatsapp user=0 id=2 tag=null key=0|com.whatsapp|2|null|2):\n"
        "  android.title=String (Backup in progress)\n"
        "  android.text=String (Uploading messages)\n"
        "NotificationRecord(0x3: pkg=com.whatsapp user=0 id=3 tag=null key=0|com.whatsapp|3|null|3):\n"
        "  android.title=String (Kiran)\n"
        "  android.text=String (Can you call me?)\n"
    )
    parsed = parse_dumpsys_notifications_detailed(raw_dumpsys)
    assert len(parsed) == 1
    assert next(iter(parsed.values()))[1] == "Kiran"

    def _sit(win_title: str, proc: str = "brave.exe"):
        return SimpleNamespace(
            flow_state=UserFlowState.ACTIVE_TASK,
            veto_class="NONE",
            in_call=False,
            screen_share=False,
            dnd=False,
            password_focus=False,
            ai_speaking=False,
            idle_s=1.0,
            intervenability=0.7,
            screen=SimpleNamespace(window_title=win_title, process_name=proc),
        )

    now_ts = time.time()
    log_file = tmp_path / "informative_detector.jsonl"
    pb = PhoneBridge()
    sig = CommunicationSocialSignals(informative_log_path=log_file, phone_bridge=pb)

    def _append_msg(platform: str, sender: str, urgency: float, chash: str) -> None:
        with open(log_file, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "ts": now_ts,
                "is_informative": True,
                "category": "REQUEST",
                "urgency": urgency,
                "sender": sender,
                "platform": platform,
                "summary": f"{sender} sent a message",
                "content_hash": chash,
            }) + "\n")

    # 2. WhatsApp open on PC -> suppresses routine WhatsApp alert
    _append_msg("whatsapp", "Kiran", 0.72, "h_pc_open")
    assert len([e for e in sig.poll(_sit("(11) WhatsApp - Brave"), now=now_ts + 1) if e.event_type == "INFORMATIVE_MESSAGE_VOICE"]) == 0

    # 3. WhatsApp open on Phone -> suppresses routine WhatsApp alert even if PC is on VS Code
    pb.update_phone_presence(screen_on=True, foreground_pkg="com.whatsapp", now=now_ts + 2)
    _append_msg("whatsapp", "Kiran", 0.72, "h_phone_open")
    assert len([e for e in sig.poll(_sit("main.py - Visual Studio Code", "Code.exe"), now=now_ts + 3) if e.event_type == "INFORMATIVE_MESSAGE_VOICE"]) == 0

    # 3b. WhatsApp open in Phone Browser (Chrome + logged in) -> suppresses routine WhatsApp alert
    pb.update_phone_presence(screen_on=True, foreground_pkg="com.android.chrome", page_hint="web.whatsapp.com", now=now_ts + 3)
    _append_msg("whatsapp", "Kiran", 0.72, "h_phone_browser_open")
    assert len([e for e in sig.poll(_sit("main.py - Visual Studio Code", "Code.exe"), now=now_ts + 3.5) if e.event_type == "INFORMATIVE_MESSAGE_VOICE"]) == 0

    # 3c. WhatsApp open on PC or Phone Browser, but NOT logged in (QR/login screen) -> DOES speak!
    pb.update_phone_presence(screen_on=True, foreground_pkg="com.android.chrome", page_hint="whatsapp:login_screen", now=now_ts + 3.6)
    _append_msg("whatsapp", "Kiran", 0.72, "h_not_logged_in")
    assert len([e for e in sig.poll(_sit("WhatsApp - Log in - Brave"), now=now_ts + 3.8) if e.event_type == "INFORMATIVE_MESSAGE_VOICE"]) == 1

    # 4. Cross-app: WhatsApp message while user is on Instagram (on Phone & PC) -> DOES speak!
    pb.update_phone_presence(screen_on=True, foreground_pkg="com.instagram.android", now=now_ts + 4)
    _append_msg("whatsapp", "Kiran", 0.72, "h_cross_app")
    evs_cross = [e for e in sig.poll(_sit("Instagram - Brave"), now=now_ts + 5) if e.event_type == "INFORMATIVE_MESSAGE_VOICE"]
    assert len(evs_cross) == 1

    # 5. MOBILE_DISMISSED on Phone -> suppresses pending WhatsApp alert
    pb.update_phone_presence(screen_on=False, foreground_pkg="", now=now_ts + 6)
    pb.ingest_envelope({
        "app_pkg": "com.whatsapp",
        "sender_title": "Kiran",
        "text_body": "Call me",
        "action_taken": "MOBILE_DISMISSED",
    }, now=now_ts + 7)
    _append_msg("whatsapp", "Kiran", 0.72, "h_dismissed")
    assert len([e for e in sig.poll(_sit("main.py - Visual Studio Code", "Code.exe"), now=now_ts + 8) if e.event_type == "INFORMATIVE_MESSAGE_VOICE"]) == 0

    # 6. CompanionPhrasing tags [PC] vs [Phone] and includes anti-conflation instruction
    dec = SocialDecision(
        action="DELIVER",
        tier=ModalityTier.SOFT_VOICE_NUDGE,
        events=[
            ProactiveEvent(pov=ProactivePOV.SYSTEM, event_type="HOST_RESOURCE_CRITICAL", title="PC RAM 94%", message="PC RAM high."),
            ProactiveEvent(pov=ProactivePOV.COMMUNICATION, event_type="SOCIAL_MESSAGE_DELIVERY", title="Phone msg", message="Ping", metadata={"is_phone_notification": True}),
        ],
        coalesced=True,
        reason="coalesced",
        score=0.75,
    )
    turn = CompanionPhrasing.render(dec, _sit("Desktop", "explorer.exe"), user_name="Boss")
    assert "[PC]" in turn.spoken_prompt
    assert "[Phone]" in turn.spoken_prompt
    assert "strictly separate" in turn.spoken_prompt


def test_social_media_map_registry() -> None:
    """Verify unified socialmedia.map resolves platforms, Android packages, and browsers across consumers."""
    from brain.cognitive.memory.tom import is_user_viewing_platform, normalize_platform_family
    from connections.phone.phone_bridge import PhoneBridge
    from connections.social_map import get_browser_packages, resolve_android_channel

    assert normalize_platform_family("web.whatsapp.com") == "whatsapp"
    assert normalize_platform_family("org.thoughtcrime.securesms") == "signal"
    assert normalize_platform_family("com.microsoft.teams") == "teams"
    assert normalize_platform_family("linkedin.com") == "linkedin"
    assert resolve_android_channel("com.whatsapp.w4b") == "whatsapp_mobile"
    assert "com.android.chrome" in get_browser_packages()

    pb = PhoneBridge()
    assert pb.resolve_channel_id("org.thoughtcrime.securesms") == "signal_mobile"
    pb.update_phone_presence(screen_on=True, foreground_pkg="org.thoughtcrime.securesms")
    assert is_user_viewing_platform("signal", phone_bridge=pb) is True
    assert is_user_viewing_platform("whatsapp", phone_bridge=pb) is False


def test_central_thresholds_config_and_hot_reload(tmp_path) -> None:
    """Verify thresholds.json auto-creation, partial-override merging, and mtime hot-reload."""
    import json
    from core.thresholds import DEFAULT_THRESHOLDS, get_threshold, load_thresholds

    cfg_path = tmp_path / "ai" / "thresholds.json"
    # Auto-creates defaults if missing
    loaded = load_thresholds(path=cfg_path, ensure_file=True)
    assert cfg_path.is_file()
    assert loaded["proactive_social"]["urgent_bypass_tom_threshold"] == 0.90

    # Partial override merges cleanly and keeps other defaults intact
    cfg_path.write_text(json.dumps({"proactive_social": {"urgent_bypass_tom_threshold": 0.78}}), encoding="utf-8")
    assert get_threshold("proactive_social", "urgent_bypass_tom_threshold", path=cfg_path) == 0.78
    assert get_threshold("proactive_system", "ram_warn_pct", path=cfg_path) == DEFAULT_THRESHOLDS["proactive_system"]["ram_warn_pct"]

    # Out-of-bounds values are clamped by core.guardrails.clamp_threshold
    from types import SimpleNamespace
    from core.guardrails import evaluate_voice_guardrail, is_irreversible_action

    cfg_path.write_text(json.dumps({"proactive_system": {"ram_warn_pct": 999.0}}), encoding="utf-8")
    assert get_threshold("proactive_system", "ram_warn_pct", path=cfg_path) == 95.0
    ok_abs, reason_abs = evaluate_voice_guardrail(SimpleNamespace(veto_class="ABSOLUTE", screen_share=True))
    assert not ok_abs and reason_abs == "ABSOLUTE_PRIVACY_LOCK"
    assert isinstance(is_irreversible_action("delete_file"), bool)


def test_central_settings_and_preference_auto_tuner(tmp_path, monkeypatch) -> None:
    """Verify settings.json defaults, AFK-safe ignore guard, NLI reaction gating, and threshold auto-tuning."""
    from types import SimpleNamespace
    from core.settings import get_setting, load_settings, update_settings
    from core.thresholds import get_threshold, load_thresholds
    from brain.awareness.proactive.preference_tuner import PreferenceAutoTuner

    set_path = tmp_path / "ai" / "settings.json"
    thr_path = tmp_path / "ai" / "thresholds.json"
    state_path = tmp_path / "state" / "preference_tuner_state.json"

    settings_data = load_settings(path=set_path, ensure_file=True)
    assert set_path.is_file()
    assert settings_data["preference_tuner"]["count_barge_in_as_dismiss"] is False
    assert settings_data["preference_tuner"]["skip_silent_ignore_when_afk"] is True
    load_thresholds(path=thr_path, ensure_file=True)

    # Route settings/thresholds lookups to tmp_path
    import brain.awareness.proactive.preference_tuner as pt_mod

    monkeypatch.setattr(pt_mod, "_get_setting", lambda s, k, d: get_setting(s, k, d, path=set_path))
    monkeypatch.setattr(
        pt_mod,
        "_get_threshold",
        lambda s, k, d, path=None: get_threshold(s, k, d, path=thr_path),
    )

    tuner = PreferenceAutoTuner(state_file=state_path, thresholds_path=thr_path)

    # 1. Barge-in is disabled by default (count_barge_in_as_dismiss=False)
    tuner.register_delivery("k1", "INFORMATIVE_MESSAGE_VOICE", platform="whatsapp", summary="Msg from Kiran", now=100.0)
    assert tuner.record_barge_in(now=103.0) is None

    # 2. AFK guard: user AWAY or idle_s >= 45 -> AFK_NO_PENALTY (zero drift)
    tuner.register_delivery("k_afk", "HOST_RESOURCE_CRITICAL", summary="RAM high", now=200.0)
    res_afk = tuner.poll_implicit_outcomes(
        SimpleNamespace(flow_state="AWAY", idle_s=120.0, screen=SimpleNamespace(process_name="code.exe", window_title=""), mobile_replied=False),
        now=300.0,
    )
    assert ("k_afk", "AFK_NO_PENALTY") in res_afk
    assert get_threshold("proactive_system", "ram_warn_pct", path=thr_path) == 92.0

    # 3. Active user ignores 3 times -> nudges ram_warn_pct up by +1.0
    for idx in range(3):
        t0 = 400.0 + idx * 200.0
        tuner.register_delivery(f"k_ign_{idx}", "HOST_RESOURCE_CRITICAL", summary="RAM high", now=t0)
        res_act = tuner.poll_implicit_outcomes(
            SimpleNamespace(flow_state="LIGHT_WORK", idle_s=5.0, screen=SimpleNamespace(process_name="code.exe", window_title=""), mobile_replied=False),
            now=t0 + 95.0,
        )
        assert (f"k_ign_{idx}", "SILENT_IGNORE") in res_act
    assert get_threshold("proactive_system", "ram_warn_pct", path=thr_path) == 93.0

    # 4. Cross-device APP_OPENED -> ACTED
    tuner.register_delivery("k_app", "INFORMATIVE_MESSAGE_VOICE", platform="whatsapp", summary="Kiran texted", active_app="code.exe", now=1200.0)
    res_open = tuner.poll_implicit_outcomes(
        SimpleNamespace(flow_state="LIGHT_WORK", idle_s=2.0, screen=SimpleNamespace(process_name="WhatsApp.exe", window_title="WhatsApp"), mobile_replied=False),
        now=1210.0,
    )
    assert ("k_app", "ACTED") in res_open

    # 5. NLI spoken reaction (DISMISS_NEGATIVE) with 2 streak -> nudges informative_high_threshold
    import brain.cognitive.memory.nli_classifier as nli_mod

    monkeypatch.setattr(nli_mod, "classify_proactive_reaction_nli", lambda *a, **kw: ("DISMISS_NEGATIVE", 0.82))
    before_thr = get_threshold("cognitive_attention", "informative_high_threshold", path=thr_path)
    tuner.register_delivery("k_v1", "INFORMATIVE_MESSAGE_VOICE", summary="Alert 1", now=1400.0)
    assert tuner.observe_user_reaction("mat batao abhi", now=1405.0) == "DISMISS_NEGATIVE"
    tuner.register_delivery("k_v2", "INFORMATIVE_MESSAGE_VOICE", summary="Alert 2", now=1500.0)
    assert tuner.observe_user_reaction("chup raho yaar", now=1505.0) == "DISMISS_NEGATIVE"
    after_thr = get_threshold("cognitive_attention", "informative_high_threshold", path=thr_path)
    assert after_thr > before_thr

    # 6. Enabling count_barge_in_as_dismiss in settings.json activates barge-in tracking
    update_settings({"preference_tuner": {"count_barge_in_as_dismiss": True}}, path=set_path)
    tuner.register_delivery("k_barge", "INFORMATIVE_MESSAGE_VOICE", summary="Alert 3", now=1700.0)
    assert tuner.record_barge_in(now=1703.0) == "k_barge"


def test_real_time_weights_registry_and_debounce(tmp_path) -> None:
    """Verify weights.json structured ledger, guardrail clamping, instant RAM updates, and debounced flush."""
    from core.weights import flush_pending_weights, get_weight, get_weight_entry, load_weights, schedule_weights_update

    w_path = tmp_path / "ai" / "weights.json"
    loaded = load_weights(path=w_path, ensure_file=True)
    assert w_path.is_file()
    assert loaded["_meta"]["schema"] == "ayu.weights.v2"
    assert loaded["proactive_event_score"]["severity_weight"]["value"] == 0.45
    assert loaded["proactive_event_score"]["severity_weight"]["bounds"] == [0.1, 0.8]

    # Instant RAM update + guardrail clamping (max 1.50 for affinity)
    schedule_weights_update(
        {"proactive_category_affinity": {"INFORMATIVE_MESSAGE_VOICE": 9.99}},
        path=w_path,
        flush_delay_s=5.0,
    )
    assert get_weight("proactive_category_affinity", "INFORMATIVE_MESSAGE_VOICE", path=w_path) == 1.50

    # Immediate flush writes JSONC ledger with delta, updates count, and inline comments intact
    flush_pending_weights()
    raw_txt = w_path.read_text(encoding="utf-8")
    assert "// Real-time affinity multiplier" in raw_txt
    entry = get_weight_entry("proactive_category_affinity", "INFORMATIVE_MESSAGE_VOICE", path=w_path)
    assert entry is not None and entry["value"] == 1.50 and entry["delta"] == 0.50 and entry["updates"] >= 1


def test_zero_keyword_intent_and_nli_tiebreaker(tmp_path, monkeypatch) -> None:
    """Verify ContentIntentClassifier works without static _SEED_* lists and uses NLI tie-breaker."""
    import speech.filters.intent_classifier as ic_mod
    from speech.filters.intent_classifier import ContentIntentClassifier

    assert not hasattr(ic_mod, "_SEED_IMPERATIVES")
    assert not hasattr(ic_mod, "_SEED_PEER_VOCATIVES")

    clf = ContentIntentClassifier(map_path=tmp_path / "empty_intent.map", semantic_mode=False)
    # Borderline score boosted by NLI AI_DIRECTED
    import brain.cognitive.memory.nli_classifier as nli_mod

    monkeypatch.setattr(nli_mod, "classify_addressee_nli", lambda *a, **kw: ("AI_DIRECTED", 0.85))
    res_ai = clf.classify_intent("open terminal and check logs")
    assert res_ai.is_device_directed is True
    assert res_ai.score >= 0.55

    # Pure peer chatter is rejected immediately by DynamicAddresseeModel
    res_hm = clf.classify_intent("kal milte chai peene")
    assert res_hm.is_device_directed is False
    assert res_hm.intent_type == "PEER_CHATTER"

    # Borderline score (e.g. active task lease) is resolved by NLI HUMAN_PEER
    monkeypatch.setattr(nli_mod, "classify_addressee_nli", lambda *a, **kw: ("HUMAN_PEER", 0.85))
    res_tp = clf.classify_intent("tell him later", has_active_task_lease=True)
    assert res_tp.is_device_directed is False
    assert res_tp.third_person_directed is True


def test_proactive_speaking_pipeline_production_fixes(tmp_path) -> None:
    """Verify presence tiering, RAM hysteresis/bounds, ADB filtering/hysteresis, INFO routing, memory guards & No-Narration."""
    import json
    from types import SimpleNamespace
    from brain.awareness.proactive.communication.social_signals import CommunicationSocialSignals
    from brain.awareness.proactive.contracts import ModalityTier, ProactiveEvent, ProactivePOV, SituationSnapshot, SocialDecision, UserFlowState
    from brain.awareness.proactive.delivery.companion_phrasing import CompanionPhrasing
    from brain.awareness.proactive.memory.cognitive_signals import MemoryCognitiveSignals
    from brain.awareness.proactive.sensory.presence_signals import SensoryPresenceSignals
    from brain.awareness.proactive.system.runtime_signals import SystemRuntimeSignals
    from connections.phone.daemon import AdbPhoneDaemon, parse_dumpsys_notifications_detailed, parse_dumpsys_notifications_rich
    from connections.phone.phone_bridge import PhoneBridge
    from core.guardrails import sanitize_thresholds_dict

    # 1. Presence tiers: VICTORY_MILESTONE -> SOFT_VOICE_NUDGE; USER_RETURNED_PRESENCE >= 1800s -> SOFT_VOICE_NUDGE
    pres = SensoryPresenceSignals()
    t0 = 1_700_100_000.0
    def _sit(flow: UserFlowState, idle: float = 0.5, frust: float = 0.0, away_dur: float = 0.0) -> SituationSnapshot:
        return SituationSnapshot(
            timestamp=t0, flow_state=flow, veto_class="NONE", r_soft=0.8, r_effective=0.8,
            intervenability=0.8, timing_action="ACT_NOW", recommended_delay_s=0.0,
            idle_s=idle, vad_prob=0.0, in_call=False, screen_share=False, dnd=False,
            password_focus=False, ai_speaking=False, focus_mode=False,
            frustration_score=frust, away_duration_s=away_dur,
        )

    pres.poll(
        SituationSnapshot(
            timestamp=t0, flow_state=UserFlowState.ACTIVE_TASK, veto_class="NONE", r_soft=0.8, r_effective=0.8,
            intervenability=0.8, timing_action="ACT_NOW", recommended_delay_s=0.0,
            idle_s=0.5, vad_prob=0.0, in_call=False, screen_share=False, dnd=False,
            password_focus=False, ai_speaking=False, focus_mode=False,
            frustration_score=0.70, frustration_driver="error_loop",
            screen=SimpleNamespace(process_name="Code.exe"),
        ),
        now=t0,
    )
    vic_evs = pres.poll(_sit(UserFlowState.TASK_BREAKPOINT, frust=0.10), now=t0 + 10)
    vic = next(e for e in vic_evs if e.event_type == "VICTORY_MILESTONE")
    assert vic.max_tier == ModalityTier.SOFT_VOICE_NUDGE
    assert "error loop" in vic.message and "Code.exe" in vic.message
    assert vic.metadata.get("peak_driver") == "error_loop"

    pres.poll(_sit(UserFlowState.AWAY, idle=120.0), now=t0 + 100)
    short_ret = pres.poll(_sit(UserFlowState.RETURNED_FROM_AWAY, idle=1.0, away_dur=120.0), now=t0 + 220)
    assert short_ret[0].max_tier == ModalityTier.ORB_AURA_PULSE

    pres2 = SensoryPresenceSignals()
    pres2.poll(_sit(UserFlowState.AWAY, idle=350.0), now=t0)
    long_ret = pres2.poll(_sit(UserFlowState.RETURNED_FROM_AWAY, idle=1.0, away_dur=350.0), now=t0 + 360)
    assert long_ret[0].max_tier == ModalityTier.SOFT_VOICE_NUDGE

    # 2. RAM guardrails invariant & sustained-spike + hysteresis
    san = sanitize_thresholds_dict({"proactive_system": {"ram_warn_pct": 95.0, "ram_crit_pct": 94.0}})
    assert san["proactive_system"]["ram_warn_pct"] <= 95.0
    assert san["proactive_system"]["ram_crit_pct"] >= san["proactive_system"]["ram_warn_pct"] + 2.0

    rt = SystemRuntimeSignals(ram_warn_pct=94.0, ram_crit_pct=98.0)
    sit_ok = _sit(UserFlowState.ACTIVE_TASK)
    with patch("brain.awareness.proactive.system.runtime_signals.psutil.virtual_memory", return_value=SimpleNamespace(percent=98.5)):
        e1 = rt.poll(sit_ok, now=t0 + 10)
        e2 = rt.poll(sit_ok, now=t0 + 20)
        assert all(e.urgency < 0.90 for e in e1)
        assert all(e.urgency < 0.90 for e in e2)
        e3 = rt.poll(sit_ok, now=t0 + 30)
        assert any(e.severity >= 0.86 and e.urgency >= 0.90 for e in e3)
    # Stays at 95% (above warn=94, above hysteresis=90) -> suppressed
    with patch("brain.awareness.proactive.system.runtime_signals.psutil.virtual_memory", return_value=SimpleNamespace(percent=95.0)):
        assert rt.poll(sit_ok, now=t0 + 40) == []

    # 3. ADB non-messaging drop, SpannableString strip, group detection, & 120s reconnect hysteresis
    raw_adb = (
        "NotificationRecord(0x1: pkg=com.google.android.youtube user=0 id=1 tag=null key=0|yt|1):\n"
        "  android.title=SpannableString (New video uploaded)\n"
        "  android.text=CharSequence (Watch now)\n"
        "NotificationRecord(0x2: pkg=com.facebook.katana user=0 id=2 tag=null key=0|fb|2):\n"
        "  android.title=String (Suggested for you)\n"
        "  android.text=String (Check out this reel)\n"
        "NotificationRecord(0x3: pkg=com.whatsapp user=0 id=3 tag=null key=0|wa|3):\n"
        "  android.isGroupConversation=true\n"
        "  android.title=SpannableString (Project Team)\n"
        "  android.text=SpannedString (Alice: Deploy is ready)\n"
    )
    detailed = parse_dumpsys_notifications_detailed(raw_adb)
    assert list(detailed.keys()) == ["0|wa|3"]
    assert detailed["0|wa|3"][1] == "Project Team"
    assert detailed["0|wa|3"][2] == "Alice: Deploy is ready"
    rich = parse_dumpsys_notifications_rich(raw_adb)
    assert rich["0|wa|3"][4] is True  # is_group detected

    connect_calls = []
    daemon = AdbPhoneDaemon(PhoneBridge(), adb_path="adb", on_connect=lambda s, tr, m: connect_calls.append((s, tr, m)))
    daemon._model_cache["192.168.1.50"] = "Pixel 8"
    assert daemon._handle_online_serial("192.168.1.50:37001", now_m=100.0) is True
    assert connect_calls[-1] == ("192.168.1.50:37001", "Wi-Fi", "Pixel 8")
    # Ephemeral port change on same LAN IP suppressed
    assert daemon._handle_online_serial("192.168.1.50:41234", now_m=105.0) is False
    # Brief drop < 120s suppressed
    daemon._handle_offline(now_m=110.0)
    assert daemon._handle_online_serial("192.168.1.50:41235", now_m=150.0) is False
    # True offline >= 120s fires again
    daemon._handle_offline(now_m=200.0)
    assert daemon._handle_online_serial("192.168.1.50:5555", now_m=330.0) is True

    # 4. INFO routing: low-urgency INFO not inflated, generic group capped at HUD_WHISPER
    log_file = tmp_path / "inf_test.jsonl"
    sig = CommunicationSocialSignals(informative_log_path=log_file)
    with open(log_file, "w", encoding="utf-8") as fh:
        fh.write(json.dumps({"ts": t0, "is_informative": True, "category": "INFO", "urgency": 0.40, "sender": "Dev", "platform": "whatsapp", "summary": "FYI update", "content_hash": "h1"}) + "\n")
        fh.write(json.dumps({"ts": t0, "is_informative": True, "category": "REQUEST", "urgency": 0.72, "sender": "Team", "platform": "whatsapp", "summary": "Anyone free?", "is_group": True, "directed": False, "content_hash": "h2"}) + "\n")
    inf_evs = sig.poll(_sit(UserFlowState.ACTIVE_TASK, idle=1.0), now=t0 + 1)
    assert len(inf_evs) == 2
    assert inf_evs[0].severity <= 0.50 and inf_evs[0].max_tier == ModalityTier.HUD_WHISPER and inf_evs[0].requires_breakpoint is True
    assert inf_evs[1].max_tier == ModalityTier.HUD_WHISPER and inf_evs[1].requires_breakpoint is True

    # 5. MemoryCognitiveSignals: numeric counterparty suppressed if due_conf < 0.70, TestUser filtered & score >= 0.80
    mock_cog = SimpleNamespace(
        expectation_monitor=SimpleNamespace(
            check_overdue_expectations=lambda now=None: [
                SimpleNamespace(commitment_id="c1", counterparty="199548643356806", title="Hinglish", is_overdue=True, slack_hours=-1.0, due_conf=0.55)
            ],
            commitment_engine=SimpleNamespace(items={}),
        ),
        embedder=SimpleNamespace(embed=lambda q, mode="query": [0.1, 0.2]),
        retriever=SimpleNamespace(
            retrieve_context=lambda **kw: [
                SimpleNamespace(score=0.90, content="TestUser: Live test ingress turn", actor="TestUser"),
                SimpleNamespace(score=0.75, content="Earlier note below 0.80", actor="Boss"),
            ]
        ),
    )
    mem_sig = MemoryCognitiveSignals(mock_cog)
    sit_doc = _sit(UserFlowState.IDLE_PRESENT)
    sit_doc.screen.active_document = "design_spec.md"
    assert mem_sig.poll(sit_doc, now=t0) == []

    # 6. CompanionPhrasing includes No-Narration directive
    dec = SocialDecision(
        action="DELIVER",
        tier=ModalityTier.SOFT_VOICE_NUDGE,
        events=[ProactiveEvent(pov=ProactivePOV.SENSORY, event_type="VICTORY_MILESTONE", title="Smooth recovery", message="Settled cleanly.")],
        coalesced=False,
        reason="ok",
        score=0.70,
    )
    turn = CompanionPhrasing.render(dec, _sit(UserFlowState.TASK_BREAKPOINT), user_name="Boss")
    assert "No-Narration rule" in turn.spoken_prompt


def test_proactive_edge_cases_paren_hysteresis_and_zero_urgency(tmp_path) -> None:
    """Verify inner-paren Android fields, RAM hysteresis unlatching, and zero-urgency preservation."""
    import json
    from types import SimpleNamespace
    from unittest.mock import patch

    from brain.awareness.proactive.communication.social_signals import CommunicationSocialSignals
    from brain.awareness.proactive.contracts import ModalityTier, ScreenContext, SituationSnapshot, UserFlowState
    from brain.awareness.proactive.system.runtime_signals import SystemRuntimeSignals
    from connections.phone.daemon import parse_dumpsys_notifications_detailed

    # 1. Inner parentheses in Android SpannableString / CharSequence
    raw_adb = (
        "NotificationRecord(0x1: pkg=com.whatsapp user=0 id=1 tag=null key=0|wa|99):\n"
        "  android.title=SpannableString(Meeting (Urgent))\n"
        "  android.text=CharSequence(Call me (ASAP))\n"
    )
    detailed = parse_dumpsys_notifications_detailed(raw_adb)
    assert detailed["0|wa|99"][1] == "Meeting (Urgent)"
    assert detailed["0|wa|99"][2] == "Call me (ASAP)"

    # 2. Zero urgency is not inflated to 0.7
    t0 = 1_700_040_000.0
    log_file = tmp_path / "inf_zero.jsonl"
    sig = CommunicationSocialSignals(informative_log_path=log_file)
    log_file.write_text(
        json.dumps({
            "ts": t0,
            "is_informative": True,
            "category": "INFO",
            "urgency": 0.0,
            "sender": "Dev",
            "platform": "whatsapp",
            "summary": "Low prio",
            "content_hash": "hz0",
        }) + "\n",
        encoding="utf-8",
    )
    sit_active = SituationSnapshot(
        timestamp=t0, flow_state=UserFlowState.ACTIVE_TASK, veto_class="NONE", r_soft=0.8, r_effective=0.8,
        intervenability=0.8, timing_action="ACT_NOW", recommended_delay_s=0.0,
        idle_s=1.0, vad_prob=0.0, in_call=False, screen_share=False, dnd=False,
        password_focus=False, ai_speaking=False, focus_mode=False, screen=ScreenContext(),
    )
    evs = sig.poll(sit_active, now=t0 + 1)
    assert len(evs) == 1
    assert evs[0].urgency == 0.10
    assert evs[0].max_tier == ModalityTier.HUD_WHISPER

    # 3. RAM hysteresis unlatches below ram_warn_pct - 4.0 and works at small timestamps
    rt = SystemRuntimeSignals(ram_warn_pct=94.0, ram_crit_pct=98.0)
    with patch("brain.awareness.proactive.system.runtime_signals.psutil.virtual_memory", return_value=SimpleNamespace(percent=95.0)):
        w1 = rt.poll(sit_active, now=10.0)
        assert len(w1) == 1 and w1[0].severity < 0.85
    # Drop below 90% -> unlatches
    with patch("brain.awareness.proactive.system.runtime_signals.psutil.virtual_memory", return_value=SimpleNamespace(percent=89.0)):
        assert rt.poll(sit_active, now=15.0) == []
    # Rise back to 95% within cooldown -> unlatched, so warns again
    with patch("brain.awareness.proactive.system.runtime_signals.psutil.virtual_memory", return_value=SimpleNamespace(percent=95.0)):
        w2 = rt.poll(sit_active, now=20.0)
        assert len(w2) == 1


def test_unresponsive_1m_hold_5m_return_and_sequential_delivery(tmp_path) -> None:
    """Verify 1m unresponsive hold, 5+ min USER_RETURNED_PRESENCE, and sequential non-coalesced release."""
    from brain.awareness.proactive.contracts import ModalityTier, ProactiveEvent, ProactivePOV, UserFlowState
    from brain.awareness.proactive.hooks.cognitive_hooks import HwSnapshot
    from brain.awareness.proactive.sensory.presence_signals import SensoryPresenceSignals
    from brain.awareness.proactive.situation import SituationEngine
    from brain.awareness.proactive.social_policy import SocialPolicyEngine

    t0 = 1_700_050_000.0
    sit_eng = SituationEngine()
    policy = SocialPolicyEngine(min_voice_gap_s=70.0)

    # 1. Idle >= 60s -> unresponsive_hold=True, holds normal/urgent speeches without expiring TTL
    snap_idle_1m = sit_eng.evaluate(
        now=t0,
        hw_override=HwSnapshot(valid=True, ts=t0, idle_s=65.0),
        window_override={"process_name": "code.exe", "category": "DEVELOPMENT", "title": "app.py"},
        study_override={"active": False},
    )
    assert snap_idle_1m.unresponsive_hold is True
    assert snap_idle_1m.just_returned_from_hold is False

    ev1 = ProactiveEvent(
        pov=ProactivePOV.COMMUNICATION,
        event_type="SOCIAL_MESSAGE_DELIVERY",
        title="Msg 1",
        message="Hey, check this",
        severity=0.72,
        urgency=0.75,
        ttl_s=120.0,
        min_tier=ModalityTier.HUD_WHISPER,
        max_tier=ModalityTier.SOFT_VOICE_NUDGE,
        created_at=t0,
    )
    ev2 = ProactiveEvent(
        pov=ProactivePOV.MEMORY,
        event_type="COMMITMENT_DUE_SOON",
        title="Task 2",
        message="Send report",
        severity=0.65,
        urgency=0.70,
        ttl_s=120.0,
        min_tier=ModalityTier.HUD_WHISPER,
        max_tier=ModalityTier.SOFT_VOICE_NUDGE,
        created_at=t0 + 1,
    )
    policy.stage_event(ev1, now=t0)
    policy.stage_event(ev2, now=t0 + 1)

    # Still held during 1m+ idle (even after 200s, TTL is paused/extended)
    snap_idle_3m = sit_eng.evaluate(
        now=t0 + 200.0,
        hw_override=HwSnapshot(valid=True, ts=t0 + 200.0, idle_s=265.0),
        window_override={"process_name": "code.exe", "category": "DEVELOPMENT", "title": "app.py"},
        study_override={"active": False},
    )
    assert snap_idle_3m.unresponsive_hold is True
    assert policy.evaluate_staging(snap_idle_3m, now=t0 + 200.0) == []
    assert policy.get_staging_count() == 2

    # Critical INCOMING_CALL (>=0.90) still bypasses 1m hold
    call_ev = ProactiveEvent(
        pov=ProactivePOV.COMMUNICATION,
        event_type="INCOMING_CALL",
        title="Incoming call",
        message="Mom calling",
        severity=0.95,
        urgency=0.95,
        min_tier=ModalityTier.URGENT_VOICE_INTERRUPT,
        max_tier=ModalityTier.URGENT_VOICE_INTERRUPT,
        created_at=t0 + 205.0,
    )
    policy.stage_event(call_ev, now=t0 + 205.0)
    call_decs = policy.evaluate_staging(snap_idle_3m, now=t0 + 205.0)
    assert len(call_decs) == 1 and call_decs[0].events[0].event_type == "INCOMING_CALL"

    # 2. User returns via keyboard/mouse (idle_s drops from 265s -> 1s) after voice gap -> sequential one-by-one release!
    snap_ret = sit_eng.evaluate(
        now=t0 + 280.0,
        hw_override=HwSnapshot(valid=True, ts=t0 + 280.0, idle_s=1.0),
        window_override={"process_name": "code.exe", "category": "DEVELOPMENT", "title": "app.py"},
        study_override={"active": False},
    )
    assert snap_ret.unresponsive_hold is False
    assert snap_ret.just_returned_from_hold is True

    ret_decs = policy.evaluate_staging(snap_ret, now=t0 + 280.0)
    assert len(ret_decs) == 2
    assert all(d.coalesced is False for d in ret_decs)
    assert all(d.metadata.get("sequential_drain") is True for d in ret_decs)
    assert all(len(d.events) == 1 for d in ret_decs)

    # 3. USER_RETURNED_PRESENCE promotes to SOFT_VOICE_NUDGE at 5+ min (305s) and stays ORB_AURA_PULSE at 2 min (120s)
    pres = SensoryPresenceSignals()
    snap_away_5m = sit_eng.evaluate(
        now=t0 + 600.0,
        hw_override=HwSnapshot(valid=True, ts=t0 + 600.0, idle_s=310.0),
        window_override={"process_name": "code.exe", "category": "DEVELOPMENT", "title": "app.py"},
        study_override={"active": False},
    )
    assert snap_away_5m.flow_state == UserFlowState.AWAY
    assert pres.poll(snap_away_5m, now=t0 + 600.0) == []

    snap_ret_5m = sit_eng.evaluate(
        now=t0 + 605.0,
        hw_override=HwSnapshot(valid=True, ts=t0 + 605.0, idle_s=1.0),
        window_override={"process_name": "code.exe", "category": "DEVELOPMENT", "title": "app.py"},
        study_override={"active": False},
    )
    assert snap_ret_5m.flow_state == UserFlowState.RETURNED_FROM_AWAY
    ret_evs = pres.poll(snap_ret_5m, now=t0 + 605.0)
    assert len(ret_evs) == 1
    assert ret_evs[0].event_type == "USER_RETURNED_PRESENCE"
    assert ret_evs[0].max_tier == ModalityTier.SOFT_VOICE_NUDGE

    # 4. DeskClock / AppUpdate with fullScreenIntent must NOT be misclassified as INCOMING_CALL
    from connections.phone.daemon import parse_dumpsys_notifications_rich

    raw_alarm_and_update = (
        "NotificationRecord(0x1: pkg=com.google.android.deskclock user=0 id=1 tag=null key=0|com.google.android.deskclock|1|null|1):\n"
        "  android.title=String (Time's up)\n"
        "  android.text=String (Timer)\n"
        "  fullScreenIntent=PendingIntent{abc}\n"
        "NotificationRecord(0x2: pkg=com.transsion.appupdate user=0 id=2 tag=null key=0|com.transsion.appupdate|2|null|2):\n"
        "  android.title=String (1 apps waiting for updates)\n"
        "  android.text=String (Tap to update)\n"
        "  fullScreenIntent=PendingIntent{def}\n"
    )
    assert parse_dumpsys_notifications_rich(raw_alarm_and_update) == {}


def test_customizable_tier3_promotion_and_context_demotion_overrides(monkeypatch) -> None:
    """Verify Tier 1-2 -> Tier 3 promotion and context demotion overrides via proactive settings."""
    from brain.awareness.proactive.contracts import (
        ModalityTier,
        ProactiveEvent,
        ProactivePOV,
        SituationSnapshot,
        UserFlowState,
        resolve_max_tier,
    )
    from brain.awareness.proactive.sensory.presence_signals import SensoryPresenceSignals
    from brain.awareness.proactive.social_policy import SocialPolicyEngine

    overrides: dict[str, bool] = {}

    def _fake_get_setting(section: str, key: str, default=None):
        if section == "proactive" and key == "voice_enabled":
            return True
        if section == "proactive" and key in overrides:
            return overrides[key]
        return default

    monkeypatch.setattr("core.settings.get_setting", _fake_get_setting)

    def _make_sit(**kw):
        defaults = dict(
            timestamp=1_700_050_000.0,
            flow_state=UserFlowState.TASK_BREAKPOINT,
            veto_class="NONE",
            r_soft=0.80,
            r_effective=0.80,
            intervenability=0.80,
            timing_action="DELIVER_NOW",
            recommended_delay_s=0.0,
            idle_s=0.0,
            vad_prob=0.0,
            in_call=False,
            screen_share=False,
            dnd=False,
            password_focus=False,
            ai_speaking=False,
            focus_mode=False,
        )
        defaults.update(kw)
        return SituationSnapshot(**defaults)

    # 1. resolve_max_tier helper
    assert resolve_max_tier("speak_ambient_world_cues", ModalityTier.HUD_WHISPER) == ModalityTier.HUD_WHISPER
    overrides["speak_ambient_world_cues"] = True
    assert resolve_max_tier("speak_ambient_world_cues", ModalityTier.HUD_WHISPER) == ModalityTier.SOFT_VOICE_NUDGE

    # 2. Short AFK return (< 300s) promotes to Tier 3 when speak_short_afk_return=True
    pres = SensoryPresenceSignals()
    t0 = 1_700_050_000.0
    away_sit = _make_sit(timestamp=t0, flow_state=UserFlowState.AWAY, idle_s=90.0)
    ret_sit = _make_sit(timestamp=t0 + 5.0, flow_state=UserFlowState.RETURNED_FROM_AWAY, idle_s=0.0)

    pres.poll(away_sit, now=t0)
    evs_default = pres.poll(ret_sit, now=t0 + 5.0)
    assert len(evs_default) == 1
    assert evs_default[0].max_tier == ModalityTier.ORB_AURA_PULSE

    pres2 = SensoryPresenceSignals()
    overrides["speak_short_afk_return"] = True
    pres2.poll(away_sit, now=t0)
    evs_promoted = pres2.poll(ret_sit, now=t0 + 5.0)
    assert len(evs_promoted) == 1
    assert evs_promoted[0].max_tier == ModalityTier.SOFT_VOICE_NUDGE

    # 3. Context demotion overrides in SocialPolicyEngine
    policy = SocialPolicyEngine()
    ev = ProactiveEvent(
        pov=ProactivePOV.SYSTEM,
        event_type="HOST_RESOURCE_CRITICAL",
        title="RAM high",
        message="RAM at 90%",
        severity=0.60,
        urgency=0.65,
        min_tier=ModalityTier.HUD_WHISPER,
        max_tier=ModalityTier.SOFT_VOICE_NUDGE,
    )

    deep_sit = _make_sit(
        timestamp=t0,
        flow_state=UserFlowState.DEEP_FLOW,
        veto_class="NONE",
        intervenability=0.70,
    )
    assert policy._select_tier(ev, deep_sit, now=t0) == ModalityTier.HUD_WHISPER
    overrides["speak_in_deep_flow"] = True
    assert policy._select_tier(ev, deep_sit, now=t0) == ModalityTier.SOFT_VOICE_NUDGE

    hard_sit = _make_sit(
        timestamp=t0,
        flow_state=UserFlowState.HARD_VETO,
        veto_class="HARD",
        in_call=True,
        intervenability=0.0,
    )
    assert policy._select_tier(ev, hard_sit, now=t0) == ModalityTier.HUD_WHISPER
    overrides["speak_in_hard_veto"] = True
    assert policy._select_tier(ev, hard_sit, now=t0) == ModalityTier.SOFT_VOICE_NUDGE

    # ai_speaking=True must still prevent speaking over itself
    ai_speaking_sit = _make_sit(
        timestamp=t0,
        flow_state=UserFlowState.HARD_VETO,
        veto_class="HARD",
        ai_speaking=True,
        intervenability=0.0,
    )
    assert policy._select_tier(ev, ai_speaking_sit, now=t0) == ModalityTier.HUD_WHISPER

    abs_sit = _make_sit(
        timestamp=t0,
        flow_state=UserFlowState.HARD_VETO,
        veto_class="ABSOLUTE",
        dnd=True,
        intervenability=0.0,
    )
    assert policy._select_tier(ev, abs_sit, now=t0) == ModalityTier.HUD_WHISPER
    overrides["speak_in_absolute_veto"] = True
    assert policy._select_tier(ev, abs_sit, now=t0) == ModalityTier.SOFT_VOICE_NUDGE

