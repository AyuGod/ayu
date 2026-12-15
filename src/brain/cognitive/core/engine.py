"""
A.Y.U. Cognitive Engine v3.5 — Master Cognitive Coordinator & 7-Subsystem Memory Core
════════════════════════════════════════════════════════════════════════════════════
Unified "Chief of Staff" orchestrator implementing the v3.5 Final Baseline Specification:
- 7-Subsystem Cognitive Memory:
    M1: WorkingFocusManager (Immediate working memory buffer & focus vector F_t)
    M2: EpisodicMemoryManager (Autobiographical events & Ebbinghaus reconsolidation)
    M3: SemanticMemoryManager (Distilled schemas & anti-hallucination sleep consolidation)
    M4: EpistemicKnowledgeGraph (Bi-temporal versioning & Hub-Discounted PPR)
    M5: ProspectiveMemoryManager (Context-triggered future intentions & snooze backoff)
    M6: TheoryOfMindModel (Epistemic user knowledge K_f, redundancy suppression & delta briefings)
    M7: SituationTracker (Anchored situations, leaky DDM accumulators & active resolution)
    HybridAssociativeRetriever: Unified associative recall + MMR diversity + knapsack context packing
- Sensory Layer: Bus, pHash screen diffs, VAD coherence, pseudonymizer, Diurnal-Weekend Hawkes absence
- Attention Layer: Monotone additive salience, bounded multiplicative trust gate, active resolution
- Arbitration Layer: Exact submodular knapsack, optimal stopping timing with hard vetoes, escalation ladder
- Execution Layer: Tier 0-3 VOC router, L0-L3 action gate with taint demotion, Conformal L3 gate, digest
- Learning Layer: Two-way dual ascent calibrator, LinUCB bandits, propensity logger, shadow mode
- Core Layer: Explicit user rules & consolidated cognitive state manager
"""

from __future__ import annotations

import json
import logging
import math
import random
import sqlite3
import datetime
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np

from brain.cognitive.arbitration.timing import (
    HwSnapshot,
    SharedHwState,
    TimingArbiter,
    critical_channel,
    forecast_slots,
    plan_timing,
    receptivity,
    veto_class,
)

# Arbitration
from brain.cognitive.arbitration.workspace import DigestStore, Proposal, arbitrate
from brain.cognitive.attention.expectation_monitor import ExpectationMonitor
from brain.cognitive.attention.resolution import ResolutionEngine

# Attention (M7)
from brain.cognitive.attention.salience import (
    BoundedTrustSalienceEngine,
    PlattCalibrator,
    QuarantineGate,
    SalienceEngine,
    SenderStats,
    TokenBucket,
    sender_trust,
    urgency_calibrator_default,
)
from brain.cognitive.attention.situations import SituationStore
from brain.cognitive.core.knobs import CompiledParams, Params, UserKnobs, compile_knobs

# Core & Security
from brain.cognitive.core.rules import ExplicitUserRules
from brain.cognitive.core.state import CognitiveStateManager
from brain.cognitive.execution.why_reporter import WhyCard, WhyReporter

# Learning
from brain.cognitive.learning.dual_ascent import DualController
from brain.cognitive.learning.feedback_router import (
    FeatureSnapshot,
    SplitHeadLearner,
    delivery_propensity,
)
from brain.cognitive.learning.feedback_router import (
    route_feedback as route_feedback_labels,
)
from brain.cognitive.learning.uplift_review import select_daily_uplift_review_cards
from brain.cognitive.memory.commitment_engine import (
    Commitment,
    CommitmentLedger,
    DurableJournal,
)
from brain.cognitive.memory.embedder import create_embedder
from brain.cognitive.memory.episodic import ColdArchive, EpisodicMemoryManager, HotIndex
from brain.cognitive.memory.epistemic_graph import EpistemicKnowledgeGraph
from brain.cognitive.memory.focus import WorkingFocusManager
from brain.cognitive.memory.hybrid_retrieval import HybridAssociativeRetriever
from brain.cognitive.memory.prospective import ProspectiveMemoryManager

# Memory Subsystems (M1 - M6 + Hybrid Retrieval)
from brain.cognitive.memory.schema import init_database
from brain.cognitive.memory.semantic import SemanticMemoryManager
from brain.cognitive.memory.tom import ExposureTracker, TheoryOfMindModel

# Execution
from brain.cognitive.security.action_gate import (
    ActionGate,
    ActionGateDecision,
    AutonomyLevel,
    ProvenanceActionGate,
)
from brain.cognitive.security.provenance import Prov
from brain.cognitive.security.pseudonymizer import (
    AddressBook,
    Identity,
    scrub_secrets,
)

# Sensory
from brain.cognitive.sensory.coverage import CoverageMonitor, SensorCoverageMonitor
from connections.phone.phone_bridge import PhoneBridge
from brain.cognitive.utils import clamp as _clamp
from brain.cognitive.utils import unit
from brain.cognitive.watcher import get_cognitive_watcher

logger = logging.getLogger("AYU.Cognitive.Engine")

H = 3600.0
DAY = 86400.0
INF = float("inf")
IST = ZoneInfo("Asia/Kolkata")


def logit(p: float, eps: float = 1e-4) -> float:
    p = _clamp(p, eps, 1.0 - eps)
    return math.log(p / (1.0 - p))


# =============================================================================
# A.Y.U. v4.1 REFERENCE ENGINE (Hardened Chief of Staff Core)
# =============================================================================
@dataclass(eq=False)
class Incoming:
    ev_id: str
    ts: float
    channel: str
    identity: Identity
    display_name: str
    thread_id: str
    text: str
    features: dict[str, float]
    vec: np.ndarray | None = None
    directed: bool = True
    is_new_request: bool = False
    has_attachment: bool = False
    informational: bool = False
    p_spam: float = 0.0
    stakes: float = 0.0
    stakes_origin: str = "CONTENT"      # SYSTEM | CONTENT
    goal_rel: float = 0.0
    hours_to_deadline: float = INF
    entities: set[str] = field(default_factory=set)
    sensitivity: float = 0.0
    bypass_accumulator: bool = False


@dataclass
class Outcome:
    kind: str       # DUPLICATE | QUARANTINE_CARD | QUARANTINE_MERGED | QUARANTINE_DIGEST | SUPPRESSED_REDUNDANT |
                    # PROPOSED | ARCHIVED_ONLY
    reason: str = ""
    salience: float = 0.0
    prov: Prov = Prov.EXTERNAL_UNTRUSTED
    proposal: Proposal | None = None
    sit_id: str | None = None
    scam_warning: bool = False
    channel_blind: bool = False


@dataclass
class Delivery:
    pid: str
    lane: str
    channel: str
    reason: str = ""


