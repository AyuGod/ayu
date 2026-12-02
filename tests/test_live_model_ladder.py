"""
tests/test_live_model_ladder.py
═══════════════════════════════════════════════════════════════════════════════
Verification suite for:
1. Model ladder coverage for Gemini 3.8 Flash, 3.6 Flash, 3.5 Flash Lite, 3.1 Flash Lite, 3 Flash
2. Live WebSocket candidate resolution, cooldown filtering, and Flash-to-Live alias mapping
3. LiveSessionEngine model ladder integration via speech.gemini
4. Staged tool call deduplication (preventing duplicate locate_file runs)
5. Multi-tool batch response consolidation (preventing repeated model speech)
6. Cross-turn tool response suppression (preventing stale tool leakage into new turns)
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_SRC = _PROJECT_ROOT / "src"
for p in (_SRC, _PROJECT_ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from speech import gemini
from speech.live_session_main import LiveSessionEngine, HeadlessSessionUI


class TestLiveModelLadder(unittest.TestCase):
    """Test model ladders and fallback progression."""

    def setUp(self):
        with gemini._REGISTRY_LOCK:
            gemini._COOLDOWN_REGISTRY.clear()

    def tearDown(self):
        with gemini._REGISTRY_LOCK:
            gemini._COOLDOWN_REGISTRY.clear()

    def test_all_user_models_present_in_ladders(self):
        """All models from user screenshot must be present in FAST, SMART, and SEARCH ladders."""
        required_models = [
            "gemini-3.8-flash",
            "gemini-3.6-flash",
            "gemini-3.5-flash-lite",
            "gemini-3.1-flash-lite",
            "gemini-3-flash",
        ]
        for tier in (gemini.FAST, gemini.SMART, gemini.SEARCH):
            ladder = gemini._LADDERS.get(tier, ())
            for model in required_models:
                self.assertIn(
                    model,
                    ladder,
                    f"Model {model} must be present in ladder for tier {tier}",
                )

    def test_live_models_include_native_audio_fallbacks(self):
        """LIVE_MODELS must include the GA live models and native audio fallbacks."""
        ladder = gemini.get_live_model_ladder()
        self.assertIn("gemini-3.8-live", ladder)
        self.assertIn("gemini-3.8-live-extended-thinking", ladder)
        self.assertIn("gemini-3.1-flash-live-preview", ladder)
        self.assertIn("gemini-2.5-flash-native-audio-latest", ladder)

    def test_flash_to_live_alias_mapping(self):
        """Requesting a Flash model for Live WebSocket must map to its Live equivalent."""
        candidates = gemini.get_live_model_candidates("gemini-3.8-flash")
        # Primary candidate should be gemini-3.8-live
        self.assertEqual(candidates[0], "gemini-3.8-live")
        self.assertIn("gemini-3.8-flash", candidates)

        lite_candidates = gemini.get_live_model_candidates("gemini-3.5-flash-lite")
        self.assertEqual(lite_candidates[0], "gemini-3.1-flash-live-preview")

    def test_cooldown_excludes_failing_model(self):
        """Models under cooldown must be bypassed in candidate list."""
        model = "gemini-3.8-live"
        gemini.apply_endpoint_cooldown(model, seconds=60)
        self.assertTrue(gemini.is_endpoint_cooling(model))
        candidates = gemini.get_live_model_candidates(model)
        # The cooling model should NOT be first candidate
        self.assertNotEqual(candidates[0], model)


class TestLiveSessionToolStagingAndDeduplication(unittest.IsolatedAsyncioTestCase):
    """Test tool staging, deduplication, and turn synchronization in LiveSessionEngine."""

    async def asyncSetUp(self):
        self.ui = HeadlessSessionUI()
        self.engine = LiveSessionEngine(ui=self.ui)
        self.engine._task_group = MagicMock()
        self.mock_session = MagicMock()
        self.engine.session = self.mock_session
        self.engine._authorized_voice_id = "Boss"

    async def test_stage_unique_tool_calls_deduplicates(self):
        """Duplicate tool calls with same ID or name+args must not be enqueued twice."""
        call1 = SimpleNamespace(id="call_123", name="locate_file", args={"pattern": "echo.py"})
        call2 = SimpleNamespace(id="call_123", name="locate_file", args={"pattern": "echo.py"})
        call3 = SimpleNamespace(id="call_456", name="locate_file", args={"pattern": "echo.py"})

        self.engine._stage_unique_tool_calls([call1, call2, call3])
        # Only 1 unique locate_file call for "echo.py" should be staged
        self.assertEqual(len(self.engine._pending_turn_tool_calls), 1)

    async def test_batch_tool_responses_sent_in_single_message(self):
        """Multiple tool calls in a batch must be sent in a single send_tool_response to avoid duplicate model speech."""
        call1 = SimpleNamespace(id="call_1", name="tool_a", args={})
        call2 = SimpleNamespace(id="call_2", name="tool_b", args={})

        async def fake_dispatch(call):
            resp = MagicMock()
            resp.id = call.id
            resp.name = call.name
            return resp

        self.engine.dispatch_tool_call = AsyncMock(side_effect=fake_dispatch)
        self.engine._send = AsyncMock()

        await self.engine._execute_and_reply_tool_calls(
            [call1, call2],
            session=self.mock_session,
            turn_serial=0,
        )

        # _send should have been called ONCE with both responses
        self.assertEqual(self.engine._send.call_count, 1)
        args, kwargs = self.engine._send.call_args
        self.assertEqual(args[1], "send_tool_response")
        self.assertEqual(len(kwargs["function_responses"]), 2)

    async def test_stale_turn_tool_response_is_discarded(self):
        """Tool responses from an older turn must not be sent if user starts a new turn."""
        call = SimpleNamespace(id="call_old", name="locate_file", args={"pattern": "echo.py"})

        self.engine.dispatch_tool_call = AsyncMock(return_value=MagicMock())
        self.engine._send = AsyncMock()

        # Dispatched during turn 1
        turn_serial = 1
        self.engine._active_turn_serial = 2  # Turn advanced to 2 in the meantime!

        await self.engine._execute_and_reply_tool_calls(
            [call],
            session=self.mock_session,
            turn_serial=turn_serial,
        )

        # _send should NOT have been called because turn is stale
        self.assertEqual(self.engine._send.call_count, 0)


if __name__ == "__main__":
    unittest.main()
