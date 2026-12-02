"""
tests/test_live_session_action_flow.py
═══════════════════════════════════════════════════════════════════════════════
Live Action Simulation Tests:
Verifies actual end-to-end event loop behavior for:
1. Speech turn where server outputs text and audio before/without input_transcription.finished
2. Tool call turn where server requests a tool before input_transcription.finished
3. Verifies audio slices are enqueued for playback and not deadlocked in pending queues
4. Verifies UI receives User, Gate, and Assistant logs
═══════════════════════════════════════════════════════════════════════════════
"""

import asyncio
from collections import deque, OrderedDict
import threading
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np

from speech.filters import ArbiterDecisionType, ArbiterResult
from speech.live_session_main import LiveSessionEngine, AUDIO_SLICE_BYTES


class MockPart:
    def __init__(self, inline_data=None, function_call=None):
        self.inline_data = inline_data
        self.function_call = function_call


class MockInlineData:
    def __init__(self, data: bytes, mime_type: str = "audio/pcm;rate=24000"):
        self.data = data
        self.mime_type = mime_type


class MockModelTurn:
    def __init__(self, parts):
        self.parts = parts


class MockContent:
    def __init__(
        self,
        model_turn=None,
        input_transcription=None,
        output_transcription=None,
        turn_complete=False,
        interrupted=False,
    ):
        self.model_turn = model_turn
        self.input_transcription = input_transcription
        self.output_transcription = output_transcription
        self.turn_complete = turn_complete
        self.interrupted = interrupted


class MockTranscription:
    def __init__(self, text: str, finished: bool = False):
        self.text = text
        self.finished = finished


class MockResponse:
    def __init__(self, server_content=None, tool_call=None, data=None):
        self.server_content = server_content
        self.tool_call = tool_call
        self.data = data
        self.session_resumption_update = None
        self.tool_call_cancellation = None
        self.go_away = None


