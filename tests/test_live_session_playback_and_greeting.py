"""
tests/test_live_session_playback_and_greeting.py
Regression tests for startup greeting authorization, unified assistant transcript
flushing, VAD-gated barge-in, and resilient speaker playback recovery.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict, deque
import threading
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np

from speech.filters import ArbiterDecisionType, ArbiterResult
from speech.live_session_main import LiveSessionEngine


class _MockInlineData:
    def __init__(self, data: bytes, mime_type: str = "audio/pcm;rate=24000"):
        self.data = data
        self.mime_type = mime_type


class _MockPart:
    def __init__(self, inline_data=None, function_call=None):
        self.inline_data = inline_data
        self.function_call = function_call


class _MockModelTurn:
    def __init__(self, parts):
        self.parts = parts


class _MockTranscription:
    def __init__(self, text: str, finished: bool = False):
        self.text = text
        self.finished = finished


class _MockContent:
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


class _MockResponse:
    def __init__(self, server_content=None, tool_call=None, data=None):
        self.server_content = server_content
        self.tool_call = tool_call
        self.data = data
        self.session_resumption_update = None
        self.tool_call_cancellation = None
        self.go_away = None


def _build_engine() -> LiveSessionEngine:
    engine = LiveSessionEngine.__new__(LiveSessionEngine)
    engine._awake = True
    engine._phone_active = False
    engine._ptt_enabled = False
    engine._ptt_held = False
    engine._interrupted = False
    engine._is_speaking = False
    engine._speaking_lock = threading.Lock()
    engine._out_latency = 0.05
    engine._tail_until = 0.0
    engine._playback_generation = 0
    engine._play_cursor = 0.0
    engine._suppress_current_turn_audio = False
    engine._is_authorized_turn = False
    engine._text_turn_active = False
    engine._text_prompt_authorized = False
    engine._authorized_voice_id = None
    engine._last_authorized_voice_id = None
    engine._last_authorized_time = 0.0
    engine._turn_audio_needs_reset = True
    engine._active_turn_serial = 0
    engine._turn_complete_received = False
    engine._pending_output_tx_finished = False
    engine._addressee_eval_pending = False
    engine._addressee_eval_task = None
    engine._turn_vad_speech_detected = False
    engine._wake_triggered_this_turn = False
    engine._last_heartbeat = 0.0
    engine._last_interaction_time = 0.0
    engine._fresh_session_serial = 1
    engine._assume_headphones = True
    engine._user_speaking = False
    engine._wake_enabled = False
    engine._wake_detector = None
    engine._device_input_active = False
    engine._device_output_active = False

    engine.audio_in_queue = asyncio.Queue(maxsize=100)
    engine.out_queue = asyncio.Queue(maxsize=100)
    engine._pending_turn_audio_slices = []
    engine._pending_turn_tool_calls = []
    engine._pending_assistant_chunks = []
    engine._executed_turn_tools = {}
    engine._cancelled_turn_tool_calls = set()
    engine._cancelled_turn_tool_ids = set()
    engine._tool_tasks = {}
    engine._tool_response_cache = OrderedDict()
    engine._tool_semaphore = asyncio.Semaphore(1)
    engine._tool_outcomes = deque()
    engine._tool_call_history = []
    engine._conversation = deque(maxlen=40)
    engine._turn_done_event = asyncio.Event()
    engine._addressee_turn_audio = deque()
    engine._addressee_audio_lock = threading.Lock()
    engine._visemes = MagicMock()
    engine._memory = MagicMock()
    engine._echo = MagicMock()
    engine._vad = None
    engine._metrics = {
        "microphone_frames_dropped": 0,
        "upstream_frames_dropped": 0,
        "input_status_events": 0,
        "output_underflows": 0,
        "reconnections": 0,
    }
    engine._ui_dispatch = None
    engine._briefing_sent = False
    engine.ui = MagicMock()
    engine.ui.muted = False
    engine.ui_logs = []
    engine.ui.write_log = lambda msg: engine.ui_logs.append(msg)
    engine.arm_watchdog_timer = MagicMock()
    engine.clear_watchdog_timer = MagicMock()
    engine._send = AsyncMock()
    engine._resolve_audio_device = MagicMock(return_value=None)
    return engine


class TestLiveSessionPlaybackAndGreeting(unittest.IsolatedAsyncioTestCase):
    async def test_startup_briefing_is_not_suppressed_by_addressee_gate(self):
        engine = _build_engine()

        # Simulate Boss enrolled and prior suppression state / zero VAD activity
        mock_pipeline = MagicMock()
        mock_verifier = MagicMock()
        mock_verifier.is_enrolled = True
        mock_pipeline.speaker_verifier = mock_verifier
        mock_pipeline.evaluate.return_value = ArbiterResult(
            decision=ArbiterDecisionType.SILENCE,
            final_confidence=0.0,
            emit_audio=False,
            trigger_visual_pulse=False,
            suggested_prompt=None,
            explanation="Suppressed: Neural VAD classified audio as non-vocal ambient noise.",
            telemetry_payload={"reason": "VAD_REJECTED"},
        )
        engine._addressee_pipeline = mock_pipeline

        sample_audio = b"\x01\x00" * 2400
        events = [
            _MockResponse(
                server_content=_MockContent(
                    output_transcription=_MockTranscription(
                        "Good evening! How can I assist you?", finished=True
                    ),
                    model_turn=_MockModelTurn(
                        [_MockPart(inline_data=_MockInlineData(sample_audio))]
                    ),
                )
            ),
            _MockResponse(server_content=_MockContent(turn_complete=True)),
        ]

        delivered = False

        async def mock_receive():
            nonlocal delivered
            if not delivered:
                delivered = True
                await asyncio.sleep(0.02)
                for ev in events:
                    yield ev
            await asyncio.Event().wait()

        mock_session = MagicMock()
        mock_session.receive = mock_receive
        engine.session = mock_session
        engine._require_session = MagicMock(return_value=mock_session)

        proc_task = asyncio.create_task(engine.process_live_server_events())
        with patch("speech.live_session_main.asyncio.sleep", new=AsyncMock()):
            await engine.deliver_startup_briefing()
        await asyncio.sleep(0.05)
        proc_task.cancel()
        try:
            await proc_task
        except asyncio.CancelledError:
            pass

        # Startup briefing must NOT trigger voiceprint/VAD gate and must play audio
        mock_pipeline.evaluate.assert_not_called()
        self.assertFalse(engine.audio_in_queue.empty())
        self.assertIn(
            "Assistant: Good evening! How can I assist you?",
            engine.ui_logs,
        )
        # Once greeting turn completes, authorization resets so future ambient mic isn't pre-authorized
        self.assertFalse(engine._is_authorized_turn)

    async def test_assistant_reply_not_split_when_eval_finishes_mid_sentence(self):
        engine = _build_engine()

        eval_started = asyncio.Event()
        allow_eval_finish = asyncio.Event()

        def slow_evaluate(**kwargs):
            # Runs inside default executor thread
            while not allow_eval_finish.is_set():
                time.sleep(0.005)
            return ArbiterResult(
                decision=ArbiterDecisionType.RESPOND,
                final_confidence=0.82,
                emit_audio=True,
                trigger_visual_pulse=False,
                suggested_prompt=None,
                explanation="Authorized Boss",
                telemetry_payload={"matched_voice_id": "Boss"},
            )

        mock_pipeline = MagicMock()
        mock_verifier = MagicMock()
        mock_verifier.is_enrolled = True
        mock_verifier.get_voice_threshold.return_value = 0.22
        mock_pipeline.speaker_verifier = mock_verifier
        mock_pipeline.evaluate.side_effect = slow_evaluate
        engine._addressee_pipeline = mock_pipeline

        with engine._addressee_audio_lock:
            engine._addressee_turn_audio.append(np.ones(16000, dtype=np.int16) * 500)

        async def mock_receive():
            yield _MockResponse(
                server_content=_MockContent(
                    input_transcription=_MockTranscription("What can you do?", finished=False)
                )
            )
            yield _MockResponse(
                server_content=_MockContent(
                    output_transcription=_MockTranscription("I can manage", finished=False),
                    model_turn=_MockModelTurn(
                        [_MockPart(inline_data=_MockInlineData(b"\x01\x00" * 1200))]
                    ),
                )
            )
            eval_started.set()
            # Let evaluation complete BEFORE the rest of the sentence arrives
            await asyncio.sleep(0.05)
            yield _MockResponse(
                server_content=_MockContent(
                    output_transcription=_MockTranscription(
                        " applications and files.", finished=True
                    ),
                    model_turn=_MockModelTurn(
                        [_MockPart(inline_data=_MockInlineData(b"\x01\x00" * 1200))]
                    ),
                )
            )
            yield _MockResponse(server_content=_MockContent(turn_complete=True))
            await asyncio.Event().wait()

        mock_session = MagicMock()
        mock_session.receive = mock_receive
        engine.session = mock_session
        engine._require_session = MagicMock(return_value=mock_session)

        proc_task = asyncio.create_task(engine.process_live_server_events())
        await eval_started.wait()
        await asyncio.sleep(0.01)
        allow_eval_finish.set()
        await asyncio.sleep(0.1)
        proc_task.cancel()
        try:
            await proc_task
        except asyncio.CancelledError:
            pass

        assistant_logs = [m for m in engine.ui_logs if m.startswith("Assistant:")]
        self.assertEqual(
            assistant_logs,
            ["Assistant: I can manage applications and files."],
        )

    async def test_noise_spike_during_speaking_does_not_abort_playback(self):
        engine = _build_engine()
        engine.update_speaking_state(True)

        # Mock Silero VAD classifying the spike as non-vocal noise (is_speech=False)
        mock_vad = MagicMock()
        mock_vad.is_available = True
        mock_vad.process_chunk.return_value = (False, 0.05, [])
        engine._vad = mock_vad

        # Loud non-vocal transient (> 0.02 energy) that previously killed playback before VAD ran
        loud_click = (np.ones(1024, dtype=np.int16) * 2500).tobytes()

        class _FakeStream:
            def __init__(self, *args, **kwargs):
                self._cb = kwargs["callback"]
                self.active = True

            def __enter__(self):
                self._cb(loud_click, 1024, None, 0)
                return self

            def __exit__(self, *args):
                return False

        with patch("speech.live_session_main.sd.RawInputStream", side_effect=_FakeStream):
            mic_task = asyncio.create_task(engine.capture_microphone_audio())
            await asyncio.sleep(0.05)
            mic_task.cancel()
            try:
                await mic_task
            except asyncio.CancelledError:
                pass

        self.assertTrue(engine.is_speaking)
        self.assertFalse(engine._interrupted)
        self.assertEqual(engine._playback_generation, 0)

    async def test_speaker_playback_recovers_stream_on_write_failure(self):
        engine = _build_engine()
        engine._interrupted = False

        created_streams = []

        class _FlakyOutputStream:
            def __init__(self, fail_first_write: bool):
                self.active = True
                self.latency = 0.05
                self.writes = []
                self.aborted = False
                self.closed = False
                self._fail_first_write = fail_first_write

            def start(self):
                self.active = True

            def abort(self):
                self.aborted = True
                self.active = False

            def close(self):
                self.closed = True

            def write(self, data: bytes):
                if self._fail_first_write:
                    self._fail_first_write = False
                    raise RuntimeError("PortAudio transient write error")
                self.writes.append(data)
                return False

        def stream_factory(*args, **kwargs):
            # First stream fails on first write; reopened stream succeeds
            st = _FlakyOutputStream(fail_first_write=(len(created_streams) == 0))
            created_streams.append(st)
            return st

        engine.audio_in_queue.put_nowait(b"\x01\x00" * 1200)

        with patch("speech.live_session_main.sd.RawOutputStream", side_effect=stream_factory):
            spk_task = asyncio.create_task(engine.render_speaker_playback())
            await asyncio.sleep(0.15)
            spk_task.cancel()
            try:
                await spk_task
            except asyncio.CancelledError:
                pass

        self.assertEqual(len(created_streams), 2)
        self.assertEqual(len(created_streams[1].writes), 1)
        self.assertEqual(len(created_streams[1].writes[0]), 2400)


class TestUserFirstDynamicAddressee(unittest.TestCase):
    def test_learned_short_token_does_not_match_as_substring_in_request(self):
        from speech.filters.intent_classifier import ContentIntentClassifier
        import tempfile, json
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            map_path = Path(tmp) / "test.map"
            map_path.write_text(
                json.dumps(
                    {
                        "version": "1.0",
                        "assistant_imperatives": ["check", "find"],
                        "assistant_interrogatives": ["can you"],
                        "peer_social_vocatives": ["bhai", "que"],
                        "peer_social_idioms": ["kal milte"],
                        "learned_keywords": {
                            "que": {"category": "peer_social_vocatives", "confidence": 1.0}
                        },
                    }
                ),
                encoding="utf-8",
            )
            cls = ContentIntentClassifier(map_path=map_path)
            r1 = cls.classify_intent("Check for unauthorized request.")
            self.assertEqual(r1.peer_penalty, 0.0)
            self.assertGreaterEqual(r1.score, 0.65)

            r2 = cls.classify_intent(
                "Can you check why it's rejecting unauthorized request to API devices Vivo locks?"
            )
            self.assertEqual(r2.peer_penalty, 0.0)
            self.assertGreaterEqual(r2.score, 0.70)

    def test_gemini_name_and_user_first_priority(self):
        import tempfile
        from pathlib import Path
        from speech.filters import SpeechAddresseePipeline

        with tempfile.TemporaryDirectory() as tmp:
            pipeline = SpeechAddresseePipeline(
                voiceprint_path=Path(tmp) / "voices",
                telemetry_path=Path(tmp) / "tel.jsonl",
                adaptive_learning=False,
            )
            t = np.linspace(0, 1.5, int(16000 * 1.5), dtype=np.float32)
            boss_audio = (np.sin(2 * np.pi * 280.0 * t) * 0.4 + np.sin(2 * np.pi * 560.0 * t) * 0.15).astype(np.float32)
            pipeline.enroll_user_voice([boss_audio, boss_audio * 0.9], voice_id="Boss")

            # Saying "Gemini" by verified Boss should authorize via name cue
            res_name = pipeline.evaluate(samples=boss_audio, transcript="Gemini")
            self.assertEqual(res_name.decision, ArbiterDecisionType.RESPOND)

            # Verified Boss asking an actionable request with a dynamic tool domain term
            pipeline.register_tool_domain_vocabulary(
                [{"name": "dronzer_get_devices", "description": "Inspect connected vivo infinix devices"}]
            )
            res_req = pipeline.evaluate(
                samples=boss_audio,
                transcript="Check for unauthorized request on dronzer devices.",
            )
            self.assertEqual(res_req.decision, ArbiterDecisionType.RESPOND)

    def test_ema_drift_guard_skips_low_similarity_update(self):
        import tempfile
        from pathlib import Path
        from speech.filters.speaker_verifier import SpeakerVerifier

        with tempfile.TemporaryDirectory() as tmp:
            sv = SpeakerVerifier(profiles_dir=Path(tmp) / "voices")
            t = np.linspace(0, 1.5, int(16000 * 1.5), dtype=np.float32)
            boss_clip = np.sin(2 * np.pi * 300.0 * t).astype(np.float32) * 0.4
            noise_or_other = np.sin(2 * np.pi * 1400.0 * t).astype(np.float32) * 0.4
            sv.enroll_voice([boss_clip, boss_clip * 0.95], voice_id="Boss")
            updated = sv.update_enrollment(noise_or_other, voice_id="Boss", alpha=0.08)
            self.assertFalse(updated)
            self.assertEqual(sv.get_voice_info("Boss")["samples_count"], 2)


class TestAutoCalibrationAndImplicitFeedback(unittest.TestCase):
    def test_implicit_self_correction_and_negative_interruption(self):
        import tempfile
        from pathlib import Path
        from speech.filters import SpeechAddresseePipeline

        with tempfile.TemporaryDirectory() as tmp:
            tel_path = Path(tmp) / "events.jsonl"
            pipeline = SpeechAddresseePipeline(
                voiceprint_path=Path(tmp) / "voices",
                telemetry_path=tel_path,
                adaptive_learning=False,
            )
            # 1. Suppressed turn E1 followed by name-addressed retry E2 -> E1 labeled to_ai
            r1 = pipeline.evaluate(transcript="can you check the logs please")
            # Force simulate a suppressed turn event for retry test
            pipeline._last_suppressed_turn = {
                "event_id": r1.telemetry_payload["event_id"],
                "transcript": "check unauthorized device request",
                "timestamp": time.monotonic(),
            }
            r2 = pipeline.evaluate(transcript="Hey Gemini check unauthorized device request")
            self.assertEqual(r2.decision, ArbiterDecisionType.RESPOND)

            events = {e["event_id"]: e for e in pipeline.telemetry.get_recent_events(limit=20)}
            self.assertEqual(events[r1.telemetry_payload["event_id"]]["user_label"], "to_ai")
            self.assertEqual(events[r1.telemetry_payload["event_id"]]["feedback_source"], "implicit_self_correction")

            # 2. Negative interruption within 4s of RESPOND -> marks previous event to_human
            r3 = pipeline.evaluate(transcript="open terminal and run tests")
            self.assertEqual(r3.decision, ArbiterDecisionType.RESPOND)
            pipeline.evaluate(transcript="wait wasn't talking to you")
            events2 = {e["event_id"]: e for e in pipeline.telemetry.get_recent_events(limit=20)}
            self.assertEqual(events2[r3.telemetry_payload["event_id"]]["user_label"], "to_human")
            self.assertEqual(events2[r3.telemetry_payload["event_id"]]["feedback_source"], "implicit_negative_barge_in")

    def test_persisted_thresholds_and_startup_replay_and_bounded_weights(self):
        import json, tempfile
        from pathlib import Path
        from speech.filters import SpeechAddresseePipeline

        with tempfile.TemporaryDirectory() as tmp:
            tel_path = Path(tmp) / "events.jsonl"
            map_path = Path(tmp) / "intent.map"
            p1 = SpeechAddresseePipeline(
                voiceprint_path=Path(tmp) / "voices",
                telemetry_path=tel_path,
            )
            p1.intent_classifier.map_path = map_path

            for i in range(12):
                eid = p1.telemetry.log_event(f"check dronzer device {i}", "RESPOND", 0.85, 0.9, 0.8, 0.1)
                p1.record_feedback(eid, "to_ai")
            for i in range(10):
                eid = p1.telemetry.log_event(f"bhai kal milte {i}", "SILENCE", 0.15, 0.9, 0.1, -0.1)
                p1.record_feedback(eid, "to_human")

            res = p1.auto_calibrate()
            self.assertEqual(res["threshold_calibration"]["status"], "calibrated")
            thresh_file = tel_path.parent / "arbiter_thresholds.json"
            self.assertTrue(thresh_file.is_file())

            saved_t = json.loads(thresh_file.read_text(encoding="utf-8"))
            self.assertGreaterEqual(saved_t["high_threshold"], 0.60)
            self.assertLessEqual(saved_t["high_threshold"], 0.85)
            self.assertGreaterEqual(saved_t["low_threshold"], 0.35)
            self.assertLessEqual(saved_t["low_threshold"], 0.55)

            # Bounded weights must never collapse baseline_score or interrogative
            w = p1.intent_classifier.weights
            self.assertGreaterEqual(w["baseline_score"], 0.15)
            self.assertGreaterEqual(w["interrogative"], 0.20)
            self.assertLessEqual(w["peer_vocative_penalty"], 0.60)

            # New pipeline instance loads persisted thresholds & replays explicit labels into dynamic_model
            p2 = SpeechAddresseePipeline(
                voiceprint_path=Path(tmp) / "voices",
                telemetry_path=tel_path,
            )
            self.assertEqual(p2.arbiter.high_threshold, saved_t["high_threshold"])
            self.assertEqual(p2.arbiter.low_threshold, saved_t["low_threshold"])
            self.assertGreater(p2.intent_classifier.dynamic_model._ai_docs, 20)


if __name__ == "__main__":
    unittest.main()

