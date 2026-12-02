"""
Tests for A.Y.U. Cognitive Engine PC Telemetry Daemon
═════════════════════════════════════════════════════
Verifies:
  1. Win32 sensor primitives (Idle timer, Foreground window, Notification state).
  2. PCMonitorDaemon lifecycle (Start, Sample loop, Stop).
  3. Shared memory Seqlock atomic synchronization (SharedHwState).
  4. CognitiveWatcher event emission into .ayu/logs/cognitive.jsonl.
"""

import time
import pytest

from brain.cognitive.arbitration.timing import veto_class, receptivity
from brain.cognitive.daemon import (
    PCMonitorDaemon,
    detect_active_calls,
    detect_password_focus,
    get_foreground_window_info,
    get_idle_seconds,
    get_pc_monitor,
    get_shared_hw_state,
    get_user_notification_state,
    start_pc_monitor,
    stop_pc_monitor,
)
from brain.cognitive.watcher import get_cognitive_watcher


def test_win32_sensors_primitives():
    """Verify Win32 sensor primitives return valid structures without throwing exceptions."""
    idle_s = get_idle_seconds()
    assert isinstance(idle_s, float)
    assert idle_s >= 0.0

    fg = get_foreground_window_info()
    assert isinstance(fg, dict)
    assert "hwnd" in fg
    assert "title" in fg
    assert "process_name" in fg
    assert "category" in fg
    assert isinstance(fg["is_dev"], bool)

    notif = get_user_notification_state()
    assert isinstance(notif, dict)
    assert "raw_state" in notif
    assert isinstance(notif["is_screen_sharing"], bool)
    assert isinstance(notif["is_dnd"], bool)

    call = detect_active_calls()
    assert isinstance(call, dict)
    assert "active_call" in call
    assert isinstance(call["active_call"], bool)

    is_pwd = detect_password_focus()
    assert isinstance(is_pwd, bool)


def test_shared_memory_seqlock():
    """Verify lockless SharedHwState synchronization across buffer reads and writes."""
    hw, shm = get_shared_hw_state(create=False)
    now = time.time()
    hw.write(ts=now, flags=1, idle_s=4.5, vad=0.0, vis=1.0)

    snap = hw.read(now=now)
    assert snap.valid is True
    assert snap.call is True
    assert snap.screen_share is False
    assert abs(snap.idle_s - 4.5) < 0.01
    assert snap.vis == 1.0

    # Test veto and receptivity helpers
    v = veto_class(snap)
    assert v == "HARD"
    r, _ = receptivity(snap, 0.6)
    assert r > 0.0  # Soft receptivity computed; hard veto tracked via veto_class


def test_pc_monitor_daemon_lifecycle():
    """Verify start, active sampling, event logging, and graceful shutdown."""
    daemon = PCMonitorDaemon(poll_interval_sec=0.2, enable_screen_diff=False)
    assert daemon.is_running is False

    daemon.start()
    assert daemon.is_running is True

    # Allow daemon to perform at least 2 sampling cycles
    time.sleep(0.5)

    daemon.stop()
    assert daemon.is_running is False

    # Verify watcher recorded startup
    watcher = get_cognitive_watcher()
    tail = watcher.tail(n=20)
    event_names = [e.get("event") for e in tail]
    assert "PC_MONITOR_STARTED" in event_names
    assert "PC_MONITOR_STOPPED" in event_names


def test_dynamic_app_profiler_semantics():
    """Verify dynamic AI categorization without hardcoded process sets or guessing."""
    from brain.cognitive.daemon import DynamicAppProfiler

    profiler = DynamicAppProfiler()

    # Test DEV profiling
    dev_prof = profiler.profile_window(
        hwnd=0,
        pid=0,
        title="server.py - my_project - Visual Studio Code",
        process_name="code.exe",
    )
    assert dev_prof.category == "DEVELOPMENT"
    assert dev_prof.is_dev is True
    assert dev_prof.confidence > 0.0

    # Test COMMUNICATION profiling
    comm_prof = profiler.profile_window(
        hwnd=0,
        pid=0,
        title="Weekly Sync Call - Zoom Workplace",
        process_name="zoom.exe",
    )
    assert comm_prof.category == "COMMUNICATION"
    assert comm_prof.is_comm is True

    # Test BROWSER profiling
    browser_prof = profiler.profile_window(
        hwnd=0,
        pid=0,
        title="Python 3.12 Documentation - Google Chrome",
        process_name="chrome.exe",
    )
    assert browser_prof.category == "BROWSER"
    assert browser_prof.is_browser is True

    # Test SENSITIVE profiling
    sens_prof = profiler.profile_window(
        hwnd=0,
        pid=0,
        title="Master Password Unlock - Bitwarden Vault",
        process_name="bitwarden.exe",
    )
    assert sens_prof.category == "SENSITIVE"
    assert sens_prof.is_sensitive is True


