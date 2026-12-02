"""
A.Y.U. Cognitive Engine v4.1 — Two-Way Dual Ascent Threshold Controller
══════════════════════════════════════════════════════════════════════
Implements Invariant 3: "No Silence Collapse" [P-33].
Balances user annoyance against missed critical/important signals:
  a_hat <- (1-rho) a_hat + rho x_annoy,   m_hat <- (1-rho) m_hat + rho x_miss
  lam_a <- clip((1-leak) lam_a + eta (a_hat - alpha), 0, lam_max)       too annoying -> raise threshold
  lam_m <- clip((1-leak) lam_m + eta (m_hat - beta),  0, lam_max)       too many misses -> lower it
  theta_eff = clip(theta_base + lam_a - lam_m,  theta_base -+ 0.15,  theta_single - 0.05)

Anti-windup: the multipliers ARE the clipped state (no hidden integrator beyond the clip),
the leak makes stale pressure fade, and the 0.15 band keeps the user's focus knob meaningful.
"""

from __future__ import annotations

import collections
import logging
import time
from dataclasses import dataclass
from typing import Any, Deque, Dict, Optional


from brain.cognitive.core.knobs import CompiledParams, Params, compile_knobs
from brain.cognitive.utils import clamp as _clamp

logger = logging.getLogger("AYU.Cognitive.DualAscent")


class DualController:
    """
    Two-way Lagrangian threshold control [P-33].
    Constraints: annoyance rate <= alpha, miss rate <= beta.
    Anti-windup: bounded multipliers, leak for stale pressure decay.
    """

    def __init__(
        self,
        p: Optional[CompiledParams | Params] = None,
        eta: float = 0.005,
        lam_max: float = 0.15,
        rho: float = 0.05,
        leak: float = 0.002,
    ):
        self.p = p or compile_knobs()
        self.eta = eta
        self.lam_max = lam_max
        self.rho = rho
        self.leak = leak
        self.lam_a = 0.0
        self.lam_m = 0.0
        self.a_hat = float(self.p.alpha_annoy)
        self.m_hat = float(self.p.beta_miss)

    def observe_annoy(self, annoyed: bool) -> None:
        """Records an annoyance event (user dismissed, muted, or complained)."""
        self.a_hat += self.rho * (float(annoyed) - self.a_hat)
        self.lam_a = _clamp(
            (1.0 - self.leak) * self.lam_a + self.eta * (self.a_hat - self.p.alpha_annoy),
            0.0,
            self.lam_max,
        )

    def observe_miss(self, missed: bool) -> None:
        """Records a miss event (user manually retrieved item or unnotified critical task)."""
        self.m_hat += self.rho * (float(missed) - self.m_hat)
        self.lam_m = _clamp(
            (1.0 - self.leak) * self.lam_m + self.eta * (self.m_hat - self.p.beta_miss),
            0.0,
            self.lam_max,
        )

    def theta_eff(self) -> float:
        """Computes current calibrated attention threshold theta_eff."""
        tb = self.p.theta_base
        raw = tb + self.lam_a - self.lam_m
        return _clamp(raw, tb - 0.15, min(tb + 0.15, self.p.theta_single - 0.05))

    @property
    def effective_threshold(self) -> float:
        """Compatibility property."""
        return self.theta_eff()


# ---------------------------------------------------------------------------
# Backward-compatibility adapter for legacy v3 callers
# ---------------------------------------------------------------------------
@dataclass
class FeedbackObservation:
    timestamp: float
    kind: str           # "annoyance" | "useful" | "miss"
    situation_id: str
    decision_id: str


class DualAscentCalibrator:
    """
    Two-way Lagrangian threshold updater balancing annoyance against misses.
    Adapter wrapping DualController.
    """

    def __init__(
        self,
        theta_base: float = 0.70,
        theta_min: float = 0.35,
        theta_max: float = 1.10,
        target_annoyance_rate: float = 0.15,
        target_miss_rate: float = 0.05,
        eta_annoy: float = 0.05,
        eta_miss: float = 0.08,
        window_size: int = 50,
    ):
        p = compile_knobs()
        self.controller = DualController(p, eta=eta_annoy)
        self.theta_base = theta_base
        self.theta_min = theta_min
        self.theta_max = theta_max
        self.target_annoy = target_annoyance_rate
        self.target_miss = target_miss_rate
        self.observations: Deque[FeedbackObservation] = collections.deque(maxlen=window_size)

    def record_feedback(
        self,
        kind: str,
        situation_id: str = "",
        decision_id: str = "",
        now: Optional[float] = None,
    ):
        obs = FeedbackObservation(
            timestamp=now if now is not None else time.time(),
            kind=kind,
            situation_id=situation_id,
            decision_id=decision_id,
        )
        self.observations.append(obs)
        if kind == "annoyance":
            self.controller.observe_annoy(True)
        elif kind == "miss":
            self.controller.observe_miss(True)
        elif kind == "useful":
            self.controller.observe_annoy(False)
            self.controller.observe_miss(False)

    @property
    def lambda_annoy(self) -> float:
        return self.controller.lam_a

    @property
    def lambda_miss(self) -> float:
        return self.controller.lam_m

    @property
    def effective_threshold(self) -> float:
        return self.controller.theta_eff()

    def get_stats(self) -> Dict[str, Any]:
        return {
            "theta_eff": self.effective_threshold,
            "theta_base": self.theta_base,
            "lambda_annoy": self.lambda_annoy,
            "lambda_miss": self.lambda_miss,
            "observations_count": len(self.observations),
        }