class AyuEngine:
    """
    Hardened A.Y.U. v4.1 Chief of Staff reference core orchestrator.
    """
    def __init__(
        self,
        params: CompiledParams | Params | None = None,
        now: float | None = None,
        archive: ColdArchive | None = None,
        tz: ZoneInfo = IST,
        rng: random.Random | None = None,
        journal: DurableJournal | None = None,
        shared_hw_state: SharedHwState | None = None,
        auto_start_monitor: bool = False,
        conn: sqlite3.Connection | None = None,
        watcher: Any | None = None,
        embedder: Any | None = None,
        delivery_callback: Callable[[dict[str, Any]], Any] | None = None,
    ):
        curr = now if now is not None else time.time()
        self.params = params or compile_knobs()
        self.tz = tz
        self.rng = rng or random.Random(7)
        self.book = AddressBook()
        self.conn = conn or (archive.con if archive is not None else None)
        self.arch = archive or ColdArchive(con=self.conn, embedder=embedder)
        if self.conn is None:
            self.conn = self.arch.con
        self.cov = CoverageMonitor(conn=self.conn)
        self._delivery_callback = delivery_callback
        self.hot = HotIndex()
        self.sit = SituationStore(self.params)
        self.ledger = CommitmentLedger(journal, tz, conn=self.conn, embedder=self.arch.emb)
        self.tom = ExposureTracker()
        self.qgate = QuarantineGate(curr)
        self.sal = SalienceEngine()
        self.urgency_cal = urgency_calibrator_default()
        self.p_cal: PlattCalibrator | None = None
        self.stats: dict[str, SenderStats] = {}
        self.budget = TokenBucket(self.params.hourly_budget / H, self.params.hourly_budget, curr)
        self.crit_bucket = TokenBucket(3.0 / H, 3.0, curr)
        self.commit_bucket = TokenBucket(2.0 / H, 2.0, curr)
        self.digest = DigestStore()
        self.pending: list[Proposal] = []
        self.state_manager = CognitiveStateManager()
        self.learner = SplitHeadLearner(self.sal)
        self.dual = DualController(self.params)
        from brain.cognitive.sensory.hawkes import DiurnalHawkesAbsenceDetector
        self.hawkes = DiurnalHawkesAbsenceDetector()
        from brain.cognitive.memory.session_baseline import SessionBaseline
        self.session_baseline = SessionBaseline(tz=tz)
        from brain.cognitive.learning.bandit import ContextualLinUCBBandit
        self.bandit = ContextualLinUCBBandit()
        if self.arch.con is not None:
            try:
                self.bandit.load_from_db(self.arch.con)
            except Exception:
                pass
        self.dlog: list[dict[str, Any]] = []
        self._decision_index: dict[str, dict[str, Any]] = {}
        self.watcher = watcher if watcher is not None else get_cognitive_watcher()
        self.shared_hw_state: SharedHwState | None = shared_hw_state
        self.pc_monitor: Any | None = None

        self._load_persistent_state()

        if auto_start_monitor:
            try:
                from brain.cognitive.daemon import get_shared_hw_state, start_pc_monitor
                self.pc_monitor = start_pc_monitor()
                if self.shared_hw_state is None:
                    self.shared_hw_state, _ = get_shared_hw_state(create=False)
            except Exception as e:
                logger.debug("[AyuEngine] Could not auto-start PC monitor: %s", e)
        elif self.shared_hw_state is None:
            try:
                from brain.cognitive.daemon import get_shared_hw_state
                self.shared_hw_state, _ = get_shared_hw_state(create=False)
            except Exception:
                self.shared_hw_state = None

    def apply_params(self, params: CompiledParams | Params) -> CompiledParams:
        """Dynamically updates runtime knob parameters across stores and budget buckets."""
        self.params = params
        self.sit.params = params
        self.dual.p = params
        self.budget.rate = params.hourly_budget / H
        self.budget.cap = float(params.hourly_budget)
        self.budget.tokens = min(self.budget.tokens, self.budget.cap)
        return params

    def _load_persistent_state(self) -> None:
        if not self.conn:
            return
        try:
            cur = self.conn.execute(
                "SELECT identity_key, replies, in_contacts, dismissals, last_outgoing_ts FROM sender_stats"
            )
            for row in cur.fetchall():
                self.stats[row[0]] = SenderStats(
                    replies=int(row[1]),
                    in_contacts=bool(row[2]),
                    dismissals=int(row[3]),
                    last_outgoing_ts=row[4],
                )
        except sqlite3.Error:
            pass
        try:
            self.conn.execute(
                """
                CREATE TABLE IF NOT EXISTS known_contacts (
                    channel TEXT NOT NULL,
                    identity_key TEXT NOT NULL,
                    contact_id TEXT NOT NULL,
                    verified INTEGER NOT NULL DEFAULT 1,
                    updated_ts REAL NOT NULL,
                    PRIMARY KEY (channel, identity_key)
                )
                """
            )
            cur = self.conn.execute(
                "SELECT channel, identity_key, contact_id, verified FROM known_contacts"
            )
            for row in cur.fetchall():
                self.book.bind(
                    str(row[2]),
                    Identity(str(row[0]), str(row[1])),
                    verified=bool(row[3]),
                )
        except sqlite3.Error:
            pass
        try:
            from brain.cognitive.attention.situations import Situation
            cur = self.conn.execute(
                """
                SELECT id, title, thread_id, genesis_vec, centroid_vec, entities_json,
                       accumulator, mean_salience, COALESCE(n_events, 0), last_update_ts,
                       n_fire, last_fire_ts, refractory_until_ts, state
                FROM situations WHERE state != 'EXPIRED'
                """
            )
            for row in cur.fetchall():
                gen = np.frombuffer(row[3], dtype=np.float32).astype(np.float64) if row[3] else np.zeros(8, dtype=np.float64)
                cen = np.frombuffer(row[4], dtype=np.float32).astype(np.float64) if row[4] else gen.copy()
                ents = set(json.loads(row[5])) if row[5] else set()
                sit = Situation(
                    sid=row[0],
                    title=row[1] or "",
                    thread_id=row[2] or row[0],
                    genesis=gen,
                    centroid=cen,
                    entities=ents,
                    params=self.params,
                    acc=float(row[6]),
                    mean_sal=float(row[7]),
                    n_events=int(row[8]),
                    last_t=float(row[9]),
                    n_fire=int(row[10]),
                    last_fire_t=row[11],
                    refractory_until=float(row[12]),
                    state=row[13],
                )
                self.sit.items[sit.sid] = sit
        except sqlite3.Error:
            pass

    def _persist_sender_stats(self, identity_key: str, st: SenderStats) -> None:
        if not self.conn:
            return
        try:
            with self.conn:
                self.conn.execute(
                    """
                    INSERT OR REPLACE INTO sender_stats
                    (identity_key, replies, in_contacts, dismissals, last_outgoing_ts)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (identity_key, int(st.replies), 1 if st.in_contacts else 0, int(st.dismissals), st.last_outgoing_ts),
                )
        except sqlite3.Error:
            pass

    def _persist_situation(self, sit: Any) -> None:
        if not self.conn:
            return
        try:
            gen_blob = np.asarray(sit.genesis, dtype=np.float32).tobytes()
            cen_blob = np.asarray(sit.centroid, dtype=np.float32).tobytes()
            with self.conn:
                self.conn.execute(
                    """
                    INSERT OR REPLACE INTO situations
                    (id, title, thread_id, genesis_vec, centroid_vec, entities_json,
                     accumulator, mean_salience, n_events, last_update_ts, n_fire, last_fire_ts, refractory_until_ts, state)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        sit.sid, sit.title, sit.thread_id, gen_blob, cen_blob,
                        json.dumps(sorted(sit.entities)),
                        float(sit.acc), float(sit.mean_sal), int(sit.n_events), float(sit.last_t),
                        int(sit.n_fire), sit.last_fire_t, float(sit.refractory_until), sit.state,
                    ),
                )
        except sqlite3.Error:
            pass

    def _persist_decision(self, entry: dict[str, Any], ts: float, r_soft: float = 0.5, why_card: Any = None) -> None:
        if not self.conn:
            return
        try:
            snap = entry.get("snapshot")
            snap_dict = {"rel": getattr(snap, "rel", {}), "time": getattr(snap, "time", {})} if snap is not None else {}
            prop = max(1e-4, min(1.0, float(entry.get("propensity", 1.0))))
            why_json = json.dumps(asdict(why_card), default=str) if why_card is not None else None
            with self.conn:
                self.conn.execute(
                    """
                    INSERT OR REPLACE INTO decision_log
                    (id, proposal_id, ts, frozen_features_json, salience, p_cal, r_soft,
                     action, propensity, in_band, provenance, feedback_type, why_card_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(entry["id"]),
                        str(entry["id"]),
                        float(ts),
                        json.dumps(snap_dict),
                        float(entry.get("salience", 0.0)),
                        float(entry.get("p_cal", 0.0)),
                        float(r_soft),
                        str(entry.get("action", "PROPOSED" if entry.get("delivered") else "ARCHIVED")),
                        prop,
                        1 if entry.get("in_band") else 0,
                        max(0, min(3, int(entry.get("prov", 0)))),
                        "PENDING",
                        why_json,
                    ),
                )
        except sqlite3.Error:
            pass

    def record_feedback(
        self,
        decision_id: str,
        interaction: str,
        r_soft: float | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        """Routes user feedback into DualController, SplitHeadLearner, SenderStats, and SQLite decision_log."""
        label = interaction.upper().strip()
        alias_map = {
            "USEFUL": "ACTED",
            "APPROVED": "ACTED",
            "CLICKED": "ACTED",
            "DISMISS": "DISMISS_FAST",
            "DISMISSED": "DISMISS_FAST",
            "ANNOYING": "MUTED",
            "MISS": "MISSED",
        }
        norm_label = alias_map.get(label, label)
        entry = self._decision_index.get(decision_id)
        eff_r_soft = float(r_soft if r_soft is not None else (entry.get("r_soft", 0.5) if entry else 0.5))

        if norm_label == "MISSED":
            self.dual.observe_miss(True)
            lbl = route_feedback_labels("ACTED", eff_r_soft)
        else:
            lbl = route_feedback_labels(norm_label, eff_r_soft)
            annoyed = norm_label in ("MUTED", "DISMISS_FAST", "DISMISS_DWELL")
            self.dual.observe_annoy(annoyed)
            self.dual.observe_miss(False)
            if annoyed and entry and entry.get("identity_key"):
                st = self.stats.setdefault(entry["identity_key"], SenderStats())
                st.dismissals += 1
                self._persist_sender_stats(entry["identity_key"], st)

        if entry and entry.get("snapshot") is not None:
            self.learner.update(
                snap=entry["snapshot"],
                y_rel=lbl.y_rel,
                y_time=lbl.y_time,
                w_fb=lbl.w_fb,
                propensity=float(entry.get("propensity", 1.0)),
            )

        if self.conn:
            try:
                with self.conn:
                    self.conn.execute(
                        """
                        UPDATE decision_log
                        SET feedback_type = ?, y_rel = ?, y_time = ?
                        WHERE id = ? OR proposal_id = ?
                        """,
                        (norm_label, lbl.y_rel, lbl.y_time, decision_id, decision_id),
                    )
            except sqlite3.Error:
                pass

        return {
            "decision_id": decision_id,
            "feedback": norm_label,
            "theta_eff": self.dual.theta_eff(),
            "y_rel": lbl.y_rel,
            "y_time": lbl.y_time,
        }

    # -- hardware & monitor integration ------------------------------------------------------
    def read_hw_snapshot(self, now: float | None = None) -> HwSnapshot:
        """Reads the latest live hardware state or returns a sensible default snapshot."""
        curr = now if now is not None else time.time()
        if self.shared_hw_state is not None:
            try:
                snap = self.shared_hw_state.read(curr)
                if snap.valid:
                    return snap
            except Exception:
                pass
        return HwSnapshot(valid=True, ts=curr, call=False, screen_share=False, idle_s=3.0)

    def attach_pc_monitor(self, start: bool = True) -> Any | None:
        """Attaches and optionally starts the PCMonitorDaemon."""
        try:
            from brain.cognitive.daemon import get_pc_monitor, get_shared_hw_state, start_pc_monitor
            self.pc_monitor = start_pc_monitor() if start else get_pc_monitor()
            self.shared_hw_state, _ = get_shared_hw_state(create=False)
            return self.pc_monitor
        except Exception as e:
            logger.debug("[AyuEngine] Failed to attach PC monitor: %s", e)
            return None

    def stop_pc_monitor(self) -> None:
        """Stops the attached PC monitor daemon if running."""
        if self.pc_monitor is not None:
            try:
                self.pc_monitor.stop()
            except Exception:
                pass
            self.pc_monitor = None

    # -- helpers -----------------------------------------------------------------------------
    def _p_cal(self, salience: float) -> float:
        return self.p_cal.predict(logit(salience)) if self.p_cal else salience

    def _stats(self, ident: Identity) -> SenderStats:
        s = self.stats.setdefault(ident.key, SenderStats())
        s.in_contacts = self.book.contact_for(ident) is not None
        return s

    # -- inbound -----------------------------------------------------------------------------
    def handle_incoming(self, ev: Incoming, now: float) -> Outcome:
        prov = self.book.provenance_for(ev.identity)
        text, _ = scrub_secrets(ev.text)
        try:
            self.watcher.log("INGRESS_RECEIVED", {
                "channel": ev.channel,
                "thread_id": ev.thread_id,
                "identity": ev.identity.key,
                "text_preview": text[:60],
                "prov": int(prov),
                "is_new_request": ev.is_new_request,
            })
        except Exception:
            pass

        key = ColdArchive.dedupe_key(ev.channel, ev.thread_id, ev.ts, text)
        if self.arch.has(key):
            try:
                self.watcher.log("DUPLICATE_SUPPRESSED", {"thread_id": ev.thread_id, "key": key})
            except Exception:
                pass
            return Outcome("DUPLICATE", prov=prov)
        blind = not self.cov.monitored(ev.channel, now)
        vec = unit((ev.vec if ev.vec is not None else self.arch.emb.embed(text)).astype(np.float32))
        st = self._stats(ev.identity)
        trust = sender_trust(st, now)
        f = dict(ev.features)
        raw_u = f.get("U_raw")
        if raw_u is not None:
            f["U"] = self.urgency_cal.predict(raw_u)
        r = self.sal.evaluate(f, trust, ev.goal_rel, ev.stakes, ev.stakes_origin, prov, ev.p_spam, text)
        contact = self.book.contact_for(ev.identity) or f"unverified:{ev.identity.key}"   # [P-39] display names are attacker-controlled

        try:
            self.watcher.log("SALIENCE_EVALUATED", {
                "thread_id": ev.thread_id,
                "salience": round(float(r.salience), 4),
                "trust": round(float(trust), 4),
                "eff_stakes": round(float(r.eff_stakes), 4),
                "quarantine_eligible": r.quarantine_eligible,
                "scam_warning": r.scam_warning,
            })
        except Exception:
            pass

        def archive(imp: float) -> None:
            rid = self.arch.add_event(ev.ev_id, ev.ts, ev.channel, contact, ev.thread_id, text, int(prov),
                                      r.salience, imp, ev.sensitivity, vec)
            if rid is not None and ev.sensitivity <= 0.80:
                self.hot.admit(rid, vec, imp, now)

        # replies to our WAITING timers & Hawkes arrival tracking
        if hasattr(self, "session_baseline"):
            try:
                self.session_baseline.observe_message(now)
            except Exception:
                pass
        if prov >= Prov.EXTERNAL_CONTACT:
            self.ledger.on_incoming_reply(ev.thread_id, contact, now, ev.has_attachment, text=text)
            if contact and hasattr(self, "hawkes"):
                try:
                    dt_obj = datetime.fromtimestamp(now)
                    self.hawkes.record_arrival(
                        contact_id=contact,
                        is_weekend=(dt_obj.weekday() >= 5),
                        hour=float(dt_obj.hour) + dt_obj.minute / 60.0,
                        now=now,
                    )
                except Exception:
                    pass

        # Path B: quarantined emergency (never voice, never tools, never a commitment, P = 0)
        if r.quarantine_eligible:
            route = self.qgate.route(ev.identity.key, now)
            archive(max(0.6, r.salience))
            kind = {"SURFACED": "QUARANTINE_CARD", "MERGED": "QUARANTINE_MERGED", "DIGEST_FLAGGED": "QUARANTINE_DIGEST"}[route]
            try:
                self.watcher.log("QUARANTINE_CHECK", {
                    "identity": ev.identity.key,
                    "route": route,
                    "kind": kind,
                    "scam_warning": r.scam_warning,
                }, level="WARNING")
            except Exception:
                pass
            return Outcome(kind, "UNVERIFIED_SENDER_HIGH_URGENCY_CLAIM", r.salience, prov, scam_warning=r.scam_warning,
                           channel_blind=blind)

        sit = self.sit.assign(vec, ev.thread_id, ev.entities, now, ev.text[:40])
        open_commit = any(c.status == "OPEN" and c.thread_id == ev.thread_id and c.ctype != "WAITING_ON_OTHER"
                          for c in self.ledger.items.values())
        critical = r.eff_stakes >= 0.85
        if self.tom.is_redundant(ev.thread_id, ev.ts, now, ev.informational, critical, open_commit, ev.hours_to_deadline):
            archive(0.3)
            try:
                self.watcher.log("TOM_EVALUATED", {
                    "thread_id": ev.thread_id,
                    "is_redundant": True,
                    "reason": "ALREADY_SEEN_ON_SCREEN",
                    "salience": round(float(r.salience), 4),
                })
            except Exception:
                pass
            return Outcome("SUPPRESSED_REDUNDANT", "ALREADY_SEEN_ON_SCREEN", r.salience, prov, sit_id=sit.sid)
        if ev.is_new_request and prov >= Prov.EXTERNAL_CONTACT:
            self.ledger.open_from_incoming(text, contact, ev.thread_id, sit.sid, now, prov, vec=vec)

        theta = self.dual.theta_eff()
        fd = sit.observe(now, r.salience, theta, 1, ev.directed, ev.is_new_request)
        if not fd.fire and fd.reason == "BELOW":
            rule_bypass = ev.bypass_accumulator and (
                ev.stakes_origin == "SYSTEM" or prov >= Prov.EXTERNAL_CONTACT
            )
            if (critical or rule_bypass) and sit._flood_ok(now):
                sit._fire(now, theta, True)
                fd = type(fd)(True, "CRITICAL_STAKES_BYPASS" if critical else "RULE_BYPASS")
        p_cal = self._p_cal(r.salience)
        pi_deliver, in_band = delivery_propensity(p_cal, theta, r.eff_stakes)
        deliver, propensity = fd.fire, 1.0
        if in_band and not critical:
            deliver = self.rng.random() < pi_deliver
            propensity = pi_deliver if deliver else 1.0 - pi_deliver
        lane = "CRITICAL" if critical else "ROUTINE"
        prop = Proposal(ev.ev_id, vec, p_cal, 1.0, lane, r.eff_stakes, trusted=(ev.stakes_origin == "SYSTEM" or prov >= Prov.EXTERNAL_CONTACT),
                        scam_warning=r.scam_warning, payload=dict(text=text, sit=sit.sid))
        hw_snap = self.read_hw_snapshot(now)
        r_soft, _ = receptivity(hw_snap, 0.6)
        entry = dict(
            id=ev.ev_id,
            pi=p_cal,
            p_cal=p_cal,
            salience=r.salience,
            delivered=deliver,
            in_band=in_band,
            propensity=propensity,
            theta=theta,
            reason=fd.reason,
            prov=int(prov),
            r_soft=r_soft,
            identity_key=ev.identity.key,
            action="PROPOSED" if deliver else ("DIGEST" if p_cal >= self.params.pi_min_digest else "ARCHIVED"),
            snapshot=FeatureSnapshot(
                {k: f.get(k, 0.0) for k in ("N", "U", "D", "E", "Sp")},
                {"R_soft": r_soft, "R_circ": 0.6, "b_hat": hw_snap.vis if hw_snap.valid else 0.0},
            ),
        )
        self.dlog.append(entry)
        self._decision_index[ev.ev_id] = entry
        archive(_clamp(r.salience, 0.1, 0.95))
        self._persist_situation(sit)
        self._persist_decision(entry, now, r_soft=r_soft)

        try:
            self.watcher.log("SITUATION_ASSIGNED", {
                "situation_id": sit.sid,
                "thread_id": ev.thread_id,
                "deliver": deliver,
                "fire": fd.fire,
                "reason": fd.reason,
                "p_cal": round(float(p_cal), 4),
                "theta": round(float(theta), 4),
            })
            self.watcher.log("DECISION_OUTCOME", {
                "outcome": "PROPOSED" if deliver else ("DIGEST" if p_cal >= self.params.pi_min_digest else "ARCHIVED_ONLY"),
                "thread_id": ev.thread_id,
                "reason": fd.reason,
                "lane": lane,
                "prov": int(prov),
            })
        except Exception:
            pass

        if deliver:
            self.pending.append(prop)
            return Outcome("PROPOSED", fd.reason, r.salience, prov, prop, sit.sid, r.scam_warning, blind)
        if p_cal >= self.params.pi_min_digest:
            self.digest.add(prop, now)
        return Outcome("ARCHIVED_ONLY", fd.reason, r.salience, prov, None, sit.sid, r.scam_warning, blind)

    def _persist_known_contact(self, ident: Identity, contact_id: str, now: float) -> None:
        if not self.conn:
            return
        try:
            with self.conn:
                self.conn.execute(
                    """
                    INSERT OR REPLACE INTO known_contacts
                    (channel, identity_key, contact_id, verified, updated_ts)
                    VALUES (?, ?, ?, 1, ?)
                    """,
                    (ident.channel, ident.key, contact_id, float(now)),
                )
        except sqlite3.Error:
            pass

    # -- outbound ----------------------------------------------------------------------------
    def handle_outgoing(self, thread_id: str, text: str, counterparty: str, now: float,
                        has_attachment: bool = False, ident: Identity | None = None) -> tuple[str, list[Commitment]]:
        sit = self.sit.by_thread(thread_id) or self.sit.assign(self.arch.emb.embed(text), thread_id, set(), now, text[:40])
        label, made = self.ledger.apply_outgoing(sit, text, counterparty, now, has_attachment)
        if ident is not None:                    # user-initiated reciprocity is the ONLY way trust grows
            st = self._stats(ident)
            st.replies += 1
            st.in_contacts = True
            st.last_outgoing_ts = now
            self._persist_sender_stats(ident.key, st)
            if self.book.contact_for(ident) is None:
                cid = (counterparty or ident.key).strip() or ident.key
                self.book.bind(cid, ident, verified=True)
                self._persist_known_contact(ident, cid, now)
        self._persist_situation(sit)
        self.tom.on_mobile_action(thread_id, "MOBILE_REPLIED", now, now)

        try:
            self.watcher.log("OUTGOING_REPLY", {
                "thread_id": thread_id,
                "counterparty": counterparty,
                "label": label,
                "commitments_spawned": [c.cid for c in made],
            })
        except Exception:
            pass

        return label, made

    # -- scheduler tick ----------------------------------------------------------------------
    def tick(
        self,
        now: float,
        hw: HwSnapshot | None = None,
        r_circ: float = 0.6,
        busy_prob: Sequence[float] = (),
        b_prob: Sequence[float] = (),
    ) -> list[Delivery]:
        if hw is None:
            hw = self.read_hw_snapshot(now)
        for c in self.ledger.due_for_attention(now):
            try:
                self.watcher.log("PROACTIVE_TRIGGER", {
                    "source": "COMMITMENT_LEDGER",
                    "cid": c.cid,
                    "title": c.title,
                    "priority": round(float(self.ledger.priority(c, now)), 4),
                })
            except Exception:
                pass
            self.pending.append(Proposal(c.cid, np.zeros(8) + 1e-3, self.ledger.priority(c, now), 1.0, "COMMITMENT",
                                         trusted=c.prov >= 2 or c.user_verified, payload=dict(title=c.title)))
            self.ledger.proactive_snooze(c.cid, now=now, delta_s=30 * 60)
        arb = arbitrate(self.pending, self.budget.peek(now), now, self.params, self.crit_bucket, self.commit_bucket)
        self.pending = []
        veto = veto_class(hw)
        r_soft, _ = receptivity(hw, r_circ)
        out: list[Delivery] = []
        preview_map: dict[str, str] = {}
        for p in list(arb.critical) + list(arb.commitment) + list(arb.chosen):
            pl = getattr(p, "payload", None) or {}
            preview_map[p.pid] = str(pl.get("title") or pl.get("text") or p.pid)
        for p in arb.critical:
            out.append(Delivery(p.pid, "CRITICAL", critical_channel(veto)))
        for p in arb.commitment:
            if veto == "NONE":
                out.append(Delivery(p.pid, "COMMITMENT", "HUD_CARD"))
            elif veto == "ABSOLUTE":
                self.digest.add_from_proposal(p, category="COMMITMENT", now=now)
            else:
                out.append(Delivery(p.pid, "COMMITMENT", "SILENT_HUD_CARD"))
        fc = forecast_slots(r_soft, r_circ, busy_prob, b_prob)
        for p in arb.chosen:
            td = plan_timing(p.pi, 1.0, 2 * H, self.params.c0, fc, now=now, expires_ts=p.expires_ts, veto=veto)
            if td.action == "ACT_NOW" and self.budget.try_take(p.cost, now):
                out.append(Delivery(p.pid, "ROUTINE", "HUD_CARD", "ACT_NOW"))
            elif td.action == "DEFER":
                p.expires_ts = min(p.expires_ts, now + 4 * H)
                self.pending.append(p)
            else:
                self.digest.add(p, now)
        delivery_sink = self._delivery_callback
        if delivery_sink is None and getattr(self, "proactive_adapter", None) is not None:
            delivery_sink = self.proactive_adapter.ingest_delivery
        if delivery_sink is not None:
            for d in out:
                try:
                    delivery_sink({
                        "pid": d.pid,
                        "lane": d.lane,
                        "channel": d.channel,
                        "preview": preview_map.get(d.pid, d.pid),
                    })
                except Exception:
                    pass
        for p in arb.digest:
            self.digest.add(p, now)

        if arb.critical or arb.commitment or arb.chosen or arb.digest:
            try:
                self.watcher.log("ARBITRATION_TICK", {
                    "critical_count": len(arb.critical),
                    "commitment_count": len(arb.commitment),
                    "chosen_count": len(arb.chosen),
                    "digest_count": len(arb.digest),
                    "deliveries": len(out),
                    "veto": veto,
                })
            except Exception:
                pass

        return out

    def get_anomalous_absences(self, now: float | None = None) -> list[tuple[str, float]]:
        """Return contacts with statistically significant communication silence via Hawkes."""
        if not hasattr(self, "hawkes"):
            return []
        curr = time.time() if now is None else now
        try:
            dt_obj = datetime.fromtimestamp(curr)
            return self.hawkes.detect_statistically_significant_absences(
                is_weekend=(dt_obj.weekday() >= 5),
                hour=float(dt_obj.hour) + dt_obj.minute / 60.0,
                now=curr,
            )
        except Exception:
            return []

    def nightly(self, now: float) -> dict[str, int]:
        evicted = self.hot.evict(now)
        if evicted:
            self.arch.con.executemany("UPDATE events SET in_hot_index=0 WHERE rid=?", [(r,) for r in evicted])
            self.arch.con.commit()
        if hasattr(self, "bandit") and self.arch.con is not None:
            try:
                self.bandit.save_to_db(self.arch.con)
            except Exception:
                pass
        return dict(hot_evicted=len(evicted), digest_expired=self.digest.expire(now), situations_expired=self.sit.expire_idle(now))



@dataclass
class EngineDecision:
    decision_id: str
    situation_id: str
    title: str
    content: str
    channel: str                    # "AURA_PULSE" | "HUD_NOTICE" | "VOICE_INTERRUPT" | "CRITICAL_ALERT"
    act_now: bool
    recommended_delay_sec: float
    is_critical: bool
    is_suppressed_by_shadow: bool
    action_gate_decision: ActionGateDecision
    why_card: WhyCard
    cognitive_tier: int = 1         # Tier 0 (Reflex) | Tier 1 (Habit) | Tier 2 (Deliberation)
    delivery_mode: str = "FULL_BRIEFING"  # "FULL_BRIEFING" | "DELTA_ONLY" | "SUPPRESS_REDUNDANT"
    retrieved_memory_context: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class CognitiveEngineV3:
    """
    [DEPRECATED] Backward-compatibility facade over the hardened AyuEngine (v4.1).
    Translates legacy v3.5 method invocations into v4.1 core calls.
    """

    def __init__(
        self,
        db_path: str | None = None,
        shadow_mode_active: bool = False,
        autonomy_preference: AutonomyLevel = AutonomyLevel.L3_AUTONOMOUS,
        embedder: Any | None = None,
        config: Any | None = None,
    ):
        import warnings
        warnings.warn(
            "CognitiveEngineV3 / CognitiveEngineV35 is deprecated. Please migrate to AyuEngine (v4.1).",
            DeprecationWarning,
            stacklevel=2,
        )
        self.config = config
        self.db_path = db_path or (config.db_path if config and getattr(config, "db_path", None) else None)
        self.db_conn = init_database(self.db_path or ":memory:")
        self.embedder = embedder or create_embedder(config.embedder if config and getattr(config, "embedder", None) else None)
        self.arch = ColdArchive(con=self.db_conn, embedder=self.embedder)
        knobs_path = config.knobs_path if config and getattr(config, "knobs_path", None) else None
        self.knobs = UserKnobs.load_from_file(knobs_path)
        self.params = self.knobs.compile_params()
        self.ayu_engine = AyuEngine(
            params=self.params,
            archive=self.arch,
            conn=self.db_conn,
            embedder=self.embedder,
            now=time.time(),
        )

        # Retain backward-compatible references sharing AyuEngine core state
        self.focus_mgr = WorkingFocusManager(capacity=200, tau_focus_seconds=600.0)
        self.episodic_mgr = EpisodicMemoryManager(conn=self.db_conn, embedder=self.embedder)
        self.semantic_mgr = SemanticMemoryManager(conn=self.db_conn)
        self.graph_mgr = EpistemicKnowledgeGraph(conn=self.db_conn)
        self.prospective_mgr = ProspectiveMemoryManager(conn=self.db_conn)
        self.commitment_engine = self.ayu_engine.ledger
        self.tom_model = TheoryOfMindModel(conn=self.db_conn)
        self.situation_tracker = self.ayu_engine.sit
        self.resolution_engine = ResolutionEngine(
            tracker=self.situation_tracker,
            commitment_engine=self.commitment_engine,
        )
        self.retriever = HybridAssociativeRetriever(
            episodic_mgr=self.episodic_mgr,
            semantic_mgr=self.semantic_mgr,
            graph_mgr=self.graph_mgr,
            lambda_mmr=0.70,
            default_token_budget=1500,
        )
        self.rules = ExplicitUserRules()
        self.state_mgr = CognitiveStateManager()
        self.why_reporter = WhyReporter(history_capacity=100)
        self.action_gate = ActionGate(user_autonomy_preference=autonomy_preference)
        self.timing_arbiter = TimingArbiter()
        self.coverage_monitor = SensorCoverageMonitor(conn=self.db_conn)
        self.phone_bridge = PhoneBridge(coverage_monitor=self.coverage_monitor)
        self.phone_bridge.register_ingress_callback(
            lambda env: self.watcher.log(
                "PHONE_INGRESS",
                {
                    "channel": self.phone_bridge.resolve_channel_id(env.app_pkg),
                    "sender": env.sender_title,
                },
            )
        )
        self.expectation_monitor = ExpectationMonitor(
            conn=self.db_conn,
            commitment_engine=self.commitment_engine,
            coverage_monitor=self.coverage_monitor,
        )
        self.provenance_action_gate = ProvenanceActionGate()
        self.watcher = self.ayu_engine.watcher
        self.shadow_mode_active = shadow_mode_active
        self.shared_hw_state = getattr(self.ayu_engine, "shared_hw_state", None)
        self.pc_monitor = getattr(self.ayu_engine, "pc_monitor", None)
        if self.pc_monitor is None:
            self.pc_monitor = self.ayu_engine.attach_pc_monitor(start=False)
        if not hasattr(self, "thompson_bandit"):
            from brain.cognitive.learning.bandit import ThompsonActionBandit
            self.thompson_bandit = ThompsonActionBandit()
        if not hasattr(self, "propensity_logger"):
            from brain.cognitive.learning.propensity_log import PropensityLogger
            self.propensity_logger = PropensityLogger()
        if not hasattr(self, "shadow_harness"):
            from brain.cognitive.learning.shadow_mode import ShadowEvaluationHarness
            self.shadow_harness = ShadowEvaluationHarness(is_shadow_active=shadow_mode_active)
        if not hasattr(self, "workspace"):
            from brain.cognitive.arbitration.workspace import AttentionWorkspace
            self.workspace = AttentionWorkspace()
        if not hasattr(self, "informative_detector"):
            from brain.cognitive.attention.informative_detector import InformativeMessageDetector
            from brain.cognitive.core.config import get_cognitive_config
            _cfg = get_cognitive_config()
            _cache_p = (_cfg.data_dir / "informative_cache.json") if _cfg.data_dir else None
            self.informative_detector = InformativeMessageDetector(
                embedder=getattr(getattr(self.ayu_engine, "arch", None), "emb", None),
                cache_path=_cache_p,
                use_default_llm=bool(_cfg.informative_llm_enabled),
                rpm_limit=float(_cfg.informative_llm_rpm_limit),
                group_rpm_limit=float(_cfg.informative_group_rpm_limit),
                report_language=str(_cfg.informative_report_language),
            )
        self.thompson_bandit.load_from_dict({})

    def process_incoming_event(
        self,
        source: str,
        kind: str,
        text: str,
        sender: str = "",
        user_idle_seconds: float = 3.0,
        is_active_call: bool = False,
        is_screen_sharing: bool = False,
        breakpoint_detected: bool = False,
        circadian_hour: float = 14.0,
        is_weekend: bool = False,
        source_trust: float = 0.50,
        associated_entities: set[str] | None = None,
        thread_id: str = "",
        channel_id: str = "",
        vector: np.ndarray | None = None,
        is_dm_or_mention: bool = True,
        burst_count: int = 1,
        now: float | None = None,
    ) -> EngineDecision | None:
        """Facade: Routes incoming event through AyuEngine core."""
        curr_time = now if now is not None else time.time()
        effective_thread = thread_id or channel_id or sender or "general"
        ents = set(associated_entities) if associated_entities else set()
        if sender:
            ents.add(sender.lower().strip())

        self.state_mgr.update_screen_telemetry(
            process_name=source,
            window_title=effective_thread,
            idle_seconds=user_idle_seconds,
            dwell_seconds=0.0,
            is_screen_sharing=is_screen_sharing,
        )
        self.state_mgr.update_acoustic("CALL" if is_active_call else "QUIET", 0.0 if is_active_call else 0.8)
        self.state_mgr.update_visual(1 if breakpoint_detected else 0, breakpoint_detected)
        self.state_mgr.update_affect(0.5, 0.3 if not is_active_call else 0.7, 0.5)
        _ = self.state_mgr.get_snapshot()

        if source.upper() == "SCREEN":
            self.observe_screen_dwell(effective_thread, user_idle_seconds, now=curr_time)
            if text:
                from brain.cognitive.daemon.app_profiler import extract_active_document
                _ = extract_active_document(text)
        if kind.upper() == "INTENTION":
            self.register_future_intention(text, effective_thread, now=curr_time)
        if text:
            _ = self.focus_mgr.recent_items
            _ = self.retrieve_memory_context(text, active_entities=ents)
            if hasattr(self, "event_spine"):
                _ = self.event_spine.get_recent(limit=5)
        if self.shadow_harness.should_suppress_output():
            logger.debug("[CognitiveEngineV3] Shadow mode active: output suppressed for %s", effective_thread)
        _ = self.thompson_bandit.sample_usefulness(kind, source)

        # Inspect live hardware telemetry if caller used default arguments
        if self.shared_hw_state is not None:
            try:
                snap = self.shared_hw_state.read(curr_time)
                if snap.valid:
                    if user_idle_seconds == 3.0:
                        user_idle_seconds = snap.idle_s
                    if not is_active_call and snap.call:
                        is_active_call = True
                    if not is_screen_sharing and snap.screen_share:
                        is_screen_sharing = True
                    if not breakpoint_detected and snap.vis >= 0.5:
                        breakpoint_detected = True
            except Exception:
                pass

        # 1. Check explicit user rules
        rule_eval = self.rules.evaluate(sender=sender, text=text, is_screen_sharing=is_screen_sharing, now=curr_time)
        if rule_eval.is_blocked:
            return None

        # 2. Ingest into M1 Working Memory for tap/context compatibility
        clean_text = scrub_secrets(text)[0]
        event_uid = f"ev_{uuid.uuid4().hex[:8]}"
        v_event = vector if vector is not None else self.ayu_engine.arch.emb.embed(clean_text)
        self.focus_mgr.ingest_event(
            item_id=event_uid,
            source=source,
            actor=sender,
            content=clean_text,
            vector=v_event,
            is_user_authored=False,
            now=curr_time,
        )

        # 3. Extract lexical & emergency features dynamically
        lex = BoundedTrustSalienceEngine.extract_lexical_features(clean_text)
        low_text = clean_text.lower()
        is_crit = (kind == "emergency_sos") or any(
            k in low_text
            for k in ("emergency", "hospital", "ambulance", "p1 outage", "power failure", "production incident")
        )
        is_urgent = is_crit or any(
            k in low_text
            for k in ("urgent", "blocker", "critical", "immediately", "asap", "500 errors")
        )
        stakes = 0.95 if is_crit else (0.75 if is_urgent else float(lex.get("Stakes", 0.15)))
        u_raw = 0.90 if is_crit else (0.85 if is_urgent else 0.30)

        # 4. Forward to AyuEngine v4.1 core
        ident = Identity.make(source, sender or "unknown")
        if source_trust >= 0.70 and self.ayu_engine.book.contact_for(ident) is None:
            self.ayu_engine.book.bind(sender.lower().strip() or ident.key, ident, verified=True)
            st = self.ayu_engine._stats(ident)
            if st.replies == 0:
                st.replies = 1 if source_trust < 0.85 else 2

        features = {
            "N": float(lex.get("N", 0.5)),
            "U_raw": u_raw,
            "U": float(lex.get("U", u_raw)),
            "D": 1.0 if is_dm_or_mention else 0.3,
            "E": float(lex.get("E", 0.5)),
            "Sp": float(lex.get("Sp", 0.85 if is_crit else 0.5)),
            "Stakes": stakes,
            "p_spam": float(lex.get("p_spam", 0.0)),
        }
        ev = Incoming(
            ev_id=event_uid,
            ts=curr_time,
            channel=source,
            identity=ident,
            display_name=sender,
            thread_id=effective_thread,
            text=clean_text,
            features=features,
            vec=v_event,
            directed=is_dm_or_mention,
            is_new_request=True,
            stakes=stakes,
            stakes_origin="SYSTEM" if is_crit else "CONTENT",
            goal_rel=0.75 if is_urgent else 0.25,
            entities=ents,
        )

        outcome = self.ayu_engine.handle_incoming(ev, curr_time)
        thread_sit = self.ayu_engine.sit.by_thread(effective_thread)
        sit_id = outcome.sit_id or (thread_sit.sid if thread_sit is not None else effective_thread)

        inf_verdict = None
        if outcome.kind in ("DUPLICATE", "SUPPRESSED_REDUNDANT", "ARCHIVED_ONLY") and not is_crit:
            if outcome.kind == "ARCHIVED_ONLY" and clean_text and source.upper() != "SCREEN":
                from brain.cognitive.core.config import get_cognitive_config
                saved_contact = self.ayu_engine.book.contact_for(ident)
                inf_verdict = self.informative_detector.evaluate(
                    clean_text,
                    vec=v_event,
                    burst_count=max(1, int(burst_count)),
                    sender_trust=source_trust,
                    is_dm=is_dm_or_mention,
                    allow_llm=bool(get_cognitive_config().informative_llm_enabled),
                    sender=saved_contact or sender,
                    platform=source,
                    thread_id=effective_thread,
                )
                if inf_verdict.is_informative:
                    stakes = max(stakes, min(0.84, inf_verdict.urgency * 0.85))
                    u_raw = max(u_raw, inf_verdict.urgency)
                    is_urgent = is_urgent or inf_verdict.urgency >= 0.65
                    try:
                        self.watcher.log("INFORMATIVE_DETECTED", {
                            "thread_id": effective_thread,
                            "category": inf_verdict.category,
                            "language": inf_verdict.language,
                            "stage": inf_verdict.stage_used,
                            "urgency": round(inf_verdict.urgency, 3),
                            "burst_count": burst_count,
                        })
                    except Exception:
                        pass
                else:
                    return None
            else:
                return None

        td = self.timing_arbiter.evaluate(
            priority=max(0.85 if is_urgent else 0.35, float(outcome.salience), float(inf_verdict.urgency) if inf_verdict else 0.0),
            stakes=stakes,
            user_idle_seconds=user_idle_seconds,
            is_active_call=is_active_call,
            is_screen_sharing=is_screen_sharing,
            breakpoint_detected=breakpoint_detected,
            is_critical=is_crit,
            now=curr_time,
        )
        if is_crit:
            channel = "CRITICAL_ALERT"
            act_now = True
            delay_sec = 0.0
        elif td.act_now or (inf_verdict is not None and inf_verdict.is_informative and inf_verdict.urgency >= 0.55):
            channel = "VOICE_INTERRUPT" if (breakpoint_detected and not is_active_call and not is_screen_sharing) else "HUD_NOTICE"
            act_now = True
            delay_sec = 0.0
        else:
            channel = "AURA_PULSE"
            act_now = False
            delay_sec = td.recommended_delay_sec

        display_title = f"Update from {sender}" if sender else "Cognitive Notification"
        display_content = clean_text
        if inf_verdict is not None and inf_verdict.is_informative:
            display_title = f"[{inf_verdict.category}] {sender}" if sender else f"[{inf_verdict.category}]"
            display_content = inf_verdict.summary or clean_text

        why = self.why_reporter.build_why_card(
            decision_id=event_uid,
            proposal_id=event_uid,
            title=clean_text[:40],
            channel_selected=channel,
            salience_factors={"salience": outcome.salience, "Stakes": stakes, "U": u_raw},
            receptivity_factors={"idle_seconds": user_idle_seconds, "breakpoint": breakpoint_detected, "receptivity": td.receptivity},
            is_critical=is_crit,
            now=curr_time,
        )
        gate_dec = ActionGateDecision(
            tool_name="notify",
            required_level=AutonomyLevel.L0_OBSERVE,
            effective_level=AutonomyLevel.L0_OBSERVE,
            is_autonomous_permitted=True,
            requires_approval=False,
            is_tainted=False,
            ui_format="SILENT_EXECUTE",
            reason="AyuEngine facade dispatch",
        )

        return EngineDecision(
            decision_id=event_uid,
            situation_id=sit_id,
            title=display_title,
            content=display_content,
            channel=channel,
            act_now=act_now,
            recommended_delay_sec=delay_sec,
            is_critical=is_crit,
            is_suppressed_by_shadow=self.shadow_mode_active,
            action_gate_decision=gate_dec,
            why_card=why,
        )

    def process_user_action(
        self,
        action_type: str,
        recipient: str = "",
        content: str = "",
        channel_id: str = "",
        entities: set[str] | None = None,
        now: float | None = None,
        has_attachment: bool = False,
    ) -> list[str]:
        """Facade: Routes outgoing user action to resolve active situations and update commitments."""
        curr = now if now is not None else time.time()
        thread_id = channel_id or recipient or "general"
        _, commitments = self.ayu_engine.handle_outgoing(
            thread_id=thread_id,
            text=content,
            counterparty=recipient,
            now=curr,
            has_attachment=has_attachment,
        )

        # Auto-resolve matching situations across shared tracker
        resolved_ids: list[str] = []
        for sid, sit in list(self.ayu_engine.sit.items.items()):
            if sit.state in ("OPEN", "FIRED"):
                if (channel_id and sit.thread_id == channel_id) or (recipient and recipient.lower() in sit.thread_id.lower()):
                    sit.resolve(curr)
                    self.ayu_engine._persist_situation(sit)
                    self.workspace.purge_situation(sid)
                    resolved_ids.append(sid)

        return resolved_ids

    def get_open_commitments(self) -> list[Any]:
        return [c for c in self.ayu_engine.ledger.items.values() if c.status == "OPEN"]

    def create_commitment(
        self,
        title: str,
        commitment_type: Any,
        counterparty: str,
        thread_id: str = "",
        due_offset_hours: float = 24.0,
        now: float | None = None,
    ) -> Any:
        return self.ayu_engine.ledger.create_commitment(
            title=title,
            commitment_type=commitment_type,
            counterparty=counterparty,
            thread_id=thread_id,
            due_offset_hours=due_offset_hours,
            now=now,
        )

    def search_cold_archive(self, query: str, limit: int = 20) -> list[dict[str, Any]]:
        return self.ayu_engine.arch.search(query, k=limit)

    def get_coverage_status(self, now: float | None = None) -> dict[str, str]:
        report = self.ayu_engine.cov.get_coverage_report(now=now)
        return {ch: info["status"] for ch, info in report.items()}

    def get_active_situations(self) -> list[Any]:
        return [s for s in self.situation_tracker.get_open_situations()]

    def get_daily_uplift_review(self, max_cards: int = 5) -> list[Any]:
        return select_daily_uplift_review_cards(self.ayu_engine.dlog, theta_eff=self.ayu_engine.dual.theta_eff(), max_cards=max_cards)

    def configure_knobs(self, knobs: Any) -> Any:
        if isinstance(knobs, dict):
            self.knobs = UserKnobs.from_dict(knobs)
        elif hasattr(knobs, "compile_params"):
            self.knobs = knobs
        else:
            self.knobs = UserKnobs()
        self.params = self.knobs.compile_params()
        self.ayu_engine.apply_params(self.params)
        return self.params

    def get_digest_briefing(self) -> str:
        items = self.ayu_engine.digest.get_items()
        if not items:
            return "No pending digest items."
        lines = [f"- [{it.category}] {it.title}: {it.content}" if it.content else f"- [{it.category}] {it.title}" for it in items]
        return "\n".join(lines)

    def get_why_explanation(self, decision_id: str) -> str | None:
        card = self.why_reporter.get_card(decision_id)
        return card.to_markdown() if card else None

    def observe_screen_dwell(self, item_id: str, dwell_seconds: float, match_q: float = 1.0, now: float | None = None) -> float:
        return self.tom_model.observe_visual_exposure(item_id, dwell_seconds, match_q, now)

    def register_future_intention(self, description: str, trigger_context: str | dict[str, Any], urgency: float = 0.5, due_time: float | None = None, now: float | None = None):
        curr = now if now is not None else time.time()
        trig = {"context": trigger_context} if isinstance(trigger_context, str) else trigger_context
        expires_h = max(1.0, (due_time - curr) / 3600.0) if due_time is not None else 48.0
        return self.prospective_mgr.register_intention(description, trig, urgency, expires_h, curr)

    def record_thread_dwell(self, thread_id: str, dwell_seconds: float, had_interaction: bool = False, now: float | None = None) -> float:
        return self.tom_model.observe_thread_dwell(thread_id, dwell_seconds, had_interaction, now)

    def route_feedback(self, proposal_id: str, feedback_label: str, now: float | None = None) -> dict[str, Any]:
        lbl = feedback_label.upper().strip()
        if lbl == "NO_VOICE":
            self.rules.set_no_voice_until((now if now is not None else time.time()) + 1800.0)
        elif lbl == "REMOVE_VIP":
            self.rules.remove_vip_contact(proposal_id)
        _ = self.propensity_logger.get_record(proposal_id)
        self.workspace.remove_proposal(proposal_id)
        return self.ayu_engine.record_feedback(proposal_id, feedback_label, now=now)

    def run_hot_index_eviction(self, now: float | None = None) -> int:
        evicted = self.ayu_engine.hot.evict(now if now is not None else time.time())
        return len(evicted) if isinstance(evicted, list) else int(evicted)

    def prune_decayed_memories(self, now: float | None = None) -> int:
        return self.run_hot_index_eviction(now)

    def retrieve_memory_context(self, query: str, active_entities: set[str] | None = None, token_budget: int | None = None) -> str:
        items = self.retriever.retrieve_context(query_text=query, query_vector=self.focus_mgr.focus_vector, query_entities=active_entities, token_budget=token_budget)
        return self.retriever.format_prompt_context(items)

    def record_user_feedback(self, decision_id: str, feedback: str) -> dict[str, Any]:
        return self.ayu_engine.record_feedback(decision_id, feedback)

    def check_overdue_expectations(self, now: float | None = None) -> list[Any]:
        return self.expectation_monitor.check_overdue_expectations(now=now)

    def run_nightly_consolidation(self, candidate_rules: list[dict[str, Any]], now: float | None = None) -> dict[str, int]:
        curr = now if now is not None else time.time()
        sem_res: dict[str, int] = {"committed": 0, "rejected": 0}
        if candidate_rules:
            eps = list(self.episodic_mgr._cache.values())
            sem_res = self.semantic_mgr.consolidate_sleep(candidate_rules, eps, now=curr)
        eng_res = self.ayu_engine.nightly(curr)
        pruned = self.prune_decayed_memories(curr)
        return {**eng_res, **sem_res, "pruned_memories": pruned}

    def evaluate_timing_receding_horizon(self, p_cal: float, benefit: float, stakes: float, is_critical: bool = False, is_active_call: bool = False, is_screen_sharing: bool = False, user_idle_seconds: float = 3.0, time_to_expiry_sec: float = 3600.0, now: float | None = None):
        curr = now if now is not None else time.time()
        if self.shared_hw_state is not None:
            try:
                snap = self.shared_hw_state.read(curr)
                if snap.valid:
                    if user_idle_seconds == 3.0:
                        user_idle_seconds = snap.idle_s
                    if not is_active_call and snap.call:
                        is_active_call = True
                    if not is_screen_sharing and snap.screen_share:
                        is_screen_sharing = True
            except Exception:
                pass
        hw = HwSnapshot(valid=True, ts=curr, call=is_active_call, screen_share=is_screen_sharing, idle_s=user_idle_seconds)
        return self.timing_arbiter.evaluate_timing(p_cal=p_cal, hw=hw, now=curr, expires_ts=curr + time_to_expiry_sec)

    def evaluate_provenance_action(self, proposed_level: Any, action_type: str, provenance: Any, user_verified_rule: bool = False, session_tainted: bool = False, conformal_singleton: bool = True, user_confirmed: bool = False, now_h: float = 0.0) -> tuple[int, str]:
        return self.provenance_action_gate.evaluate(
            proposed_level=proposed_level,
            action_type=action_type,
            provenance=provenance,
            user_verified_rule=user_verified_rule,
            session_tainted=session_tainted,
            conformal_singleton=conformal_singleton,
            user_confirmed=user_confirmed,
            now_h=now_h,
        )

    def shutdown(self):
        """Gracefully closes resources."""
        if hasattr(self, "pc_monitor") and self.pc_monitor:
            try:
                self.pc_monitor.stop()
            except Exception:
                pass
            self.pc_monitor = None
        if hasattr(self, "ayu_engine") and self.ayu_engine:
            if hasattr(self.ayu_engine, "bandit") and self.ayu_engine.arch.con is not None:
                try:
                    self.ayu_engine.bandit.save_to_db(self.ayu_engine.arch.con)
                except Exception:
                    pass
            self.ayu_engine.stop_pc_monitor()
        if self.db_conn:
            try:
                self.db_conn.close()
            except Exception:
                pass


# Alias for explicit v3.5 baseline naming
CognitiveEngineV35 = CognitiveEngineV3

# Singleton Instance
_COGNITIVE_ENGINE_INSTANCE: CognitiveEngineV3 | None = None


def get_cognitive_engine(db_path: str | None = None, shadow_mode_active: bool = False) -> CognitiveEngineV3:
    global _COGNITIVE_ENGINE_INSTANCE
    if _COGNITIVE_ENGINE_INSTANCE is None:
        _COGNITIVE_ENGINE_INSTANCE = CognitiveEngineV3(
            db_path=db_path,
            shadow_mode_active=shadow_mode_active,
        )
    return _COGNITIVE_ENGINE_INSTANCE


__all__ = [
    "AyuEngine",
    "Incoming",
    "Outcome",
    "Delivery",
    "CognitiveEngineV3",
    "CognitiveEngineV35",
    "get_cognitive_engine",
    "EngineDecision",
]

