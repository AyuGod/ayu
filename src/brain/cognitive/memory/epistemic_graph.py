"""
A.Y.U. Cognitive Engine v3.5 — Subsystem M4: Bi-Temporal Epistemic Knowledge Graph
═════════════════════════════════════════════════════════════════════════════════
Implements multi-hop relational memory with temporal validity and hub discounting:
1. Valid-Time Versioning: Non-destructive historical preservation (valid_from, valid_to).
2. Hub-Discounted (IDF) Personalized PageRank (PPR): Prevents hub nodes (User, PC)
   from flooding unrelated relational queries.
3. Synaptic Edge Dynamics: Exponential decay (tau_e = 30d) and co-occurrence reinforcement.
4. Entity Resolution: Merges cross-channel alias nodes with an audit undo log.
"""

from __future__ import annotations

import logging
import math
import sqlite3
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

logger = logging.getLogger("AYU.Cognitive.Memory.EpistemicGraph")


@dataclass
class KGNode:
    id: str
    type: str                           # "Person" | "Project" | "Task" | "File" | "Org" | "Place"
    name: str
    embedding: Optional[np.ndarray] = None
    importance: float = 0.50
    degree_active: int = 0


@dataclass
class KGEdge:
    id: int
    src_id: str
    relation: str                       # e.g., "leads", "assigned_to", "deadline_for", "brother_of"
    dst_id: str
    valid_from: float
    valid_to: Optional[float] = None    # None means currently active
    confidence: float = 0.90
    weight: float = 1.00
    last_seen: float = field(default_factory=time.time)
    evidence_ids: List[str] = field(default_factory=list)


