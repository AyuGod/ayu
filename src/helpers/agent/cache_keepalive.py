"""
A.Y.U. Prompt-Cache Keepalive Helper (cache_keepalive.py)
═════════════════════════════════════════════════════════
Refreshes ephemeral prompt caches during long-running tool awaits (e.g. shell
builds/tests or stateful Python kernel jobs) on cache-capable routes
(`route_supports_cache_markers`).

Design guarantees:
- Only fires when `enabled=True`, provider/model supports cache markers, and
  the awaited tool runs longer than `interval_s` (clamped strictly < 300s).
- Bounded by `max_pings` per tool call and checks `is_interrupted()`.
- Fails silently and disables further pings on any error so a keepalive problem
  can never stall or fail the underlying tool execution.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import TypeVar

from routers.prompt_caching import route_supports_cache_markers

logger = logging.getLogger("AYU.Agent.CacheKeepalive")

T = TypeVar("T")

KEEPALIVE_TOOL_NAMES = frozenset({
    "bash__run_script",
    "ayu_exec_code",
    "manage_process",
})


async def run_with_cache_keepalive(
    coro: Awaitable[T],
    *,
    enabled: bool,
    provider_name: str,
    model_name: str = "",
    ping_fn: Callable[[], Awaitable[None]] | None = None,
    interval_s: float = 240.0,
    max_pings: int = 3,
    is_interrupted: Callable[[], bool] | None = None,
) -> T:
    """Await `coro` while periodically calling `ping_fn` to keep prompt cache warm."""
    if (
        not enabled
        or ping_fn is None
        or max_pings <= 0
        or not route_supports_cache_markers(provider_name, model_name)
    ):
        return await coro

    safe_interval = max(1.0, min(295.0, float(interval_s)))
    stop_event = asyncio.Event()

    async def _keepalive_loop() -> None:
        for _ in range(int(max_pings)):
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=safe_interval)
                return
            except TimeoutError:
                pass
            if stop_event.is_set() or (is_interrupted is not None and is_interrupted()):
                return
            try:
                await ping_fn()
            except Exception as exc:
                logger.warning("[CacheKeepalive] Ping failed (%s); disabling for this call.", exc)
                return

    keeper = asyncio.create_task(_keepalive_loop())
    try:
        return await coro
    finally:
        stop_event.set()
        keeper.cancel()
        try:
            await keeper
        except (asyncio.CancelledError, Exception):
            pass


__all__ = ["KEEPALIVE_TOOL_NAMES", "run_with_cache_keepalive"]

