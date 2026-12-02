"""
A.Y.U. Cognitive Engine v4.1 — Anchored Situations & Leaky Accumulators (P-06, P-07, P-08, P-09)
═════════════════════════════════════════════════════════════════════════════════════════════════
Implements Ratcliff's Drift-Diffusion Model (DDM) leaky accumulator
with topological anchor checkpointing and flood-protected direct escalation:
1. Prior-Mean Escalation (P-06): Sharp rise (>= 0.35) evaluated against prior mean
   BEFORE folding in current event salience, with absolute threshold floor.
2. Direct Fire Flood Guard (P-07): Direct and sharp fires strictly limited to
   max 1 per 120s and max 3 per hour per situation.
3. Resilient Resolution (P-08): Resolved situations re-open upon new directed requests.
4. Bounded Centroid Drift (P-09): Pulls centroid toward genesis vector if similarity < 0.5.
5. Firing Count Decay: n_fire decays by 1 per 24 hours of quiet.
"""

from __future__ import annotations

import logging
import math
import time
from collections import deque
from dataclasses import dataclass, field, replace
from typing import Deque, Dict, List, Optional, Set, Tuple, Any

import numpy as np

from brain.cognitive.core.knobs import CompiledParams, compile_knobs
from brain.cognitive.utils import unit

logger = logging.getLogger("AYU.Cognitive.Situations")

DAY = 86400.0
H = 3600.0


@dataclass
class EvidenceItem:
    timestamp: float
    source: str
    salience: float
    summary: str
    contribution: float


@dataclass
class FireDecision:
    fire: bool
    reason: str


