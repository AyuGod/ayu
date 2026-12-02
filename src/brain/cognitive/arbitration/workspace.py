"""
A.Y.U. Cognitive Engine v4.1 — 3-Lane Submodular Knapsack Attention Workspace (P-11, P-23, P-24)
═══════════════════════════════════════════════════════════════════════════════════════════════
Implements competitive attention arbitration:
1. 3-Lane Priority Architecture (P-11, P-24):
   - CRITICAL: Requires trusted origin and token bucket take; untrusted demoted to routine with stakes capped at 0.84.
   - COMMITMENT: Dedicated commitment token bucket; overflows to digest, NEVER dropped.
   - ROUTINE: Competes in exact submodular knapsack under rolling token bucket.
2. Exact Submodular Knapsack (P-23):
   Solves argmax x'pi - 0.5 x' S x s.t. x'c <= B with lateral inhibition and lower-cost tie-breaking.
3. Digest Store:
   Maintains deferred proposals with 24h TTL; commitment items never expire.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from brain.cognitive.attention.salience import TokenBucket
from brain.cognitive.core.knobs import CompiledParams, compile_knobs
from brain.cognitive.utils import unit

logger = logging.getLogger("AYU.Cognitive.Workspace")

INF = float("inf")
DAY = 86400.0


# =============================================================================
# 1. PROPOSAL DEFINITION
# =============================================================================
@dataclass(eq=False)
class Proposal:
    pid: str = ""
    vec: np.ndarray = field(default_factory=lambda: np.zeros(8, dtype=np.float32))
    pi: float = 0.5
    cost: float = 1.0               # Attention tokens
    lane: str = "ROUTINE"           # ROUTINE | COMMITMENT | CRITICAL
    stakes: float = 0.0
    trusted: bool = True            # SYSTEM origin or bound contact
    expires_ts: float = INF
    scam_warning: bool = False
    payload: Any = None

    def __init__(
        self,
        pid: Optional[str] = None,
        vec: Optional[np.ndarray] = None,
        pi: Optional[float] = None,
        cost: float = 1.0,
        lane: str = "ROUTINE",
        stakes: float = 0.0,
        trusted: bool = True,
        expires_ts: float = INF,
        scam_warning: bool = False,
        payload: Any = None,
        id: Optional[str] = None,
        situation_id: Optional[str] = None,
        title: Optional[str] = None,
        content: Optional[str] = None,
        priority: Optional[float] = None,
        is_critical: Optional[bool] = None,
        **kwargs: Any,
    ) -> None:
        self.pid = pid or id or f"prop_{time.time()}"
        self.vec = vec if vec is not None else np.zeros(8, dtype=np.float32)
        self.pi = pi if pi is not None else (priority if priority is not None else 0.5)
        self.cost = cost
        self.lane = "CRITICAL" if (is_critical or lane == "CRITICAL") else lane
        self.stakes = stakes
        self.trusted = trusted
        self.expires_ts = expires_ts
        self.scam_warning = scam_warning
        p = dict(payload) if isinstance(payload, dict) else {}
        if situation_id:
            p["situation_id"] = situation_id
        if title:
            p["title"] = title
        if content:
            p["content"] = content
        self.payload = p or payload

    # Backward compatibility properties
    @property
    def id(self) -> str:
        return self.pid

    @property
    def priority(self) -> float:
        return self.pi

    @property
    def is_critical(self) -> bool:
        return self.lane == "CRITICAL"

    @property
    def title(self) -> str:
        if isinstance(self.payload, dict):
            return self.payload.get("title", self.payload.get("text", self.pid))
        return self.pid

    @property
    def situation_id(self) -> str:
        if isinstance(self.payload, dict):
            return self.payload.get("sit", "")
        return ""


@dataclass
class Arbitration:
    critical: List[Proposal]
    commitment: List[Proposal]
    chosen: List[Proposal]
    digest: List[Proposal]
    dropped: List[Proposal]
    demoted: List[str]


# =============================================================================
# 2. EXACT SUBMODULAR KNAPSACK (P-23)
# =============================================================================
def knapsack_exact(routine: List[Proposal], budget: float, gamma_inh: float) -> List[Proposal]:
    """
    x* = argmax_{x in F} x.pi - 1/2 x' S x, F = {x in {0,1}^n : x.c <= B},
    S_ij = gamma * max(0, cos(v_i, v_j)) (i != j), unit-normalized vectors.
    Feasible masks selected from cost vector first; ties break to lower cost.
    """
    n = len(routine)
    if n == 0 or budget <= 0:
        return []

    pis = np.array([p.pi for p in routine])
    costs = np.array([p.cost for p in routine])
    V = np.stack([unit(p.vec.astype(np.float64)) for p in routine])
    S = gamma_inh * np.clip(V @ V.T, 0.0, None)
    np.fill_diagonal(S, 0.0)

    masks = ((np.arange(1 << n)[:, None] >> np.arange(n)) & 1).astype(np.float64)
    tc = masks @ costs
    feas = np.flatnonzero(tc <= budget + 1e-9)
    M = masks[feas]
    sc = M @ pis - 0.5 * np.einsum("mi,ij,mj->m", M, S, M)
    best = feas[np.lexsort((tc[feas], -np.round(sc, 12)))[0]]
    return [routine[i] for i in range(n) if (int(best) >> i) & 1]


def arbitrate(
    proposals: Sequence[Proposal],
    budget_tokens: float,
    now: float,
    params: CompiledParams,
    crit_bucket: TokenBucket,
    commit_bucket: TokenBucket,
    max_routine: int = 12,
) -> Arbitration:
    """
    3-lane arbitration (P-11, P-24):
    - CRITICAL needs trusted origin AND token bucket take (else demoted).
    - COMMITMENT has dedicated bucket and overflows to digest (never dropped).
    - ROUTINE competes in knapsack under rolling hourly budget.
    """
    valid = sorted([p for p in proposals if p.expires_ts > now], key=lambda p: (-p.pi, p.pid))
    crit, commit, pool, digest, demoted = [], [], [], [], []

    for p in valid:
        if p.lane == "CRITICAL":
            if p.trusted and crit_bucket.try_take(1, now):
                crit.append(p)
            else:
                p.lane, p.stakes = "ROUTINE", min(p.stakes, 0.84)
                demoted.append(p.pid)
                pool.append(p)
        elif p.lane == "COMMITMENT":
            (commit if commit_bucket.try_take(1, now) else digest).append(p)
        else:
            pool.append(p)

    routine, overflow = pool[:max_routine], pool[max_routine:]
    chosen = knapsack_exact(routine, budget_tokens, params.gamma_inh)
    chosen_ids = {p.pid for p in chosen}
    rest = overflow + [p for p in routine if p.pid not in chosen_ids]
    digest += [p for p in rest if p.pi >= params.pi_min_digest]
    dropped = [p for p in rest if p.pi < params.pi_min_digest]
    return Arbitration(crit, commit, chosen, digest, dropped, demoted)


# =============================================================================
# 3. DIGEST STORE
# =============================================================================
@dataclass
class DigestItem:
    id: str
    title: str
    content: str
    category: str = "General"
    priority: float = 0.50
    created_at: float = field(default_factory=time.time)
    source: str = "workspace"
    metadata: Dict[str, Any] = field(default_factory=dict)


class DigestStore:
    """Unified Digest store with TTL: routine items expire in 24h; commitment items never expire."""
    def __init__(self, max_capacity: int = 100, **kwargs: Any) -> None:
        self.max_capacity = max_capacity
        self.items: Dict[str, Tuple[Proposal, float]] = {}

    def add(self, p: Proposal, now: float) -> None:
        if len(self.items) >= self.max_capacity and p.pid not in self.items:
            lowest_k = min(self.items, key=lambda k: (self.items[k][0].lane == "COMMITMENT", self.items[k][0].pi))
            del self.items[lowest_k]
        self.items.setdefault(p.pid, (p, now))

    def add_item(self, item: DigestItem) -> str:
        """Converts legacy DigestItem into canonical Proposal in unified DigestStore."""
        vec = np.zeros(8, dtype=np.float32)
        p = Proposal(
            pid=item.id,
            vec=vec,
            pi=item.priority,
            cost=1.0,
            lane="COMMITMENT" if item.category.lower() == "commitment" else "ROUTINE",
            stakes=0.2,
            trusted=True,
            payload={"title": item.title, "text": item.content, "category": item.category, **item.metadata},
        )
        self.add(p, item.created_at)
        return item.id

    def add_from_proposal(self, p: Proposal, category: str = "Routine", now: Optional[float] = None) -> str:
        curr = now if now is not None else time.time()
        self.add(p, curr)
        return p.pid

    @property
    def count(self) -> int:
        return len(self.items)

    def clear(self) -> int:
        n = len(self.items)
        self.items.clear()
        return n

    def get_items(self, category: Optional[str] = None) -> List[DigestItem]:
        out: List[DigestItem] = []
        for p, ts in self.items.values():
            cat = str((p.payload or {}).get("category", p.lane))
            if category and cat.lower() != category.lower():
                continue
            out.append(
                DigestItem(
                    id=p.pid,
                    title=str((p.payload or {}).get("title", p.pid)),
                    content=str((p.payload or {}).get("text", "")),
                    category=cat,
                    priority=p.pi,
                    created_at=ts,
                )
            )
        return sorted(out, key=lambda x: -x.priority)

    def expire(self, now: float, ttl_s: float = DAY) -> int:
        dead = [k for k, (p, t) in self.items.items() if p.lane != "COMMITMENT" and now - t > ttl_s]
        for k in dead:
            del self.items[k]
        return len(dead)

    def flush(self, now: float, max_items: int = 7) -> List[Proposal]:
        ranked = sorted(self.items.values(), key=lambda pt: (pt[0].lane != "COMMITMENT", -pt[0].pi))
        out = [p for p, _ in ranked[:max_items]]
        for p in out:
            del self.items[p.pid]
        return out

    def compile_digest(self) -> str:
        if not self.items:
            return "No pending items in digest."
        lines = ["# Digest Summary"]
        for p, _ in sorted(self.items.values(), key=lambda pt: -pt[0].pi):
            if isinstance(p.payload, dict):
                t = str(p.payload.get("title", "") or "").strip()
                c = str(p.payload.get("text", "") or "").strip()
                label = f"{t} — {c}" if t and c and t != c else (t or c or p.pid)
            else:
                label = str(p.pid)
            lines.append(f"- [{p.lane}] {label} (priority: {p.pi:.2f})")
        return "\n".join(lines)

    def pending(self) -> List[Proposal]:
        """Returns list of all pending proposals currently held in digest."""
        return [p for p, _ in self.items.values()]



# =============================================================================
# 4. BACKWARD COMPATIBLE ATTENTION WORKSPACE
# =============================================================================
class AttentionWorkspace:
    """Global competitive workspace managing candidate proposals and continuous token buckets."""
    def __init__(self, gamma_inhibition: float = 0.70, hourly_budget: int = 3):
        self.gamma_inhibition = gamma_inhibition
        self.params = compile_knobs(hourly_budget=hourly_budget)
        self.crit_bucket = TokenBucket(3.0 / 3600.0, 3, time.time())
        self.commit_bucket = TokenBucket(2.0 / 3600.0, 2, time.time())
        self.budget_bucket = TokenBucket(hourly_budget / 3600.0, float(hourly_budget), time.time())
        self.digest = DigestStore()
        self._proposals: Dict[str, Proposal] = {}

    def submit_proposal(self, proposal: Proposal) -> str:
        self._proposals[proposal.pid] = proposal
        return proposal.pid

    def remove_proposal(self, proposal_id: str) -> Optional[Proposal]:
        return self._proposals.pop(proposal_id, None)

    def purge_situation(self, situation_id: str) -> List[Proposal]:
        purged = [p for p in self._proposals.values() if getattr(p, "situation_id", None) == situation_id or p.payload.get("situation_id") == situation_id]
        for p in purged:
            self._proposals.pop(p.pid, None)
        return purged

    def solve(
        self,
        budget: Optional[float] = None,
        now: Optional[float] = None,
        digest_threshold: Optional[float] = None,
    ) -> Tuple[List[Proposal], List[Proposal]]:
        curr = now if now is not None else time.time()
        b = budget if budget is not None else self.budget_bucket.peek(curr)
        arb = arbitrate(
            proposals=list(self._proposals.values()),
            budget_tokens=b,
            now=curr,
            params=self.params,
            crit_bucket=self.crit_bucket,
            commit_bucket=self.commit_bucket,
        )
        for p in arb.critical + arb.commitment + arb.chosen:
            self._proposals.pop(p.pid, None)
        for p in arb.digest:
            self.digest.add(p, curr)
        return arb.critical + arb.commitment + arb.chosen, arb.digest
