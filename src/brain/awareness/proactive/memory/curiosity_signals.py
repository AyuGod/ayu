"""
src/brain/awareness/proactive/memory/curiosity_signals.py
═══════════════════════════════════════════════════════════════════════════════
Epistemic Curiosity & Default-Mode Associative Drift Signal Producer.
Activates `CareStance.CURIOUS_COMPANION` with two zero-LLM mechanisms:
  1. Information-Gap Curiosity:
     C_t = Novelty(w_t) * min(1, Dwell(w_t)/tau) * (1 - Familiarity(K_f, w_t)) * Receptivity_t
  2. Default-Mode Network (DMN) Associative Drift:
     Poisson-gated background recall during quiet co-presence (`IDLE_PRESENT` /
     `TASK_BREAKPOINT`) querying `HybridAssociativeRetriever` filtered by `ExposureTracker`.
"""

from __future__ import annotations

import math
import time
from typing import Any

from brain.awareness.proactive.contracts import (
    ModalityTier,
    ProactiveEvent,
    ProactivePOV,
    SituationSnapshot,
    UserFlowState,
    resolve_max_tier,
)


class CuriositySignalProducer:
    """Generates low-friction, human-like curiosity & associative callback nudges."""

    def __init__(
        self,
        cognitive_adapter: Any | None = None,
        *,
        tau_dwell_s: float = 180.0,
        min_curiosity_gap_s: float = 900.0,
        min_dmn_gap_s: float = 420.0,
    ) -> None:
        self._cog = cognitive_adapter
        self.tau_dwell_s = float(tau_dwell_s)
        self.min_curiosity_gap_s = float(min_curiosity_gap_s)
        self.min_dmn_gap_s = float(min_dmn_gap_s)
        self._last_curiosity_ts: float = 0.0
        self._last_dmn_ts: float = 0.0
        self._seen_topics: dict[str, float] = {}

    def bind_cognitive(self, cognitive_adapter: Any) -> None:
        self._cog = cognitive_adapter

    def poll(self, sit: SituationSnapshot, now: float | None = None) -> list[ProactiveEvent]:
        curr = float(time.time() if now is None else now)
        events: list[ProactiveEvent] = []

        if sit.veto_class != "NONE" or sit.screen.is_sensitive:
            return events
        if sit.flow_state not in (UserFlowState.IDLE_PRESENT, UserFlowState.TASK_BREAKPOINT, UserFlowState.ACTIVE_TASK):
            return events

        # 1. Information-Gap Curiosity on prolonged non-sensitive dwell
        doc = (sit.screen.active_document or sit.screen.window_title or "").strip()
        proc = (sit.screen.process_name or "").strip()
        topic_key = f"{proc}:{doc[:60]}".lower().strip(":")
        if (
            doc
            and sit.dwell_s >= 120.0
            and (curr - self._last_curiosity_ts) >= self.min_curiosity_gap_s
            and (curr - self._seen_topics.get(topic_key, 0.0)) >= 3600.0
        ):
            familiarity = self._estimate_familiarity(doc)
            novelty = 1.0 - familiarity
            dwell_factor = min(1.0, sit.dwell_s / max(30.0, self.tau_dwell_s))
            c_score = novelty * dwell_factor * float(sit.r_effective)
            if c_score >= 0.42:
                self._last_curiosity_ts = curr
                self._seen_topics[topic_key] = curr
                short_doc = doc[:48]
                err_sig = (getattr(sit, "active_error_signature", "") or "").strip()
                msg = (
                    f"Still hitting '{err_sig}' in '{short_doc}' — want me to look into it, or are you already on it?"
                    if err_sig
                    else f"You've been deep in '{short_doc}' for a bit — exploring something new or chasing a tricky edge case?"
                )
                events.append(
                    ProactiveEvent(
                        pov=ProactivePOV.MEMORY,
                        event_type="CURIOSITY_INFO_GAP",
                        title=f"Curious about {short_doc}",
                        message=msg,
                        severity=0.35,
                        urgency=0.25,
                        confidence=min(0.88, 0.50 + c_score * 0.4),
                        dedup_key=f"curiosity:gap:{topic_key[:40]}",
                        topic="curiosity",
                        ttl_s=600.0,
                        requires_breakpoint=True,
                        min_tier=ModalityTier.HUD_WHISPER,
                        max_tier=resolve_max_tier("speak_curiosity_nudge", ModalityTier.SOFT_VOICE_NUDGE),
                        metadata={"curiosity_score": round(c_score, 3), "dwell_s": round(sit.dwell_s, 1)},
                        created_at=curr,
                    )
                )

        # 2. Default-Mode Network (DMN) Associative Drift during quiet openings
        if (
            self._cog is not None
            and sit.flow_state in (UserFlowState.IDLE_PRESENT, UserFlowState.TASK_BREAKPOINT)
            and (curr - self._last_dmn_ts) >= self.min_dmn_gap_s
            and doc
        ):
            recall_ev = self._dmn_associative_recall(doc, sit, curr)
            if recall_ev is not None:
                self._last_dmn_ts = curr
                events.append(recall_ev)

        return events

    def _estimate_familiarity(self, topic: str) -> float:
        if self._cog is None:
            return 0.25
        try:
            tom = getattr(getattr(self._cog, "engine", None), "tom", None)
            if tom is not None and hasattr(tom, "knowledge_prob"):
                return float(tom.knowledge_prob(topic))
        except Exception:
            pass
        return 0.25

    def _dmn_associative_recall(self, query_text: str, sit: SituationSnapshot, curr: float) -> ProactiveEvent | None:
        try:
            eng = getattr(self._cog, "engine", None)
            retriever = getattr(eng, "retriever", None)
            if retriever is None or not hasattr(retriever, "retrieve"):
                return None
            hits = retriever.retrieve(query_text, top_k=3)
            if not hits:
                return None
            top = hits[0]
            score = float(getattr(top, "score", 0.0) or 0.0)
            content = str(getattr(top, "content", "") or "").strip()
            item_id = str(getattr(top, "id", content[:32]))
            if score < 0.72 or not content:
                return None
            if (curr - self._seen_topics.get(f"dmn:{item_id}", 0.0)) < 7200.0:
                return None
            self._seen_topics[f"dmn:{item_id}"] = curr
            return ProactiveEvent(
                pov=ProactivePOV.MEMORY,
                event_type="DMN_ASSOCIATIVE_CALLBACK",
                title="Quick memory callback",
                message=f"Random thought — this reminds me of earlier: {content[:110]}",
                severity=0.32,
                urgency=0.22,
                confidence=min(0.85, score),
                dedup_key=f"dmn:recall:{item_id[:32]}",
                topic="associative_drift",
                ttl_s=480.0,
                requires_breakpoint=True,
                min_tier=ModalityTier.HUD_WHISPER,
                max_tier=ModalityTier.SOFT_VOICE_NUDGE,
                metadata={"retrieval_score": round(score, 3), "phone_app": sit.phone_app},
                created_at=curr,
            )
        except Exception:
            return None
