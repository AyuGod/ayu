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

    @staticmethod
    def _mood_profile(sit: SituationSnapshot) -> tuple[float, float, bool]:
        """
        Compute dynamic timing/gating from live user mood:
        returns `(gap_multiplier, dmn_min_score, allow_dmn)`.
        """
        mood = str(getattr(sit, "mood_label", "calm") or "calm").strip().lower()
        frustration = float(getattr(sit, "frustration_score", 0.0) or 0.0)
        has_err = bool((getattr(sit, "active_error_signature", "") or "").strip())

        if mood in ("frustrated", "stressed", "exhausted") or frustration >= 0.55:
            # Never interrupt with random associative callbacks when tense/tired;
            # keep concrete error-help nudges responsive while backing off general curiosity.
            return (1.0 if has_err else 2.0), 0.90, False
        if mood == "focused":
            return 1.5, 0.82, True
        if mood == "upbeat":
            return 0.6, 0.68, True
        return 1.0, 0.72, True

    def poll(self, sit: SituationSnapshot, now: float | None = None) -> list[ProactiveEvent]:
        curr = float(time.time() if now is None else now)
        events: list[ProactiveEvent] = []

        if sit.veto_class != "NONE" or sit.screen.is_sensitive:
            return events
        if sit.flow_state not in (UserFlowState.IDLE_PRESENT, UserFlowState.TASK_BREAKPOINT, UserFlowState.ACTIVE_TASK):
            return events

        # 1. Information-Gap Curiosity on prolonged non-sensitive dwell
        ctx_tier = str(getattr(sit.screen, "context_tier", "fallback") or "fallback").lower()
        if ctx_tier == "silent":
            return events
        ui_preview = " ".join(str(getattr(sit.screen, "ui_context_preview", "") or "").split())[:90]
        ctx_conf = float(getattr(sit.screen, "context_confidence", 0.0) or 0.0)
        timeline_summary = str(getattr(sit, "recent_event_summary", "") or "")[:240]

        gap_mult, dmn_min_score, allow_dmn = self._mood_profile(sit)
        eff_curiosity_gap = self.min_curiosity_gap_s * gap_mult
        eff_dmn_gap = self.min_dmn_gap_s * gap_mult
        mood_label = str(getattr(sit, "mood_label", "calm") or "calm").strip().lower()

        doc = (sit.screen.active_document or sit.screen.window_title or "").strip()
        proc = (sit.screen.process_name or "").strip()
        # Ignore A.Y.U.'s own console/runner windows so curiosity never asks about itself.
        _self_haystack = f"{doc} {sit.screen.window_title or ''} {ui_preview}".lower()
        _is_self_window = any(
            marker in _self_haystack
            for marker in ("ayu-holo-orb", "run_dts.py", "ayu dashboard", "ayu globe")
        )
        topic_key = f"{proc}:{doc[:60]}".lower().strip(":")
        if (
            doc
            and not _is_self_window
            and sit.dwell_s >= 120.0
            and (curr - self._last_curiosity_ts) >= eff_curiosity_gap
            and (curr - self._seen_topics.get(topic_key, 0.0)) >= 3600.0
        ):
            familiarity = self._estimate_familiarity(ui_preview or doc)
            novelty = 1.0 - familiarity
            dwell_factor = min(1.0, sit.dwell_s / max(30.0, self.tau_dwell_s))
            c_score = novelty * dwell_factor * float(sit.r_effective)
            if c_score >= 0.42:
                self._last_curiosity_ts = curr
                self._seen_topics[topic_key] = curr
                short_doc = doc[:48]
                err_sig = (getattr(sit, "active_error_signature", "") or "").strip()
                if err_sig:
                    msg = f"Still hitting '{err_sig}' in '{short_doc}' — want me to look into it, or are you already on it?"
                elif ctx_tier == "specific" and ui_preview:
                    msg = f"Looks like you've been deep in '{short_doc}' ({ui_preview}) — want a second pair of eyes on it?"
                elif ctx_tier == "soft" and ui_preview:
                    msg = f"Spending a bit of time in '{short_doc}' — exploring something new or chasing a tricky detail?"
                else:
                    msg = f"You've been deep in '{short_doc}' for a bit — exploring something new or chasing a tricky edge case?"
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
                        metadata={
                            "curiosity_score": round(c_score, 3),
                            "dwell_s": round(sit.dwell_s, 1),
                            "context_tier": ctx_tier,
                            "context_confidence": round(ctx_conf, 3),
                            "ui_context_preview": ui_preview,
                            "activity_timeline": timeline_summary,
                            "mood_label": mood_label,
                            "mood_gap_multiplier": round(gap_mult, 2),
                        },
                        created_at=curr,
                    )
                )

        # 2. Default-Mode Network (DMN) Associative Drift during quiet openings
        if (
            allow_dmn
            and self._cog is not None
            and sit.flow_state in (UserFlowState.IDLE_PRESENT, UserFlowState.TASK_BREAKPOINT)
            and (curr - self._last_dmn_ts) >= eff_dmn_gap
            and doc
        ):
            recall_ev = self._dmn_associative_recall(doc, sit, curr, min_score=dmn_min_score)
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

    def _dmn_associative_recall(
        self,
        query_text: str,
        sit: SituationSnapshot,
        curr: float,
        *,
        min_score: float = 0.72,
    ) -> ProactiveEvent | None:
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
            if score < min_score or not content:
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