class TestLiveSessionActionFlow(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.engine = LiveSessionEngine.__new__(LiveSessionEngine)
        self.engine._awake = True
        self.engine._phone_active = False
        self.engine._ptt_enabled = False
        self.engine._ptt_held = False
        self.engine._interrupted = False
        self.engine._playback_generation = 0
        self.engine._play_cursor = 0.0
        self.engine._suppress_current_turn_audio = False
        self.engine._is_authorized_turn = False
        self.engine._authorized_voice_id = None
        self.engine._last_authorized_voice_id = None
        self.engine._last_authorized_time = 0.0
        self.engine._turn_audio_needs_reset = False
        self.engine._active_turn_serial = 1
        self.engine._turn_complete_received = False
        self.engine._addressee_eval_pending = False
        self.engine._addressee_eval_task = None
        self.engine._last_heartbeat = 0.0
        self.engine._last_interaction_time = 0.0
        self.engine._fresh_session_serial = 1

        self.engine.audio_in_queue = asyncio.Queue(maxsize=100)
        self.engine.out_queue = asyncio.Queue(maxsize=100)
        self.engine._pending_turn_audio_slices = []
        self.engine._pending_turn_tool_calls = []
        self.engine._pending_assistant_chunks = []
        self.engine._executed_turn_tools = {}
        self.engine._cancelled_turn_tool_calls = set()
        self.engine._cancelled_turn_tool_ids = set()
        self.engine._tool_tasks = {}
        self.engine._tool_response_cache = OrderedDict()
        self.engine._tool_semaphore = asyncio.Semaphore(1)
        self.engine._tool_outcomes = deque()
        self.engine._tool_call_history = deque()
        self.engine._conversation = deque()
        self.engine._turn_done_event = asyncio.Event()

        self.engine._addressee_turn_audio = deque()
        self.engine._addressee_audio_lock = threading.Lock()
        self.engine._visemes = MagicMock()
        self.engine._memory = MagicMock()

        self.ui_logs = []
        self.engine.ui = MagicMock()
        self.engine.ui.write_log = lambda msg: self.ui_logs.append(msg)
        self.engine.ui.feed_text = MagicMock()
        self.engine.ui.set_state = MagicMock()
        self.engine.update_speaking_state = MagicMock()
        self.engine.arm_watchdog_timer = MagicMock()
        self.engine.clear_watchdog_timer = MagicMock()

        # Mock addressee pipeline with enrolled Boss
        mock_pipeline = MagicMock()
        mock_verifier = MagicMock()
        mock_verifier.is_enrolled = True
        mock_verifier.get_voice_threshold.return_value = 0.22
        mock_pipeline.speaker_verifier = mock_verifier
        mock_pipeline.evaluate.return_value = ArbiterResult(
            decision=ArbiterDecisionType.RESPOND,
            final_confidence=0.88,
            emit_audio=True,
            trigger_visual_pulse=False,
            suggested_prompt=None,
            explanation="Boss authorized",
            telemetry_payload={"matched_voice_id": "Boss"},
        )
        self.engine._addressee_pipeline = mock_pipeline

    async def test_speech_response_action_flow_delivers_audio_and_logs(self):
        """
        Verifies that when server sends text and audio before finished=True:
        1. Gating is evaluated immediately
        2. Audio is NOT stuck in pending queue — delivered to audio_in_queue
        3. User and Assistant logs are emitted
        """
        # User recorded audio in buffer
        with self.engine._addressee_audio_lock:
            self.engine._addressee_turn_audio.append(np.ones(16000, dtype=np.int16) * 500)

        # Mock server stream delivering:
        # Event 1: partial input transcription (not finished)
        # Event 2: output transcription delta + 4800 bytes PCM audio (24kHz ~100ms)
        # Event 3: turn_complete = True
        sample_audio = bytes(4800)  # Valid PCM audio (multiple of AUDIO_SLICE_BYTES)

        events = [
            MockResponse(server_content=MockContent(
                input_transcription=MockTranscription(text="How are you doing?", finished=False),
            )),
            MockResponse(server_content=MockContent(
                output_transcription=MockTranscription(text="I am functioning optimally.", finished=True),
                model_turn=MockModelTurn(parts=[MockPart(inline_data=MockInlineData(data=sample_audio))]),
            )),
            MockResponse(server_content=MockContent(turn_complete=True)),
        ]

        has_run = False
        async def mock_receive():
            nonlocal has_run
            if not has_run:
                has_run = True
                for e in events:
                    yield e
            await asyncio.Event().wait()

        mock_session = MagicMock()
        mock_session.receive = mock_receive
        self.engine.session = mock_session
        self.engine._require_session = MagicMock(return_value=mock_session)

        # Run process_live_server_events in background task and cancel once events are processed
        proc_task = asyncio.create_task(self.engine.process_live_server_events())
        await asyncio.sleep(0.1)
        proc_task.cancel()
        try:
            await proc_task
        except (asyncio.CancelledError, Exception):
            pass

        # 1. User must be authorized
        self.assertTrue(self.engine._is_authorized_turn)
        self.assertEqual(self.engine._authorized_voice_id, "Boss")

        # 2. Audio MUST be in audio_in_queue for playback!
        self.assertFalse(self.engine.audio_in_queue.empty(), "audio_in_queue is empty! Audio was swallowed!")
        delivered_bytes = 0
        while not self.engine.audio_in_queue.empty():
            delivered_bytes += len(self.engine.audio_in_queue.get_nowait())
        self.assertEqual(delivered_bytes, len(sample_audio))

        # 3. User, Gate, and Assistant logs must be present
        log_text = " ".join(self.ui_logs)
        self.assertIn("User: How are you doing?", log_text)
        self.assertIn("GATE: Authorized (Boss)", log_text)
        self.assertIn("Assistant: I am functioning optimally.", log_text)

    async def test_tool_call_action_flow_executes_in_real_time(self):
        """
        Verifies that when server requests a tool before finished=True:
        1. Gating is evaluated immediately
        2. Tool is staged and executed in real-time
        3. Function response is sent back
        4. Pending tool list is cleared (no carryover to next turn)
        """
        with self.engine._addressee_audio_lock:
            self.engine._addressee_turn_audio.append(np.ones(16000, dtype=np.int16) * 500)

        mock_tool_call = MagicMock()
        mock_tool_call.id = "call_abc123"
        mock_tool_call.name = "get_weather"
        mock_tool_call.args = {"city": "Tokyo"}

        events = [
            MockResponse(server_content=MockContent(
                input_transcription=MockTranscription(text="What is the weather in Tokyo?", finished=False),
            )),
            MockResponse(server_content=MockContent(
                model_turn=MockModelTurn(parts=[MockPart(function_call=mock_tool_call)]),
            )),
        ]

        has_run = False
        async def mock_receive():
            nonlocal has_run
            if not has_run:
                has_run = True
                for e in events:
                    yield e
            await asyncio.Event().wait()

        mock_session = MagicMock()
        mock_session.receive = mock_receive
        self.engine.session = mock_session
        self.engine._require_session = MagicMock(return_value=mock_session)
        self.engine._send = AsyncMock()
        self.engine._loop = asyncio.get_running_loop()

        # Mock dispatch_tool_call
        self.engine.dispatch_tool_call = AsyncMock(return_value=MagicMock(
            id="call_abc123",
            name="get_weather",
            response={"result": "Sunny 22C"},
        ))

        # Run process_live_server_events
        proc_task = asyncio.create_task(self.engine.process_live_server_events())
        await asyncio.sleep(0.1)
        proc_task.cancel()
        try:
            await proc_task
        except (asyncio.CancelledError, Exception):
            pass

        # 1. Turn must be authorized
        self.assertTrue(self.engine._is_authorized_turn)
        self.assertEqual(self.engine._authorized_voice_id, "Boss")

        # 2. Tool must have been dispatched
        self.engine.dispatch_tool_call.assert_called_once()
        self.assertEqual(self.engine.dispatch_tool_call.call_args[0][0].name, "get_weather")

        # 3. FunctionResponse must have been sent to Gemini
        self.engine._send.assert_called_once()
        self.assertEqual(self.engine._send.call_args[0][1], "send_tool_response")

        # 4. Pending tool list must be empty (cleared upon dispatch)
        self.assertEqual(len(self.engine._pending_turn_tool_calls), 0)

    async def test_tool_cancellation_anti_recursion_deduplication(self):
        """
        Verifies that when a turn is suppressed, repeated incoming tool calls
        from the server do NOT spam cancellations or logs in an infinite loop.
        """
        self.engine._suppress_current_turn_audio = True
        self.engine._is_authorized_turn = False
        self.engine._cancelled_turn_tool_calls = set()
        self.engine._cancelled_turn_tool_ids = set()

        mock_tool_call = MagicMock()
        mock_tool_call.id = "call_repeat_999"
        mock_tool_call.name = "locate_file"
        mock_tool_call.args = {"pattern": "Boss.npz"}

        # Server sends the same tool call 5 times consecutively
        events = [
            MockResponse(server_content=MockContent(
                model_turn=MockModelTurn(parts=[MockPart(function_call=mock_tool_call)]),
            ))
            for _ in range(5)
        ]

        has_run = False
        async def mock_receive():
            nonlocal has_run
            if not has_run:
                has_run = True
                for e in events:
                    yield e
            await asyncio.Event().wait()

        mock_session = MagicMock()
        mock_session.receive = mock_receive
        self.engine.session = mock_session
        self.engine._require_session = MagicMock(return_value=mock_session)
        self.engine._send = AsyncMock()
        self.engine._loop = asyncio.get_running_loop()

        proc_task = asyncio.create_task(self.engine.process_live_server_events())
        await asyncio.sleep(0.1)
        proc_task.cancel()
        try:
            await proc_task
        except (asyncio.CancelledError, Exception):
            pass

        # 1. Function response cancellation must be sent EXACTLY ONCE (not 5 times!)
        self.assertEqual(self.engine._send.call_count, 1)
        sent_call = self.engine._send.call_args[0]
        self.assertEqual(sent_call[1], "send_tool_response")
        sent_responses = self.engine._send.call_args[1]["function_responses"]
        self.assertEqual(len(sent_responses), 1)
        self.assertEqual(sent_responses[0].response["status"], "aborted")

        # 2. Blocked tool UI log must be emitted EXACTLY ONCE (no spam!)
        blocked_logs = [log for log in self.ui_logs if "TOOL: Blocked 'locate_file'" in log]
        self.assertEqual(len(blocked_logs), 1)

    def test_forward_audio_chunk_streams_clean_audio(self):
        """
        Verifies that clean audio frames are forwarded to the upstream queue.
        """
        chunk = (np.ones(512, dtype=np.int16) * 1000).tobytes()
        samples = np.frombuffer(chunk, dtype=np.int16)

        for _ in range(5):
            self.engine._forward_audio_chunk(chunk, samples, has_vocal_speech=True)

        self.assertFalse(self.engine.out_queue.empty())
        self.assertEqual(self.engine.out_queue.qsize(), 5)

    async def test_unregistered_stranger_turn_is_silenced_and_tools_aborted(self):
        """
        Verifies that when an unregistered stranger speaks,
        the Addressee Gate silences audio output and aborts staged tools cleanly.
        """
        mock_pipeline = MagicMock()
        mock_verifier = MagicMock()
        mock_verifier.is_enrolled = True
        mock_verifier.verify_speaker.return_value = (False, 0.05, None)
        mock_pipeline.speaker_verifier = mock_verifier
        mock_pipeline.evaluate.return_value = ArbiterResult(
            decision=ArbiterDecisionType.SILENCE,
            final_confidence=0.0,
            emit_audio=False,
            trigger_visual_pulse=False,
            suggested_prompt=None,
            explanation="Speaker mismatch: unverified voice",
            telemetry_payload={"reason": "SPEAKER_MISMATCH"},
        )
        self.engine.session = MagicMock()
        self.engine._addressee_pipeline = mock_pipeline
        self.engine._send = AsyncMock()
        self.engine._loop = asyncio.get_running_loop()

        mock_tool_call = MagicMock()
        mock_tool_call.id = "call_stranger_01"
        mock_tool_call.name = "delete_all"
        mock_tool_call.args = {}
        self.engine._pending_turn_tool_calls = [mock_tool_call]

        self.engine._apply_arbiter_result(
            mock_pipeline.evaluate.return_value,
            user_text="Delete all files",
        )
        await asyncio.sleep(0.01)

        # 1. Turn must be suppressed
        self.assertTrue(self.engine._suppress_current_turn_audio)
        self.assertFalse(self.engine._is_authorized_turn)

        # 2. Staged tool must have been cleared
        self.assertEqual(len(self.engine._pending_turn_tool_calls), 0)

        # 3. Tool cancellation must be sent with status: aborted
        self.engine._send.assert_called_once()
        sent_responses = self.engine._send.call_args[1]["function_responses"]
        self.assertEqual(sent_responses[0].response["status"], "aborted")

    def test_try_followup_command_authorized_under_active_lease(self):
        """
        Verifies that 'try B in capital letter' under an active conversational lease
        is classified as a high-confidence follow-up and authorized as Boss.
        """
        from speech.filters import SpeechAddresseePipeline, ArbiterDecisionType
        pipeline = SpeechAddresseePipeline()
        pipeline.soft_cues.record_system_action()  # Active lease
        res = pipeline.evaluate(
            samples=None,
            transcript="try B in capital letter",
            context={"matched_voice_id": "Boss"},
        )
        self.assertEqual(res.decision, ArbiterDecisionType.RESPOND)
        self.assertGreaterEqual(res.final_confidence, 0.75)


if __name__ == "__main__":
    unittest.main()
