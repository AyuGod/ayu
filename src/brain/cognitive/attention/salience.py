"""
A.Y.U. Cognitive Engine v4.1 — Monotone Dual-Path Salience Engine (P-01, P-02, P-10, P-11, P-12)
═════════════════════════════════════════════════════════════════════════════════════════════════
Implements v4.1 attention filtering with mathematical guarantees:
1. Monotonicity: Increasing urgency, source trust, or critical stakes never lowers salience.
2. Stakes Laundering Guard: Content-derived stakes from untrusted senders are capped at 0.84,
   preventing attackers from blowing open the critical attention lane.
3. Pure Evaluation: SalienceEngine.evaluate() is a pure function without mutating timers.
4. Token-Bucketed Quarantine: Dedicated QuarantineGate (burst 2, refill 1/4h, sender merge,
   overflow to flagged digest, never silently dropped).
5. Platt-Calibrated Urgency: Calibrated sigmoid maps cosine similarities to meaningful [0, 1] probabilities.
"""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass
from typing import Any, Dict, Optional, Sequence, Tuple

import numpy as np

from brain.cognitive.security.provenance import Prov
from brain.cognitive.utils import clamp, sigmoid

logger = logging.getLogger("AYU.Cognitive.Salience")


# =============================================================================
# 1. RATE LIMITER TOKEN BUCKET (P-24)
# =============================================================================
class TokenBucket:
    """Rate limiter with continuous refill."""
    def __init__(self, rate_per_s: float, capacity: float, now: float, initial: Optional[float] = None):
        self.rate, self.cap = rate_per_s, capacity
        self.tokens = capacity if initial is None else initial
        self.t = now

    def _refill(self, now: float) -> None:
        if now > self.t:
            self.tokens = min(self.cap, self.tokens + (now - self.t) * self.rate)
            self.t = now

    def peek(self, now: float) -> float:
        self._refill(now)
        return self.tokens

    def try_take(self, cost: float, now: float) -> bool:
        self._refill(now)
        if self.tokens + 1e-9 >= cost:
            self.tokens -= cost
            return True
        return False


# =============================================================================
# 2. PLATT CALIBRATOR (P-12)
# =============================================================================
class PlattCalibrator:
    """p = sigmoid(a * x + b); fit by L2-regularised gradient descent on log-loss."""
    def __init__(self, a: float = 1.0, b: float = 0.0):
        self.a, self.b = a, b

    def predict(self, x: float) -> float:
        return sigmoid(self.a * x + self.b)

    def fit(self, xs: Sequence[float], ys: Sequence[float], iters: int = 800, lr: float = 0.3, l2: float = 1e-3) -> None:
        x, y = np.asarray(xs, float), np.asarray(ys, float)
        a, b = self.a, self.b
        for _ in range(iters):
            p = 1.0 / (1.0 + np.exp(-np.clip(a * x + b, -30, 30)))
            ga = float(np.mean((p - y) * x)) + l2 * a
            gb = float(np.mean(p - y))
            a -= lr * ga
            b -= lr * gb
        self.a, self.b = a, b


def urgency_calibrator_default() -> PlattCalibrator:
    """U = sigmoid(14 (c - 0.55)) -> c=0.55: 0.50, c=0.69: 0.88, c=0.75: 0.94."""
    return PlattCalibrator(a=14.0, b=-14.0 * 0.55)


# =============================================================================
# 3. SENDER TRUST COMPUTATION (P-01, P-04)
# =============================================================================
@dataclass
class SenderStats:
    replies: int = 0
    in_contacts: bool = False
    dismissals: int = 0
    last_outgoing_ts: Optional[float] = None


TRUST_BETA = dict(b0=-2.0, b1=0.9, b2=2.2, b3=0.35, b4=0.8)
TRUST_RECENCY_TAU_S = 14 * 86400.0


def sender_trust(s: SenderStats, now: float) -> float:
    """
    S = sigma(b0 + b1 ln(1+replies) + b2 [in_contacts] - b3 dismissals + b4 e^{-(t-t_out)/14d})
    Unknown sender with 0 replies: sigma(-2.0) = 0.119 < 0.25 (P-01 deadlock resolved).
    """
    rec = 0.0 if s.last_outgoing_ts is None else math.exp(-max(0.0, now - s.last_outgoing_ts) / TRUST_RECENCY_TAU_S)
    b = TRUST_BETA
    z = b["b0"] + b["b1"] * math.log1p(s.replies) + b["b2"] * float(s.in_contacts) - b["b3"] * s.dismissals + b["b4"] * rec
    return sigmoid(z)


# =============================================================================
# 4. SALIENCE EVALUATION RESULT & ENGINE
# =============================================================================
_SCAM = re.compile(
    r"(?i)\b(upi|gift\s?card|bitcoin|crypto|wire|send\s+money|transfer|paytm|gpay|phonepe|"
    r"otp|kyc|lottery|prize|bank\s+details|account\s+number|new\s+number)\b"
)


@dataclass
class SalienceResult:
    p_content: float
    g_trust: float
    salience: float
    eff_stakes: float
    quarantine_eligible: bool
    scam_warning: bool

    # Backward compatibility properties
    @property
    def is_quarantine_emergency(self) -> bool:
        return self.quarantine_eligible

    @property
    def path(self) -> str:
        return "QUARANTINED_URGENT_HUD" if self.quarantine_eligible else "NORMAL"


