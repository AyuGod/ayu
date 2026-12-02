"""
A.Y.U. Cognitive Engine v4.1 — Subsystem M2: Autobiographical Episodic Memory & Cold Archive (P-17, P-20, P-21, P-38)
══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════
Implements:
1. Permanent Cold Archive (P-17, P-38):
   SQLite/SQLCipher + FTS5 + quantized INT8 vectors with explicit dedupe key and stable rid.
   Cascaded erasure through fact_evidence join table and downgrade to NEEDS_REVERIFY (P-21).
2. Hot RAM Index (P-20):
   Bounded working memory index (<= 5000 items, <= 500 pinned).
   Ebbinghaus stability decay with retrieval spacing-effect reinforcement.
3. Hybrid Retrieval:
   Score-aware Reciprocal Rank Fusion (RRF) combining BM25 keyword matching with INT8 dot products.
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
import sqlite3
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

import numpy as np

from brain.cognitive.memory.embedder import (
    HashingEmbedder as HashingEmbedder,
    create_embedder,
)
from brain.cognitive.memory.schema import init_database
from brain.cognitive.security.provenance import Prov, Provenance, meet
from brain.cognitive.utils import clamp, norm, unit

logger = logging.getLogger("AYU.Cognitive.Memory.Episodic")

H = 3600.0
DAY = 86400.0


# =============================================================================
# 1. QUANTIZATION & EMBEDDING UTILITIES
# =============================================================================
def quantize_int8(v: np.ndarray) -> bytes:
    """Quantizes unit float vector into signed int8 bytes."""
    return np.clip(np.rint(unit(v) * 127.0), -127, 127).astype(np.int8).tobytes()


def dequantize(b: bytes) -> np.ndarray:
    """Dequantizes signed int8 bytes back to unit float32 vector."""
    return np.frombuffer(b, dtype=np.int8).astype(np.float32) / 127.0


dequantize_int8 = dequantize



def _safe_embed(emb: Any, text: str, mode: str = "passage") -> np.ndarray:
    try:
        return emb.embed(text, mode=mode)
    except TypeError:
        return emb.embed(text)


# =============================================================================
# 2. HOT RAM INDEX (P-20)
# =============================================================================
@dataclass(eq=False)
class HotItem:
    rid: int
    vec: np.ndarray
    importance: float
    stability_s: float
    last_access: float
    pinned: bool = False


class HotIndex:
    """
    Working-memory cache (<= max_items, <= max_pinned) with spacing-effect reinforcement.
    """
    def __init__(
        self,
        max_items: int = 5000,
        eps_evict: float = 0.02,
        max_pinned: int = 500,
        eta: float = 0.6,
        s_max_s: float = 720 * H,
        tau0_s: float = 72 * H,
    ):
        self.items: Dict[int, HotItem] = {}
        self.max_items = max_items
        self.eps = eps_evict
        self.max_pinned = max_pinned
        self.eta = eta
        self.s_max = s_max_s
        self.tau0 = tau0_s

    def retention(self, it: HotItem, now: float) -> float:
        return it.importance * math.exp(-max(0.0, now - it.last_access) / it.stability_s)

    def admit(self, rid: int, vec: np.ndarray, importance: float, now: float, pinned: bool = False) -> None:
        I = clamp(importance, 0.0, 1.0)
        self.items[rid] = HotItem(rid, unit(vec.astype(np.float32)), I, self.tau0 * (1 + 3 * I), now, pinned)

    def touch(self, rid: int, now: float, vec: Optional[np.ndarray] = None, importance: float = 0.5) -> None:
        it = self.items.get(rid)
        if it is None:
            if vec is not None:
                self.admit(rid, vec, importance, now)
            return
        r = self.retention(it, now)
        it.stability_s = min(self.s_max, it.stability_s * (1 + self.eta * (1 - r)))
        it.last_access = now

    def evict(self, now: float) -> List[int]:
        gone = [rid for rid, it in self.items.items() if not it.pinned and self.retention(it, now) < self.eps]
        for rid in gone:
            del self.items[rid]

        over = len(self.items) - self.max_items
        if over > 0:
            cand = sorted((self.retention(it, now), rid) for rid, it in self.items.items() if not it.pinned)
            for _, rid in cand[:over]:
                del self.items[rid]
                gone.append(rid)

        # Pin limit hygiene
        over = len(self.items) - self.max_items
        if over > 0:
            pins = sorted((it.last_access, rid) for rid, it in self.items.items() if it.pinned)
            for _, rid in pins[:over]:
                self.items[rid].pinned = False

        pinned = sorted((it.last_access, rid) for rid, it in self.items.items() if it.pinned)
        for _, rid in pinned[:max(0, len(pinned) - self.max_pinned)]:
            self.items[rid].pinned = False

        return gone

    def query(self, vec: np.ndarray, k: int = 5) -> List[Tuple[int, float]]:
        if not self.items:
            return []
        rids = list(self.items)
        mat = np.stack([self.items[r].vec for r in rids])
        sims = mat @ unit(vec.astype(np.float32))
        return [(rids[i], float(sims[i])) for i in np.argsort(-sims)[:k]]

    def __len__(self) -> int:
        return len(self.items)


# =============================================================================
# 3. PERMANENT COLD ARCHIVE (P-17, P-21, P-38)
# =============================================================================
class ColdArchive:
    """
    Immutable-by-default permanent memory in SQLite/SQLCipher.
    Supports score-aware Reciprocal Rank Fusion (RRF) and cascading erasure.
    """
    def __init__(
        self,
        con: Optional[sqlite3.Connection] = None,
        embedder: Optional[Any] = None,
    ):
        self.con = con or init_database()
        self.emb = embedder if embedder is not None else create_embedder()

    @staticmethod
    def dedupe_key(source: str, thread_id: str, ts: float, content: str) -> str:
        return hashlib.sha1(f"{source}|{thread_id}|{ts:.3f}|{content}".encode()).hexdigest()

    def has(self, key: str) -> bool:
        return (
            self.con.execute("SELECT 1 FROM events WHERE dedupe_key=?", (key,)).fetchone()
            is not None
        )

    def add_event(
        self,
        ev_id: str,
        ts: float,
        source: str,
        actor: str,
        thread_id: str,
        content: str,
        prov: int,
        salience: float = 0.0,
        importance: float = 0.5,
        sensitivity: float = 0.0,
        vec: Optional[np.ndarray] = None,
        pinned: bool = False,
        pin_reason: Optional[str] = None,
    ) -> Optional[int]:
        key = self.dedupe_key(source, thread_id, ts, content)
        if self.has(key):
            return None

        mode = "METADATA_ONLY" if sensitivity > 0.80 else "FULL"
        body = "[METADATA_ONLY]" if mode == "METADATA_ONLY" else content

        if pinned and not pin_reason:
            raise ValueError("pin_reason is required when pinned is True")

        cur = self.con.execute(
            """
            INSERT INTO events(
                id, dedupe_key, ts, source, actor, thread_id, content,
                content_mode, sensitivity, provenance, salience, importance,
                stability_s, last_access_ts, pinned, pin_reason
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ev_id, key, ts, source, actor, thread_id, body,
                mode, sensitivity, prov, salience, importance,
                72 * H * (1 + 3 * clamp(importance, 0, 1)), ts,
                int(pinned), pin_reason if pinned else None,
            ),
        )
        rid = cur.lastrowid

        if mode == "FULL":
            v = vec if vec is not None else _safe_embed(self.emb, content, mode="passage")
            self.con.execute(
                """
                INSERT INTO embeddings(rid, model_version, dim, vec_int8)
                VALUES (?, ?, ?, ?)
                """,
                (rid, getattr(self.emb, "model_version", "unknown"), getattr(self.emb, "dim", len(v)), quantize_int8(v)),
            )

        self.con.commit()
        return rid

    def search(
        self,
        query: str,
        k: int = 5,
        since: Optional[float] = None,
        until: Optional[float] = None,
        actor: Optional[str] = None,
        rrf_k: int = 60,
    ) -> List[Dict[str, Any]]:
        """Score-aware RRF search fusing BM25 (FTS5) and INT8 vector cosine."""
        where, args = ["1=1"], []
        if since is not None:
            where.append("e.ts >= ?")
            args.append(since)
        if until is not None:
            where.append("e.ts < ?")
            args.append(until)
        if actor:
            where.append("lower(e.actor) = ?")
            args.append(actor.lower())

        w = " AND ".join(where)
        toks = [t for t in re.findall(r"\w+", norm(query)) if len(t) >= 2]
        fts_rank: List[int] = []
        w_fts = 1.0

        fts_specificity: Dict[int, float] = {}
        if toks:
            q = " OR ".join('"%s"' % t.replace('"', "") for t in toks)
            rows = self.con.execute(
                f"""
                SELECT e.rid, bm25(events_fts)
                FROM events_fts f
                JOIN events e ON e.rid=f.rowid
                WHERE events_fts MATCH ? AND {w}
                ORDER BY bm25(events_fts)
                LIMIT 200
                """,
                [q] + args,
            ).fetchall()
            fts_rank = [r[0] for r in rows]
            if len(rows) >= 2 and rows[0][1] != 0:
                w_fts = 1.0 + 2.0 * clamp(
                    (abs(rows[0][1]) - abs(rows[1][1])) / abs(rows[0][1]), 0.0, 1.0
                )
            if len(rows) >= 3:
                abs_scores = [abs(float(r[1])) for r in rows]
                max_abs = max(abs_scores)
                med_abs = float(np.median(abs_scores))
                if max_abs > med_abs + 1e-6:
                    for rid, bm in rows:
                        spec = max(0.0, (abs(float(bm)) - med_abs) / max_abs)
                        if spec > 0.10:
                            fts_specificity[int(rid)] = 0.06 * spec

        qv = _safe_embed(self.emb, query, mode="query")
        rows = self.con.execute(
            f"SELECT e.rid, m.vec_int8 FROM embeddings m JOIN events e ON e.rid=m.rid WHERE m.dim=? AND {w}",
            [int(len(qv))] + args,
        ).fetchall()
        vec_rank: List[int] = []

        if rows:
            mat = np.stack([np.frombuffer(b, np.int8) for _, b in rows]).astype(np.float32) / 127.0
            sims = mat @ qv
            order = np.argsort(-sims)[:200]
            vec_rank = [rows[i][0] for i in order]

        score: Dict[int, float] = dict(fts_specificity)
        for ranks, wt in ((fts_rank, w_fts), (vec_rank, 1.0)):
            for i, rid in enumerate(ranks):
                score[rid] = score.get(rid, 0.0) + wt / (rrf_k + i + 1)

        top = sorted(score.items(), key=lambda kv: -kv[1])[:k]
        out = []
        for rid, sc in top:
            r = self.con.execute(
                "SELECT rid, id, ts, actor, thread_id, content, provenance FROM events WHERE rid=?",
                (rid,),
            ).fetchone()
            if r:
                out.append(
                    dict(
                        rid=r[0],
                        id=r[1],
                        ts=r[2],
                        actor=r[3],
                        thread_id=r[4],
                        content=r[5],
                        provenance=r[6],
                        score=sc,
                    )
                )
        return out

    def get_vec(self, rid: int) -> Optional[np.ndarray]:
        r = self.con.execute("SELECT vec_int8 FROM embeddings WHERE rid=?", (rid,)).fetchone()
        return dequantize(r[0]) if r else None

    def add_fact(
        self,
        fid: str,
        subject: str,
        predicate: str,
        obj: str,
        evidence_rids: Sequence[int],
        now: float,
        confidence: float = 0.5,
    ) -> int:
        """Derived fact provenance = lattice meet over supporting evidence."""
        ps = [
            r[0]
            for r in self.con.execute(
                f"SELECT provenance FROM events WHERE rid IN ({','.join('?' * len(evidence_rids))})",
                list(evidence_rids),
            )
        ]
        prov = int(meet(*[Prov(p) for p in ps]))
        self.con.execute(
            """
            INSERT INTO facts(id, subject, predicate, object, confidence, provenance, first_seen_ts, last_confirmed_ts)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (fid, subject, predicate, obj, confidence, prov, now, now),
        )
        self.con.executemany(
            "INSERT INTO fact_evidence(fact_id, rid) VALUES (?, ?)",
            [(fid, r) for r in evidence_rids],
        )
        self.con.commit()
        return prov

    def fact_can_drive_action(self, fid: str) -> bool:
        r = self.con.execute(
            "SELECT provenance, user_verified, status FROM facts WHERE id=?", (fid,)
        ).fetchone()
        return bool(r) and r[2] != "NEEDS_REVERIFY" and (r[0] >= 2 or r[1] == 1)

    def verify_fact(self, fid: str) -> None:
        self.con.execute("UPDATE facts SET user_verified=1, status='ACTIVE' WHERE id=?", (fid,))
        self.con.commit()

    def erase(
        self,
        now: float,
        actor: Optional[str] = None,
        thread_id: Optional[str] = None,
        source: Optional[str] = None,
        before_ts: Optional[float] = None,
        note: str = "",
    ) -> int:
        """Cascading erasure across FTS, vectors, and fact lineage (P-21)."""
        cond, args = [], []
        for col, val in (("actor", actor), ("thread_id", thread_id), ("source", source)):
            if val is not None:
                cond.append(f"{col}=?")
                args.append(val)
        if before_ts is not None:
            cond.append("ts<?")
            args.append(before_ts)

        if not cond:
            raise ValueError("erase() needs at least one rule")

        rids = [
            r[0]
            for r in self.con.execute(
                f"SELECT rid FROM events WHERE {' AND '.join(cond)}", args
            )
        ]
        if not rids:
            return 0

        ph = ",".join("?" * len(rids))
        affected = [
            r[0]
            for r in self.con.execute(
                f"SELECT DISTINCT fact_id FROM fact_evidence WHERE rid IN ({ph})", rids
            )
        ]

        self.con.execute(f"DELETE FROM events WHERE rid IN ({ph})", rids)
        self.con.execute("DELETE FROM facts WHERE id NOT IN (SELECT fact_id FROM fact_evidence)")

        for fid in affected:
            self.con.execute(
                """
                UPDATE facts SET status='NEEDS_REVERIFY', user_verified=0, provenance=
                COALESCE((SELECT MIN(e.provenance) FROM fact_evidence fe JOIN events e ON e.rid=fe.rid WHERE fe.fact_id=facts.id), 0)
                WHERE id=?
                """,
                (fid,),
            )

        self.con.execute(
            """
            INSERT INTO erase_rules(created_ts, actor, thread_id, source, before_ts, note)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (now, actor, thread_id, source, before_ts, note),
        )
        self.con.commit()
        return len(rids)


