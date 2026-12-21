"""
A.Y.U. Token Window & Proactive Compaction Engine (token_window.py)
═══════════════════════════════════════════════════════════════════
Deterministic multi-turn token budgeting for `DevAgent`:
1. Usage telemetry (`prompt_tokens`, `completion_tokens`, `total_tokens`) + char estimation.
2. Proactive pruning (`proactive_prune`): Zero-cost shrinking of oversized aged `role="tool"`
   outputs (> 1,200 chars) outside the active tail before hitting compaction threshold.
3. Layer 1 (`prune_aged_observations`): Zero-cost deterministic shrinking of stale tool rows (> 800 chars).
4. Layer 2 (`compact_transcript`): Bounded LLM summary over tool-batch-safe slice.
5. Tool-seam advisory queue: Attaches guidance inside trailing `role="tool"` results
   so provider prefix caches remain intact.
"""

from __future__ import annotations

import copy
import logging
from collections.abc import Callable, Coroutine
from typing import Any

from helpers.agent.context.transcript_hygiene import align_compaction_slice
from tools.registry.runtime_utils import redact_secrets

logger = logging.getLogger("AYU.Agent.TokenWindow")

DIGEST_MAX_CHARS = 6_000
_DIGEST_HEAD_CHARS = 4_000
_DIGEST_TAIL_CHARS = 1_500
_AGED_TOOL_CHAR_LIMIT = 800
_PROACTIVE_TOOL_CHAR_LIMIT = 1_200
_AGED_TOOL_HEAD = 260
_AGED_TOOL_TAIL = 220


def count_transcript_tokens(messages: list[dict[str, Any]]) -> int:
    """Estimate token usage across OpenAI-format messages (~3.8 chars/token + overhead)."""
    total_chars = 0
    for m in messages:
        content = m.get("content")
        if isinstance(content, str):
            total_chars += len(content)
        elif isinstance(content, list):
            for part in content:
                if isinstance(part, dict):
                    total_chars += len(str(part.get("text") or ""))
        for tc in m.get("tool_calls") or []:
            fn = tc.get("function") or {}
            total_chars += len(str(fn.get("name") or "")) + len(str(fn.get("arguments") or ""))
        total_chars += 24
    return max(1, int(total_chars / 3.8))


def clean_digest_text(raw_text: str) -> str:
    """Redact secrets and clamp summary length cleanly with head+tail preservation."""
    cleaned = redact_secrets((raw_text or "").strip(), strip_ansi=True)
    if len(cleaned) <= DIGEST_MAX_CHARS:
        return cleaned
    return (
        cleaned[:_DIGEST_HEAD_CHARS]
        + "\n...[context digest middle elided]...\n"
        + cleaned[-_DIGEST_TAIL_CHARS:]
    )


def prune_aged_observations(
    messages: list[dict[str, Any]],
    *,
    protect_head: int = 2,
    protect_tail: int = 6,
    char_limit: int = _AGED_TOOL_CHAR_LIMIT,
) -> tuple[list[dict[str, Any]], int]:
    """
    Deterministically compact bulky old `role="tool"` observations outside `[0:protect_head]`
    and `[-protect_tail:]` without calling any LLM. Returns `(new_messages, pruned_count)`.
    """
    total = len(messages)
    cutoff_hi = total - max(0, protect_tail)
    if cutoff_hi <= protect_head:
        return list(messages), 0

    out: list[dict[str, Any]] = []
    pruned = 0
    for idx, msg in enumerate(messages):
        if (
            protect_head <= idx < cutoff_hi
            and isinstance(msg, dict)
            and msg.get("role") == "tool"
            and isinstance(msg.get("content"), str)
            and len(msg["content"]) > char_limit
            and not msg.get("_ayu_pruned")
        ):
            raw = msg["content"]
            t_name = str(msg.get("name") or "tool")
            compact = (
                f"[Pruned aged `{t_name}` output ({len(raw)} chars)]\n"
                f"{raw[:_AGED_TOOL_HEAD].rstrip()}\n...\n{raw[-_AGED_TOOL_TAIL:].lstrip()}"
            )
            cpy = dict(msg)
            cpy["content"] = compact
            cpy["_ayu_pruned"] = True
            out.append(cpy)
            pruned += 1
        else:
            out.append(msg)
    return out, pruned


