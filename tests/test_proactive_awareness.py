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
    # 1. 93% RAM while ACTIVE_TASK -> held in staging (waits for TASK_BREAKPOINT / IDLE_PRESENT)
    with patch("brain.awareness.proactive.system.runtime_signals.psutil.virtual_memory", return_value=SimpleNamespace(percent=93.0)):
        turns_active = pro.coordinator.step(
            now=t0,
            hw_override=HwSnapshot(valid=True, ts=t0, idle_s=0.5),
            window_override={"process_name": "code.exe", "category": "DEVELOPMENT", "title": "main.py"},
            study_override={"active": False},
        )
    assert turns_active == []
    assert pro.coordinator.policy.get_staging_count() == 1

    # Switch to TASK_BREAKPOINT -> staged RAM warning releases and speaks
    with patch("brain.awareness.proactive.system.runtime_signals.psutil.virtual_memory", return_value=SimpleNamespace(percent=93.0)):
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

    # 2. 95.5% RAM -> bypasses 92% cooldown and speaks during ACTIVE_TASK (when no HARD_VETO & past voice gap)
    with patch("brain.awareness.proactive.system.runtime_signals.psutil.virtual_memory", return_value=SimpleNamespace(percent=95.5)):
        turns_crit = pro.coordinator.step(
            now=t0 + 60,
            hw_override=HwSnapshot(valid=True, ts=t0 + 60, idle_s=0.5),
            window_override={"process_name": "code.exe", "category": "DEVELOPMENT", "title": "main.py"},
            study_override={"active": False},
        )
    assert len(turns_crit) == 1
    assert turns_crit[0].tier >= ModalityTier.SOFT_VOICE_NUDGE
    assert len(spoken) == 2
    pro.close()