# =============================================================================
# 4. BACKWARD COMPATIBLE EPISODIC RECORD & MANAGER
# =============================================================================
@dataclass
class EpisodicRecord:
    id: str
    timestamp: float
    source: str
    actor: str
    content: str
    vector: np.ndarray
    salience: float
    sensitivity: float
    importance: float
    stability_hours: float = 72.0
    access_count: int = 0
    last_access: float = field(default_factory=time.time)
    pad_affect: Tuple[float, float, float] = (0.0, 0.0, 0.0)
    linked_fact_id: Optional[str] = None
    archived: bool = False
    provenance: Provenance = Provenance.EXTERNAL_UNTRUSTED
    in_hot_index: bool = True
    pinned: bool = False
    pin_reason: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def current_retention(self, now: Optional[float] = None) -> float:
        curr_time = now if now is not None else time.time()
        dt_hours = max(0.0, (curr_time - self.last_access) / 3600.0)
        decay = math.exp(-dt_hours / max(0.1, self.stability_hours))
        return float(self.importance * decay)


class EpisodicMemoryManager:
    """Subsystem M2: Backward-compatible wrapper integrating ColdArchive and HotIndex."""
    def __init__(
        self,
        conn: sqlite3.Connection,
        alpha_recon: float = 0.35,
        forget_threshold: float = 0.02,
        initial_stability_hours: float = 72.0,
        embedder: Optional[Any] = None,
    ):
        self.conn = conn
        self.cold = ColdArchive(con=conn, embedder=embedder)
        self.hot = HotIndex(eps_evict=forget_threshold, tau0_s=initial_stability_hours * H)
        self.alpha_recon = alpha_recon
        self.forget_threshold = forget_threshold
        self.init_stability_h = initial_stability_hours
        self._cache: Dict[str, EpisodicRecord] = {}
        self._id_to_rid: Dict[str, int] = {}

    def search_fts(self, query: str, limit: int = 20) -> List[Dict[str, Any]]:
        return self.cold.search(query, k=limit)

    def search_similar(
        self,
        query_vector: np.ndarray,
        top_k: int = 20,
        now: Optional[float] = None,
    ) -> List[Tuple[EpisodicRecord, float]]:
        """
        Retrieves top-K similar episodic memories from the HotIndex,
        rehydrating them into full EpisodicRecord objects.
        """
        curr = now if now is not None else time.time()
        hot_matches = self.hot.query(query_vector, k=top_k)
        if not hot_matches:
            return []

        results: List[Tuple[EpisodicRecord, float]] = []
        for rid, sim in hot_matches:
            if str(rid) in self._cache:
                rec = self._cache[str(rid)]
                results.append((rec, sim))
                continue

            row = None
            if self.conn:
                try:
                    cur = self.conn.execute(
                        """
                        SELECT id, ts, source, actor, content, salience, sensitivity,
                               importance, stability_s, last_access_ts, provenance, in_hot_index, pinned
                        FROM events WHERE rid = ?
                        """,
                        (rid,),
                    )
                    row = cur.fetchone()
                except Exception as e:
                    logger.debug("[Episodic] DB fetch error for rid %d: %s", rid, e)

            hot_it = self.hot.items.get(rid)
            v = hot_it.vec if hot_it is not None else unit(query_vector.astype(np.float32))

            if row:
                if isinstance(row, dict) or hasattr(row, "keys"):
                    prov_val = row["provenance"] if "provenance" in row.keys() else 0
                    rec = EpisodicRecord(
                        id=row["id"],
                        timestamp=row["ts"],
                        source=row["source"],
                        actor=row["actor"],
                        content=row["content"],
                        vector=v,
                        salience=row["salience"],
                        sensitivity=row["sensitivity"],
                        importance=row["importance"],
                        stability_hours=row["stability_s"] / 3600.0,
                        last_access=row["last_access_ts"],
                        provenance=Provenance.from_value(prov_val),
                        in_hot_index=bool(row["in_hot_index"]),
                        pinned=bool(row["pinned"]),
                    )
                else:
                    # SELECT id, ts, source, actor, content, salience, sensitivity, importance, stability_s, last_access_ts, provenance, in_hot_index, pinned
                    r_id, r_ts, r_src, r_act, r_cnt, r_sal, r_sen, r_imp, r_stab, r_acc, r_prov, r_hot, r_pin = row[:13]
                    rec = EpisodicRecord(
                        id=r_id,
                        timestamp=r_ts,
                        source=r_src,
                        actor=r_act,
                        content=r_cnt,
                        vector=v,
                        salience=r_sal,
                        sensitivity=r_sen,
                        importance=r_imp,
                        stability_hours=r_stab / 3600.0,
                        last_access=r_acc,
                        provenance=Provenance.from_value(r_prov),
                        in_hot_index=bool(r_hot),
                        pinned=bool(r_pin),
                    )
            else:
                rec = EpisodicRecord(
                    id=f"ev_{rid}",
                    timestamp=hot_it.last_access if hot_it else curr,
                    source="system",
                    actor="user",
                    content="",
                    vector=v,
                    salience=hot_it.importance if hot_it else 0.5,
                    sensitivity=0.0,
                    importance=hot_it.importance if hot_it else 0.5,
                    stability_hours=(hot_it.stability_s / 3600.0) if hot_it else 72.0,
                    last_access=hot_it.last_access if hot_it else curr,
                )

            self._cache[str(rid)] = rec
            results.append((rec, sim))

        return results

    def record_episode(
        self,
        event_id: str,
        source: str,
        actor: str,
        content: str,
        vector: Optional[np.ndarray],
        salience: float,
        provenance: Union[int, Provenance] = 0,
        sensitivity: float = 0.0,
        now: Optional[float] = None,
        thread_id: str = "",
    ) -> EpisodicRecord:
        curr = now if now is not None else time.time()
        vec = unit(vector.astype(np.float32)) if vector is not None else unit(_safe_embed(self.cold.emb, content, mode="passage"))
        prov_val = int(provenance) if isinstance(provenance, (int, Provenance)) else 0
        rid = self.cold.add_event(
            ev_id=event_id,
            ts=curr,
            source=source,
            actor=actor,
            thread_id=thread_id,
            content=content,
            prov=prov_val,
            salience=salience,
            importance=salience,
            sensitivity=sensitivity,
            vec=vec,
        )
        in_hot = False
        stab_h = self.init_stability_h
        if rid is not None and sensitivity <= 0.80:
            self.hot.admit(rid=rid, vec=vec, importance=salience, now=curr)
            in_hot = True
            self._id_to_rid[event_id] = rid

        rec = EpisodicRecord(
            id=event_id,
            timestamp=curr,
            source=source,
            actor=actor,
            content=content,
            vector=vec,
            salience=salience,
            sensitivity=sensitivity,
            importance=salience,
            stability_hours=stab_h,
            last_access=curr,
            provenance=Provenance.from_value(prov_val),
            in_hot_index=in_hot,
            metadata={"rid": rid} if rid is not None else {},
        )
        self._cache[event_id] = rec
        if rid is not None:
            self._cache[str(rid)] = rec
        return rec

    def run_hot_index_eviction(self, now: Optional[float] = None) -> int:
        curr = now if now is not None else time.time()
        evicted_set = set(self.hot.evict(curr))
        for rec in list(self._cache.values()):
            rid = rec.metadata.get("rid") or self._id_to_rid.get(rec.id)
            if not rec.pinned and rec.in_hot_index and rec.current_retention(now=curr) < self.forget_threshold:
                rec.in_hot_index = False
                if rid is not None:
                    self.hot.items.pop(rid, None)
                    evicted_set.add(rid)
        evicted = list(evicted_set)
        if evicted and self.conn:
            with self.conn:
                for rid in evicted:
                    self.conn.execute("UPDATE events SET in_hot_index=0 WHERE rid=?", (rid,))
        return len(evicted)

    prune_active_forgetting = run_hot_index_eviction

    def reconsolidate(self, record_id: str, now: Optional[float] = None) -> Optional[EpisodicRecord]:
        """
        Reactivates and strengthens an episodic memory upon retrieval/working-prompt injection.
        Supports both string event IDs (e.g. 'ep_deploy') and numeric row IDs.
        """
        curr = now if now is not None else time.time()
        rid: Optional[int] = None
        if record_id.isdigit():
            rid = int(record_id)
        elif record_id in self._id_to_rid:
            rid = self._id_to_rid[record_id]
        elif self.conn:
            try:
                row = self.conn.execute("SELECT rid FROM events WHERE id=?", (record_id,)).fetchone()
                if row is not None:
                    rid = int(row[0])
                    self._id_to_rid[record_id] = rid
            except Exception:
                rid = None

        rec = self._cache.get(record_id) or (self._cache.get(str(rid)) if rid is not None else None)

        if rid is not None:
            self.hot.touch(rid, curr)
            hot_it = self.hot.items.get(rid)
            if rec is not None:
                rec.last_access = curr
                rec.access_count += 1
                rec.stability_hours = max(rec.stability_hours * (1.0 + self.alpha_recon), rec.stability_hours + 1.0)
            if self.conn:
                try:
                    new_stab_s = (rec.stability_hours * 3600.0 if rec else (hot_it.stability_s if hot_it else self.init_stability_h * 3600.0))
                    with self.conn:
                        self.conn.execute(
                            "UPDATE events SET last_access_ts=?, access_count=access_count+1, stability_s=? WHERE rid=?",
                            (curr, new_stab_s, rid),
                        )
                except Exception as e:
                    logger.debug("[EpisodicMemoryManager] reconsolidate error for rid %s: %s", rid, e)
        elif rec is not None:
            rec.last_access = curr
            rec.access_count += 1
            rec.stability_hours = rec.stability_hours * (1.0 + self.alpha_recon)

        return rec
