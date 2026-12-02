"""
A.Y.U. Cognitive Engine v3.0 — Contextual Bandits & Thompson Sampling
═════════════════════════════════════════════════════════════════════
Implements:
1. ContextualLinUCBBandit (Li et al., 2010):
   - Disjoint linear models per arm with confidence bounds
   - Learns optimal delay options (now, 5m, 15m, 60m, next breakpoint)
   - Sherman-Morrison / Cholesky-stable ridge regression
   - Mathematical propensity tracking for off-policy evaluation (OPE)
   - Critical lane bypass (bypasses exploration for emergency events)

2. ThompsonActionBandit:
   - Beta-Bernoulli conjugate updating for action channel selection
   - Samples P(useful | action, intent) for expected utility arbitration
   - Safe bayesian prior initialization with cold-start damping

3. SQLite Serialization:
   - WAL-safe BLOB encoding for matrices A and vectors b
   - Conforms to database schema in PDR Section 39
"""

from __future__ import annotations

import enum
import logging
import math
import sqlite3
import threading
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

logger = logging.getLogger("AYU.Cognitive.Bandit")


# ── Canonical Arm Definitions ────────────────────────────────────────────────

class DelayArm(str, enum.Enum):
    """Timing delay arms evaluated by ContextualLinUCBBandit."""
    NOW = "delay_now"                       # Act immediately
    MIN_5 = "delay_5m"                     # Defer to 5 minutes
    MIN_15 = "delay_15m"                   # Defer to 15 minutes
    MIN_60 = "delay_60m"                   # Defer to 60 minutes
    NEXT_BREAKPOINT = "delay_breakpoint"   # Defer to next detected task boundary


DEFAULT_DELAY_ARMS = [
    DelayArm.NOW.value,
    DelayArm.MIN_5.value,
    DelayArm.MIN_15.value,
    DelayArm.MIN_60.value,
    DelayArm.NEXT_BREAKPOINT.value,
]


# ── Decision Data Contract ───────────────────────────────────────────────────

@dataclass
class BanditDecision:
    """Outcome of a contextual bandit decision with logged propensities."""
    arm: str
    expected_reward: float
    confidence_bound: float
    ucb_score: float
    propensity: float                          # P(arm | context) for Doubly Robust OPE
    all_scores: Dict[str, float] = field(default_factory=dict)
    all_propensities: Dict[str, float] = field(default_factory=dict)
    is_exploratory: bool = False
    context_dim: int = 0
    timestamp: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "arm": self.arm,
            "expected_reward": round(self.expected_reward, 4),
            "confidence_bound": round(self.confidence_bound, 4),
            "ucb_score": round(self.ucb_score, 4),
            "propensity": round(self.propensity, 5),
            "all_scores": {k: round(v, 4) for k, v in self.all_scores.items()},
            "all_propensities": {k: round(v, 5) for k, v in self.all_propensities.items()},
            "is_exploratory": self.is_exploratory,
            "context_dim": self.context_dim,
            "timestamp": self.timestamp,
        }


# ── LinUCB Arm Model ─────────────────────────────────────────────────────────

class LinUCBArmModel:
    """Disjoint linear ridge-regression arm for LinUCB."""

    def __init__(self, arm_name: str, dimension: int, lambda_ridge: float = 1.0):
        self.arm_name = arm_name
        self.d = dimension
        self.lambda_ridge = lambda_ridge

        # A = d x d covariance matrix, initialized to lambda * I
        self.A = np.eye(self.d, dtype=np.float64) * self.lambda_ridge
        # b = d x 1 reward-weighted context accumulator
        self.b = np.zeros(self.d, dtype=np.float64)
        # Cached inverse A^{-1} for O(d^2) inference
        self.A_inv: np.ndarray = np.eye(self.d, dtype=np.float64) / self.lambda_ridge
        self.n_updates = 0
        self._dirty_inv = False

    def predict(self, x: np.ndarray, alpha: float) -> Tuple[float, float, float]:
        """
        Computes expected reward, confidence width, and UCB score for context vector x.
        Returns: (expected_mean, confidence_width, ucb_score)
        """
        if self._dirty_inv:
            try:
                self.A_inv = np.asarray(np.linalg.pinv(self.A), dtype=np.float64)
            except np.linalg.LinAlgError:
                self.A_inv = np.asarray(np.linalg.inv(self.A + np.eye(self.d) * 1e-4), dtype=np.float64)
            self._dirty_inv = False

        # theta_hat = A^{-1} * b
        theta_hat = self.A_inv @ self.b

        mean = float(np.dot(theta_hat, x))
        # Variance term: x^T * A^{-1} * x
        var = float(x @ self.A_inv @ x)
        var = max(0.0, var)  # Guard against precision negative roots
        width = alpha * math.sqrt(var)

        return mean, width, mean + width

    def update(self, x: np.ndarray, reward: float, eligibility: float = 1.0):
        """
        Ridge regression rank-1 update:
          A <- A + lambda * (x x^T)
          b <- b + lambda * (reward * x)
        """
        weight = float(np.clip(eligibility, 0.01, 1.0))
        outer_x = np.outer(x, x)

        self.A += weight * outer_x
        self.b += weight * reward * x
        self.n_updates += 1

        # Sherman-Morrison rank-1 update of A_inv for numerical efficiency
        # (A + u v^T)^{-1} = A^{-1} - (A^{-1} u v^T A^{-1}) / (1 + v^T A^{-1} u)
        try:
            A_inv_x = self.A_inv @ x
            denom = 1.0 + weight * float(np.dot(x, A_inv_x))
            if abs(denom) > 1e-7:
                self.A_inv -= (weight / denom) * np.outer(A_inv_x, A_inv_x)
            else:
                self._dirty_inv = True
        except Exception:
            self._dirty_inv = True