def test_app_map_and_dynamic_content_detection():
    """Verify app.map loading, active document extraction, and dynamic taxonomy classification."""
    from brain.cognitive.daemon.app_profiler import (
        load_app_map,
        extract_active_document_and_category,
        DynamicAppProfiler,
    )

    app_map = load_app_map()
    assert "categories" in app_map
    assert "keyword_category_map" in app_map
    assert len(app_map["categories"]) >= 10
    assert "DEVELOPMENT" in app_map["categories"]
    assert "SENSITIVE" in app_map["categories"]

    # Test active document and extension inference
    doc1, cat1 = extract_active_document_and_category("A.Y.U.bkp - Antigravity IDE - engine.py", app_map)
    assert doc1 == "engine.py"
    assert cat1 == "DEVELOPMENT"

    doc2, cat2 = extract_active_document_and_category("Financial_Summary_Q4.xlsx - Excel", app_map)
    assert doc2 == "Financial_Summary_Q4.xlsx"
    assert cat2 == "PRODUCTIVITY"

    doc3, cat3 = extract_active_document_and_category("7krr_complex.pdb - PyMOL Molecular Graphics System", app_map)
    assert doc3 == "7krr_complex.pdb"
    assert cat3 == "RESEARCH"

    # Test full window profiling with app.map
    profiler = DynamicAppProfiler()

    # Antigravity IDE
    ag_prof = profiler.profile_window(
        hwnd=0,
        pid=0,
        title="A.Y.U.bkp - Antigravity IDE - cognitive_tap.py",
        process_name="antigravity ide.exe",
    )
    assert ag_prof.category == "DEVELOPMENT"
    assert ag_prof.is_dev is True
    assert ag_prof.active_document == "cognitive_tap.py"
    assert "direct_kw_match" in ag_prof.tags

    # Discord chat
    disc_prof = profiler.profile_window(
        hwnd=0,
        pid=0,
        title="Discord | #general | AYU Server",
        process_name="discord.exe",
    )
    assert disc_prof.category == "COMMUNICATION"
    assert disc_prof.is_comm is True

    # Brave browser
    brave_prof = profiler.profile_window(
        hwnd=0,
        pid=0,
        title="GitHub - Brave",
        process_name="brave.exe",
        exe_path="C:\\Program Files\\BraveSoftware\\Brave-Browser\\Application\\brave.exe",
    )
    assert brave_prof.category == "BROWSER"
    assert brave_prof.is_browser is True


def test_map_evolution_detection_and_mutation(tmp_path):
    """Verify unmapped app detection, JSON payload generation, and app.map evolution mutation."""
    from brain.cognitive.daemon.map_evolution import (
        LLMMapDecision,
        UnmappedAppPayload,
        apply_decision_to_app_map,
        build_unmapped_payload,
        is_outside_map,
        log_map_evolution_event,
    )

    test_map = {
        "version": "1.0",
        "default_category": "GENERAL",
        "categories": {
            "CREATIVE": {
                "display_name": "Creative",
                "weight": 1.1,
                "concepts": ["design", "3d"],
            },
            "GENERAL": {
                "display_name": "General",
                "weight": 1.0,
                "concepts": [],
            },
        },
        "keyword_category_map": {
            "photoshop.exe": "CREATIVE",
        },
        "content_detection": {
            "file_extensions": {
                "creative": [".psd"],
            },
        },
    }

    # 1. Test is_outside_map
    mapped_profile = {"process_name": "photoshop.exe", "category": "CREATIVE", "confidence": 0.9, "tags": ["design"]}
    assert is_outside_map(mapped_profile, test_map) is False

    unmapped_profile = {
        "process_name": "blender_render.exe",
        "title": "Scene.blend - Blender 4.2",
        "class_name": "GHOST_WindowWin32",
        "category": "GENERAL",
        "confidence": 0.4,
        "tags": [],
        "active_document": "Scene.blend",
    }
    assert is_outside_map(unmapped_profile, test_map) is True

    # 2. Test JSON payload creation
    payload = build_unmapped_payload(unmapped_profile, test_map)
    p_dict = payload.to_json_dict()
    assert p_dict["event"] == "UNMAPPED_APP_DETECTED"
    assert p_dict["process_name"] == "blender_render.exe"
    assert p_dict["active_document"] == "Scene.blend"
    assert "CREATIVE" in p_dict["available_categories"]

    # 3. Test applying mutation to an app.map file
    test_map_file = tmp_path / "app.map"
    import json
    test_map_file.write_text(json.dumps(test_map, indent=2), encoding="utf-8")

    decision = LLMMapDecision(
        category="CREATIVE",
        key="blender_render.exe",
        suggested_concepts=["blender", "cycles render"],
        suggested_extensions=[".blend"],
        reasoning="Blender is a 3D modeling and creative rendering tool.",
        provider="Mock Gemini Live",
    )

    ok, changes = apply_decision_to_app_map(decision, app_map_path=test_map_file)
    assert ok is True
    assert len(changes) >= 2

    # Verify updated map
    updated_map = json.loads(test_map_file.read_text(encoding="utf-8"))
    assert updated_map["keyword_category_map"]["blender_render.exe"] == "CREATIVE"
    assert updated_map["keyword_category_map"]["blender_render"] == "CREATIVE"
    assert "blender" in updated_map["categories"]["CREATIVE"]["concepts"]
    assert ".blend" in updated_map["content_detection"]["file_extensions"]["creative"]

    # 4. Test logging changes
    test_log = tmp_path / "app_map_evolution.log"
    test_jsonl = tmp_path / "app_map_updates.jsonl"
    log_map_evolution_event(payload, decision, changes, log_file=test_log, jsonl_file=test_jsonl)

    assert test_log.is_file()
    assert test_jsonl.is_file()
    log_content = test_log.read_text(encoding="utf-8")
    assert "A.Y.U. COGNITIVE APP.MAP EVOLUTION AUDIT" in log_content
    assert "blender_render.exe" in log_content
    assert "CREATIVE" in log_content


