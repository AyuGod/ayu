"""Unit tests for THINKING/IDLE state stability, duplicate tool loop breaking, and progress updates."""

from __future__ import annotations

import asyncio
import threading
import time
import unittest
from collections import OrderedDict, deque
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from google.genai import types
from speech.frontend_engine import LiveSessionEngine


def _make_stub_engine() -> LiveSessionEngine:
    eng = LiveSessionEngine.__new__(LiveSessionEngine)
    eng._awake = True
    eng._ptt_enabled = False
    eng._ptt_held = False
    eng._user_speaking = False
    eng._is_speaking = False
    eng._speaking_lock = threading.Lock()
    eng._tool_tasks = {}
    eng._model_thinking_active = False
    eng._model_thinking_since = 0.0
    eng._turn_thinking_started_at = 0.0
    eng._turn_progress_ack_count = 0
    eng._last_turn_progress_ack_at = 0.0
    eng._active_turn_serial = 1
    eng._fresh_session_serial = 1
    eng._suppress_current_turn_audio = False
    eng._is_authorized_turn = True
    eng._text_turn_active = False
    eng._text_prompt_authorized = False
    eng._system_turn_active = False
    eng._system_turn_until = 0.0
    eng._authorized_voice_id = "Boss"
    eng._addressee_pipeline = None
    eng._executed_turn_tools = {}
    eng._executed_turn_tool_counts = {}
    eng._cancelled_turn_tool_calls = set()
    eng._cancelled_turn_tool_ids = set()
    eng._pending_turn_tool_calls = []
    eng._pending_turn_audio_slices = []
    eng._pending_assistant_chunks = []
    eng._tool_response_cache = OrderedDict()
    eng._tool_call_history = []
    eng._tool_failure_streaks = {}
    eng._tool_outcomes = deque(maxlen=10)
    eng._conversation = deque(maxlen=20)
    eng._memory = MagicMock()
    eng._last_heartbeat = time.monotonic()
    eng._stall_watchdog_active = True
    eng._last_emitted_state = None
    eng.ui = SimpleNamespace(muted=False)
    eng._state_history = []
    eng._ui_logs = []

    def _ui(method: str, *args):
        if method == "set_state" and args:
            if args[0] == eng._last_emitted_state:
                return
            eng._last_emitted_state = args[0]
            eng._state_history.append(args[0])
        elif method == "write_log" and args:
            eng._ui_logs.append(args[0])

    eng._ui = _ui
    eng.session = MagicMock()
    eng._require_session = MagicMock(return_value=eng.session)
    eng._send = AsyncMock()
    eng.arm_watchdog_timer = MagicMock()
    return eng


class TestLiveThinkingAndProgress(unittest.TestCase):
    def test_duplicate_turn_tool_calls_trigger_loop_breaker(self) -> None:
        eng = _make_stub_engine()
        call1 = SimpleNamespace(id="c1", name="whatsapp__search_contacts", args={"query": "receptionist"})
        call2 = SimpleNamespace(id="c2", name="whatsapp__search_contacts", args={"query": "receptionist"})
        call3 = SimpleNamespace(id="c3", name="whatsapp__search_contacts", args={"query": "receptionist"})

        first_resp = types.FunctionResponse(
            id="c1",
            name="whatsapp__search_contacts",
            response={"result": {"success": True, "output": "No contacts"}},
        )
        eng.dispatch_tool_call = AsyncMock(return_value=first_resp)

        async def _run() -> None:
            await eng._execute_and_reply_tool_calls([call1], session=eng.session, turn_serial=1)
            await eng._execute_and_reply_tool_calls([call2], session=eng.session, turn_serial=1)
            await eng._execute_and_reply_tool_calls([call3], session=eng.session, turn_serial=1)

        asyncio.run(_run())

        # dispatch_tool_call should only have executed once
        eng.dispatch_tool_call.assert_awaited_once()
        # 2nd call includes _note; 3rd call triggers loop_blocked
        second_sent = eng._send.call_args_list[1].kwargs["function_responses"][0].response
        self.assertIn("_note", second_sent)
        third_sent = eng._send.call_args_list[2].kwargs["function_responses"][0].response
        self.assertTrue(third_sent["result"]["loop_blocked"])
        self.assertEqual(third_sent["result"]["status"], "repeated_call_suppressed")
        self.assertTrue(any("repeated call in turn" in log for log in eng._ui_logs))

    def test_state_holds_thinking_between_tool_calls_without_idle_flicker(self) -> None:
        eng = _make_stub_engine()
        call1 = SimpleNamespace(id="c1", name="tool_describe", args={"names": ["whatsapp__search_contacts"]})
        eng.dispatch_tool_call = AsyncMock(
            return_value=types.FunctionResponse(
                id="c1",
                name="tool_describe",
                response={"result": {"success": True}},
            )
        )

        async def _run() -> None:
            eng._set_model_thinking(True)
            await eng._execute_and_reply_tool_calls([call1], session=eng.session, turn_serial=1)
            # Simulate _tool_tasks emptying after tool finishes while awaiting model response
            eng._tool_tasks.clear()
            eng._refresh_state()

        asyncio.run(_run())

        self.assertEqual(eng._state_history, ["THINKING"])

        # Clearing on turn_complete transitions cleanly to IDLE
        eng._set_model_thinking(False)
        self.assertEqual(eng._state_history, ["THINKING", "IDLE"])

    def test_progress_hint_injected_after_4_5s_and_preserve_turn_keeps_serial(self) -> None:
        eng = _make_stub_engine()
        eng._turn_thinking_started_at = time.monotonic() - 5.0
        call1 = SimpleNamespace(id="c1", name="whatsapp__list_chats", args={})
        eng.dispatch_tool_call = AsyncMock(
            return_value=types.FunctionResponse(
                id="c1",
                name="whatsapp__list_chats",
                response={"result": {"success": True}},
            )
        )

        async def _run() -> None:
            await eng._execute_and_reply_tool_calls([call1], session=eng.session, turn_serial=1)
            await eng.send_text_turn(
                "[SYSTEM_UPDATE] Still checking.",
                record=False,
                allow_tools=False,
                preserve_turn=True,
            )

        asyncio.run(_run())

        sent_resp = eng._send.call_args_list[0].kwargs["function_responses"][0].response
        self.assertIn("_progress_hint", sent_resp)
        self.assertEqual(eng._turn_progress_ack_count, 1)
        # preserve_turn=True must NOT increment _active_turn_serial
        self.assertEqual(eng._active_turn_serial, 1)


if __name__ == "__main__":
    unittest.main()

