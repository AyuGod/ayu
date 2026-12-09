"""Unit tests for speech.transcript_normalizer and frontend_engine integration."""

from __future__ import annotations

import asyncio
import os
import time
import unittest
from collections import deque
from unittest.mock import AsyncMock, MagicMock, patch

from speech.transcript_normalizer import (
    _DEFAULT_MODEL_TIER,
    correct_transcript_from_context,
    normalize_user_transcript,
    normalize_user_transcript_async,
)


class TestTranscriptNormalizer(unittest.TestCase):
    def test_normalizes_phonetic_and_cross_lingual_slips(self) -> None:
        with patch(
            "speech.gemini.generate_text_response",
            return_value="terminate Discord",
        ) as mock_gen:
            out = normalize_user_transcript(
                "terminar de Discord",
                recent_turns=[
                    {"role": "user", "content": "check top 10 processes running"},
                    {"role": "assistant", "content": "Discord is using high memory."},
                ],
                is_voice=True,
            )
        self.assertEqual(out, "terminate Discord")
        self.assertTrue(mock_gen.called)

    def test_strips_wrapping_quotes(self) -> None:
        with patch(
            "speech.gemini.generate_text_response",
            return_value='"check top 10 processes running"',
        ):
            out = normalize_user_transcript("cheque top 10 processes running")
        self.assertEqual(out, "check top 10 processes running")

    def test_guards_against_overlong_hallucinated_reply(self) -> None:
        long_reply = "I am checking your top 10 processes now. " * 5
        with patch(
            "speech.gemini.generate_text_response",
            return_value=long_reply,
        ):
            out = normalize_user_transcript("cheque top 10 processes running")
        self.assertEqual(out, "cheque top 10 processes running")

    def test_skips_paths_and_urls_and_disabled_env(self) -> None:
        with patch("speech.gemini.generate_text_response") as mock_gen:
            self.assertEqual(
                normalize_user_transcript(r"Z:\A.Y.U.bkp\src\main.py"),
                r"Z:\A.Y.U.bkp\src\main.py",
            )
            self.assertEqual(
                normalize_user_transcript("https://example.com/test"),
                "https://example.com/test",
            )
            mock_gen.assert_not_called()

        with patch.dict(os.environ, {"AYU_TRANSCRIPT_NORMALIZER": "0"}):
            with patch("speech.gemini.generate_text_response") as mock_gen:
                self.assertEqual(
                    normalize_user_transcript("terminar de Discord"),
                    "terminar de Discord",
                )
                mock_gen.assert_not_called()

    def test_async_timeout_falls_back_to_raw(self) -> None:
        def slow_gen(*_args, **_kwargs) -> str:
            time.sleep(0.5)
            return "terminate Discord"

        async def _run() -> str:
            with patch("speech.gemini.generate_text_response", side_effect=slow_gen):
                return await normalize_user_transcript_async(
                    "terminar de Discord",
                    timeout_ms=50,
                )

        # timeout_ms=50 -> wait_for timeout = max(0.2, 0.35) = 0.35s < 0.5s
        out = asyncio.run(_run())
        self.assertEqual(out, "terminar de Discord")

    def test_context_entity_correction_fixes_secret_key_dogs_without_llm(self) -> None:
        recent = [
            {
                "role": "assistant",
                "content": (
                    "Boss, you received a document named SECRET_KEY docx "
                    "from the EMFT debbard 26-27 discussion."
                ),
            }
        ]
        # Deterministic corrector fixes it in <2ms even with no LLM
        fixed = correct_transcript_from_context(
            "Wait, what is Secret Key Dogs? Who sent it?",
            recent,
        )
        self.assertEqual(fixed, "Wait, what is SECRET_KEY.docx? Who sent it?")

        # And normalize_user_transcript preserves the context fix even if LLM fails/returns default
        with patch("speech.gemini.generate_text_response", side_effect=TimeoutError("504")):
            out = normalize_user_transcript(
                "Wait, what is Secret Key Dogs? Who sent it?",
                recent_turns=recent,
            )
        self.assertEqual(out, "Wait, what is SECRET_KEY.docx? Who sent it?")
        self.assertEqual(_DEFAULT_MODEL_TIER, "fast")


class TestFrontendEngineNormalizationWiring(unittest.TestCase):
    def _make_stub_engine(self):
        from speech.frontend_engine import LiveSessionEngine

        eng = LiveSessionEngine.__new__(LiveSessionEngine)
        eng._conversation = deque()
        eng._memory = MagicMock()
        eng._ui_logs = []
        eng._ui = lambda event, payload=None: eng._ui_logs.append((event, payload))
        eng.set_focus_mode = MagicMock()
        return eng

    def test_finalize_user_transcript_updates_conversation_and_memory(self) -> None:
        eng = self._make_stub_engine()
        entry = eng._record_message("user", "terminar de Discord", persist_memory=False)
        eng._ui("write_log", "User: terminar de Discord")

        async def _run() -> None:
            with patch(
                "speech.transcript_normalizer.normalize_user_transcript_async",
                new=AsyncMock(return_value="terminate Discord"),
            ):
                await eng._finalize_user_transcript("terminar de Discord", entry)

        asyncio.run(_run())

        self.assertEqual(entry["content"], "terminate Discord")
        self.assertEqual(list(eng._conversation)[-1]["content"], "terminate Discord")
        eng._memory.log_message.assert_called_once_with(
            role="user", content="terminate Discord"
        )
        self.assertIn(("write_log", "User: terminar de Discord"), eng._ui_logs)
        self.assertIn(("write_log", "User (clean): terminate Discord"), eng._ui_logs)

    def test_send_normalized_text_prompt_cleans_typed_chat(self) -> None:
        eng = self._make_stub_engine()
        eng._send_text = AsyncMock()

        async def _run() -> None:
            with patch(
                "speech.transcript_normalizer.normalize_user_transcript_async",
                new=AsyncMock(return_value="check top 10 processes"),
            ):
                await eng._send_normalized_text_prompt("chk top 10 proc")

        asyncio.run(_run())

        eng._send_text.assert_awaited_once_with(
            "check top 10 processes",
            record=True,
            allow_tools=True,
        )
        self.assertIn(("write_log", "User: chk top 10 proc"), eng._ui_logs)
        self.assertIn(("write_log", "User (clean): check top 10 processes"), eng._ui_logs)


if __name__ == "__main__":
    unittest.main()

