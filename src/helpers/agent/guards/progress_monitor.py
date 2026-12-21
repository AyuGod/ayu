"""
A.Y.U. Silence-Aware Progress Monitor (progress_monitor.py)
═══════════════════════════════════════════════════════════
Tracks consecutive silent tool-calling turns and elapsed time since the last
user-facing assistant message. Emits bounded 1-sentence reminders that fold into
existing trailing tool observations (zero extra LLM calls, cache-friendly).
"""

from __future__ import annotations

import time
from collections.abc import Callable

PROGRESS_REMINDER_TEXT = (
    "[AYU PROGRESS REMINDER] The user hasn't received a brief update in a while. "
    "On your next tool-calling turn, include one short sentence summarizing your "
    "latest finding, plan change, or blocker alongside the tool call."
)


class SilenceProgressMonitor:
    """Bounded silence budget for a single `DevAgent` run."""

    def __init__(
        self,
        *,
        silent_turns: int = 5,
        silent_seconds: float = 60.0,
        max_reminders: int = 3,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.silent_turns_limit = max(1, int(silent_turns))
        self.silent_seconds_limit = max(1.0, float(silent_seconds))
        self.max_reminders = max(0, int(max_reminders))
        self._clock = clock or time.monotonic
        self._since: float = self._clock()
        self._silent_turns: int = 0
        self._sent: int = 0

    def reset(self) -> None:
        self._since = self._clock()
        self._silent_turns = 0
        self._sent = 0

    def observe(self, visible_text: str) -> None:
        """Record whether the assistant included user-facing progress text this turn."""
        if (visible_text or "").strip():
            self._since = self._clock()
            self._silent_turns = 0
            self._sent = 0
        else:
            self._silent_turns += 1

    def pop_reminder(self) -> str:
        """Return a reminder when the silence budget expires, re-arming afterwards."""
        if self._silent_turns == 0 or self._sent >= self.max_reminders:
            return ""
        elapsed = self._clock() - self._since
        if self._silent_turns < self.silent_turns_limit and elapsed < self.silent_seconds_limit:
            return ""
        self._sent += 1
        self._silent_turns = 0
        self._since = self._clock()
        return PROGRESS_REMINDER_TEXT


__all__ = ["PROGRESS_REMINDER_TEXT", "SilenceProgressMonitor"]

