"""
A.Y.U. Read-Parallel, Write-Serial Tool Dispatch Helper (parallel_dispatch.py)
═════════════════════════════════════════════════════════════════════════════
Partitions a single LLM turn's validated tool calls into ordered consecutive
groups:
- Consecutive read-only calls (`PARALLEL_READ_ONLY_TOOLS`) execute concurrently
  under a bounded `asyncio.Semaphore` when group size > 1.
- Every other call (writes, edits, patches, shell/Python, inline state tools,
  delegation, unknown/MCP tools) runs strictly sequentially.
- Original call indices are preserved so results always emit in exact
  `tool_call_id` order.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from typing import Any, TypeVar

T = TypeVar("T")
R = TypeVar("R")

PARALLEL_READ_ONLY_TOOLS = frozenset({
    "read_file",
    "search_files",
    "locate_file",
    "search_web",
})


def partition_tool_batches(
    calls: Sequence[T],
    *,
    name_fn: Callable[[T], str],
    read_only_tools: frozenset[str] = PARALLEL_READ_ONLY_TOOLS,
) -> list[tuple[bool, list[tuple[int, T]]]]:
    """
    Split `calls` into consecutive `(is_parallel, [(orig_idx, call), ...])` groups.
    Never reorders calls across a non-read-only call. Singletons are marked serial.
    """
    groups: list[tuple[bool, list[tuple[int, T]]]] = []
    pending_reads: list[tuple[int, T]] = []

    def _flush_reads() -> None:
        if not pending_reads:
            return
        if len(pending_reads) == 1:
            groups.append((False, list(pending_reads)))
        else:
            groups.append((True, list(pending_reads)))
        pending_reads.clear()

    for idx, call in enumerate(calls):
        clean_name = name_fn(call).strip().lower()
        if clean_name in read_only_tools:
            pending_reads.append((idx, call))
        else:
            _flush_reads()
            groups.append((False, [(idx, call)]))

    _flush_reads()
    return groups


async def run_parallel_bounded(
    items: Sequence[T],
    runner: Callable[[T], Awaitable[R]],
    *,
    max_concurrency: int = 4,
) -> list[R | BaseException]:
    """Execute `runner(item)` concurrently under a semaphore, returning exceptions per item."""
    if not items:
        return []
    sem = asyncio.Semaphore(max(1, max_concurrency))

    async def _guarded(item: T) -> R:
        async with sem:
            return await runner(item)

    return await asyncio.gather(
        *(_guarded(it) for it in items),
        return_exceptions=True,
    )


__all__ = [
    "PARALLEL_READ_ONLY_TOOLS",
    "partition_tool_batches",
    "run_parallel_bounded",
]