class SalienceEngine:
    """
    Path A (monotone, trust-gated, stakes-laundering protected)
    Path B (quarantine rescue, pure function without side effects)
    """
    def __init__(self) -> None:
        self.weights = {"N": 0.75, "U": 1.80, "D": 0.40, "E": 0.50, "Sp": 0.80}
        self.w_ud = 0.35
        self.bias = -2.80
        self.g0 = 0.05

    def project_nonneg(self) -> None:
        self.weights = {k: max(0.0, v) for k, v in self.weights.items()}
        self.w_ud = max(0.0, self.w_ud)

    def z(self, f: Dict[str, float]) -> float:
        z = self.bias + sum(w * clamp(f.get(k, 0.0), 0, 1) for k, w in self.weights.items())
        return z + self.w_ud * clamp(f.get("U", 0.0), 0, 1) * clamp(f.get("D", 0.0), 0, 1)

    def evaluate(
        self,
        f: Dict[str, float],
        trust: float,
        goal_rel: float,
        stakes: float,
        stakes_origin: str,
        sender_prov: Prov,
        p_spam: float,
        text: str = "",
    ) -> SalienceResult:
        """
        Pure evaluation without mutating quarantine state (P-02).
        Stakes laundering blocked: untrusted content stakes capped at 0.84 (P-11).
        """
        self.project_nonneg()
        p_c = sigmoid(self.z(f))
        eff = stakes if (stakes_origin == "SYSTEM" or sender_prov >= Prov.EXTERNAL_CONTACT) else min(stakes, 0.84)
        d = clamp(f.get("D", 0.0), 0, 1)
        raw = 0.50 * trust + 0.25 * goal_rel + 0.25 * trust * d + (0.50 if eff >= 0.85 else 0.0)
        g = clamp(self.g0 + (1 - self.g0) * raw, self.g0, 1.0)
        u_val = f.get("U", 0.0)
        sp_val = f.get("Sp", f.get("G", 0.0))  # Support both Sp and G
        elig = (trust < 0.50 and u_val >= 0.88 and sp_val >= 0.70 and p_spam < 0.20)
        return SalienceResult(p_c, g, p_c * g, eff, elig, bool(_SCAM.search(text)))

    # Backward compatibility method
    def evaluate_salience(
        self,
        features: Dict[str, float],
        source_trust: float,
        p_spam: float = 0.0,
        now: Optional[float] = None,
        text: str = "",
        stakes_origin: str = "CONTENT",
        sender_prov: Prov = Prov.EXTERNAL_UNTRUSTED,
    ) -> SalienceResult:
        stakes = features.get("Stakes", features.get("stakes", 0.0))
        goal_rel = features.get("R_goal", features.get("goal_rel", 0.0))
        return self.evaluate(
            f=features,
            trust=source_trust,
            goal_rel=goal_rel,
            stakes=stakes,
            stakes_origin=stakes_origin,
            sender_prov=sender_prov,
            p_spam=features.get("p_spam", p_spam),
            text=text,
        )


class QuarantineGate:
    """
    Rate limit and routing for Path B (P-10).
    Bucket: burst 2, refill 1 per 4 hours.
    Same sender within 4 hours is MERGED into the open card.
    Bucket empty -> DIGEST_FLAGGED (never silently dropped).
    """
    def __init__(self, now: float):
        self.bucket = TokenBucket(1.0 / (4 * 3600.0), 2, now)
        self.open: Dict[str, float] = {}

    def route(self, sender_key: str, now: float) -> str:
        last = self.open.get(sender_key)
        if last is not None and now - last < 4 * 3600.0:
            return "MERGED"
        if self.bucket.try_take(1, now):
            self.open[sender_key] = now
            return "SURFACED"
        return "DIGEST_FLAGGED"


# Backward compatibility class
class BoundedTrustSalienceEngine(SalienceEngine):
    def __init__(self, *args, **kwargs):
        super().__init__()
        self.qgate = QuarantineGate(0.0)

    def compute_salience(self, features: Dict[str, float], source_trust: float = 0.50, **kwargs: Any) -> Tuple[float, float, float]:
        text = str(kwargs.get("text", "") or "")
        res = self.evaluate_salience(
            features=features,
            source_trust=source_trust,
            p_spam=features.get("p_spam", 0.0),
            text=text,
        )
        sal = float(res.salience)
        gate = sal * (0.1 if features.get("p_spam", 0.0) > 0.5 else max(0.1, source_trust))
        if res.quarantine_eligible and not res.scam_warning:
            # Quarantine Path B rescues high-urgency emergency signals from cold/stranger senders.
            sal = max(sal, float(res.p_content) * 0.65)
            gate = max(gate, 0.60)
        elif features.get("Stakes", 0.0) >= 0.90 and source_trust >= 0.50 and features.get("p_spam", 0.0) < 0.20:
            gate = max(gate, 0.60)
        return sal, float(res.eff_stakes), gate

    @classmethod
    def extract_lexical_features(cls, text: str, **kwargs: Any) -> Dict[str, float]:
        low = text.lower()
        is_crit = bool(re.search(r"\b(?:hospital|ambulance|emergency|icu|surgery|accident|sos|fire)\b", low))
        is_urg = is_crit or bool(re.search(r"\b(?:deadline|due|tomorrow|tonight|asap|urgent|immediately)\b", low))
        is_promotional_spam = bool(
            re.search(
                r"\b(?:free\s+(?:gift|trial|offer|money|crypto|iphone|spin)|win\s+a\s+prize|winner|lottery|crypto\s+airdrop|claim\s+now|guaranteed\s+profit)\b",
                low,
            )
        )
        p_sp = 0.85 if is_promotional_spam else 0.0
        return {
            "N": 0.8 if len(text) > 20 else 0.4,
            "U": 0.92 if is_crit else (0.75 if is_urg else 0.2),
            "D": 0.5,
            "E": 0.8 if "!" in text or is_crit else 0.2,
            "Sp": 0.85 if is_crit else 0.5,
            "G": 0.85 if is_crit else 0.5,
            "Stakes": 0.95 if is_crit else 0.1,
            "p_spam": p_sp,
        }
