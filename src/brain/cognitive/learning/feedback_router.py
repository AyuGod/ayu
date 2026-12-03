"""
A.Y.U. Cognitive Engine v4.1 — Feedback Router, Split-Head Learner & Causal Uplift
══════════════════════════════════════════════════════════════════════════════════
Implements:
  - Receptivity-conditioned split labels [P-31]:
      Disentangles content relevance (y_rel) from timing appropriateness (y_time).
      A fast dismissal while R_soft < 0.40 says 'bad timing', not 'irrelevant' -> y_rel = NULL.
  - SplitHeadLearner [P-32]:
      Two logistic heads with non-negative projection (w >= 0) to preserve monotonicity.
  - Delivery propensity logging & exploration band [P-30]:
      Ensures valid inverse propensity scoring (IPS).
  - Uplift card selection with valid randomized probes [P-34].
  - Statistical guarantees (Wilson upper bound, Net Value LCB, sample size).
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass
from statistics import NormalDist
from typing import Any

from brain.cognitive.attention.salience import SalienceEngine
from brain.cognitive.utils import clamp as _clamp
from brain.cognitive.utils import sigmoid as _sigmoid

INF = float("inf")
EXPLORE_BAND = 0.10


@dataclass
class Labels:
    y_rel: float | None
    y_time: float | None
    weight: float

    @property
    def w_fb(self) -> float:
        return self.weight



def route_feedback(interaction: str, r_soft: float) -> Labels:
    """
    Receptivity-conditioned split labels [P-31].
    A fast dismissal while R_soft < 0.40 says 'bad timing', not 'irrelevant' -> y_rel = NULL.
    IGNORED carries zero weight but still counts in the annoyance denominator.
    """
    table = {
        "ACTED": Labels(1.0, 1.0, 1.0),
        "DWELL_KEPT": Labels(0.8, 0.8, 0.6),
        "DISMISS_DWELL": Labels(0.2, 0.7, 0.5),
        "SNOOZED": Labels(0.8, 0.0, 1.0),
        "MUTED": Labels(0.0, None, 1.0),
        "IGNORED": Labels(None, None, 0.0),
    }
    if interaction == "DISMISS_FAST":
        return Labels(None, 0.0, 0.6) if r_soft < 0.40 else Labels(0.0, 0.2, 0.5)
    return table.get(interaction, Labels(None, None, 0.0))


def route_feedback_labels(
    interaction: str,
    r_soft_at_delivery: float,
) -> tuple[float | None, float | None, float]:
    """Compatibility tuple return."""
    lbl = route_feedback(interaction, r_soft_at_delivery)
    return lbl.y_rel, lbl.y_time, lbl.w_fb


def delivery_propensity(
    p_cal: float,
    theta_eff: float,
    stakes: float,
    band: float = EXPLORE_BAND,
) -> tuple[float, bool]:
    """
    Exploration with EXACT logged propensity [P-30].
      in band (|p - theta| <= 0.10, stakes < 0.85):
        pi_deliver = clamp(0.5 + 1.5 * (p - theta), 0.2, 0.8), in_band = True
      outside / critical:
        deterministic (propensity 1.0 / 0.0, in_band = False)
    """
    if stakes >= 0.85 or abs(p_cal - theta_eff) > band:
        return (1.0 if p_cal >= theta_eff else 0.0), False
    return _clamp(0.5 + 1.5 * (p_cal - theta_eff), 0.2, 0.8), True


def select_uplift_cards(
    cands: list[dict[str, Any]],
    theta_eff: float,
    rng: random.Random,
    max_cards: int = 5,
) -> list[dict[str, Any]]:
    """
    Selects cards for uplift review [P-34]:
    3 top-pi suppressed (ips_valid False) + 2 random in-band randomized-out probes (ips_valid True).
    """
    probes = [c for c in cands if c.get("in_band") and not c.get("delivered")]
    rng.shuffle(probes)
    probes = probes[:2]
    ids = {c["id"] for c in probes}
    top = sorted(
        [c for c in cands if c["id"] not in ids and not c.get("delivered")],
        key=lambda c: -c["pi"],
    )
    top = top[:max(0, max_cards - len(probes))]
    return (
        [dict(c, ips_valid=False, weight=1.0) for c in top]
        + [dict(c, ips_valid=True, weight=1.0 / max(c["propensity"], 1e-3)) for c in probes]
    )


def uplift_labels(button: str) -> dict[str, float | None]:
    table: dict[str, dict[str, float | None]] = {
        "PING": {"y_rel": 1.0, "y_time": None, "y_uplift": 1.0},
        "DIGEST_OK": {"y_rel": 0.7, "y_time": 0.0, "y_uplift": 0.0},
        "NOISE": {"y_rel": 0.0, "y_time": 0.0, "y_uplift": -1.0},
    }
    return table[button]


@dataclass(frozen=True)
class FeatureSnapshot:
    rel: dict[str, float]     # N,U,D,E,Sp (+UD computed) frozen at decision time t0
    time: dict[str, float]    # R_soft, R_circ, b_hat


class SplitHeadLearner:
    """
    Two logistic heads on FROZEN decision-time snapshots [P-32]:
      p_rel  = sigma(b + w . phi_rel)      phi_rel  = [N,U,D,E,Sp,UD]
      p_time = sigma(v . phi_time + c)     phi_time = [R_soft, R_circ, b_hat]

    Projection: after each step w_rel <- clip(w_rel, 0, w_max) to enforce monotonicity.
    """

    def __init__(
        self,
        sal: SalienceEngine,
        eta0: float = 0.05,
        n0: float = 200.0,
        mu: float = 0.01,
        ips_clip: float = 20.0,
        w_max: float = 4.0,
    ):
        self.sal = sal
        self.eta0 = eta0
        self.n0 = n0
        self.mu = mu
        self.clip = ips_clip
        self.w_max = w_max
        self.w0 = dict(sal.weights, UD=sal.w_ud)
        self.b0 = sal.bias
        self.time_w = {"R_soft": 1.0, "R_circ": 0.5, "b_hat": 0.5}
        self.time_b = -0.8
        self.n = 0

    def update(
        self,
        snap: FeatureSnapshot,
        y_rel: float | None,
        y_time: float | None,
        w_fb: float,
        propensity: float = 1.0,
    ) -> None:
        ips = min(1.0 / max(propensity, 1e-6), self.clip)
        lr = self.eta0 / math.sqrt(1.0 + self.n / self.n0)
        if y_rel is not None and w_fb > 0:
            x = {k: _clamp(snap.rel.get(k, 0.0), 0.0, 1.0) for k in self.sal.weights}
            x["UD"] = _clamp(snap.rel.get("U", 0.0), 0.0, 1.0) * _clamp(snap.rel.get("D", 0.0), 0.0, 1.0)
            w = dict(self.sal.weights, UD=self.sal.w_ud)
            p = _sigmoid(self.sal.bias + sum(w[k] * x[k] for k in w))
            g = w_fb * ips * (p - y_rel)
            for k in w:
                w[k] = _clamp(w[k] - lr * (g * x[k] + self.mu * (w[k] - self.w0[k])), 0.0, self.w_max)
            self.sal.bias = _clamp(self.sal.bias - lr * (g + self.mu * (self.sal.bias - self.b0)), -6.0, 2.0)
            self.sal.w_ud = w.pop("UD")
            self.sal.weights = w
        if y_time is not None and w_fb > 0:
            z = self.time_b + sum(self.time_w[k] * snap.time.get(k, 0.0) for k in self.time_w)
            g = w_fb * ips * (_sigmoid(z) - y_time)
            for k in self.time_w:
                self.time_w[k] = _clamp(self.time_w[k] - lr * g * snap.time.get(k, 0.0), -self.w_max, self.w_max)
            self.time_b = _clamp(self.time_b - lr * g, -6.0, 6.0)
        self.n += 1


def required_n(sigma: float, delta: float, alpha: float = 0.05, power: float = 0.80) -> int:
    """n >= ((z_{1-alpha} + z_{power}) sigma / delta)^2 (one-sided paired test)."""
    nd = NormalDist()
    return math.ceil(((nd.inv_cdf(1 - alpha) + nd.inv_cdf(power)) * sigma / delta) ** 2)


def net_value_lcb(deltas: Sequence[float], alpha: float = 0.05, looks: int = 1) -> float:
    """Lower confidence bound of mean paired NV difference with Bonferroni correction."""
    n = len(deltas)
    if n < 2:
        return -INF
    m = sum(deltas) / n
    s = math.sqrt(sum((d - m) ** 2 for d in deltas) / (n - 1))
    return m - NormalDist().inv_cdf(1 - alpha / looks) * s / math.sqrt(n)


def wilson_upper(k: int, n: int, alpha: float = 0.05) -> float:
    """Upper Wilson bound for the annoyance rate [P-34]."""
    if n == 0:
        return 1.0
    z, p = NormalDist().inv_cdf(1 - alpha / 2), k / n
    den = 1.0 + z * z / n
    return (p + z * z / (2 * n) + z * math.sqrt(p * (1.0 - p) / n + z * z / (4 * n * n))) / den