class EpistemicKnowledgeGraph:
    """
    Subsystem M4: Bi-Temporal Epistemic Knowledge Graph with Hub-Discounted PPR.
    """

    def __init__(self, conn: sqlite3.Connection, tau_edge_days: float = 30.0):
        self.conn = conn
        self.tau_edge_sec = tau_edge_days * 86400.0

        self.nodes: Dict[str, KGNode] = {}
        self.edges: Dict[int, KGEdge] = {}
        self._merge_undo_log: List[Dict[str, Any]] = []

        self._load_graph()

    def _load_graph(self):
        cursor = self.conn.cursor()
        cursor.execute("SELECT id, type, name, embedding, importance, degree_active FROM kg_nodes")
        for row in cursor.fetchall():
            vec = np.frombuffer(row[3], dtype=np.float32) if row[3] else None
            node = KGNode(
                id=row[0],
                type=row[1],
                name=row[2],
                embedding=vec,
                importance=row[4],
                degree_active=row[5],
            )
            self.nodes[node.id] = node

        cursor.execute("SELECT id, src_id, relation, dst_id, valid_from_ts, valid_to_ts, confidence, weight, last_seen_ts FROM kg_edges WHERE valid_to_ts IS NULL")
        for row in cursor.fetchall():
            edge = KGEdge(
                id=row[0],
                src_id=row[1],
                relation=row[2],
                dst_id=row[3],
                valid_from=row[4],
                valid_to=row[5],
                confidence=row[6],
                weight=row[7],
                last_seen=row[8],
                evidence_ids=[],
            )
            self.edges[edge.id] = edge

    def add_node(
        self,
        node_id: str,
        name: str,
        type_: str = "Concept",
        embedding: Optional[np.ndarray] = None,
        importance: float = 0.50,
    ) -> KGNode:
        """Adds or updates an entity node in the graph."""
        clean_id = node_id.lower().strip()
        if clean_id in self.nodes:
            node = self.nodes[clean_id]
            node.name = name
            node.type = type_
            if embedding is not None:
                node.embedding = embedding
            return node

        node = KGNode(
            id=clean_id,
            type=type_,
            name=name,
            embedding=embedding,
            importance=importance,
            degree_active=0,
        )
        self.nodes[clean_id] = node

        blob = embedding.tobytes() if embedding is not None else None
        with self.conn:
            self.conn.execute(
                """
                INSERT OR REPLACE INTO kg_nodes (id, type, name, embedding, importance, degree_active)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (node.id, node.type, node.name, blob, node.importance, node.degree_active)
            )

        return node

    def add_or_update_edge(
        self,
        src_id: str,
        relation: str,
        dst_id: str,
        confidence: float = 0.90,
        weight: float = 1.00,
        evidence_id: Optional[str] = None,
        now: Optional[float] = None,
    ) -> KGEdge:
        """
        Inserts or non-destructively versions an edge.
        """
        curr_time = now if now is not None else time.time()
        s_id = src_id.lower().strip()
        d_id = dst_id.lower().strip()
        rel = relation.lower().strip()

        # Ensure endpoints exist
        if s_id not in self.nodes:
            self.add_node(s_id, s_id, "Concept")
        if d_id not in self.nodes:
            self.add_node(d_id, d_id, "Concept")

        # Check existing active edge
        existing: Optional[KGEdge] = None
        for e in self.edges.values():
            if e.valid_to is None and e.src_id == s_id and e.dst_id == d_id and e.relation == rel:
                existing = e
                break

        if existing is not None:
            # Synaptic co-occurrence boost
            dt = max(0.0, curr_time - existing.last_seen)
            decay = math.exp(-dt / self.tau_edge_sec)
            existing.weight = min(1.0, (existing.weight * decay) + 0.15)
            existing.last_seen = curr_time
            existing.confidence = min(1.0, max(existing.confidence, confidence))
            if evidence_id and evidence_id not in existing.evidence_ids:
                existing.evidence_ids.append(evidence_id)

            with self.conn:
                self.conn.execute(
                    """
                    UPDATE kg_edges
                    SET weight = ?, confidence = ?, last_seen_ts = ?
                    WHERE id = ?
                    """,
                    (existing.weight, existing.confidence, existing.last_seen, existing.id)
                )
            return existing

        # Insert new edge
        with self.conn:
            cursor = self.conn.execute(
                """
                INSERT INTO kg_edges
                (src_id, relation, dst_id, valid_from_ts, valid_to_ts, confidence, weight, provenance, last_seen_ts)
                VALUES (?, ?, ?, ?, NULL, ?, ?, 1, ?)
                """,
                (s_id, rel, d_id, curr_time, confidence, weight, curr_time)
            )
            edge_id = cursor.lastrowid or int(curr_time * 1000)

        edge = KGEdge(
            id=edge_id,
            src_id=s_id,
            relation=rel,
            dst_id=d_id,
            valid_from=curr_time,
            valid_to=None,
            confidence=confidence,
            weight=weight,
            last_seen=curr_time,
            evidence_ids=[evidence_id] if evidence_id else [],
        )
        self.edges[edge_id] = edge
        self.nodes[s_id].degree_active += 1
        self.nodes[d_id].degree_active += 1

        return edge

    def compute_hub_discounted_ppr(
        self,
        seed_nodes: Dict[str, float],
        restart_prob: float = 0.15,
        iterations: int = 20,
    ) -> Dict[str, float]:
        """
        Hub-Discounted Personalized PageRank (PPR):
          idf(v) = ln( (|V| + 1) / (deg_active(v) + 1) ) + 0.10
          w_tilde_{u -> v} = w_{u -> v} * c_{u -> v} * idf(v)
          pi^{(k+1)} = (1 - d) p_0 + d * P_{IDF}^T pi^{(k)}
        """
        if not self.nodes or not seed_nodes:
            return {}

        n_nodes = len(self.nodes)
        node_list = list(self.nodes.keys())
        node_to_idx = {nid: i for i, nid in enumerate(node_list)}

        # Build initial restart vector p_0
        p0 = np.zeros(n_nodes, dtype=np.float64)
        for nid, weight in seed_nodes.items():
            if nid in node_to_idx:
                p0[node_to_idx[nid]] = max(0.0, weight)

        norm_p0 = np.sum(p0)
        if norm_p0 == 0:
            return {}
        p0 /= norm_p0

        # Build IDF-weighted transition matrix
        # Outgoing adjacency
        adj: Dict[int, List[Tuple[int, float]]] = {i: [] for i in range(n_nodes)}

        for edge in self.edges.values():
            if edge.valid_to is not None:
                continue
            u = node_to_idx.get(edge.src_id)
            v = node_to_idx.get(edge.dst_id)
            if u is None or v is None:
                continue

            deg_v = self.nodes[edge.dst_id].degree_active
            deg_u = self.nodes[edge.src_id].degree_active
            idf_v = math.log((n_nodes + 1.0) / (deg_v + 1.0)) + 0.10
            idf_u = math.log((n_nodes + 1.0) / (deg_u + 1.0)) + 0.10

            tilde_w_uv = edge.weight * edge.confidence * idf_v
            tilde_w_vu = edge.weight * edge.confidence * idf_u

            adj[u].append((v, tilde_w_uv))
            # Graph is bidirectionally navigable with target-node IDF discounting
            adj[v].append((u, tilde_w_vu))

        # Normalized transition probabilities
        T_matrix = np.zeros((n_nodes, n_nodes), dtype=np.float64)
        for u in range(n_nodes):
            neighbors = adj[u]
            if neighbors:
                total_w = sum(w for _, w in neighbors)
                for v, w in neighbors:
                    T_matrix[u, v] = w / total_w
            else:
                # Dangling node jumps back to restart vector
                T_matrix[u, :] = p0

        # Power iteration
        pi = p0.copy()
        d = 1.0 - restart_prob

        for _ in range(iterations):
            pi = (1.0 - d) * p0 + d * np.dot(pi, T_matrix)

        results = {}
        for nid, idx in node_to_idx.items():
            if pi[idx] > 1e-4:
                results[nid] = float(pi[idx])

        return results
