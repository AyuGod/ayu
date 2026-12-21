"""
A.Y.U. Step Quota & Attempt Recovery Ledger (execution_ledger.py)
═════════════════════════════════════════════════════════════════
1. `StepQuota`: Thread-safe `consume()` / `refund()` iteration counter so
   compaction and encoding/truncation retries do not consume user turns, plus a
   one-shot 85% checkpoint advisory attached to the trailing tool observation.
2. `AttemptRecoveryFlags`: One-shot per-attempt recovery guards.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

QUOTA_CHECKPOINT_NOTICE = (
    "[SYSTEM NOTICE — step quota checkpoint] You have used {used} of {maximum} "
    "steps. Persist durable progress and prioritize finishing verification."
)


class StepQuota:
    """Thread-safe step counter supporting refunds on compacted or retried calls."""

    def __init__(self, max_steps: int, *, warn_at_ratio: float = 0.85) -> None:
        self.max_steps = max(1, int(max_steps))
        self.warn_at_ratio = max(0.5, min(0.98, float(warn_at_ratio)))
        self._used = 0
        self._warned = False
        self._lock = threading.Lock()

    def consume(self) -> bool:
        with self._lock:
            if self._used >= self.max_steps:
                return False
            self._used += 1
            return True

    def refund(self) -> None:
        with self._lock:
            if self._used > 0:
                self._used -= 1

    @property
    def used(self) -> int:
        with self._lock:
            return self._used

    @property
    def remaining(self) -> int:
        with self._lock:
            return max(0, self.max_steps - self._used)

    def pop_checkpoint_notice(self) -> str:
        """Emit a one-shot checkpoint advisory when usage crosses `warn_at_ratio`."""
        with self._lock:
            if (
                self._warned
                or self.max_steps <= 2
                or self._used < min(int(self.warn_at_ratio * self.max_steps), self.max_steps - 1)
            ):
                return ""
            self._warned = True
            return QUOTA_CHECKPOINT_NOTICE.format(used=self._used, maximum=self.max_steps)


@dataclass
class AttemptRecoveryFlags:
    """One-shot recovery counters for a single autonomous run."""

    encoding_repairs: int = 0
    overflow_compactions: int = 0
    truncated_arg_retries: int = 0


__all__ = [
    "AttemptRecoveryFlags",
    "QUOTA_CHECKPOINT_NOTICE",
    "StepQuota",
]

