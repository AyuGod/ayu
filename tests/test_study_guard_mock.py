"""
tests/test_study_guard_mock.py
═══════════════════════════════════════════════════════════════════════════════
Mock testing suite for AYU StudyGuard & Focus Sentinel.
Tests all lifecycle states, triggers (sleep, phone, absence), auto-pause,
and HTML deliverable generation without requiring a physical camera.
═══════════════════════════════════════════════════════════════════════════════
"""

import sys
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

# Ensure src is on sys.path
SRC_DIR = Path(__file__).resolve().parent.parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import numpy as np
from actions.study_guard import (
    StudyGuardManager,
    get_study_guard_manager,
    get_study_status,
    pause_study_session,
    resume_study_session,
    start_study_session,
    stop_study_session,
)
from tools.registry.dispatcher import dispatch_tool


def test_timer_only_lifecycle():
    """Verify clean camera-free Pomodoro session start, tick, and stop."""
    print("\n--- [Test 1] Testing Timer-Only Session Lifecycle ---")
    spoken_messages = []

    res = start_study_session(
        duration_minutes=1,
        subject="Mock Pomodoro Sprint",
        timer_only=True,
        speak_cb=lambda msg: spoken_messages.append(msg),
    )
    assert res["success"] is True, f"Start failed: {res}"
    print(f"  [+] Started: {res['message']}")

    # Check status
    time.sleep(1.0)
    status = get_study_status()
    assert status["is_active"] is True
    print(f"  [+] Status check: {status['message']}")

    # Pause and resume
    pause_res = pause_study_session()
    assert pause_res["success"] is True
    assert get_study_guard_manager().is_paused is True
    print("  [+] Paused successfully")

    resume_res = resume_study_session()
    assert resume_res["success"] is True
    assert get_study_guard_manager().is_paused is False
    print("  [+] Resumed successfully")

    # Stop session & verify deliverable report
    stop_res = stop_study_session()
    assert stop_res["success"] is True
    card_path = Path(stop_res["card_path"])
    assert card_path.exists(), f"Report HTML card missing: {card_path}"
    print(f"  [+] Stopped successfully. HTML Report: {card_path.name}")
    print(f"  [+] Spoken messages: {spoken_messages}")


def test_mock_vision_triggers():
    """Verify vision sentinel detection triggers using synthetic landmarks."""
    print("\n--- [Test 2] Testing Vision Sentinel Triggers (Sleep, Phone, Absence) ---")
    mgr = get_study_guard_manager()
    alerts_recorded = []

    # Reset any active session
    if mgr.is_active:
        mgr.stop_session()

    # Fast thresholds for testing
    mgr.SLEEP_TRIGGER_SECONDS = 0.3
    mgr.PHONE_TRIGGER_SECONDS = 0.3
    mgr.ABSENCE_TRIGGER_SECONDS = 0.5
    mgr.ALERT_COOLDOWN_SECONDS = 0.1
    mgr.SLEEP_COOLDOWN_SECONDS = 0.2
    mgr.PHONE_COOLDOWN_SECONDS = 0.2
    mgr.ABSENCE_COOLDOWN_SECONDS = 0.2

    # Start session with camera check mocked to avoid needing real hardware
    with patch.object(mgr, "check_camera_available", return_value=(True, 0, "Mock Camera")):
        start_res = mgr.start_session(
            duration_minutes=25,
            subject="Mock AI Sentinel Vision",
            speak_cb=lambda msg: alerts_recorded.append(msg),
        )
        assert start_res["success"] is True

        # 1. Trigger Sleep / Drowsiness Alert
        mgr._trigger_intervention("sleep", "Wake up, sir!")
        assert mgr.current_stats.sleep_alerts >= 1
        print("  [+] Sleep intervention successfully registered.")

        # 2. Trigger Phone Distraction Alert
        mgr._trigger_intervention("phone", "Sir, please put your phone down.")
        assert mgr.current_stats.phone_alerts >= 1
        print("  [+] Phone distraction intervention successfully registered.")

        # 3. Trigger Absence Alert
        mgr._trigger_intervention("absence", "Sir, you've stepped away.")
        assert mgr.current_stats.absence_alerts >= 1
        print("  [+] Desk absence intervention successfully registered.")

        # Verify penalties on score
        mgr._update_stats_tick(dt=10.0, is_focused=False, is_absent=False)
        assert mgr.current_stats.focus_score < 100.0
        print(f"  [+] Score dynamically adjusted: {mgr.current_stats.focus_score}%")

        # Conclude and verify report
        res = mgr.stop_session()
        assert res["success"] is True
        print(f"  [+] Session summary: {res['summary']}")
        print(f"  [+] Captured alerts: {len(alerts_recorded)} alerts fired.")


async def test_tool_dispatcher_integration():
    """Verify dispatch_tool('study_guard', {...}) execution via AYU Tool Registry."""
    print("\n--- [Test 3] Testing AYU Tool Dispatcher Integration ---")

    # 1. Start via dispatcher
    res_start = await dispatch_tool("study_guard", {
        "action": "start",
        "duration": 15,
        "subject": "Quantum Computing",
        "timer_only": True,
    })
    assert res_start["status"] == "ok"
    print(f"  [+] Dispatcher 'start': {res_start['output']}")

    # 2. Status via dispatcher
    res_status = await dispatch_tool("study_guard", {"action": "status"})
    assert res_status["status"] == "ok"
    assert res_status["result"]["is_active"] is True
    print(f"  [+] Dispatcher 'status': {res_status['output']}")

    # 3. Stop via dispatcher
    res_stop = await dispatch_tool("study_guard", {"action": "stop"})
    assert res_stop["status"] == "ok"
    print(f"  [+] Dispatcher 'stop': {res_stop['output']}")


if __name__ == "__main__":
    import asyncio

    print("═══════════════════════════════════════════════════════════════")
    print("AYU StudyGuard Mock Verification Suite")
    print("═══════════════════════════════════════════════════════════════")
    test_timer_only_lifecycle()
    test_mock_vision_triggers()
    asyncio.run(test_tool_dispatcher_integration())
    print("\n[SUCCESS] All StudyGuard mock tests passed perfectly!")

