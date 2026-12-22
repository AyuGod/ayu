"""
Unit tests verifying:
  1. inject_verbal_speech() routes through existing queue_speech_turn() and never
     bumps _active_turn_serial while tool calls are running.
  2. _send_text() hard-defers system announcements if _tool_tasks is active.
  3. runtime_signals.emit_job_completion() guarantees spoken delivery for both
     success and failure without stalling behind requires_breakpoint=True.
  4. transcript_normalizer._DEFAULT_TIMEOUT_MS is realistic (>= 8000 ms).
  5. execute_screen_process() attaches live foreground window metadata.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
for p in (str(ROOT), str(SRC)):
    if p not in sys.path:
        sys.path.insert(0, p)

from brain.awareness.proactive.contracts import ModalityTier
from brain.awareness.proactive.system.runtime_signals import SystemRuntimeSignals
from speech import transcript_normalizer
from speech.frontend_engine import LiveSessionEngine


def test_inject_verbal_speech_queues_instead_of_hijacking():
    eng = LiveSessionEngine.__new__(LiveSessionEngine)
    captured: list[tuple[str, str]] = []
    eng.queue_speech_turn = lambda msg, priority="normal": captured.append((msg, priority))
    eng._active_turn_serial = 20

    eng.inject_verbal_speech("CPU is high")
    assert captured == [("CPU is high", "normal")]
    assert eng._active_turn_serial == 20


def test_send_text_defers_system_announcement_during_active_tool_task():
    eng = LiveSessionEngine.__new__(LiveSessionEngine)
    eng._awake = True
    eng.session = object()
    eng._active_turn_serial = 20
    eng._tool_tasks = {object()}
    queued: list[tuple[str, str]] = []
    eng.queue_speech_turn = lambda msg, priority="normal": queued.append((msg, priority))

    asyncio.run(eng._send_text("CPU spike alert", record=False, allow_tools=False))
    assert eng._active_turn_serial == 20
    assert queued == [("CPU spike alert", "normal")]


def test_job_completion_guarantees_spoken_tier_and_no_breakpoint_stall():
    sig = SystemRuntimeSignals()
    sig.emit_job_completion("bg:pytest", "exit_code=0", success=True)
    sig.emit_job_completion("bg:build", "exit_code=1", success=False)
    evs = sig._manual_queue
    assert len(evs) == 2

    ok_ev, fail_ev = evs
    assert ok_ev.min_tier == ModalityTier.SOFT_VOICE_NUDGE
    assert ok_ev.requires_breakpoint is False
    assert ok_ev.allow_coalesce is True

    assert fail_ev.min_tier == ModalityTier.SOFT_VOICE_NUDGE
    assert fail_ev.requires_breakpoint is False
    assert fail_ev.allow_coalesce is False


def test_transcript_normalizer_timeout_bumped():
    assert transcript_normalizer._DEFAULT_TIMEOUT_MS >= 8000


def test_screen_process_attaches_live_foreground_grounding():
    from tools.builtins.system_tools import execute_screen_process

    class _FakeEngine:
        _vision_busy = False
        _vision_last_time = 0.0
        _pending_vision = None

        def capture_desktop_screenshot_bytes(self) -> bytes:
            return b"jpegbytes"

        async def transmit_pending_vision_frame(self, send_text_prompt: bool = False) -> bool:
            return True

    fake_fg = {
        "process_name": "antigravity ide.exe",
        "title": "A.Y.U.bkp - Antigravity IDE - reliability_and_completion_plan.md",
        "active_document": "reliability_and_completion_plan.md",
        "category": "DEVELOPMENT",
        "is_sensitive": False,
    }
    with patch(
        "brain.cognitive.daemon.win32_sensors.get_foreground_window_info",
        return_value=fake_fg,
    ):
        res = asyncio.run(
            execute_screen_process({"angle": "screen"}, {"session_engine": _FakeEngine()})
        )

    assert res["success"] is True
    assert res["foreground_window"]["active_document"] == "reliability_and_completion_plan.md"
    assert "reliability_and_completion_plan.md" in res["output"]