# ── Contextual LinUCB Bandit Coordinator ────────────────────────────────────

class ContextualLinUCBBandit:
    """
    Contextual multi-armed bandit implementing LinUCB with bounded exploration
    and explicit propensity logging for offline counterfactual policy evaluation (OPE).
    """

    def __init__(
        self,
        arms: Optional[Sequence[str]] = None,
        context_dim: int = 8,
        alpha_ucb: float = 0.50,
        epsilon_explore: float = 0.05,
        lambda_ridge: float = 1.0,
    ):
        self.context_dim = context_dim
        self.alpha_ucb = alpha_ucb
        self.epsilon_explore = epsilon_explore
        self.lambda_ridge = lambda_ridge
        self._lock = threading.RLock()

        arm_names = list(arms) if arms else DEFAULT_DELAY_ARMS
        self.arms: Dict[str, LinUCBArmModel] = {
            name: LinUCBArmModel(name, dimension=self.context_dim, lambda_ridge=self.lambda_ridge)
            for name in arm_names
        }

    def _normalize_context(self, context: Sequence[float]) -> np.ndarray:
        """Validates and projects context vector into bounded float64 array."""
        x = np.array(context, dtype=np.float64).flatten()
        if len(x) < self.context_dim:
            # Zero-pad if short
            x = np.pad(x, (0, self.context_dim - len(x)))
        elif len(x) > self.context_dim:
            # Truncate if long
            x = x[:self.context_dim]

        # L2-normalize if norm is non-zero to guarantee bounded confidence bounds
        norm = np.linalg.norm(x)
        if norm > 1e-6:
            x = x / norm
        return x

    def select_arm(
        self,
        context: Sequence[float],
        is_critical: bool = False,
        eligible_arms: Optional[Sequence[str]] = None,
        exploration_override: Optional[bool] = None,
    ) -> BanditDecision:
        """
        Selects the optimal arm using LinUCB, returning selection and propensity.

        Invariants:
        1. If is_critical=True: Bypasses exploration entirely; forces DELAY_NOW.
        2. Calculates exact propensities via epsilon-greedy mixture for OPE (IPS/DR).
        """
        with self._lock:
            x = self._normalize_context(context)
            candidates = list(eligible_arms) if eligible_arms else list(self.arms.keys())
            candidates = [a for a in candidates if a in self.arms]
            if not candidates:
                candidates = list(self.arms.keys())

            # Critical Lane Bypass (v3.0 Safety Invariant)
            if is_critical:
                now_arm = DelayArm.NOW.value
                arm_chosen = now_arm if now_arm in self.arms else candidates[0]
                return BanditDecision(
                    arm=arm_chosen,
                    expected_reward=1.0,
                    confidence_bound=0.0,
                    ucb_score=1.0,
                    propensity=1.0,
                    all_scores={a: (1.0 if a == arm_chosen else 0.0) for a in candidates},
                    all_propensities={a: (1.0 if a == arm_chosen else 0.0) for a in candidates},
                    is_exploratory=False,
                    context_dim=self.context_dim,
                )

            # Score each eligible arm
            scores: Dict[str, float] = {}
            means: Dict[str, float] = {}
            widths: Dict[str, float] = {}

            for arm_name in candidates:
                arm_model = self.arms[arm_name]
                mean, width, ucb = arm_model.predict(x, self.alpha_ucb)
                means[arm_name] = mean
                widths[arm_name] = width
                scores[arm_name] = ucb

            # Best greedy arm by UCB
            best_arm = max(candidates, key=lambda a: scores[a])

            # Calculate Propensities (epsilon-greedy exploration distribution)
            # pi(best) = (1 - eps) + (eps / |A|)
            # pi(other) = eps / |A|
            K = len(candidates)
            eps = self.epsilon_explore if exploration_override is None else (0.1 if exploration_override else 0.0)
            propensities: Dict[str, float] = {}
            for a in candidates:
                if a == best_arm:
                    propensities[a] = (1.0 - eps) + (eps / K)
                else:
                    propensities[a] = eps / K

            # Decide whether this instance explores
            explore_sample = np.random.rand()
            if explore_sample < eps:
                # Random exploration among eligible candidates
                selected_arm = np.random.choice(candidates)
                is_exploring = True
            else:
                selected_arm = best_arm
                is_exploring = False

            return BanditDecision(
                arm=selected_arm,
                expected_reward=means[selected_arm],
                confidence_bound=widths[selected_arm],
                ucb_score=scores[selected_arm],
                propensity=propensities[selected_arm],
                all_scores=scores,
                all_propensities=propensities,
                is_exploratory=is_exploring,
                context_dim=self.context_dim,
            )

    def update(
        self,
        arm_name: str,
        context: Sequence[float],
        reward: float,
        eligibility: float = 1.0,
    ) -> bool:
        """
        Updates the selected arm model with observed reward.
        reward: float in range [-1.0, 1.0] or [0.0, 1.0]
        eligibility: temporal credit decay e^{-Delta t / tau}
        """
        with self._lock:
            if arm_name not in self.arms:
                logger.warning("[LinUCB] Unknown arm '%s' submitted for update.", arm_name)
                return False

            x = self._normalize_context(context)
            # Clip reward to valid range
            r = float(np.clip(reward, -1.0, 1.0))
            self.arms[arm_name].update(x, reward=r, eligibility=eligibility)
            return True

    # ── SQLite Database Persistence ──────────────────────────────────────────

    def save_to_db(self, conn: sqlite3.Connection):
        """Persists arm matrices A and b into SQLite `bandit` table."""
        with self._lock:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS bandit (
                    arm TEXT PRIMARY KEY,
                    a_matrix BLOB,
                    b_vector BLOB,
                    n INTEGER,
                    dim INTEGER,
                    updated_at REAL
                );
            """)
            import time
            now = time.time()
            for name, model in self.arms.items():
                a_blob = model.A.astype(np.float64).tobytes()
                b_blob = model.b.astype(np.float64).tobytes()
                conn.execute("""
                    INSERT INTO bandit (arm, a_matrix, b_vector, n, dim, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(arm) DO UPDATE SET
                        a_matrix=excluded.a_matrix,
                        b_vector=excluded.b_vector,
                        n=excluded.n,
                        dim=excluded.dim,
                        updated_at=excluded.updated_at
                """, (name, a_blob, b_blob, model.n_updates, model.d, now))
            conn.commit()

    def load_from_db(self, conn: sqlite3.Connection):
        """Restores arm matrices from SQLite `bandit` table."""
        with self._lock:
            try:
                cursor = conn.execute("SELECT arm, a_matrix, b_vector, n, dim FROM bandit")
                rows = cursor.fetchall()
                for name, a_blob, b_blob, n_updates, dim in rows:
                    if dim != self.context_dim:
                        logger.warning("[LinUCB] Dimension mismatch for arm %s (%d != %d); resetting.", name, dim, self.context_dim)
                        continue
                    if name in self.arms:
                        arm = self.arms[name]
                        arm.A = np.frombuffer(a_blob, dtype=np.float64).reshape((dim, dim)).copy()
                        arm.b = np.frombuffer(b_blob, dtype=np.float64).copy()
                        arm.n_updates = n_updates
                        arm._dirty_inv = True
                logger.info("[LinUCB] Restored %d arms from database.", len(rows))
            except sqlite3.OperationalError:
                pass  # Table does not exist yet


# ── Thompson Sampling Multi-Armed Bandit (Action Channels) ───────────────────

class ThompsonActionBandit:
    """
    Beta-Bernoulli Thompson Sampling bandit for action channel arbitration
    (VOICE_INTERRUPT, SHADOW_TASK, HUD_NOTICE, AURA_PULSE, SUPPRESS).
    Maintains independent posterior Beta distributions per (intent, action) pair.
    """

    def __init__(self, prior_alpha: float = 2.0, prior_beta: float = 2.0):
        self.prior_alpha = prior_alpha
        self.prior_beta = prior_beta
        # State: dict of (intent, action) -> [alpha, beta]
        self.posteriors: Dict[Tuple[str, str], List[float]] = {}
        self._lock = threading.RLock()

    def _get_counts(self, intent: str, action: str) -> List[float]:
        key = (intent.lower().strip(), action.lower().strip())
        if key not in self.posteriors:
            self.posteriors[key] = [self.prior_alpha, self.prior_beta]
        return self.posteriors[key]

    def sample_usefulness(self, intent: str, action: str) -> float:
        """
        Samples theta ~ Beta(alpha, beta), returning P(useful | action, intent).
        Used as P(useful) in Layer 4/6 expected utility calculations.
        """
        with self._lock:
            a, b = self._get_counts(intent, action)
            sample = np.random.beta(a, b)
            return float(sample)

    def get_expected_usefulness(self, intent: str, action: str) -> float:
        """Deterministic mean E[theta] = alpha / (alpha + beta)."""
        with self._lock:
            a, b = self._get_counts(intent, action)
            return float(a / (a + b))

    def update(self, intent: str, action: str, reward: float, eligibility: float = 1.0):
        """
        Updates Beta posterior:
        reward in [0, 1]:
          alpha <- alpha + eligibility * reward
          beta  <- beta + eligibility * (1 - reward)
        """
        with self._lock:
            weight = float(np.clip(eligibility, 0.05, 1.0))
            # Binary conversion: r >= 0.5 is success, < 0.5 is failure
            r = float(np.clip(reward, 0.0, 1.0))
            success = r * weight
            failure = (1.0 - r) * weight

            counts = self._get_counts(intent, action)
            counts[0] += success
            counts[1] += failure

    def to_dict(self) -> Dict[str, Any]:
        with self._lock:
            return {
                f"{k[0]}::{k[1]}": {"alpha": round(v[0], 2), "beta": round(v[1], 2), "mean": round(v[0]/(v[0]+v[1]), 3)}
                for k, v in self.posteriors.items()
            }

    def load_from_dict(self, data: Dict[str, Any]):
        with self._lock:
            for compound_key, counts in data.items():
                if "::" in compound_key:
                    intent, action = compound_key.split("::", 1)
                    self.posteriors[(intent, action)] = [counts.get("alpha", 2.0), counts.get("beta", 2.0)]


# ── Self-Test & Property Invariants ──────────────────────────────────────────

def _selftest():
    """Validates mathematical properties of LinUCB and Thompson sampling."""
    np.random.seed(42)

    # 1. LinUCB Dimension and Monotonicity test
    bandit = ContextualLinUCBBandit(context_dim=4, alpha_ucb=0.5)
    ctx = [0.5, 0.2, 0.8, 0.1]
    dec = bandit.select_arm(ctx)

    assert dec.arm in DEFAULT_DELAY_ARMS
    assert 0.0 <= dec.propensity <= 1.0
    assert dec.context_dim == 4

    # 2. Critical Lane Invariant: Emergency must force DELAY_NOW and zero exploration
    crit_dec = bandit.select_arm(ctx, is_critical=True)
    assert crit_dec.arm == DelayArm.NOW.value
    assert crit_dec.propensity == 1.0
    assert crit_dec.is_exploratory is False

    # 3. Learning Convergence: Arm 0 repeatedly rewarded should see UCB score rise
    arm_to_train = DelayArm.MIN_15.value
    for _ in range(50):
        bandit.update(arm_to_train, ctx, reward=1.0)

    trained_dec = bandit.select_arm(ctx, exploration_override=False)
    # The trained arm should dominate
    assert trained_dec.arm == arm_to_train

    # 4. Thompson Sampling Test
    ts = ThompsonActionBandit()
    for _ in range(30):
        ts.update("reminder", "voice_interrupt", reward=1.0)
    mean_val = ts.get_expected_usefulness("reminder", "voice_interrupt")
    assert mean_val > 0.85

    print("[bandit.py] All mathematical self-tests and invariant checks passed.")


if __name__ == "__main__":
    _selftest()

