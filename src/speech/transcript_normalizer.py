"""Lightweight context-aware transcript and prompt normalizer.

Rephrases noisy ASR transcriptions (e.g. phonetic homophones or cross-lingual
slips like "cheque" -> "check", "terminar de Discord" -> "terminate Discord")
and shorthand typed prompts into clean, unambiguous text for conversation
history, memory persistence, and downstream turns.
"""

from __future__ import annotations

import asyncio
import difflib
import logging
import os
from collections.abc import Sequence

_LOG = logging.getLogger("transcript_normalizer")

_DEFAULT_TIMEOUT_MS = 1800
_DEFAULT_MODEL_TIER = "fast"

_STOPWORDS: frozenset[str] = frozenset({
    "a", "an", "the", "is", "are", "was", "were", "what", "who", "where", "when",
    "why", "how", "which", "that", "this", "it", "in", "on", "at", "to", "for",
    "of", "from", "with", "by", "and", "or", "but", "not", "do", "did", "does",
    "wait", "please", "can", "you", "me", "my", "your", "sent", "send", "boss",
})

_PROMPT_TEMPLATE = (
    "You are a strict speech-to-text and shorthand normalizer.\n"
    "Rewrite the user's utterance into clear, natural English by fixing only:\n"
    "1. Phonetic/ASR misrecognitions (e.g., 'cheque' -> 'check', 'open dis code' -> 'open Discord').\n"
    "2. Accidental foreign-language ASR slips in an English command (e.g., 'terminar de Discord' -> 'terminate Discord').\n"
    "3. Obvious shorthand or typos (e.g., 'chk top 10 proc' -> 'check top 10 processes').\n"
    "4. Context-grounded filenames, extensions, contacts, and terms from Recent conversation context "
    "(e.g., 'Secret Key Dogs' when context mentions 'SECRET_KEY docx' -> 'SECRET_KEY.docx').\n\n"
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
    if len(text) >= 3 and text[0].isalpha() and text[1] == ":" and text[2] in ("/", "\\"):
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


def _slug(text: str) -> str:
    return "".join(ch for ch in (text or "").lower() if ch.isalnum())


def _phonetic_key(text: str) -> str:
    """Compute a dynamic phonetic consonant skeleton for ASR homophone matching."""
    s = _slug(text)
    if not s:
        return ""
    for src, dst in (("ph", "f"), ("qu", "kw"), ("ck", "k"), ("cx", "ks"), ("x", "ks")):
        s = s.replace(src, dst)
    mapped: list[str] = []
    for idx, ch in enumerate(s):
        if ch in "aeiouy" and idx > 0:
            continue
        if ch in ("c", "q", "g"):
            ch = "k"
        elif ch == "z":
            ch = "s"
        elif ch == "v":
            ch = "f"
        if not mapped or mapped[-1] != ch:
            mapped.append(ch)
    return "".join(mapped)


def _scan_tokens(text: str) -> list[tuple[int, int, str]]:
    """Return (start, end, token) spans for word/identifier tokens without regex."""
    spans: list[tuple[int, int, str]] = []
    n = len(text)
    i = 0
    while i < n:
        while i < n and not (text[i].isalnum() or text[i] in "_.-"):
            i += 1
        start = i
        while i < n and (text[i].isalnum() or text[i] in "_.-"):
            i += 1
        raw_tok = text[start:i]
        # Trim trailing/leading punctuation dots/hyphens so sentence periods stay outside
        trimmed = raw_tok.strip(".-")
        if trimmed:
            lead = raw_tok.find(trimmed)
            spans.append((start + lead, start + lead + len(trimmed), trimmed))
    return spans


def _is_salient_token(tok: str) -> bool:
    """True for identifiers, filenames, numbers, or capitalized/mixed-case terms."""
    if len(tok) < 3 or tok.lower() in _STOPWORDS:
        return False
    return (
        any(ch in tok for ch in "._-/\\")
        or any(ch.isdigit() for ch in tok)
        or not tok.islower()
    )


def _extract_context_entities(recent_turns: Sequence[dict[str, str]] | None) -> list[tuple[str, str, str]]:
    """Dynamically extract (slug, phonetic_key, canonical) entities from recent turns."""
    if not recent_turns:
        return []
    entities: dict[str, str] = {}
    for turn in list(recent_turns)[-4:]:
        content = str(turn.get("content") or turn.get("text") or "").strip()
        if not content:
            continue
        toks = [t[2] for t in _scan_tokens(content)]
        for idx, tok in enumerate(toks):
            if not _is_salient_token(tok):
                continue
            # Single salient token (e.g. SECRET_KEY.docx, SECRET_KEY, EMFT)
            s1 = _slug(tok)
            if len(s1) >= 4:
                entities.setdefault(s1, tok)
            # Pair with adjacent token (e.g. "SECRET_KEY docx" -> "SECRET_KEY.docx", "EMFT debbard")
            if idx + 1 < len(toks):
                nxt = toks[idx + 1]
                if nxt.lower() not in _STOPWORDS and len(nxt) >= 2:
                    if ("_" in tok or "-" in tok) and nxt.isalnum() and nxt.islower() and 2 <= len(nxt) <= 5:
                        canon = f"{tok}.{nxt}"
                    else:
                        canon = f"{tok} {nxt}"
                    s2 = _slug(canon)
                    if len(s2) >= 5:
                        entities.setdefault(s2, canon)
    ordered = sorted(entities.items(), key=lambda item: -len(item[0]))
    return [(slug, _phonetic_key(slug), canon) for slug, canon in ordered]


def correct_transcript_from_context(
    raw_text: str,
    recent_turns: Sequence[dict[str, str]] | None = None,
) -> str:
    """Fast (<2ms) dynamic ASR correction against recent conversation entities."""
    raw = (raw_text or "").strip()
    if not raw or not recent_turns or not is_normalizer_enabled() or _should_skip(raw):
        return raw

    entities = _extract_context_entities(recent_turns)
    if not entities:
        return raw

    tokens = _scan_tokens(raw)
    if not tokens:
        return raw

    best_replacements: list[tuple[int, int, str, float]] = []
    n_tok = len(tokens)
    for i in range(n_tok):
        if tokens[i][2].lower() in _STOPWORDS:
            continue
        for span_len in range(4, 0, -1):
            j = i + span_len
            if j > n_tok:
                continue
            if tokens[j - 1][2].lower() in _STOPWORDS:
                continue
            raw_span = raw[tokens[i][0] : tokens[j - 1][1]]
            span_slug = _slug(raw_span)
            if len(span_slug) < 5:
                continue
            span_phon = _phonetic_key(span_slug)

            for ent_slug, ent_phon, canon in entities:
                if raw_span == canon:
                    continue
                char_ratio = difflib.SequenceMatcher(None, span_slug, ent_slug).ratio()
                phon_ratio = (
                    difflib.SequenceMatcher(None, span_phon, ent_phon).ratio()
                    if span_phon and ent_phon
                    else 0.0
                )
                combined = 0.45 * char_ratio + 0.55 * phon_ratio
                if char_ratio >= 0.84 or (phon_ratio >= 0.90 and char_ratio >= 0.72) or combined >= 0.86:
                    best_replacements.append((tokens[i][0], tokens[j - 1][1], canon, combined + 0.12 * span_len))
                    break

    if not best_replacements:
        return raw

    best_replacements.sort(key=lambda item: -item[3])
    chosen: list[tuple[int, int, str]] = []
    for start, end, canon, _ in best_replacements:
        if any(not (end <= cs or start >= ce) for cs, ce, _ in chosen):
            continue
        chosen.append((start, end, canon))

    chosen.sort(key=lambda item: item[0], reverse=True)
    out = raw
    for start, end, canon in chosen:
        out = out[:start] + canon + out[end:]
    return out


def normalize_user_transcript(
    raw_text: str,
    recent_turns: Sequence[dict[str, str]] | None = None,
    *,
    is_voice: bool = True,
    timeout_ms: int = _DEFAULT_TIMEOUT_MS,
) -> str:
    """Synchronously normalize a raw voice transcript or typed prompt.

    Applies fast deterministic context-entity correction first, then optionally
    refines with the fast LLM fallback ladder. Returns context-corrected text
    on LLM timeout or API failure.
    """
    raw = (raw_text or "").strip()
    if not raw or not is_normalizer_enabled() or _should_skip(raw):
        return raw

    contextual = correct_transcript_from_context(raw, recent_turns)

    try:
        from google.genai import types
        from speech.gemini import generate_text_response
    except ImportError:
        return contextual

    source = "voice ASR" if is_voice else "typed chat"
    prompt = _PROMPT_TEMPLATE.format(
        context_block=_format_context(recent_turns),
        source=source,
        raw_text=contextual,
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
            default=contextual,
        )
        return _sanitize_output(contextual, result)
    except Exception as exc:
        _LOG.debug("Transcript normalization failed (%s); using contextual text.", exc)
        return contextual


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

    contextual = correct_transcript_from_context(raw, recent_turns)
    timeout_s = max(0.2, (timeout_ms / 1000.0) + 0.3)
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(
                normalize_user_transcript,
                contextual,
                recent_turns,
                is_voice=is_voice,
                timeout_ms=timeout_ms,
            ),
            timeout=timeout_s,
        )
    except Exception as exc:
        _LOG.debug("Async transcript normalization skipped (%s).", exc)
        return contextual

