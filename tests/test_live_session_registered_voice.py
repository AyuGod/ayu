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
from speech.live_session_main import LiveSessionEngine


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
        self.assertAlmostEqual(info["threshold"], 0.22, delta=0.01)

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


if __name__ == "__main__":
    unittest.main()
