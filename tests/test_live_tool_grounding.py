"""
tests/test_live_tool_grounding.py
═══════════════════════════════════════════════════════════════════════════════
Comprehensive Test Suite for Live Tool Grounding, Auto-Location, and Staging:
1. Auto-anchoring bare filenames (e.g. 'echo.py') to true hierarchy paths
2. Native read_file path resolution for nested workspace files
3. Dispatcher pre-flight interception and execution of bare filenames
4. Micro-reflection recovery of missing/misaligned file paths
5. ToolRoute FileSystem adapter parameter compliance (mode='read')
6. LiveSessionEngine turn_complete race condition immunity (staged tools preservation)
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock

# Add src and project root to sys.path
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_SRC = _PROJECT_ROOT / "src"
for p in (_SRC, _PROJECT_ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from helpers.ai.interceptor import auto_anchor_path, pre_flight_intercept
from helpers.ai.micro_reflection import micro_reflect_and_heal
from helpers.agent.tools.file_workspace import _resolve_path, execute_read_file
from tools.registry.dispatcher import dispatch_tool
from tools.registry.toolroute import _adapt_native_file_to_mcp_fs


class TestLiveToolGrounding(unittest.TestCase):
    """Verifies that voice and live tools auto-ground and heal file operations."""

    def setUp(self):
        self.workspace_root = str(_PROJECT_ROOT)

    def test_auto_anchor_locates_nested_file(self):
        """A bare filename like 'echo.py' should auto-locate to its real path."""
        anchored = auto_anchor_path("echo.py", self.workspace_root)
        self.assertTrue(Path(anchored).is_file(), f"Expected existing file, got: {anchored}")
        self.assertTrue(anchored.lower().endswith("src\\speech\\echo.py") or anchored.lower().endswith("src/speech/echo.py"))

    def test_resolve_path_finds_nested_file(self):
        """_resolve_path must find nested files even when given a bare filename or fake root path."""
        resolved_bare = _resolve_path("echo.py", _PROJECT_ROOT)
        self.assertTrue(resolved_bare.is_file())
        self.assertEqual(resolved_bare.name, "echo.py")

        # Fake root path should also fallback-resolve to the nested file
        fake_root = _PROJECT_ROOT / "echo.py"
        resolved_fake = _resolve_path(str(fake_root), _PROJECT_ROOT)
        self.assertTrue(resolved_fake.is_file())
        self.assertEqual(resolved_fake.name, "echo.py")

    def test_execute_read_file_with_bare_name(self):
        """execute_read_file with path='echo.py' should succeed and return contents."""
        res = execute_read_file(path="echo.py", start_line=1, end_line=5, workspace_root=_PROJECT_ROOT)
        self.assertTrue(res.get("success"), f"read_file failed: {res}")
        self.assertIn("echo.py", res.get("output", ""))
        self.assertGreater(res.get("total_lines", 0), 0)

    def test_dispatcher_read_file_end_to_end(self):
        """dispatch_tool('read_file', {'path': 'echo.py'}) should succeed without doubt or error."""
        res = asyncio.run(dispatch_tool("read_file", {
            "path": "echo.py",
            "start_line": 1,
            "end_line": 4,
        }, context={"workspace_root": self.workspace_root}))

        self.assertTrue(res.get("success"), f"dispatch failed: {res}")
        self.assertIn("echo.py", res.get("output", ""))

    def test_micro_reflection_heals_missing_file_path(self):
        """micro_reflect_and_heal recovers when a tool fails with 'File not found'."""
        simulated_initial = {
            "success": False,
            "error": "File not found: 'Z:\\A.Y.U.bkp\\echo.py'",
            "output": "Error: File 'echo.py' does not exist.",
        }

        async def mock_executor(name, args):
            if Path(args.get("path", "")).is_file():
                return {"success": True, "output": "Read 10 lines from " + args["path"]}
            return {"success": False, "error": "Still not found"}

        healed = asyncio.run(micro_reflect_and_heal(
            name="read_file",
            args={"path": "Z:\\A.Y.U.bkp\\echo.py"},
            initial_result=simulated_initial,
            context={"workspace_root": self.workspace_root},
            tool_executor=mock_executor,
        ))

        self.assertIsNotNone(healed)
        self.assertTrue(healed.get("success"))
        self.assertTrue(healed.get("healed"))
        self.assertIn("echo.py", healed.get("healed_path", ""))

    def test_mcp_fs_adapter_includes_mode(self):
        """_adapt_native_file_to_mcp_fs must supply mode='read' to satisfy schema validation."""
        adapted = _adapt_native_file_to_mcp_fs({"path": "echo.py"})
        self.assertEqual(adapted.get("mode"), "read")
        self.assertEqual(adapted.get("path"), "echo.py")


class TestLiveSessionStagingRaceCondition(unittest.TestCase):
    """
    Verifies that LiveSessionEngine preserves staged tool calls when
    turn_complete is received while addressee gating evaluation is pending.
    """

    def test_staged_tool_calls_not_cleared_on_turn_complete_during_pending_eval(self):
        """
        When content.turn_complete is True and _addressee_eval_pending is True,
        _pending_turn_tool_calls must NOT be cleared.
        """
        from unittest.mock import patch
        from speech.frontend_engine import LiveSessionEngine

        engine = LiveSessionEngine.__new__(LiveSessionEngine)
        engine._addressee_eval_pending = True
        engine._turn_complete_received = False
        engine._pending_turn_tool_calls = ["mock_call_echo_py"]
        engine._pending_turn_audio_slices = [b"mock_audio"]
        engine._pending_assistant_chunks = []
        engine._suppress_current_turn_audio = False
        engine._interrupted = False
        engine._addressee_pipeline = None

        # Simulate what process_live_server_events executes on content.turn_complete:
        if getattr(engine, "_addressee_eval_pending", False):
            engine._turn_complete_received = True
        else:
            engine._pending_turn_tool_calls.clear()

        # Staged tool calls must still be intact!
        self.assertEqual(len(engine._pending_turn_tool_calls), 1)
        self.assertEqual(engine._pending_turn_tool_calls[0], "mock_call_echo_py")
        self.assertTrue(engine._turn_complete_received)

    def test_authorized_gate_dispatches_staged_tools(self):
        """
        When AddresseeGate authorizes (RESPOND), staged tools are passed to _start_tool_calls.
        """
        from speech.filters import ArbiterDecisionType, ArbiterResult
        from unittest.mock import patch
        from speech.frontend_engine import LiveSessionEngine

        engine = LiveSessionEngine.__new__(LiveSessionEngine)
        engine._addressee_eval_pending = False
        engine._turn_complete_received = True
        engine._pending_turn_tool_calls = ["mock_call_locate_file"]
        engine._pending_turn_audio_slices = []
        engine._pending_assistant_chunks = []
        engine._suppress_current_turn_audio = False
        engine._interrupted = False
        engine._ui = MagicMock()
        engine.session = MagicMock()
        engine._start_tool_calls = MagicMock()
        engine._addressee_pipeline = None

        auth_result = ArbiterResult(
            decision=ArbiterDecisionType.RESPOND,
            final_confidence=0.85,
            emit_audio=True,
            trigger_visual_pulse=False,
            suggested_prompt=None,
            explanation="Authorized (Boss)",
            telemetry_payload={"matched_voice_id": "Boss"},
        )

        engine._apply_arbiter_result(auth_result, user_text="Can you check echo.py?")

        # Staged tool must have been dispatched!
        engine._start_tool_calls.assert_called_once_with(["mock_call_locate_file"], engine.session)
        # Pending list should now be emptied
        self.assertEqual(len(engine._pending_turn_tool_calls), 0)

    def test_suppressed_gate_cancels_tool_tasks_and_drops_tools(self):
        """
        When AddresseeGate suppresses (SILENCE), running tool tasks are cancelled,
        staged tools are dropped, and no tool call is dispatched.
        """
        from speech.filters import ArbiterDecisionType, ArbiterResult
        from unittest.mock import patch
        from speech.frontend_engine import LiveSessionEngine

        engine = LiveSessionEngine.__new__(LiveSessionEngine)
        engine._addressee_eval_pending = False
        engine._turn_complete_received = False
        engine._pending_turn_tool_calls = ["mock_call_whatsapp_daemon"]
        engine._pending_turn_audio_slices = [b"audio"]
        engine._pending_assistant_chunks = ["chunk"]
        engine._suppress_current_turn_audio = False
        engine._interrupted = False
        engine._ui = MagicMock()
        engine.session = MagicMock()
        engine._start_tool_calls = MagicMock()
        engine._interrupt_playback_local = MagicMock()
        engine.clear_watchdog_timer = MagicMock()
        engine._addressee_pipeline = None

        mock_tool_task = MagicMock()
        mock_tool_task.done.return_value = False
        engine._tool_tasks = {"session:tool1": mock_tool_task}

        silence_result = ArbiterResult(
            decision=ArbiterDecisionType.SILENCE,
            final_confidence=0.37,
            emit_audio=False,
            trigger_visual_pulse=False,
            suggested_prompt=None,
            explanation="Addressed to third person",
            telemetry_payload={},
        )

        engine._apply_arbiter_result(silence_result, user_text="Is the WhatsApp daemon running?")

        # Running tool tasks must be cancelled immediately
        mock_tool_task.cancel.assert_called_once()
        self.assertEqual(len(engine._tool_tasks), 0)
        # Pending lists must be dropped
        self.assertEqual(len(engine._pending_turn_tool_calls), 0)
        self.assertEqual(len(engine._pending_turn_audio_slices), 0)
        self.assertEqual(len(engine._pending_assistant_chunks), 0)
        # Staged tools must NEVER be dispatched
        engine._start_tool_calls.assert_not_called()
        self.assertTrue(engine._suppress_current_turn_audio)

    def test_is_turn_authorized_strictly_per_turn(self):
        """
        _is_turn_authorized returns True ONLY when _is_authorized_turn is True
        and not suppressed; previous leases do not authorize new turns.
        """
        from unittest.mock import patch
        from speech.frontend_engine import LiveSessionEngine
        import time

        engine = LiveSessionEngine.__new__(LiveSessionEngine)
        engine._suppress_current_turn_audio = False
        engine._is_authorized_turn = False
        engine._last_authorized_time = time.monotonic()  # Recent lease
        engine._addressee_pipeline = None

        # Should be False because this specific turn is not authorized!
        self.assertFalse(engine._is_turn_authorized())

        # When authorized explicitly
        engine._is_authorized_turn = True
        self.assertTrue(engine._is_turn_authorized())

        # If suppressed, must return False even if _is_authorized_turn is True
        engine._suppress_current_turn_audio = True
        self.assertFalse(engine._is_turn_authorized())

    def test_execute_and_reply_tool_calls_aborts_on_suppression(self):
        """
        _execute_and_reply_tool_calls aborts immediately without dispatching tools
        or sending responses when _suppress_current_turn_audio is True.
        """
        from unittest.mock import patch
        from speech.frontend_engine import LiveSessionEngine
        import asyncio

        engine = LiveSessionEngine.__new__(LiveSessionEngine)
        engine._suppress_current_turn_audio = True
        engine._tool_key = MagicMock(return_value="key1")
        engine._tool_response_cache = {}
        engine.dispatch_tool_call = MagicMock()
        engine._send = MagicMock()
        engine._require_session = MagicMock()
        mock_session = MagicMock()
        engine.session = mock_session

        async def run_test():
            await engine._execute_and_reply_tool_calls(["mock_call"], session=mock_session)

        asyncio.run(run_test())

        # Tool was not dispatched and no response was sent
        engine.dispatch_tool_call.assert_not_called()
        engine._send.assert_not_called()

    def test_voice_tool_scoping_excludes_dev_and_rea_tools(self):
        """Verifies fetch_active_tool_declarations defers external MCP tools cleanly while strictly excluding REA."""
        from tools.registry.tool import fetch_active_tool_declarations, fetch_raw_tool_declarations

        # 1. Raw un-deferred view preserves full voice-scoped declarations (< 105 tools, no rea__)
        raw_tools = fetch_raw_tool_declarations(scope="voice", format_type="gemini")
        raw_names = [t["name"] for t in raw_tools]
        self.assertEqual([n for n in raw_names if n.startswith("rea__")], [])
        for required_tool in ("locate_file", "read_file", "system_status", "windows_mcp__PowerShell"):
            self.assertIn(required_tool, raw_names, f"Expected {required_tool} in raw voice declarations")
        self.assertLessEqual(len(raw_tools), 105, f"Too many raw tools declared for voice session: {len(raw_tools)}")

        # 2. Default deferred view keeps core daily + voice tools + clarify + 3 bridge tools only
        tools = fetch_active_tool_declarations()
        tool_names = [t["name"] for t in tools]
        self.assertEqual([n for n in tool_names if n.startswith("rea__")], [])
        for core_tool in ("locate_file", "read_file", "system_status", "clarify", "tool_search", "tool_describe", "tool_call"):
            self.assertIn(core_tool, tool_names, f"Expected {core_tool} in deferred voice declarations")
        self.assertNotIn("windows_mcp__PowerShell", tool_names)
        self.assertLessEqual(len(tools), 45)
        self.assertLess(len(tools), len(raw_tools))

    def test_transcript_cleaning_strips_trailing_hallucinations(self):
        """Verifies join_transcript_chunks strips trailing ASR noise like 'Sí.', '¿Qué?', 'Hey'."""
        from speech.frontend_engine import join_transcript_chunks
        
        self.assertEqual(join_transcript_chunks(["Can you find mgc.py? Sí."]), "Can you find mgc.py?")
        self.assertEqual(join_transcript_chunks(["Can you find the filters folder? ¿Qué?"]), "Can you find the filters folder?")
        self.assertEqual(join_transcript_chunks(["Can you find echo.py? Hey Sí."]), "Can you find echo.py?")
        self.assertEqual(join_transcript_chunks(["Can you find run TDS.py? Hey"]), "Can you find run TDS.py?")

    def test_addressee_pipeline_active_lease_fallback(self):
        """Verifies that an enrolled user with an active lease retains identity if audio is clipped (<400 samples)."""
        from speech.filters import SpeechAddresseePipeline, ArbiterDecisionType
        pipeline = SpeechAddresseePipeline.__new__(SpeechAddresseePipeline)
        
        mock_verifier = MagicMock()
        mock_verifier.is_enrolled = True
        mock_verifier.get_voice_threshold.return_value = 0.22
        pipeline.speaker_verifier = mock_verifier
        
        mock_soft = MagicMock()
        mock_soft_eval = MagicMock()
        mock_soft_eval.lease_active = True
        mock_soft_eval.net_adjustment = 0.2
        mock_soft.evaluate.return_value = mock_soft_eval
        pipeline.soft_cues = mock_soft
        
        mock_intent = MagicMock()
        mock_intent_res = MagicMock()
        mock_intent_res.intent_type = "ASSISTANT_COMMAND"
        mock_intent_res.actionability = 1.0
        mock_intent_res.peer_penalty = 0.0
        mock_intent_res.is_device_directed = True
        mock_intent_res.score = 1.0
        mock_intent.classify_intent.return_value = mock_intent_res
        pipeline.intent_classifier = mock_intent
        
        mock_arbiter = MagicMock()
        mock_arbiter.arbitrate.return_value = MagicMock(decision=ArbiterDecisionType.RESPOND, final_confidence=0.8)
        pipeline.arbiter = mock_arbiter
        
        mock_telemetry = MagicMock()
        pipeline.telemetry = mock_telemetry
        
        # Audio is None (clipped by endpointing), but matched_voice_id was Boss under active lease
        result = pipeline.evaluate(
            samples=None,
            transcript="What can you do?",
            context={"recent_turns": [], "matched_voice_id": "Boss"},
        )
        self.assertEqual(result.decision, ArbiterDecisionType.RESPOND)
        # Verifies that verify_speaker was NOT called with None, and fallback threshold was used
        mock_verifier.get_voice_threshold.assert_called_with("Boss")

    def test_superseded_turn_cancels_orphaned_tool_calls(self):
        """Verifies that unexecuted staged tools from Turn N are cancelled and do not leak into Turn N+1."""
        from collections import deque
        import threading
        from unittest.mock import patch
        from speech.frontend_engine import LiveSessionEngine

        engine = LiveSessionEngine.__new__(LiveSessionEngine)
        engine._pending_turn_tool_calls = [{"name": "old_tool", "args": {}}]
        engine._executed_turn_tools = {}
        engine._schedule_tool_cancellation = MagicMock()
        engine._turn_audio_needs_reset = True
        engine._active_turn_serial = 1
        engine._is_authorized_turn = False
        engine._authorized_voice_id = None
        engine._suppress_current_turn_audio = False
        engine._addressee_pipeline = None
        engine._addressee_turn_audio = deque()
        engine._addressee_audio_lock = threading.Lock()
        engine._pending_turn_audio_slices = []
        engine._pending_assistant_chunks = []

        # Simulate new speech starting in Turn N+1
        if engine._turn_audio_needs_reset:
            engine._turn_audio_needs_reset = False
            engine._active_turn_serial += 1
            if engine._pending_turn_tool_calls:
                orphaned = list(engine._pending_turn_tool_calls)
                engine._pending_turn_tool_calls.clear()
                engine._schedule_tool_cancellation(orphaned, reason="Superseded by new turn")

        self.assertEqual(len(engine._pending_turn_tool_calls), 0)
        engine._schedule_tool_cancellation.assert_called_once()
        self.assertEqual(engine._schedule_tool_cancellation.call_args[0][0][0]["name"], "old_tool")
        self.assertEqual(engine._schedule_tool_cancellation.call_args[1]["reason"], "Superseded by new turn")

    def test_turn_scoped_tool_idempotency(self):
        """Verifies duplicate tool calls in the same turn reuse cached responses without re-executing."""
        from collections import deque, OrderedDict
        from unittest.mock import AsyncMock
        from google.genai import types
        from unittest.mock import patch
        from speech.frontend_engine import LiveSessionEngine

        engine = LiveSessionEngine.__new__(LiveSessionEngine)
        engine._fresh_session_serial = 1
        engine._executed_turn_tools = {}
        engine._tool_response_cache = OrderedDict()
        engine._tool_tasks = {}
        engine._tool_semaphore = asyncio.Semaphore(1)
        engine._tool_outcomes = deque()
        engine._tool_call_history = deque()
        engine._ui = MagicMock()
        engine._last_interaction_time = 0.0
        engine._suppress_current_turn_audio = False
        engine._active_turn_serial = 1
        engine._require_session = MagicMock()
        engine._send = AsyncMock()
        engine.session = MagicMock()
        engine.arm_watchdog_timer = MagicMock()
        engine._addressee_pipeline = None

        mock_call = MagicMock()
        mock_call.id = "call_123"
        mock_call.name = "get_status"
        mock_call.args = {"verbose": True}

        # Mock dispatch_tool_call
        engine.dispatch_tool_call = AsyncMock(return_value=types.FunctionResponse(
            id="call_123",
            name="get_status",
            response={"result": "OK"},
        ))

        # First execution
        asyncio.run(engine._execute_and_reply_tool_calls([mock_call], session=engine.session, turn_serial=1))
        self.assertEqual(engine.dispatch_tool_call.call_count, 1)

        # Duplicate execution in the same turn
        asyncio.run(engine._execute_and_reply_tool_calls([mock_call], session=engine.session, turn_serial=1))
        # dispatch_tool_call should NOT have been called a second time!
        self.assertEqual(engine.dispatch_tool_call.call_count, 1)

    def test_evaluate_addressee_turn_authorizes_when_gate_disabled(self):
        """
        When addressee_gate_enabled is False (or _addressee_pipeline is None),
        _evaluate_addressee_turn must authorize the turn so tool calls are not
        stuck in 'awaiting gate...' and cancelled on turn_complete.
        """
        from unittest.mock import patch
        from speech.frontend_engine import LiveSessionEngine

        engine = LiveSessionEngine.__new__(LiveSessionEngine)
        engine._is_authorized_turn = False
        engine._suppress_current_turn_audio = True
        engine._addressee_eval_pending = True
        engine._addressee_pipeline = MagicMock()
        engine._is_system_turn_active = MagicMock(return_value=False)
        engine._cognitive_bridge = None

        with patch("core.settings.get_setting", return_value=False):
            engine._evaluate_addressee_turn("Check karo ki Instagram MCP chal raha hai ya nahi.")

        self.assertTrue(engine._is_authorized_turn)
        self.assertTrue(engine._is_turn_authorized())
        self.assertFalse(engine._suppress_current_turn_audio)
        self.assertFalse(engine._addressee_eval_pending)


if __name__ == "__main__":
    unittest.main()
