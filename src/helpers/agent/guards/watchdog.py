"""
A.Y.U. Async Watchdog & Wall-Clock Quota (watchdog.py)
══════════════════════════════════════════════════════
Native `asyncio.wait_for` + `time.monotonic()` deadline enforcement for `DevAgent`:
1. `WallClockQuota`: Tracks optional wall-clock budgets and emits a one-shot
   80% wrap-up advisory into `AyuTokenWindow`.
2. `await_with_deadline`: Bounds individual LLM/tool awaits so stalled calls
   cannot wedge an autonomous run indefinitely.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable
from typing import TypeVar

T = TypeVar("T")

WALL_CLOCK_WRAPUP_NOTICE = (
    "[SYSTEM NOTICE — wall-clock budget checkpoint] Over {pct}% of the wall-clock run "
    "budget has elapsed ({elapsed:.0f}s / {limit:.0f}s). Stop new discovery and "
    "complete final verification or summary now."
)


class StepDeadlineError(TimeoutError):
    """Raised when a single LLM or tool await exceeds `step_timeout_seconds`."""

    def __init__(self, label: str, timeout_s: float) -> None:
        self.label = label
        self.timeout_s = timeout_s
        super().__init__(f"{label} timed out after {timeout_s:.1f}s")


class WallClockQuota:
    """Monotonic wall-clock budget tracker with one-shot 80% wrap-up notice."""

    def __init__(
        self,
        max_wall_seconds: float | None = None,
        *,
        wrapup_ratio: float = 0.80,
    ) -> None:
        self.max_wall_seconds = (
            float(max_wall_seconds)
            if max_wall_seconds is not None and float(max_wall_seconds) > 0
            else None
        )
        self.wrapup_ratio = max(0.50, min(0.95, float(wrapup_ratio)))
        self.started_at = time.monotonic()
        self._wrapup_emitted = False

    @property
    def elapsed_seconds(self) -> float:
        return max(0.0, time.monotonic() - self.started_at)

    def is_expired(self) -> bool:
        if self.max_wall_seconds is None:
            return False
        return self.elapsed_seconds >= self.max_wall_seconds

    def pop_wrapup_notice(self) -> str:
        """Return a one-shot wrap-up notice once elapsed time crosses `wrapup_ratio`."""
        if self.max_wall_seconds is None or self._wrapup_emitted:
            return ""
        elapsed = self.elapsed_seconds
        if elapsed < self.max_wall_seconds * self.wrapup_ratio:
            return ""
        self._wrapup_emitted = True
        return WALL_CLOCK_WRAPUP_NOTICE.format(
            pct=int(round(self.wrapup_ratio * 100)),
            elapsed=elapsed,
            limit=self.max_wall_seconds,
        )


async def await_with_deadline(
    coro: Awaitable[T],
    *,
    timeout_s: float | None,
    label: str = "step",
) -> T:
    """Await `coro` with an optional wall-clock timeout, raising `StepDeadlineError` on expiry."""
    if timeout_s is None or timeout_s <= 0:
        return await coro
    try:
        return await asyncio.wait_for(coro, timeout=float(timeout_s))
    except TimeoutError as exc:
        raise StepDeadlineError(label, float(timeout_s)) from exc


__all__ = [
    "StepDeadlineError",
    "WALL_CLOCK_WRAPUP_NOTICE",
    "WallClockQuota",
    "await_with_deadline",
]

