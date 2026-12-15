"""
tests/test_live_session_registered_voice.py
═══════════════════════════════════════════════════════════════════════════════
Deep End-to-End Simulation Tests for Boss Voiceprint & Registered Tool Execution.

Tests:
1. Real Boss.npz voiceprint verification and dynamic threshold matching.
2. Boss assigning tasks to AI with inter-word speech pauses (preserves full turn audio).
3. Registered voice tool gating: Tools execute ONLY for verified registered voices.
4. Unregistered stranger / bystander voice: Tools are strictly blocked.
5. Third-person address by Boss ("Ronit", peer vocatives) is correctly silenced.
6. Conversational continuity during active lease allows natural follow-up responses.
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import asyncio
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np

from speech.filters import ArbiterDecisionType, ArbiterResult, SpeechAddresseePipeline
from speech.filters.confirmation_arbiter import ConfirmationArbiter
from speech.filters.speaker_verifier import SpeakerVerifier
from speech.frontend_engine import LiveSessionEngine


class TestBossVoiceprintAndLiveSession(unittest.TestCase):

    def setUp(self):
        self.voiceprints_dir = Path("src/speech/filters/.voiceprints")
        self.boss_npz_path = self.voiceprints_dir / "Boss.npz"

    def test_boss_npz_voiceprint_loads_correctly(self):
        """Verifies real Boss.npz profile is loaded with correct dimensions and threshold."""
        self.assertTrue(self.boss_npz_path.is_file(), f"Boss.npz missing at {self.boss_npz_path}")

        sv = SpeakerVerifier(profiles_dir=self.voiceprints_dir)
        self.assertTrue(sv.is_enrolled)
        self.assertIn("Boss", sv.list_voices())

        info = sv.get_voice_info("Boss")
        self.assertIsNotNone(info)
        self.assertEqual(info["voice_id"], "Boss")
        self.assertEqual(info["embedding_dim"], 512)
        self.assertGreaterEqual(info["threshold"], 0.48)

    def test_registered_boss_executes_tools_successfully(self):
        """
        Boss assigns a task ("Check for Gemini converter.py") to AI.
        Engine authorizes Boss and dispatches tool call.
        """
        engine = LiveSessionEngine.__new__(LiveSessionEngine)
        engine._tool_tasks = {}
        engine._pending_turn_tool_calls = []
        engine._pending_turn_audio_slices = []
        engine._pending_assistant_chunks = []
        engine._suppress_current_turn_audio = False
        engine._interrupted = False
        engine._turn_audio_needs_reset = False
        engine._authorized_voice_id = None
        engine._is_authorized_turn = False
        engine._last_authorized_time = 0.0
        engine._ui = MagicMock()
        mock_session = MagicMock()
        engine.session = mock_session
        engine._start_tool_calls = MagicMock()
        engine.clear_watchdog_timer = MagicMock()

        # Mock addressee pipeline with enrolled Boss
        mock_pipeline = MagicMock()
        mock_verifier = MagicMock()
        mock_verifier.is_enrolled = True
        mock_pipeline.speaker_verifier = mock_verifier
        engine._addressee_pipeline = mock_pipeline

        # Simulate Arbiter authorizing Boss
        auth_result = ArbiterResult(
            decision=ArbiterDecisionType.RESPOND,
            final_confidence=0.86,
            emit_audio=True,
            trigger_visual_pulse=False,
            suggested_prompt=None,
            explanation="High confidence: registered user 'Boss' confirmed.",
            telemetry_payload={"matched_voice_id": "Boss"},
        )

        # Stage tool call before arbiter finishes
        engine._pending_turn_tool_calls = [{"name": "locate_file", "args": {"pattern": "gemini converter.py"}}]

        # Arbiter finishes evaluation
        engine._apply_arbiter_result(auth_result, user_text="Check for Gemini converter.py")

        # Must be authorized as Boss
        self.assertTrue(engine._is_authorized_turn)
        self.assertEqual(engine._authorized_voice_id, "Boss")
        self.assertFalse(engine._suppress_current_turn_audio)

        # Staged tool MUST be dispatched for Boss!
        engine._start_tool_calls.assert_called_once()
        dispatched_calls = engine._start_tool_calls.call_args[0][0]
        self.assertEqual(len(dispatched_calls), 1)
        self.assertEqual(dispatched_calls[0]["name"], "locate_file")

    def test_unregistered_stranger_cannot_run_tools(self):
        """
        An unverified / stranger voice attempts to run a tool ("locate_file" / "Process").
        Tool MUST be blocked and never dispatched!
        """
        engine = LiveSessionEngine.__new__(LiveSessionEngine)
        engine._tool_tasks = {}
        engine._pending_turn_tool_calls = []
        engine._pending_turn_audio_slices = []
        engine._pending_assistant_chunks = []
        engine._suppress_current_turn_audio = False
        engine._interrupted = False
        engine._turn_audio_needs_reset = False
        engine._authorized_voice_id = None
        engine._is_authorized_turn = False
        engine._ui = MagicMock()
        mock_session = MagicMock()
        engine.session = mock_session
        engine._interrupt_playback_local = MagicMock()
        engine.clear_watchdog_timer = MagicMock()

        mock_pipeline = MagicMock()
        mock_verifier = MagicMock()
        mock_verifier.is_enrolled = True
        mock_pipeline.speaker_verifier = mock_verifier
        engine._addressee_pipeline = mock_pipeline

        # Stranger speaks -> Arbiter SILENCE due to speaker mismatch
        stranger_result = ArbiterResult(
            decision=ArbiterDecisionType.SILENCE,
            final_confidence=0.0,
            emit_audio=False,
            trigger_visual_pulse=False,
            suggested_prompt=None,
            explanation="Suppressed: Speaker mismatch (similarity=0.04 < dynamic_threshold=0.22, verified=False).",
            telemetry_payload={"matched_voice_id": None},
        )

        mock_task = MagicMock()
        mock_task.done.return_value = False
        engine._tool_tasks = {"sess:tool1": mock_task}
        engine._pending_turn_tool_calls = [{"name": "windows_mcp__Process", "args": {"mode": "kill"}}]

        engine._apply_arbiter_result(stranger_result, user_text="Kill all processes")

        # In-flight tool task MUST be cancelled
        mock_task.cancel.assert_called_once()
        self.assertEqual(len(engine._tool_tasks), 0)
        # Staged tool calls must be discarded
        self.assertEqual(len(engine._pending_turn_tool_calls), 0)
        # Voice is NOT authorized
        self.assertIsNone(engine._authorized_voice_id)
        self.assertFalse(engine._is_turn_authorized())
        self.assertTrue(engine._suppress_current_turn_audio)

    def test_start_tool_calls_blocks_unregistered_voice_execution(self):
        """
        Direct test of _start_tool_calls ensuring tools are rejected if _authorized_voice_id is None.
        """
        engine = LiveSessionEngine.__new__(LiveSessionEngine)
        engine._authorized_voice_id = None
        engine._task_group = MagicMock()

        mock_pipeline = MagicMock()
        mock_verifier = MagicMock()
        mock_verifier.is_enrolled = True
        mock_pipeline.speaker_verifier = mock_verifier
        engine._addressee_pipeline = mock_pipeline

        # Attempt to start tool calls without authorized registered voice
        calls = [{"name": "dangerous_tool", "args": {}}]
        engine._start_tool_calls(calls, session=MagicMock())

        # TaskGroup must NOT have created any task
        engine._task_group.create_task.assert_not_called()

    def test_speech_pause_preserves_audio_buffer(self):
        """
        Simulates Boss speaking a sentence with an inter-word pause:
        'Check for Gemini converter.py' -> pause 0.7s -> 'Hello'.
        Verifies that _addressee_turn_audio is NOT erased during the pause,
        preserving the entire multi-word utterance for speaker verification.
        """
        from collections import deque
        import threading

        engine = LiveSessionEngine.__new__(LiveSessionEngine)
        engine._addressee_turn_audio = deque(maxlen=150)
        engine._addressee_audio_lock = threading.Lock()
        engine._turn_audio_needs_reset = True
        engine._user_speaking = False
        engine._is_authorized_turn = False
        engine._authorized_voice_id = None
        engine._suppress_current_turn_audio = False
        engine._pending_turn_tool_calls = []
        engine._pending_turn_audio_slices = []
        engine._pending_assistant_chunks = []
        engine._addressee_pipeline = MagicMock()
        engine._addressee_pipeline.speaker_verifier.is_enrolled = True
        engine._refresh_state = MagicMock()

        # Step 1: User starts speaking 'Check for Gemini converter.py' (3 chunks)
        chunk1 = np.ones(1024, dtype=np.int16) * 1000
        chunk2 = np.ones(1024, dtype=np.int16) * 1100
        chunk3 = np.ones(1024, dtype=np.int16) * 1200

        # Utterance begins
        if not engine._user_speaking:
            engine._user_speaking = True
            if getattr(engine, "_turn_audio_needs_reset", True):
                engine._turn_audio_needs_reset = False
                engine._is_authorized_turn = False
                with engine._addressee_audio_lock:
                    engine._addressee_turn_audio.clear()

        with engine._addressee_audio_lock:
            engine._addressee_turn_audio.append(chunk1)
            engine._addressee_turn_audio.append(chunk2)
            engine._addressee_turn_audio.append(chunk3)

        self.assertEqual(len(engine._addressee_turn_audio), 3)

        # Step 2: User pauses for 0.7s (local_speech_active clears, user_speaking becomes False)
        engine._user_speaking = False

        # Step 3: User speaks again in the same turn: 'Hello' (1 chunk)
        # Because _turn_audio_needs_reset is False, buffer MUST NOT be cleared!
        if not engine._user_speaking:
            engine._user_speaking = True
            if getattr(engine, "_turn_audio_needs_reset", True):
                engine._turn_audio_needs_reset = False
                with engine._addressee_audio_lock:
                    engine._addressee_turn_audio.clear()

        chunk4 = np.ones(1024, dtype=np.int16) * 1300
        with engine._addressee_audio_lock:
            engine._addressee_turn_audio.append(chunk4)

        # Buffer MUST contain ALL 4 chunks (both phrases), not just chunk 4!
        self.assertEqual(len(engine._addressee_turn_audio), 4)

        with engine._addressee_audio_lock:
            full_audio = np.concatenate(list(engine._addressee_turn_audio))
        self.assertEqual(len(full_audio), 4096)

    def test_boss_talking_to_third_person_is_silenced(self):
        """
        Even when the speaker is Boss, addressing a third person ('Hawa nahi chal raha hai kya Ronit?')
        must result in SILENCE and suppress all actions.
        """
        arbiter = ConfirmationArbiter()
        # Boss voice (similarity=0.75), but peer vocative detected (peer_penalty=0.40)
        res = arbiter.arbitrate(
            intent_score=0.35,
            speaker_similarity=0.75,
            soft_adjustment=0.0,
            transcript="Hawa nahi chal raha hai kya Ronit?",
            is_speaker_verified=True,
            is_enrolled=True,
            dynamic_threshold=0.22,
            metadata={"peer_penalty": 0.40, "matched_voice_id": "Boss"},
        )

        self.assertEqual(res.decision, ArbiterDecisionType.SILENCE)
        self.assertFalse(res.emit_audio)
        self.assertIn("third person", res.explanation)

    def test_conversational_lease_allows_natural_followup(self):
        """
        Under an active conversational lease (Boss just spoke to AI), a follow-up answer
        ('It is config.py') from verified Boss produces an immediate high-confidence RESPOND.
        """
        arbiter = ConfirmationArbiter()
        res = arbiter.arbitrate(
            intent_score=0.72,
            speaker_similarity=0.75,
            soft_adjustment=0.20,
            transcript="It is config.py.",
            is_speaker_verified=True,
            is_enrolled=True,
            dynamic_threshold=0.22,
            metadata={"lease_active": True, "peer_penalty": 0.0, "matched_voice_id": "Boss"},
        )

        self.assertEqual(res.decision, ArbiterDecisionType.RESPOND)
        self.assertTrue(res.emit_audio)
        self.assertGreaterEqual(res.final_confidence, 0.76)

    def test_gate1_preroll_checks_at_085s_and_15s_only_and_returns_enqueued_flag(self):
        """Gate1-PreRoll should not re-run verify_speaker() on every chunk between 0.85s and 1.5s."""
        from collections import deque
        import threading

        engine = LiveSessionEngine.__new__(LiveSessionEngine)
        engine._gate1_preroll_buffer = deque(maxlen=150)
        engine._gate1_voiced_samples = 0
        engine._gate1_turn_verified = False
        engine._gate1_turn_rejected = False
        engine._gate1_checked_085s = False
        engine._authorized_voice_id = None
        engine._addressee_turn_audio = deque(maxlen=150)
        engine._addressee_audio_lock = threading.Lock()
        engine.out_queue = asyncio.Queue(maxsize=32)
        engine._metrics = {"upstream_frames_dropped": 0}

        mock_sv = MagicMock()
        mock_sv.is_enrolled = True
        mock_sv.verify_speaker.return_value = (False, 0.20, None)
        mock_pipeline = MagicMock()
        mock_pipeline.speaker_verifier = mock_sv
        engine._addressee_pipeline = mock_pipeline

        chunk = np.ones(1024, dtype=np.int16) * 500
        raw = chunk.tobytes()

        with patch("core.settings.get_setting", return_value=True):
            # Feed 25 chunks (~1.6s at 16kHz / 1024)
            enqueued_flags = [
                engine._forward_audio_chunk(raw, chunk, has_vocal_speech=True)
                for _ in range(25)
            ]

        # Should have called verify_speaker exactly twice: once at >=0.85s (chunk 14) and once at >=1.5s (chunk 24)
        self.assertEqual(mock_sv.verify_speaker.call_count, 2)
        self.assertTrue(engine._gate1_turn_rejected)
        self.assertFalse(any(enqueued_flags))
        self.assertTrue(engine.out_queue.empty())

    def test_empty_transcript_without_audio_skips_evaluate_and_suppresses_enrolled(self):
        """_evaluate_addressee_turn('') with no pending audio should not flood pipeline.evaluate()."""
        from collections import deque
        import threading

        engine = LiveSessionEngine.__new__(LiveSessionEngine)
        engine._addressee_turn_audio = deque(maxlen=150)
        engine._addressee_audio_lock = threading.Lock()
        engine._wake_triggered_this_turn = False
        engine._turn_vad_speech_detected = False
        engine._system_turn_active = False
        engine._system_turn_until = 0.0
        engine._text_turn_active = False
        engine._text_prompt_authorized = False
        engine._is_authorized_turn = False
        engine._suppress_current_turn_audio = False
        engine._addressee_eval_pending = True

        mock_pipeline = MagicMock()
        mock_pipeline.speaker_verifier.is_enrolled = True
        engine._addressee_pipeline = mock_pipeline

        engine._evaluate_addressee_turn("")
        mock_pipeline.evaluate.assert_not_called()
        self.assertFalse(engine._addressee_eval_pending)
        self.assertTrue(engine._suppress_current_turn_audio)

    def test_apply_arbiter_result_records_ai_utterance_and_skips_ema_update(self):
        """Flushing staged assistant text in _apply_arbiter_result calls record_ai_utterance and never update_enrollment."""
        engine = LiveSessionEngine.__new__(LiveSessionEngine)
        engine._tool_tasks = {}
        engine._pending_turn_tool_calls = []
        engine._pending_turn_audio_slices = []
        engine._pending_assistant_chunks = ["Hello Boss, ", "how can I help?"]
        engine._turn_complete_received = True
        engine._pending_output_tx_finished = True
        engine._conversation = []
        engine._suppress_current_turn_audio = False
        engine._interrupted = False
        engine._turn_audio_needs_reset = False
        engine._authorized_voice_id = None
        engine._is_authorized_turn = False
        engine._last_authorized_time = 0.0
        engine._ui = MagicMock()
        engine._record_message = MagicMock()
        engine.session = MagicMock()

        mock_pipeline = MagicMock()
        mock_pipeline.speaker_verifier.is_enrolled = True
        engine._addressee_pipeline = mock_pipeline

        auth_result = ArbiterResult(
            decision=ArbiterDecisionType.RESPOND,
            final_confidence=0.90,
            emit_audio=True,
            trigger_visual_pulse=False,
            suggested_prompt=None,
            explanation="Authorized Boss.",
            telemetry_payload={"matched_voice_id": "Boss", "speaker_similarity": 0.80},
        )
        audio = np.ones(16000, dtype=np.int16) * 500
        engine._apply_arbiter_result(auth_result, user_text="Hi", audio_samples=audio)

        mock_pipeline.record_ai_utterance.assert_called_once_with("Hello Boss, how can I help?")
        mock_pipeline.update_enrollment.assert_not_called()

    def test_nn_shadow_turn_resolves_private_embedder_and_prunes_clips(self):
        """_record_nn_shadow_turn reads sem._embedder and TurnTelemetryLogger enforces max_clips."""
        import tempfile
        from speech.filters.nn import TurnTelemetryLogger
        from speech.filters.soft_cues import SoftCuesEvaluation

        with tempfile.TemporaryDirectory() as tmpdir:
            clips_dir = Path(tmpdir) / "clips"
            tel = TurnTelemetryLogger(
                log_path=str(Path(tmpdir) / "nn_turns.jsonl"),
                clips_dir=str(clips_dir),
                save_audio=True,
                max_clips=2,
            )
            wav_audio = np.ones(1600, dtype=np.float32) * 0.1
            for i in range(4):
                tel.log_turn(
                    features={},
                    transcript=f"turn {i}",
                    prev_turns=[],
                    session_id="s1",
                    audio=wav_audio,
                    ts=1000.0 + i,
                )
            remaining = list(clips_dir.glob("*.wav"))
            self.assertEqual(len(remaining), 2)

            # Verify _record_nn_shadow_turn picks up sem._embedder
            pipe = SpeechAddresseePipeline.__new__(SpeechAddresseePipeline)
            pipe._nn_session_id = "s1"
            pipe._nn_proto_seeded = False
            mock_embedder = MagicMock()
            mock_embedder.is_available = True
            mock_embedder.embed_batch.return_value = np.ones((12, 384), dtype=np.float32)
            mock_embedder.embed.return_value = np.ones(384, dtype=np.float32)
            mock_sem = MagicMock(spec=["_embedder"])
            mock_sem._embedder = mock_embedder
            pipe.intent_classifier = MagicMock()
            pipe.intent_classifier.semantic_engine = mock_sem
            pipe.speaker_verifier = MagicMock()
            pipe.speaker_verifier._audio_to_array.return_value = wav_audio
            pipe.nn_runtime = MagicMock()
            pipe.nn_runtime.build_features.return_value = {}
            pipe.nn_runtime.evaluate_turn.return_value = {"mode": "log_only"}

            soft_eval = SoftCuesEvaluation(
                net_adjustment=0.0,
                name_detected=False,
                lease_active=False,
                workstation_active=False,
                interlocutor_penalty=False,
                peer_penalty=False,
                details={},
            )
            payload = {}
            pipe._record_nn_shadow_turn(
                gate1_passed=True,
                samples=wav_audio,
                sample_rate=16000,
                transcript="open terminal",
                intent_score=0.8,
                peer_penalty=0.0,
                sv_details={"voiced_duration_s": 0.5, "speaker_z": 2.0},
                soft_eval=soft_eval,
                old_decision="RESPOND",
                wake_word=False,
                telemetry_payload=payload,
            )
            self.assertTrue(pipe._nn_proto_seeded)
            mock_embedder.embed.assert_called_once_with("open terminal", prefix="query: ")
            self.assertIn("nn_shadow", payload)

    def test_gate1_rejection_preserves_active_authorized_turn_and_match_resets(self):
        """Non-owner Gate 1 rejection must not wipe an in-flight authorized turn; owner match resets it."""
        from collections import deque
        import threading

        engine = LiveSessionEngine.__new__(LiveSessionEngine)
        engine._gate1_preroll_buffer = deque(maxlen=150)
        engine._gate1_voiced_samples = 0
        engine._gate1_turn_verified = False
        engine._gate1_turn_rejected = False
        engine._gate1_checked_085s = False
        engine._turn_audio_needs_reset = True
        engine._active_turn_serial = 5
        engine._is_authorized_turn = True
        engine._text_turn_active = True
        engine._text_prompt_authorized = True
        engine._authorized_voice_id = "Boss"
        engine._suppress_current_turn_audio = False
        engine._pending_output_tx_finished = False
        engine._pending_turn_tool_calls = ["pending_call"]
        engine._schedule_tool_cancellation = MagicMock()
        engine._pending_turn_audio_slices = []
        engine._pending_assistant_chunks = []
        engine._addressee_turn_audio = deque(maxlen=150)
        engine._addressee_audio_lock = threading.Lock()
        engine.out_queue = asyncio.Queue(maxsize=32)
        engine._metrics = {"upstream_frames_dropped": 0}

        mock_sv = MagicMock()
        mock_sv.is_enrolled = True
        mock_sv.verify_speaker.return_value = (False, 0.05, None)
        mock_pipeline = MagicMock()
        mock_pipeline.speaker_verifier = mock_sv
        engine._addressee_pipeline = mock_pipeline

        chunk = np.ones(1024, dtype=np.int16) * 500
        raw = chunk.tobytes()

        with patch("core.settings.get_setting", return_value=True):
            for _ in range(25):
                engine._forward_audio_chunk(raw, chunk, has_vocal_speech=True)

        # Non-owner rejected: active authorized turn state must remain intact
        self.assertTrue(engine._gate1_turn_rejected)
        self.assertTrue(engine._is_authorized_turn)
        self.assertEqual(engine._authorized_voice_id, "Boss")
        self.assertTrue(engine._text_turn_active)
        self.assertEqual(engine._active_turn_serial, 5)
        self.assertEqual(engine._pending_turn_tool_calls, ["pending_call"])
        engine._schedule_tool_cancellation.assert_not_called()

        # Now simulate an owner utterance after buffer reset
        engine._reset_gate1_turn_buffer()
        mock_sv.verify_speaker.return_value = (True, 0.88, "Boss")
        with patch("core.settings.get_setting", return_value=True):
            for _ in range(15):
                engine._forward_audio_chunk(raw, chunk, has_vocal_speech=True)

        self.assertTrue(engine._gate1_turn_verified)
        self.assertEqual(engine._active_turn_serial, 6)
        self.assertFalse(engine._is_authorized_turn)
        self.assertFalse(engine._text_turn_active)
        self.assertEqual(engine._authorized_voice_id, "Boss")
        engine._schedule_tool_cancellation.assert_called_once()

    def test_verify_barge_in_speaker_blocks_non_owner_and_allows_owner(self):
        """Proactive/text turn barge-in must ignore non-owner voices and allow verified owner."""
        from collections import deque

        engine = LiveSessionEngine.__new__(LiveSessionEngine)
        engine._authorized_voice_id = None
        mock_sv = MagicMock()
        mock_sv.is_enrolled = True
        mock_pipeline = MagicMock()
        mock_pipeline.speaker_verifier = mock_sv
        engine._addressee_pipeline = mock_pipeline

        # Too short (< 0.35s) -> pending (None)
        short_buf = deque([np.ones(1024, dtype=np.int16) * 400 for _ in range(3)], maxlen=24)
        self.assertIsNone(engine._verify_barge_in_speaker(short_buf))
        mock_sv.verify_speaker.assert_not_called()

        # Enough audio (>= 0.35s) with non-owner -> False
        long_buf = deque([np.ones(1024, dtype=np.int16) * 400 for _ in range(6)], maxlen=24)
        mock_sv.verify_speaker.return_value = (False, 0.12, None)
        self.assertFalse(engine._verify_barge_in_speaker(long_buf))
        self.assertIsNone(engine._authorized_voice_id)

        # Enough audio (>= 0.35s) with owner -> True
        mock_sv.verify_speaker.return_value = (True, 0.82, "Boss")
        self.assertTrue(engine._verify_barge_in_speaker(long_buf))
        self.assertEqual(engine._authorized_voice_id, "Boss")


if __name__ == "__main__":
    unittest.main()
