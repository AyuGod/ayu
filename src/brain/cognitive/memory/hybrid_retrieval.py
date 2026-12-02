"""
A.Y.U. Cognitive Engine v3.5 — Hybrid Associative Memory Retrieval & MMR Packing
═══════════════════════════════════════════════════════════════════════════════
Combines 7 memory subsystems into a unified context prompt:
1. Candidates fetched across M2 (Episodic), M3 (Semantic), and M4 (KG PPR).
2. Unified Associative Score:
     Score(m) = 0.35 cos(q, v_m) + 0.30 pi_PPR(m) + 0.15 Retention_m(t) + 0.20 I_m
3. Maximal Marginal Relevance (MMR) diversity reranking (lambda = 0.70).
4. Token-Budget Knapsack Packing (M3 facts prioritized, prompt <= 1500 tokens).
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set

import numpy as np

from brain.cognitive.memory.episodic import EpisodicMemoryManager
from brain.cognitive.memory.semantic import SemanticMemoryManager
from brain.cognitive.memory.epistemic_graph import EpistemicKnowledgeGraph

logger = logging.getLogger("AYU.Cognitive.Memory.HybridRetrieval")


@dataclass
class RetrievedMemoryItem:
    id: str
    subsystem: str                      # "M2_EPISODIC" | "M3_SEMANTIC" | "M4_GRAPH"
    title: str
    content: str
    score: float
    vector: np.ndarray
    token_cost: int = 30
    metadata: Dict[str, Any] = field(default_factory=dict)


class HybridAssociativeRetriever:
    """
    Coordinates multi-layered associative memory search across M2, M3, and M4.
    """

    def __init__(
        self,
        episodic_mgr: EpisodicMemoryManager,
        semantic_mgr: SemanticMemoryManager,
        graph_mgr: EpistemicKnowledgeGraph,
        lambda_mmr: float = 0.70,
        default_token_budget: int = 1500,
    ):
        self.episodic_mgr = episodic_mgr
        self.semantic_mgr = semantic_mgr
        self.graph_mgr = graph_mgr
        self.lambda_mmr = lambda_mmr
        self.token_budget = default_token_budget

    def retrieve_context(
        self,
        query_text: str,
        query_vector: np.ndarray,
        query_entities: Optional[Set[str]] = None,
        token_budget: Optional[int] = None,
        now: Optional[float] = None,
    ) -> List[RetrievedMemoryItem]:
        """
        Executes unified hybrid retrieval with MMR diversity and knapsack token packing.
        """
        curr_time = now if now is not None else time.time()
        budget = token_budget if token_budget is not None else self.token_budget
        norm_q = np.linalg.norm(query_vector) or 1.0
        q_unit = (query_vector / norm_q).astype(np.float32)

        candidates: List[RetrievedMemoryItem] = []

        # 1. M3 Semantic Facts: Direct entity & topic match
        facts = self.semantic_mgr.get_active_facts()
        ents = {e.lower().strip() for e in query_entities} if query_entities else set()

        for f in facts:
            is_match = False
            if ents and (f.subject.lower() in ents or f.object.lower() in ents):
                is_match = True
            elif f.subject.lower() in query_text.lower() or f.object.lower() in query_text.lower():
                is_match = True

            if is_match:
                # Semantic facts carry high intrinsic authority
                score = 0.85 * f.confidence
                content = f"Fact: {f.subject} {f.predicate} {f.object} (conf: {f.confidence:.2f})"
                candidates.append(RetrievedMemoryItem(
                    id=f.id,
                    subsystem="M3_SEMANTIC",
                    title=f"{f.subject} {f.predicate}",
                    content=content,
                    score=score,
                    vector=q_unit,  # Treat matching facts as directly aligned
                    token_cost=len(content.split()) * 2,
                ))

        # 2. M4 Graph Spreading Activation (Hub-Discounted PPR)
        if ents:
            seed_dict = {e: 1.0 for e in ents}
            ppr_results = self.graph_mgr.compute_hub_discounted_ppr(seed_dict, iterations=15)
            for nid, ppr_val in sorted(ppr_results.items(), key=lambda x: x[1], reverse=True)[:10]:
                node = self.graph_mgr.nodes.get(nid)
                if node and node.id not in ents:  # New discovered relational context
                    n_vec = node.embedding if node.embedding is not None else q_unit
                    content = f"Related Entity: [{node.type}] {node.name}"
                    candidates.append(RetrievedMemoryItem(
                        id=f"kg_{node.id}",
                        subsystem="M4_GRAPH",
                        title=node.name,
                        content=content,
                        score=float(0.40 * ppr_val + 0.30 * node.importance),
                        vector=n_vec,
                        token_cost=len(content.split()) * 2,
                    ))

        # 3. M2 Episodic Memories (HotIndex + ColdArchive SQLite/FTS5 fallback)
        seen_ids: Set[str] = set()
        seen_contents: Set[str] = set()
        ep_matches = self.episodic_mgr.search_similar(query_vector=q_unit, top_k=20, now=curr_time)
        for ep_rec, _ep_score in ep_matches:
            retention = ep_rec.current_retention(now=curr_time)
            cos = float(np.dot(q_unit, ep_rec.vector))
            unified_score = (0.35 * cos) + (0.15 * retention) + (0.20 * ep_rec.importance)
            content = f"[{ep_rec.source}] {ep_rec.actor}: {ep_rec.content}"
            seen_ids.add(str(ep_rec.id))
            seen_contents.add(str(ep_rec.content).strip())
            candidates.append(RetrievedMemoryItem(
                id=ep_rec.id,
                subsystem="M2_EPISODIC",
                title=f"{ep_rec.actor} on {ep_rec.source}",
                content=content,
                score=unified_score,
                vector=ep_rec.vector,
                token_cost=len(content.split()) * 2,
            ))

        cold_archive = getattr(self.episodic_mgr, "cold", None)
        if cold_archive is not None and query_text.strip():
            try:
                for row in cold_archive.search(query=query_text, k=10):
                    raw_content = str(row.get("content") or "").strip()
                    ev_id = str(row.get("id") or f"cold_{row.get('rid', '')}")
                    if not raw_content or ev_id in seen_ids or raw_content in seen_contents:
                        continue
                    seen_ids.add(ev_id)
                    seen_contents.add(raw_content)
                    src = str(row.get("source") or "chat")
                    act = str(row.get("actor") or "unknown")
                    imp = float(row.get("importance") or 0.5)
                    rrf_score = float(row.get("score") or 0.0)
                    vec = None
                    try:
                        rid_val = row.get("rid")
                        if rid_val is not None:
                            vec = cold_archive.get_vec(int(rid_val))
                    except Exception:
                        vec = None
                    if vec is None:
                        vec = q_unit
                    content = f"[{src}] {act}: {raw_content}"
                    candidates.append(RetrievedMemoryItem(
                        id=ev_id,
                        subsystem="M2_EPISODIC",
                        title=f"{act} on {src}",
                        content=content,
                        score=max(0.25, min(0.95, (0.35 * float(np.dot(q_unit, vec))) + (0.20 * imp) + (rrf_score * 5.0))),
                        vector=vec,
                        token_cost=len(content.split()) * 2,
                    ))
            except Exception as exc:
                logger.debug("[HybridRetrieval] ColdArchive search fallback note: %s", exc)

        if not candidates:
            return []

        # 4. Maximal Marginal Relevance (MMR) Diversity Reranking
        selected: List[RetrievedMemoryItem] = []
        remaining = list(candidates)
        current_tokens = 0

        # Always pack top semantic facts first
        m3_items = [c for c in remaining if c.subsystem == "M3_SEMANTIC"]
        for m3 in m3_items:
            if current_tokens + m3.token_cost <= budget:
                selected.append(m3)
                current_tokens += m3.token_cost
                remaining.remove(m3)

        # MMR selection loop for remaining candidates
        while remaining and current_tokens < budget:
            best_item: Optional[RetrievedMemoryItem] = None
            best_mmr = -1e9

            for cand in remaining:
                if current_tokens + cand.token_cost > budget:
                    continue

                # Max similarity to already selected items
                max_sim = 0.0
                if selected:
                    for sel in selected:
                        cos_sim = float(np.dot(cand.vector, sel.vector))
                        if cos_sim > max_sim:
                            max_sim = cos_sim

                mmr_val = (self.lambda_mmr * cand.score) - ((1.0 - self.lambda_mmr) * max_sim)
                if mmr_val > best_mmr:
                    best_mmr = mmr_val
                    best_item = cand

            if best_item is None:
                break

            selected.append(best_item)
            current_tokens += best_item.token_cost
            remaining.remove(best_item)

            # Reconsolidate episodic memories when selected into working prompt
            if best_item.subsystem == "M2_EPISODIC":
                self.episodic_mgr.reconsolidate(best_item.id, now=curr_time)

        return selected

    def format_prompt_context(self, items: List[RetrievedMemoryItem]) -> str:
        """Formats retrieved items into structured LLM context blocks."""
        if not items:
            return "No previous memory context found."

        lines = ["### 🧠 A.Y.U. Retrieved Associative Memory:"]
        for it in items:
            lines.append(f"- ({it.subsystem}) {it.content}")

        return "\n".join(lines)

