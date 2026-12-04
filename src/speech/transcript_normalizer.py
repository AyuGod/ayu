"""Lightweight context-aware transcript and prompt normalizer.

Rephrases noisy ASR transcriptions (e.g. phonetic homophones or cross-lingual
slips like "cheque" -> "check", "terminar de Discord" -> "terminate Discord")
and shorthand typed prompts into clean, unambiguous text for conversation
history, memory persistence, and downstream turns.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from collections.abc import Sequence

_LOG = logging.getLogger("transcript_normalizer")

_WIN_PATH_RE = re.compile(r"^[A-Za-z]:[\\/]")
_DEFAULT_TIMEOUT_MS = 1800
_DEFAULT_MODEL_TIER = "gemini-3.8-flash"

_PROMPT_TEMPLATE = (
    "You are a strict speech-to-text and shorthand normalizer.\n"
    "Rewrite the user's utterance into clear, natural English by fixing only:\n"
    "1. Phonetic/ASR misrecognitions (e.g., 'cheque' -> 'check', 'open dis code' -> 'open Discord').\n"
    "2. Accidental foreign-language ASR slips in an English command (e.g., 'terminar de Discord' -> 'terminate Discord').\n"
    "3. Obvious shorthand or typos (e.g., 'chk top 10 proc' -> 'check top 10 processes').\n\n"
    "Rules:\n"
    "- Preserve exact file paths, URLs, numbers, commands, and app/process names.\n"
    "- Do NOT answer the request, add commentary, or wrap the output in quotes.\n"
    "- If the input is already clear or is an intentional non-English sentence, return it unchanged.\n"
    "- Output ONLY the normalized user text.\n\n"
    "{context_block}"
    "User utterance ({source}): {raw_text}"
)


def is_normalizer_enabled() -> bool:
    """Return True unless transcript normalization is explicitly disabled."""
    flag = os.environ.get("AYU_TRANSCRIPT_NORMALIZER", "1").strip().lower()
    return flag not in ("0", "false", "no", "off")


def _should_skip(text: str) -> bool:
    if len(text) <= 2:
        return True
    if text.startswith(("http://", "https://", "/", "\\")):
        return True
    if _WIN_PATH_RE.match(text):
        return True
    return False


def _format_context(recent_turns: Sequence[dict[str, str]] | None) -> str:
    if not recent_turns:
        return ""
    lines: list[str] = []
    for turn in list(recent_turns)[-3:]:
        role = str(turn.get("role", "")).strip().capitalize() or "Turn"
        content = str(turn.get("content") or turn.get("text") or "").strip()
        if content:
            lines.append(f"- {role}: {content[:200]}")
    if not lines:
        return ""
    return "Recent conversation context:\n" + "\n".join(lines) + "\n\n"


def _sanitize_output(raw_text: str, candidate: str) -> str:
    cleaned = (candidate or "").strip()
    if not cleaned:
        return raw_text
    if (
        len(cleaned) >= 2
        and cleaned[0] == cleaned[-1]
        and cleaned[0] in ('"', "'")
    ):
        cleaned = cleaned[1:-1].strip()
    if not cleaned:
        return raw_text
    # Guard against model answering instead of normalizing
    max_len = max(int(len(raw_text) * 2.5), len(raw_text) + 40)
    if len(cleaned) > max_len:
        return raw_text
    return cleaned


def normalize_user_transcript(
    raw_text: str,
    recent_turns: Sequence[dict[str, str]] | None = None,
    *,
    is_voice: bool = True,
    timeout_ms: int = _DEFAULT_TIMEOUT_MS,
) -> str:
    """Synchronously normalize a raw voice transcript or typed prompt.

    Returns ``raw_text`` unchanged on skip, timeout, or API failure.
    """
    raw = (raw_text or "").strip()
    if not raw or not is_normalizer_enabled() or _should_skip(raw):
        return raw

    try:
        from google.genai import types
        from speech.gemini import generate_text_response
    except ImportError:
        return raw

    source = "voice ASR" if is_voice else "typed chat"
    prompt = _PROMPT_TEMPLATE.format(
        context_block=_format_context(recent_turns),
        source=source,
        raw_text=raw,
    )

    try:
        config = types.GenerateContentConfig(
            temperature=0.0,
            max_output_tokens=128,
        )
        result = generate_text_response(
            prompt,
            tier=_DEFAULT_MODEL_TIER,
            config=config,
            timeout_ms=timeout_ms,
            default=raw,
        )
        return _sanitize_output(raw, result)
    except Exception as exc:
        _LOG.debug("Transcript normalization failed (%s); using raw text.", exc)
        return raw


async def normalize_user_transcript_async(
    raw_text: str,
    recent_turns: Sequence[dict[str, str]] | None = None,
    *,
    is_voice: bool = True,
    timeout_ms: int = _DEFAULT_TIMEOUT_MS,
) -> str:
    """Asynchronously normalize a raw voice transcript or typed prompt."""
    raw = (raw_text or "").strip()
    if not raw or not is_normalizer_enabled() or _should_skip(raw):
        return raw

    timeout_s = max(0.2, (timeout_ms / 1000.0) + 0.3)
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(
                normalize_user_transcript,
                raw,
                recent_turns,
                is_voice=is_voice,
                timeout_ms=timeout_ms,
            ),
            timeout=timeout_s,
        )
    except Exception as exc:
        _LOG.debug("Async transcript normalization skipped (%s).", exc)
        return raw

