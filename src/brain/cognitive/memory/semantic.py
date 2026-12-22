"""
A.Y.U. Cognitive Engine v3.5 — Subsystem M3: Distilled Semantic Memory & Sleep Consolidation
══════════════════════════════════════════════════════════════════════════════════════════
Implements sleep consolidation and semantic schema distillation:
1. Clusters episodic memories over 24-72 hours.
2. Anti-Hallucination Replay Verification: verifies candidate rules against historical episodes (>=80% consistency).
3. Bayesian Belief Revision: updates fact confidence on confirmations (+0.20) and contradictions (*0.60).
4. Non-Destructive Superseding: facts falling below 0.25 confidence are superseded, preserving audit logs.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from brain.cognitive.security.provenance import Provenance, derive_provenance

logger = logging.getLogger("AYU.Cognitive.Memory.Semantic")


@dataclass
class SemanticFact:
    id: str
    subject: str
    predicate: str
    object: str
    confidence: float
    status: str = "ACTIVE"              # "ACTIVE" | "SUPERSEDED"
    first_seen: float = field(default_factory=time.time)
    last_confirmed: float = field(default_factory=time.time)
    evidence_ids: list[str] = field(default_factory=list)
    provenance: Provenance = Provenance.EXTERNAL_UNTRUSTED
    user_verified: bool = False

    @property
    def triple_key(self) -> str:
        return f"{self.subject.lower().strip()}|{self.predicate.lower().strip()}"


class SemanticMemoryManager:
    """
    Subsystem M3: Manages distilled world knowledge, schemas, and sleep consolidation.
    """

    def __init__(
        self,
        conn: sqlite3.Connection,
        eta_confirm: float = 0.20,
        gamma_contradict: float = 0.60,
        supersede_threshold: float = 0.25,
        min_replay_consistency: float = 0.80,
    ):
        self.conn = conn
        self.eta_confirm = eta_confirm
        self.gamma_contradict = gamma_contradict
        self.supersede_th = supersede_threshold
        self.min_consistency = min_replay_consistency

        self._facts: dict[str, SemanticFact] = {}
        self._load_facts()

    def _load_facts(self):
        cursor = self.conn.cursor()
        ev_map: dict[str, list[str]] = {}
        try:
            cursor.execute(
                """
                SELECT fe.fact_id, COALESCE(e.id, CAST(fe.rid AS TEXT)) AS ev_id
                FROM fact_evidence fe
                LEFT JOIN events e ON e.rid = fe.rid
                """
            )
            for erow in cursor.fetchall():
                ev_map.setdefault(erow[0], []).append(str(erow[1]))
        except sqlite3.OperationalError:
            pass

        cursor.execute("SELECT * FROM facts WHERE status = 'ACTIVE'")
        cols = [d[0] for d in (cursor.description or ())]
        for raw_row in cursor.fetchall():
            row = raw_row if hasattr(raw_row, "keys") else dict(zip(cols, raw_row))
            keys = row.keys()
            ev_list = list(ev_map.get(row["id"], []))
            if not ev_list and "evidence_ids" in keys and row["evidence_ids"]:
                try:
                    ev_list = json.loads(row["evidence_ids"])
                except Exception:
                    ev_list = []
            prov_val = row["provenance"] if "provenance" in keys else 0
            u_ver = bool(row["user_verified"]) if "user_verified" in keys else False
            f_seen = row["first_seen_ts"] if "first_seen_ts" in keys else (row["first_seen"] if "first_seen" in keys else time.time())
            l_conf = row["last_confirmed_ts"] if "last_confirmed_ts" in keys else (row["last_confirmed"] if "last_confirmed" in keys else time.time())
            fact = SemanticFact(
                id=row["id"],
                subject=row["subject"],
                predicate=row["predicate"],
                object=row["object"],
                confidence=row["confidence"],
                status=row["status"],
                first_seen=f_seen,
                last_confirmed=l_conf,
                evidence_ids=ev_list,
                provenance=Provenance.from_value(prov_val),
                user_verified=u_ver,
            )
            self._facts[fact.id] = fact

    def add_or_update_fact(
        self,
        subject: str,
        predicate: str,
        object_: str,
        initial_confidence: float = 0.80,
        evidence_id: str | None = None,
        provenance: int | str | Provenance = Provenance.EXTERNAL_UNTRUSTED,
        user_verified: bool = False,
        now: float | None = None,
        force_supersede: bool = False,
    ) -> SemanticFact:
        """
        Adds or revises a semantic fact using Bayesian updates with provenance tracking.
        When `force_supersede=True` or `provenance >= USER_EXPLICIT` on a conflicting
        object value, the old fact is immediately marked SUPERSEDED.
        """
        return self.upsert_fact(
            subject=subject,
            predicate=predicate,
            object_=object_,
            initial_confidence=initial_confidence,
            evidence_id=evidence_id,
            provenance=provenance,
            user_verified=user_verified,
            now=now,
            force_supersede=force_supersede,
        )["fact"]

    def upsert_fact(
        self,
        subject: str,
        predicate: str,
        object_: str,
        initial_confidence: float = 0.80,
        evidence_id: str | None = None,
        provenance: int | str | Provenance = Provenance.EXTERNAL_UNTRUSTED,
        user_verified: bool = False,
        now: float | None = None,
        force_supersede: bool = False,
    ) -> dict[str, Any]:
        """Upsert a fact and return `{action, fact, superseded_object}`."""
        curr_time = now if now is not None else time.time()
        sub_low = subject.strip()
        pred_low = predicate.strip()
        obj_low = object_.strip()
        prov = Provenance.from_value(provenance)

        # Find existing active fact for same (subject, predicate)
        existing: SemanticFact | None = None
        for f in self._facts.values():
            if f.status == "ACTIVE" and f.subject.lower() == sub_low.lower() and f.predicate.lower() == pred_low.lower():
                existing = f
                break

        if existing is not None:
            if existing.object.lower() == obj_low.lower():
                # Confirmation: c_F <- c_F + (1 - c_F) * eta_confirm
                existing.confidence += (1.0 - existing.confidence) * self.eta_confirm
                existing.confidence = min(1.0, existing.confidence)
                existing.last_confirmed = curr_time
                if evidence_id and evidence_id not in existing.evidence_ids:
                    existing.evidence_ids.append(evidence_id)

                # Transitive provenance update
                existing.provenance = derive_provenance([existing.provenance, prov])
                if user_verified:
                    existing.user_verified = True

                self._persist_fact(existing)
                logger.debug("[Semantic] Confirmed fact '%s %s %s' (conf=%.2f, prov=%s)",
                             existing.subject, existing.predicate, existing.object,
                             existing.confidence, existing.provenance.name)
                return {"action": "reinforced", "fact": existing, "superseded_object": None}
            else:
                old_obj = existing.object
                immediate_override = bool(
                    force_supersede or (prov >= Provenance.USER_EXPLICIT)
                )
                if immediate_override:
                    existing.confidence = 0.0
                    logger.info("[Semantic] User override on '%s %s': '%s' -> '%s'",
                                sub_low, pred_low, old_obj, obj_low)
                else:
                    # Contradiction: existing object differs from new evidence
                    existing.confidence *= self.gamma_contradict
                    logger.info("[Semantic] Contradiction on '%s %s': '%s' vs '%s' (conf dropped to %.2f)",
                                sub_low, pred_low, old_obj, obj_low, existing.confidence)
                existing.last_confirmed = curr_time

                # Check if existing drops below supersede threshold (or explicit override)
                if immediate_override or existing.confidence < self.supersede_th:
                    existing.status = "SUPERSEDED"
                    self._persist_fact(existing)
                    self._facts.pop(existing.id, None)

                    new_conf = max(initial_confidence, 0.90) if immediate_override else initial_confidence
                    new_fact = SemanticFact(
                        id=f"fact_{uuid.uuid4().hex[:8]}",
                        subject=sub_low,
                        predicate=pred_low,
                        object=obj_low,
                        confidence=new_conf,
                        status="ACTIVE",
                        first_seen=curr_time,
                        last_confirmed=curr_time,
                        evidence_ids=[evidence_id] if evidence_id else [],
                        provenance=prov,
                        user_verified=bool(user_verified or immediate_override),
                    )
                    self._facts[new_fact.id] = new_fact
                    self._persist_fact(new_fact)
                    return {"action": "superseded", "fact": new_fact, "superseded_object": old_obj}
                else:
                    self._persist_fact(existing)
                    return {"action": "decayed", "fact": existing, "superseded_object": None}

        # Create new fact
        fact = SemanticFact(
            id=f"fact_{uuid.uuid4().hex[:8]}",
            subject=sub_low,
            predicate=pred_low,
            object=obj_low,
            confidence=initial_confidence,
            status="ACTIVE",
            first_seen=curr_time,
            last_confirmed=curr_time,
            evidence_ids=[evidence_id] if evidence_id else [],
            provenance=prov,
            user_verified=user_verified,
        )
        self._facts[fact.id] = fact
        self._persist_fact(fact)
        logger.info("[Semantic] Learned new fact '%s %s %s' (conf=%.2f, prov=%s)",
                    fact.subject, fact.predicate, fact.object, fact.confidence, fact.provenance.name)
        return {"action": "inserted", "fact": fact, "superseded_object": None}

    def _persist_fact(self, fact: SemanticFact):
        logger.debug("[SemanticMemory] Persisting fact %s", fact.triple_key)
        with self.conn:
            self.conn.execute(
                """
                INSERT OR REPLACE INTO facts
                (id, subject, predicate, object, confidence, provenance, user_verified, status, first_seen_ts, last_confirmed_ts)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    fact.id, fact.subject, fact.predicate, fact.object,
                    fact.confidence, int(fact.provenance), 1 if fact.user_verified else 0,
                    fact.status, fact.first_seen, fact.last_confirmed,
                )
            )
            for ev_id in fact.evidence_ids:
                try:
                    rid = None
                    cur = self.conn.execute("SELECT rid FROM events WHERE id = ? LIMIT 1", (str(ev_id),))
                    row = cur.fetchone()
                    if row is not None:
                        rid = int(row[0])
                    elif str(ev_id).isdigit():
                        cur2 = self.conn.execute("SELECT rid FROM events WHERE rid = ? LIMIT 1", (int(ev_id),))
                        row2 = cur2.fetchone()
                        if row2 is not None:
                            rid = int(row2[0])
                    if rid is not None:
                        self.conn.execute(
                            "INSERT OR IGNORE INTO fact_evidence (fact_id, rid) VALUES (?, ?)",
                            (fact.id, rid),
                        )
                except sqlite3.Error:
                    pass

    def consolidate_sleep(
        self,
        candidate_rules: list[dict[str, Any]],
        historical_episodes: Sequence[Any],
        now: float | None = None,
    ) -> dict[str, int]:
        """
        Anti-Hallucination Replay Verification:
        Tests candidate semantic rules distilled during sleep consolidation against historical episodes.
        Only rules achieving >=80% consistency with >=5 supporting episodes are committed.
        """
        curr_time = now if now is not None else time.time()
        committed = 0
        rejected = 0

        for rule in candidate_rules:
            subj = rule.get("subject", "").strip()
            pred = rule.get("predicate", "").strip()
            obj = rule.get("object", "").strip()
            if not (subj and pred and obj):
                continue

            # Verify against historical episodes
            supporting_episodes = 0
            conflicting_episodes = 0
            supporting_provs: list[Provenance] = []

            for ep in historical_episodes:
                text = (getattr(ep, "content", "") if hasattr(ep, "content") else str(ep)).lower()
                subj_low = subj.lower()
                obj_low = obj.lower()

                if subj_low in text:
                    if obj_low in text:
                        supporting_episodes += 1
                        ep_prov = getattr(ep, "provenance", Provenance.EXTERNAL_UNTRUSTED)
                        supporting_provs.append(Provenance.from_value(ep_prov))
                    else:
                        conflicting_episodes += 1

            total_applicable = supporting_episodes + conflicting_episodes
            if total_applicable >= 5:
                consistency = supporting_episodes / total_applicable
                if consistency >= self.min_consistency:
                    rule_prov = derive_provenance(supporting_provs)
                    self.add_or_update_fact(
                        subject=subj,
                        predicate=pred,
                        object_=obj,
                        initial_confidence=consistency,
                        provenance=rule_prov,
                        user_verified=False,
                        now=curr_time,
                    )
                    committed += 1
                    logger.info("[SleepConsolidation] Verified & committed rule '%s %s %s' (consistency=%.1f%%, n=%d)",
                                subj, pred, obj, consistency * 100, total_applicable)
                    continue

            rejected += 1
            logger.debug("[SleepConsolidation] Rejected candidate rule '%s %s %s' (supported=%d, conflicting=%d)",
                         subj, pred, obj, supporting_episodes, conflicting_episodes)

        return {"committed": committed, "rejected": rejected}

    def get_active_facts(self) -> list[SemanticFact]:
        return [f for f in self._facts.values() if f.status == "ACTIVE"]

    def query_facts(self, subject: str | None = None, predicate: str | None = None) -> list[SemanticFact]:
        results = [f for f in self._facts.values() if f.status == "ACTIVE"]
        if subject:
            results = [f for f in results if f.subject.lower() == subject.lower().strip()]
        if predicate:
            results = [f for f in results if f.predicate.lower() == predicate.lower().strip()]
        return sorted(results, key=lambda x: x.confidence, reverse=True)

