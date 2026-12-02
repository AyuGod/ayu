"""
A.Y.U. Output Sentinel — Echo Loop, Truncation, Streaming & Blank-Reply Guards (output_sentinel.py)
═════════════════════════════════════════════════════════════════════════════════════════════════
1. `detect_echo_loop`: Flags degenerate 60+ char / line-echo loops covering >= 50% of output.
2. `extract_visible_reply`: Strips `<think>` / `<reasoning>` scratchpads from complete text.
3. `StreamThoughtFilter`: Stateful chunk-by-chunk scrubber for streaming deltas.
4. `BlankReplyMonitor`: Detects deterministic empty completions (2 consecutive zero-output
   replies with matching signature) and bounds retries.
5. `LengthCutoffMonitor`: Handles `finish_reason == "length"` continuation and reasoning exhaustion.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

MIN_ECHO_CHECK_CHARS = 400
_ECHO_WINDOW_CHARS = 60
_MIN_ECHO_REPEATS = 5
_ECHO_COVERAGE_RATIO = 0.5

_THOUGHT_BLOCK_RE = re.compile(
    r"<(?:think|thinking|reasoning|thought|REASONING_SCRATCHPAD)[^>]*>.*?</(?:think|thinking|reasoning|thought|REASONING_SCRATCHPAD)>",
    re.IGNORECASE | re.DOTALL,
)
_OPEN_THOUGHT_RE = re.compile(
    r"<(?:think|thinking|reasoning|thought|REASONING_SCRATCHPAD)[^>]*>",
    re.IGNORECASE,
)


def extract_visible_reply(text: str) -> Tuple[str, bool]:
    """Return `(visible_text, had_thought_markup)` with reasoning blocks stripped."""
    if not text:
        return "", False
    had_thought = bool(_OPEN_THOUGHT_RE.search(text))
    cleaned = _THOUGHT_BLOCK_RE.sub("", text)
    m = _OPEN_THOUGHT_RE.search(cleaned)
    if m:
        cleaned = cleaned[: m.start()]
    return cleaned.strip(), had_thought


def _line_echo_dominated(text: str, n: int) -> bool:
    counts = Counter(norm for norm in (line.strip() for line in text.splitlines()) if norm)
    return any(
        c >= _MIN_ECHO_REPEATS and c * len(line) >= n * _ECHO_COVERAGE_RATIO
        for line, c in counts.items()
    )


def detect_echo_loop(text: str) -> bool:
    """
    True when a single 60+ char substring or normalized line recurs often enough
    to cover at least half of `text`.
    """
    if not isinstance(text, str):
        return False
    n = len(text)
    if n < MIN_ECHO_CHECK_CHARS:
        return False
    if _line_echo_dominated(text, n):
        return True

    window = _ECHO_WINDOW_CHARS
    needed = max(_MIN_ECHO_REPEATS, math.ceil(n * _ECHO_COVERAGE_RATIO / window))
    counts: Dict[str, int] = {}
    for i in range(n - window + 1):
        key = text[i : i + window]
        c = counts.get(key, 0) + 1
        if c >= needed:
            return True
        counts[key] = c
    return False


@dataclass(frozen=True)
class BlankAttemptRecord:
    model: str
    provider: str
    finish_reason: str
    usage_present: bool
    zero_output: bool

    @property
    def signature(self) -> Tuple[str, str, str]:
        return (self.model, self.provider, self.finish_reason)


class BlankReplyMonitor:
    """Tracks consecutive empty completions to short-circuit deterministic empty loops."""

    def __init__(self, max_retries: int = 2) -> None:
        self.max_retries = max(1, int(max_retries))
        self.consecutive_blanks: int = 0
        self.history: List[BlankAttemptRecord] = []

    def reset(self) -> None:
        self.consecutive_blanks = 0
        self.history.clear()

    def record_blank(
        self,
        *,
        model: str = "",
        provider: str = "",
        finish_reason: str = "stop",
        usage_tokens: Optional[Dict[str, int]] = None,
    ) -> str:
        """Return `"nudge"` if retry is allowed, or `"abort"` on deterministic/exhausted blanks."""
        usage_present = isinstance(usage_tokens, dict) and bool(usage_tokens)
        comp_tokens = int((usage_tokens or {}).get("completion_tokens") or 0) if usage_present else 0
        record = BlankAttemptRecord(
            model=model,
            provider=provider,
            finish_reason=finish_reason,
            usage_present=usage_present,
            zero_output=(usage_present and comp_tokens == 0),
        )
        self.history.append(record)
        self.consecutive_blanks += 1

        if len(self.history) >= 2:
            prev, curr = self.history[-2], self.history[-1]
            if prev.zero_output and curr.zero_output and prev.signature == curr.signature:
                return "abort"

        if self.consecutive_blanks > self.max_retries:
            return "abort"
        return "nudge"


@dataclass
class CutoffVerdict:
    action: str  # "continue" | "abort" | "ok"
    reason: str = ""
    assembled_text: str = ""


class LengthCutoffMonitor:
    """Manages bounded continuation on `finish_reason == "length"`."""

    def __init__(self, max_continuations: int = 3) -> None:
        self.max_continuations = max(1, int(max_continuations))
        self.continuations_used: int = 0
        self.segments: List[str] = []

    def reset(self) -> None:
        self.continuations_used = 0
        self.segments.clear()

    def evaluate(self, raw_text: str, finish_reason: str) -> CutoffVerdict:
        if finish_reason != "length":
            if self.segments:
                combined = "".join(self.segments) + (raw_text or "")
                self.reset()
                return CutoffVerdict(action="ok", assembled_text=combined)
            return CutoffVerdict(action="ok", assembled_text=raw_text or "")

        visible, had_thought = extract_visible_reply(raw_text or "")
        if detect_echo_loop(raw_text or ""):
            self.reset()
            return CutoffVerdict(
                action="abort",
                reason="Model output entered a degenerate echo loop and hit the token limit.",
            )

        if not visible and had_thought:
            self.reset()
            return CutoffVerdict(
                action="abort",
                reason="Model exhausted its output token budget on internal reasoning with no visible reply.",
            )

        if self.continuations_used >= self.max_continuations:
            combined = "".join(self.segments) + (raw_text or "")
            self.reset()
            return CutoffVerdict(
                action="abort",
                reason="Response remained truncated after maximum continuation attempts.",
                assembled_text=combined,
            )

        self.segments.append(raw_text or "")
        self.continuations_used += 1
        return CutoffVerdict(action="continue", assembled_text=raw_text or "")


class StreamThoughtFilter:
    """
    Stateful chunk-by-chunk filter for streaming `<think>` / `<reasoning>` blocks.
    Holds back only partial `<...` tag prefixes across chunk boundaries.
    """

    _TAG_NAMES = ("think", "thinking", "reasoning", "thought", "reason_scratchpad", "reasoning_scratchpad")
    _OPEN_TAGS = tuple(f"<{t}>" for t in _TAG_NAMES)
    _CLOSE_TAGS = tuple(f"</{t}>" for t in _TAG_NAMES)
    _MAX_TAG_LEN = max(len(t) for t in _OPEN_TAGS + _CLOSE_TAGS)

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._in_block = False
        self._buf = ""
        self._at_line_start = True

    def feed(self, delta: str) -> str:
        if not delta:
            return ""
        self._buf += delta
        out: List[str] = []

        while self._buf:
            low = self._buf.lower()
            if self._in_block:
                close_pos = -1
                close_len = 0
                for ctag in self._CLOSE_TAGS:
                    idx = low.find(ctag)
                    if idx != -1 and (close_pos == -1 or idx < close_pos):
                        close_pos = idx
                        close_len = len(ctag)
                if close_pos != -1:
                    self._buf = self._buf[close_pos + close_len :].lstrip(" \t\r\n")
                    self._in_block = False
                    self._at_line_start = True
                    continue
                if len(self._buf) > self._MAX_TAG_LEN:
                    self._buf = self._buf[-(self._MAX_TAG_LEN - 1) :]
                break

            lt = self._buf.find("<")
            if lt == -1:
                out.append(self._buf)
                self._at_line_start = self._buf.endswith(("\n", "\r"))
                self._buf = ""
                break

            if lt > 0:
                prefix = self._buf[:lt]
                out.append(prefix)
                last_nl = max(prefix.rfind("\n"), prefix.rfind("\r"))
                if last_nl != -1:
                    self._at_line_start = not prefix[last_nl + 1 :].strip()
                elif self._at_line_start:
                    self._at_line_start = not prefix.strip()
                self._buf = self._buf[lt:]
                low = self._buf.lower()

            matched_open = next((otag for otag in self._OPEN_TAGS if low.startswith(otag)), None)
            if matched_open is not None:
                if self._at_line_start:
                    self._in_block = True
                    self._buf = self._buf[len(matched_open) :]
                    continue
                out.append(self._buf[: len(matched_open)])
                self._at_line_start = False
                self._buf = self._buf[len(matched_open) :]
                continue

            if len(self._buf) < self._MAX_TAG_LEN and any(
                otag.startswith(low) for otag in self._OPEN_TAGS
            ):
                break

            out.append("<")
            self._at_line_start = False
            self._buf = self._buf[1:]

        return "".join(out)

    def flush(self) -> str:
        if self._in_block:
            self._buf = ""
            return ""
        rem = self._buf
        self._buf = ""
        return rem


__all__ = [
    "BlankAttemptRecord",
    "BlankReplyMonitor",
    "CutoffVerdict",
    "LengthCutoffMonitor",
    "MIN_ECHO_CHECK_CHARS",
    "StreamThoughtFilter",
    "detect_echo_loop",
    "extract_visible_reply",
]