@dataclass(eq=False, init=False)
class Situation:
    sid: str
    title: str
    thread_id: str
    genesis: np.ndarray
    centroid: np.ndarray
    entities: Set[str]
    params: CompiledParams
    acc: float = 0.0
    mean_sal: float = 0.0
    n_events: int = 0
    last_t: float = 0.0
    state: str = "OPEN"             # OPEN | FIRED | RESOLVED | EXPIRED
    n_fire: int = 0
    last_fire_t: Optional[float] = None
    refractory_until: float = 0.0
    resolved_t: Optional[float] = None
    direct_times: Deque[float] = field(default_factory=deque)

    MIN_DIRECT_GAP_S = 120.0
    MAX_DIRECT_PER_HOUR = 3

    def __init__(
        self,
        sid: str = "",
        title: str = "",
        thread_id: str = "",
        genesis: Optional[np.ndarray] = None,
        centroid: Optional[np.ndarray] = None,
        entities: Optional[Set[str]] = None,
        params: Optional[CompiledParams] = None,
        acc: float = 0.0,
        mean_sal: float = 0.0,
        n_events: int = 0,
        last_t: float = 0.0,
        state: str = "OPEN",
        n_fire: int = 0,
        last_fire_t: Optional[float] = None,
        refractory_until: float = 0.0,
        resolved_t: Optional[float] = None,
        direct_times: Optional[Deque[float]] = None,
        **legacy_kwargs: Any,
    ) -> None:
        self.sid = str(legacy_kwargs.pop("situation_id", sid) or sid or f"sit_{int(time.time() * 1000)}")
        self.title = title or f"situation {self.sid}"
        self.thread_id = thread_id or self.sid
        self.genesis = genesis.copy() if genesis is not None else np.zeros(8, dtype=np.float64)
        self.centroid = centroid.copy() if centroid is not None else self.genesis.copy()
        self.entities = set(entities) if entities is not None else set()

        base_params = params or compile_knobs()
        tau_h = legacy_kwargs.pop("tau_accumulator_hours", None)
        theta_base = legacy_kwargs.pop("theta_base", None)
        w_acc = legacy_kwargs.pop("w_acc", None)
        rho_post_fire = legacy_kwargs.pop("rho_post_fire", None)
        overrides: Dict[str, Any] = {}
        if tau_h is not None:
            overrides["tau_a_s"] = max(1.0, float(tau_h) * H)
        if theta_base is not None:
            overrides["theta_base"] = float(theta_base)
        if w_acc is not None:
            overrides["w_acc"] = float(w_acc)
        self.params = replace(base_params, **overrides) if overrides else base_params
        self._rho_post_fire = float(rho_post_fire) if rho_post_fire is not None else 0.30

        self.acc = float(acc)
        self.mean_sal = float(mean_sal)
        self.n_events = int(n_events)
        self.last_t = float(last_t)
        self.state = state
        self.n_fire = int(n_fire)
        self.last_fire_t = last_fire_t
        self.refractory_until = float(refractory_until)
        self.resolved_t = resolved_t
        self.direct_times = direct_times if direct_times is not None else deque()

    @property
    def id(self) -> str:
        return self.sid

    def calculate_threshold(self, user_stress: float = 0.0, user_focus: float = 0.0) -> float:
        """Dynamic threshold scaling gently upwards under cognitive load/focus."""
        return float(self.params.theta_base * (1.0 + 0.15 * max(0.0, user_stress) + 0.20 * max(0.0, user_focus)))

    def fire(self, timestamp: Optional[float] = None) -> None:
        curr = timestamp if timestamp is not None else 0.0
        self._fire(curr, self.params.theta_single, False)

    def accumulate(
        self,
        salience: float,
        timestamp: float,
        summary: str = "",
        source: str = "",
        new_vector: Optional[np.ndarray] = None,
        new_entities: Optional[Set[str]] = None,
        is_dm_or_mention: bool = True,
        **kwargs: Any,
    ) -> float:
        if not self.last_t:
            self.last_t = timestamp
        if new_entities:
            self.entities |= set(new_entities)
        if new_vector is not None:
            v = unit(new_vector.astype(np.float64))
            eta = max(1.0 / (self.n_events + 1), 0.10)
            self.centroid = unit((1 - eta) * self.centroid + eta * v)
        self._decay(timestamp)
        if salience >= self.params.s_floor:
            self.acc = max(0.0, self.acc + self.params.w_acc * salience * (1.0 if is_dm_or_mention else 0.4))
            self.n_events += 1
            self.mean_sal += max(1.0 / self.n_events, 0.2) * (salience - self.mean_sal)
        return self.acc

    def is_ready_to_fire(
        self,
        timestamp: float,
        threshold: float,
        single_event_salience: Optional[float] = None,
        **kwargs: Any,
    ) -> bool:
        if single_event_salience is not None:
            fd = self.observe(timestamp, single_event_salience, threshold, direction=1, directed=True, is_new_request=False)
            return fd.fire
        if self.state in ("RESOLVED", "EXPIRED") or timestamp < self.refractory_until:
            return False
        self._decay(timestamp)
        theta_k = threshold * (1.0 + self.params.kappa_escalate * self.n_fire_eff(timestamp))
        return self.acc >= theta_k


    @property
    def accumulator(self) -> float:
        return self.acc

    @accumulator.setter
    def accumulator(self, val: float) -> None:
        self.acc = val

    @property
    def mean_salience(self) -> float:
        return self.mean_sal

    @mean_salience.setter
    def mean_salience(self, val: float) -> None:
        self.mean_sal = val

    @property
    def event_count(self) -> int:
        return self.n_events

    def _decay(self, now: float) -> None:
        dt = max(0.0, now - self.last_t) if self.last_t else 0.0
        self.acc *= math.exp(-dt / self.params.tau_a_s)
        self.last_t = now

    def n_fire_eff(self, now: float) -> int:
        """n_fire decays by 1 per 24 hours of quiet (P-07)."""
        if self.last_fire_t is None:
            return 0
        return max(0, self.n_fire - int((now - self.last_fire_t) // DAY))

    def _flood_ok(self, now: float) -> bool:
        while self.direct_times and now - self.direct_times[0] > H:
            self.direct_times.popleft()
        if self.direct_times and now - self.direct_times[-1] < self.MIN_DIRECT_GAP_S:
            return False
        return len(self.direct_times) < self.MAX_DIRECT_PER_HOUR

    def _fire(self, now: float, theta_eff: float, direct: bool) -> None:
        self.n_fire = self.n_fire_eff(now) + 1
        self.last_fire_t = now
        self.state = "FIRED"
        self.acc = getattr(self, "_rho_post_fire", 0.30) * theta_eff
        self.refractory_until = now + min(8 * H, 0.5 * H * (2 ** (self.n_fire - 1)))
        if direct:
            self.direct_times.append(now)

    def resolve(self, now: Optional[float] = None, refractory_s: float = 24 * H, timestamp: Optional[float] = None) -> None:
        curr = now if now is not None else (timestamp if timestamp is not None else time.time())
        self.state, self.acc, self.n_fire, self.resolved_t = "RESOLVED", 0.0, 0, curr
        self.refractory_until = curr + refractory_s

    def observe(
        self,
        now: float,
        salience: float,
        theta_eff: float,
        direction: int = 1,
        directed: bool = True,
        is_new_request: bool = False,
    ) -> FireDecision:
        """
        Observes an event and evaluates firing conditions (P-06, P-07, P-08):
        - Sharp rise uses prior mean captured BEFORE updating with current event.
        - Direct fire flood guard limits pings to 1 per 120s and 3 per hour.
        - Resolved threads re-open on new directed requests.
        """
        if self.state == "EXPIRED":
            return FireDecision(False, "EXPIRED")

        if self.state == "RESOLVED":
            ok = (
                is_new_request
                and direction > 0
                and salience >= self.params.s_floor
                and self.resolved_t is not None
                and now - self.resolved_t >= 300.0
            )
            if not ok:
                return FireDecision(False, "RESOLVED")
            self.state, self.acc = "OPEN", 0.0

        self._decay(now)
        prior_n, prior_mean = self.n_events, self.mean_sal

        if direction < 0 or salience >= self.params.s_floor:
            self.acc = max(0.0, self.acc + self.params.w_acc * salience * direction * (1.0 if directed else 0.4))
            if direction > 0:
                self.n_events += 1
                self.mean_sal += max(1.0 / self.n_events, 0.2) * (salience - self.mean_sal)

        sharp = prior_n >= 1 and (salience - prior_mean) >= 0.35 and salience >= theta_eff
        direct = direction > 0 and (salience >= self.params.theta_single or sharp)

        if direct:
            if self._flood_ok(now):
                self._fire(now, theta_eff, True)
                return FireDecision(True, "DIRECT" if salience >= self.params.theta_single else "SHARP")
            return FireDecision(False, "DIRECT_FLOOD_MERGED")

        theta_k = theta_eff * (1.0 + self.params.kappa_escalate * self.n_fire_eff(now))
        if now >= self.refractory_until and self.acc >= theta_k:
            self._fire(now, theta_eff, False)
            return FireDecision(True, "ACCUMULATED")

        return FireDecision(False, "BELOW")


class SituationStore:
    """
    Anchored assignment with bounded centroid drift (P-09).
    score = 0.5 cos(v, c) + 0.3 [same thread] + 0.2 Jaccard(entities)
    """
    def __init__(self, params: Optional[CompiledParams] = None, match_threshold: float = 0.55, **kwargs: Any):
        self.params = params or compile_knobs()
        self.match_threshold = match_threshold
        self.items: Dict[str, Situation] = {}
        self._n = 0

    def by_thread(self, thread_id: str) -> Optional[Situation]:
        cands = [s for s in self.items.values() if s.thread_id == thread_id and s.state != "EXPIRED"]
        return max(cands, key=lambda s: s.last_t) if cands else None

    def get_open_situations(self) -> List[Situation]:
        return [s for s in self.items.values() if s.state not in ("RESOLVED", "EXPIRED")]

    @property
    def situations(self) -> Dict[str, Situation]:
        return self.items

    def assign(
        self,
        vec: np.ndarray,
        thread_id: str,
        entities: Set[str],
        now: float,
        title: str = "",
    ) -> Situation:
        v = unit(vec.astype(np.float64))
        best, best_score = None, -1.0

        for s in self.items.values():
            if s.state == "EXPIRED":
                continue
            cg = float(v @ s.genesis)
            same = s.thread_id == thread_id
            if not (cg >= self.params.theta_topic or (same and cg >= self.params.theta_topic / 2)):
                continue
            jac = len(entities & s.entities) / max(1, len(entities | s.entities))
            sc = 0.5 * float(v @ s.centroid) + 0.3 * float(same) + 0.2 * jac
            if sc > best_score:
                best, best_score = s, sc

        if best is not None and best_score >= 0.45:
            eta = max(1.0 / (best.n_events + 1), 0.10)
            c = unit((1 - eta) * best.centroid + eta * v)
            if float(c @ best.genesis) < 0.5:
                c = unit(0.5 * c + 0.5 * best.genesis)  # Bounded anchor pull (P-09)
            best.centroid = c
            best.entities |= entities
            return best

        self._n += 1
        sid = f"sit_{self._n}"
        s = Situation(
            sid=sid,
            title=title or f"situation {self._n}",
            thread_id=thread_id,
            genesis=v.copy(),
            centroid=v.copy(),
            entities=set(entities),
            params=self.params,
            last_t=now,
        )
        self.items[s.sid] = s
        return s

    def assign_or_create(
        self,
        event_id: str = "",
        title: str = "",
        vector: Optional[np.ndarray] = None,
        thread_id: str = "",
        entities: Optional[Set[str]] = None,
        now: Optional[float] = None,
        **kwargs: Any,
    ) -> Tuple[Situation, bool]:
        curr = now if now is not None else 0.0
        v = vector if vector is not None else np.zeros(8, dtype=np.float64)
        ents = entities or set()
        prior_len = len(self.items)
        s = self.assign(v, thread_id, ents, curr, title=title)
        is_new = len(self.items) > prior_len
        return s, is_new

    def expire_idle(self, now: float, idle_s: float = 7 * DAY) -> int:
        n = 0
        for s in self.items.values():
            if s.state in ("OPEN", "FIRED") and now - s.last_t > idle_s:
                s.state, n = "EXPIRED", n + 1
        return n


# Backward compatibility alias
SituationTracker = SituationStore