class AyuTokenWindow:
    """Manages token telemetry, proactive pruning, summary folding, and tool-seam advisories."""

    def __init__(
        self,
        *,
        context_budget_tokens: int = 48_000,
        threshold_ratio: float = 0.78,
        protect_head: int = 2,
        protect_tail: int = 6,
    ) -> None:
        self.context_budget_tokens = max(4_000, int(context_budget_tokens))
        self.threshold_ratio = max(0.30, min(0.95, float(threshold_ratio)))
        self.protect_head = max(1, int(protect_head))
        self.protect_tail = max(2, int(protect_tail))

        self.last_prompt_tokens: int = 0
        self.last_completion_tokens: int = 0
        self.last_total_tokens: int = 0
        self.last_cached_tokens: int = 0
        self.total_prompt_tokens: int = 0
        self.total_cached_tokens: int = 0
        self.total_completion_tokens: int = 0
        self.compaction_count: int = 0
        self.pruned_count: int = 0
        self._queued_advisories: list[str] = []

    def record_usage(self, usage: dict[str, Any] | None) -> None:
        if not isinstance(usage, dict):
            return
        prompt_t = int(usage.get("prompt_tokens") or 0)
        comp_t = int(usage.get("completion_tokens") or 0)
        total_t = int(usage.get("total_tokens") or (prompt_t + comp_t))
        details = usage.get("prompt_tokens_details")
        cached_t = int(
            (details.get("cached_tokens") if isinstance(details, dict) else 0)
            or usage.get("cache_read_input_tokens")
            or usage.get("cached_tokens")
            or 0
        )
        self.last_prompt_tokens = prompt_t
        self.last_completion_tokens = comp_t
        self.last_total_tokens = total_t
        self.last_cached_tokens = cached_t
        self.total_prompt_tokens += prompt_t
        self.total_cached_tokens += cached_t
        self.total_completion_tokens += comp_t

    def format_meter_line(
        self,
        *,
        turn: int,
        max_turns: int,
        elapsed_s: float,
        current_tokens: int | None = None,
    ) -> str:
        """Render a compact one-line budget/cache/time meter for the model."""
        ctx_used = current_tokens if current_tokens is not None else self.last_prompt_tokens
        denom = max(1, self.context_budget_tokens)
        pct = int(min(999, round((ctx_used / denom) * 100)))
        cache_part = ""
        if self.total_prompt_tokens > 0 and self.total_cached_tokens > 0:
            hit_pct = int(round((self.total_cached_tokens / self.total_prompt_tokens) * 100))
            cache_part = f" | cached {hit_pct}%"
        return (
            f"[ayu] turn {turn}/{max_turns} | ctx {ctx_used:,}/{self.context_budget_tokens:,} ({pct}%)"
            f" | total in {self.total_prompt_tokens:,}{cache_part} out {self.total_completion_tokens:,}"
            f" | {max(0.0, elapsed_s) / 60.0:.1f} min"
        )

    def queue_advisory(self, note: str) -> None:
        clean = (note or "").strip()
        if clean and clean not in self._queued_advisories:
            self._queued_advisories.append(clean)

    def drain_advisories(self) -> str:
        if not self._queued_advisories:
            return ""
        joined = "\n\n".join(self._queued_advisories)
        self._queued_advisories.clear()
        return joined

    def fold_advisory_into_observation(self, tool_output: str) -> str:
        """Attach pending advisories inside the trailing tool observation (cache-friendly)."""
        extra = self.drain_advisories()
        if not extra:
            return tool_output
        base = (tool_output or "").rstrip()
        return f"{base}\n\n{extra}" if base else extra

    def proactive_prune(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Proactively shrink oversized (>1,200 char) old tool observations between rounds."""
        pruned_msgs, n_pruned = prune_aged_observations(
            messages,
            protect_head=self.protect_head,
            protect_tail=max(4, self.protect_tail),
            char_limit=_PROACTIVE_TOOL_CHAR_LIMIT,
        )
        if n_pruned > 0:
            self.pruned_count += n_pruned
            self.last_prompt_tokens = count_transcript_tokens(pruned_msgs)
            logger.debug("[TokenWindow] Proactively pruned %d aged tool observations.", n_pruned)
        return pruned_msgs

    def needs_compaction(self, messages: list[dict[str, Any]]) -> bool:
        trigger = int(self.context_budget_tokens * self.threshold_ratio)
        est = max(self.last_prompt_tokens, count_transcript_tokens(messages))
        return est >= trigger

    async def compact_transcript(
        self,
        messages: list[dict[str, Any]],
        *,
        summarizer: Callable[[list[dict[str, Any]]], Coroutine[Any, Any, tuple[str, str]]] | None = None,
        force: bool = False,
    ) -> list[dict[str, Any]]:
        """
        Keep transcript within budget using deterministic pruning first, then bounded
        LLM digest fallback only if still over threshold (or `force=True`).
        """
        if not force and not self.needs_compaction(messages):
            return messages

        trimmed_msgs, n_trimmed = prune_aged_observations(
            messages,
            protect_head=self.protect_head,
            protect_tail=self.protect_tail,
        )
        if n_trimmed > 0:
            self.pruned_count += n_trimmed
            self.last_prompt_tokens = count_transcript_tokens(trimmed_msgs)
            logger.info("[TokenWindow] Pruned %d aged tool outputs.", n_trimmed)
        if (not force and not self.needs_compaction(trimmed_msgs)) or summarizer is None:
            return trimmed_msgs

        lo, hi = align_compaction_slice(
            trimmed_msgs,
            self.protect_head,
            len(trimmed_msgs) - self.protect_tail,
        )
        if hi - lo < 2:
            return trimmed_msgs

        mid_slice = trimmed_msgs[lo:hi]
        lines: list[str] = []
        for entry in mid_slice:
            role = str(entry.get("role") or "unknown")
            text = str(entry.get("content") or "")
            if text:
                lines.append(f"[{role}] {text[:700]}")
        digest_input = clean_digest_text("\n".join(lines))
        summary_msgs = [
            {"role": "system", "content": "Summarize prior coding steps concisely: keep edited file paths, decisions, errors, and open verification tasks. Omit secrets."},
            {"role": "user", "content": digest_input},
        ]

        try:
            summary_text, finish_reason = await summarizer(summary_msgs)
            if finish_reason == "length" or not summary_text.strip():
                logger.warning("[TokenWindow] Discarding truncated compaction digest.")
                return trimmed_msgs
            clean_sum = clean_digest_text(summary_text)
            compacted = (
                copy.deepcopy(trimmed_msgs[:lo])
                + [{"role": "assistant", "content": f"[Compacted Session Checkpoint]\n{clean_sum}"}]
                + copy.deepcopy(trimmed_msgs[hi:])
            )
            self.compaction_count += 1
            self.last_prompt_tokens = count_transcript_tokens(compacted)
            return compacted
        except Exception as exc:
            logger.debug("[TokenWindow] Digest compaction skipped: %s", exc)
            return trimmed_msgs


__all__ = [
    "AyuTokenWindow",
    "clean_digest_text",
    "count_transcript_tokens",
    "prune_aged_observations",
]

