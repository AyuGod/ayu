"""
A.Y.U. Cognitive Engine v4.1 — Hierarchical Shrinkage Session Baseline
═════════════════════════════════════════════════════════════════════
Tier C: Session-start baseline estimation with empirical Bayes shrinkage [P-37].
Session start = message after a >= 30 min gap, counted in (dow, hour) local-time cells.
Shrunk toward its (weekday|weekend) x 4-hour-block pool:
    lam_cell = (k0 lam_pool + N_cell) / (k0 + E_cell),  k0 = 4 pseudo-hours
    P(no session in g hours) = exp(-lam_cell * g)
"""

from __future__ import annotations

import math
from datetime import datetime
from typing import Optional, Tuple
from zoneinfo import ZoneInfo

import numpy as np

IST = ZoneInfo("Asia/Kolkata")


class SessionBaseline:
    """
    Session start Poisson rate model with hierarchical empirical Bayes shrinkage.
    """

    def __init__(self, tz: ZoneInfo = IST, k0: float = 4.0):
        self.N = np.zeros((7, 24), dtype=np.float64)
        self.E = np.zeros((7, 24), dtype=np.float64)
        self.last: Optional[float] = None
        self.tz = tz
        self.k0 = k0

    def _cell(self, ts: float) -> Tuple[int, int]:
        d = datetime.fromtimestamp(ts, self.tz)
        return d.weekday(), d.hour

    def observe_message(self, ts: float) -> bool:
        """Records an incoming or outgoing message timestamp. Returns True if a new session started."""
        start = self.last is None or (ts - self.last) >= 30 * 60
        if start:
            d, h = self._cell(ts)
            self.N[d, h] += 1
        self.last = ts
        return start

    def add_exposure(self, ts: float, hours: float = 1.0) -> None:
        """Adds exposure hours for calibration in the local-time cell."""
        d, h = self._cell(ts)
        self.E[d, h] += hours

    def rate(self, d: int, h: int) -> float:
        """Computes empirical Bayes shrunk Poisson rate for day d (0=Mon..6=Sun) and hour h (0..23)."""
        days = range(0, 5) if d < 5 else range(5, 7)
        blk = range((h // 4) * 4, (h // 4) * 4 + 4)
        n = sum(self.N[i, j] for i in days for j in blk)
        e = sum(self.E[i, j] for i in days for j in blk)
        pool = (n + 0.1) / (e + 10.0)
        return (self.k0 * pool + self.N[d, h]) / (self.k0 + self.E[d, h])

    def p_silence(self, d: int, h: int, gap_h: float) -> float:
        """Probability of no session starting during a gap of gap_h hours."""
        return math.exp(-self.rate(d, h) * gap_h)