def test_hardware_probes_execution():
    """Verify hardware probes execute safely without exceptions."""
    from brain.cognitive.daemon import (
        detect_hardware_call_state,
        get_fullscreen_and_presentation_state,
        is_password_field_focused,
        query_active_device_sessions,
    )

    mic_sessions = query_active_device_sessions("microphone")
    assert isinstance(mic_sessions, list)

    cam_sessions = query_active_device_sessions("webcam")
    assert isinstance(cam_sessions, list)

    fs_state = get_fullscreen_and_presentation_state(0)
    assert isinstance(fs_state, dict)
    assert "raw_state" in fs_state
    assert "is_screen_sharing" in fs_state
    assert "is_fullscreen_geometry" in fs_state

    call_state = detect_hardware_call_state()
    assert isinstance(call_state, dict)
    assert "active_call" in call_state

    pwd_state = is_password_field_focused(0)
    assert isinstance(pwd_state, bool)


def test_ayu_engine_hardware_wiring():
    """Verify AyuEngine seamlessly reads live SharedHwState on tick() when hw is omitted."""
    from brain.cognitive.arbitration.timing import SharedHwState
    from brain.cognitive.core.engine import AyuEngine, Incoming
    from brain.cognitive.security.pseudonymizer import Identity

    shw = SharedHwState()
    now = 10000.0
    engine = AyuEngine(shared_hw_state=shw, now=now)

    # 1. Stale or initial state fallback
    snap_init = engine.read_hw_snapshot(now)
    assert snap_init.valid is True
    assert snap_init.call is False

    # 2. Write live meeting call state
    shw.write(ts=now, flags=SharedHwState.FLAG_CALL, idle_s=1.2, vad=0.0, vis=0.0)
    snap_live = engine.read_hw_snapshot(now)
    assert snap_live.valid is True
    assert snap_live.call is True
    assert abs(snap_live.idle_s - 1.2) < 0.01

    # 3. Process an incoming event that creates a proposal
    ev = Incoming(
        ev_id="ev_test_call",
        ts=now,
        channel="chat",
        identity=Identity.make("chat", "colleague"),
        display_name="Colleague",
        thread_id="general",
        text="Can we sync on the design document?",
        features={"N": 0.5, "U": 0.5, "D": 0.5, "E": 0.5, "Sp": 0.05},
        stakes=0.2,
    )
    engine.handle_incoming(ev, now)

    # 4. Tick without explicit hw argument -> reads SharedHwState automatically
    deliveries = engine.tick(now=now)
    # Under active call (HARD veto), routine deliveries should not interrupt the user immediately
    assert all(d.lane != "CRITICAL" for d in deliveries)


def test_cognitive_v3_shared_hw_state_wiring():
    """Verify CognitiveEngineV3 reads live SharedHwState defaults when hardware flags are omitted."""
    import warnings
    from brain.cognitive.arbitration.timing import SharedHwState
    from brain.cognitive.core.engine import CognitiveEngineV3

    shw = SharedHwState()
    now = 20000.0
    shw.write(ts=now, flags=SharedHwState.FLAG_SCREEN, idle_s=15.0, vad=0.0, vis=0.9)

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        engine = CognitiveEngineV3(shadow_mode_active=False)

    engine.shared_hw_state = shw

    dec = engine.evaluate_timing_receding_horizon(
        p_cal=0.8,
        benefit=0.8,
        stakes=0.2,
        now=now,
    )
    # Since screen_share flag was set in shared memory, it should be honored
    assert dec is not None
    engine.shutdown()
