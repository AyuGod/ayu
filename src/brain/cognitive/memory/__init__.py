"""
A.Y.U. Cognitive Engine v4.1 — Cognitive Memory Subsystems
═════════════════════════════════════════════════════════
Subsystem Architecture:
  - ColdArchive: Append-only relational archive with explicit deduplication, RRF hybrid search (BM25 + INT8), and cascading erasure rules.
  - HotIndex: In-memory working cache (max 5000) with spacing-effect reinforcement and nightly cold eviction.
  - CommitmentLedger: Split-state clause-level promise & delegation tracker with durable journal.
  - ExposureTracker: Watermark-based Theory of Mind tracking with seen-through bounds and dwell curves.
  - SessionBaseline: Hierarchical shrinkage Poisson baseline for user interaction sessions.
"""

from brain.cognitive.memory.commitment_engine import (
    CommitmentLedger,
    DurableJournal,
    SplitStateCommitmentEngine,
)
from brain.cognitive.memory.episodic import (
    ColdArchive,
    EpisodicMemoryManager,
    EpisodicRecord,
    HotIndex,
)
from brain.cognitive.memory.epistemic_graph import EpistemicKnowledgeGraph, KGEdge, KGNode
from brain.cognitive.memory.focus import WorkingFocusManager, WorkingMemoryItem
from brain.cognitive.memory.hybrid_retrieval import HybridAssociativeRetriever, RetrievedMemoryItem
from brain.cognitive.memory.person_context import PersonAnomaly, PersonContextTracker
from brain.cognitive.memory.prospective import Intention, ProspectiveMemoryManager
from brain.cognitive.memory.schema import init_database
from brain.cognitive.memory.semantic import SemanticFact, SemanticMemoryManager
from brain.cognitive.memory.session_baseline import SessionBaseline
from brain.cognitive.memory.tom import EpistemicState, ExposureTracker, TheoryOfMindModel

__all__ = [
    "init_database",
    "WorkingFocusManager",
    "WorkingMemoryItem",
    "EpisodicMemoryManager",
    "EpisodicRecord",
    "ColdArchive",
    "HotIndex",
    "SemanticMemoryManager",
    "SemanticFact",
    "EpistemicKnowledgeGraph",
    "KGNode",
    "KGEdge",
    "ProspectiveMemoryManager",
    "Intention",
    "TheoryOfMindModel",
    "EpistemicState",
    "ExposureTracker",
    "HybridAssociativeRetriever",
    "RetrievedMemoryItem",
    "CommitmentLedger",
    "SplitStateCommitmentEngine",
    "DurableJournal",
    "SessionBaseline",
    "PersonContextTracker",
    "PersonAnomaly",
]
