"""
src/brain/awareness/proactive/memory/cognitive_signals.py
═══════════════════════════════════════════════════════════════════════════════
Memory & Associative Curiosity POV Signal Producer.
  1. Bridges CognitiveAdapter commitment SLAs (overdue/imminent promises).
  2. Performs lightweight associative recall when the operator opens a new active
     document or project context ("By the way, last time you worked on X...").
"""

from __future__ import annotations

import os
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


def _resolve_counterparty_name(cog: Any, raw_counterparty: str) -> str:
    """Resolve raw numeric WhatsApp JID/@lid IDs to a human name via AddressBook, or 'a contact'."""
    cp = str(raw_counterparty or "").strip()
    if not cp:
        return ""
    stripped = cp.split("@")[0].strip()
    book = getattr(getattr(cog, "engine", None), "book", None)
    if book is not None:
        for cand in (cp, stripped, f"{stripped}@lid", f"{stripped}@s.whatsapp.net"):
            try:
                rec = book.lookup(cand) if hasattr(book, "lookup") else None
                name = getattr(rec, "name", None) or getattr(rec, "display_name", None)
                if name and not str(name).strip().isdigit():
                    return str(name).strip()
            except Exception:
                pass
    if stripped.isdigit() or cp.endswith(("@lid", "@s.whatsapp.net", "@c.us")):
        return "a contact"
    return cp


class MemoryCognitiveSignals:
    """Surfaces commitment SLAs and associative task-triggered memory nudges."""

    def __init__(self, cognitive_adapter: Any | None = None) -> None:
        self._cog = cognitive_adapter
        self._last_doc_checked: str = ""
        self._last_assoc_ts: float = 0.0
        self._last_hawkes_ts: float = 0.0
        self._seen_absences: set[str] = set()

    def bind_cognitive(self, cognitive_adapter: Any) -> None:
        self._cog = cognitive_adapter

    def poll(self, sit: SituationSnapshot, now: float | None = None) -> list[ProactiveEvent]:
        curr = time.time() if now is None else now
        events: list[ProactiveEvent] = []
        if self._cog is None:
            return events

        # 1. Commitment & Expectation SLA alerts
        try:
            overdue = self._cog.expectation_monitor.check_overdue_expectations(now=curr)
            c_items = getattr(getattr(self._cog.expectation_monitor, "commitment_engine", None), "items", {}) or {}
            for alert in overdue[:3]:
                raw_cp = str(alert.counterparty or "").strip()
                display_cp = _resolve_counterparty_name(self._cog, raw_cp)
                c_obj = c_items.get(alert.commitment_id) if isinstance(c_items, dict) else None
                due_conf = float(
                    getattr(c_obj, "due_conf", getattr(alert, "due_conf", 0.5))
                    if c_obj is not None
                    else getattr(alert, "due_conf", 0.5)
                )
                is_unresolved_numeric = (
                    display_cp == "a contact"
                    or raw_cp.split("@")[0].strip().isdigit()
                )
                if is_unresolved_numeric and due_conf < 0.70:
                    continue
                is_low_conf = due_conf < 0.70
                msg = str(alert.title or "")
                if raw_cp and display_cp and raw_cp != display_cp:
                    msg = msg.replace(raw_cp, display_cp)
                events.append(
                    ProactiveEvent(
                        pov=ProactivePOV.MEMORY,
                        event_type="COMMITMENT_OVERDUE" if alert.is_overdue else "COMMITMENT_DUE_SOON",
                        title=f"Promise for {display_cp}" if display_cp else "Open commitment",
                        message=msg,
                        severity=0.78 if alert.is_overdue else 0.62,
                        urgency=0.82 if alert.is_overdue else 0.65,
                        confidence=0.92,
                        dedup_key=f"mem:sla:{alert.commitment_id}",
                        topic="commitments",
                        ttl_s=1800.0,
                        requires_breakpoint=(not alert.is_overdue) or is_low_conf,
                        min_tier=ModalityTier.HUD_WHISPER,
                        max_tier=ModalityTier.SOFT_VOICE_NUDGE,
                        metadata={
                            "commitment_id": alert.commitment_id,
                            "counterparty": alert.counterparty,
                            "slack_hours": alert.slack_hours,
                            "is_overdue": alert.is_overdue,
                            "due_conf": due_conf,
                        },
                        created_at=curr,
                    )
                )
        except Exception:
            pass

        # 2. Associative Task Recall when user switches to a meaningful document (never on SENSITIVE screens)
        doc = (sit.screen.active_document or "").strip()
        if (
            doc
            and not sit.screen.is_sensitive
            and doc != self._last_doc_checked
            and (curr - self._last_assoc_ts) > 600.0
            and sit.flow_state not in (UserFlowState.HARD_VETO, UserFlowState.AWAY)
        ):
            self._last_doc_checked = doc
            base_name = os.path.basename(doc)
            if len(base_name) >= 4:
                try:
                    q_vec = self._cog.embedder.embed(base_name, mode="query")
                    items = self._cog.retriever.retrieve_context(
                        query_text=base_name,
                        query_vector=q_vec,
                        token_budget=260,
                        now=curr,
                    )
                    def _is_test_artifact(item: Any) -> bool:
                        blob = " ".join([
                            str(getattr(item, "content", "") or ""),
                            str(getattr(item, "source", "") or ""),
                            str(getattr(item, "actor", "") or ""),
                            str(getattr(item, "metadata", "") or ""),
                        ]).lower()
                        return "testuser" in blob or "test_ingress" in blob

                    top = next(
                        (it for it in items if float(it.score) >= 0.80 and not _is_test_artifact(it)),
                        None,
                    )
                    if top is not None:
                        self._last_assoc_ts = curr
                        events.append(
                            ProactiveEvent(
                                pov=ProactivePOV.MEMORY,
                                event_type="ASSOCIATIVE_TASK_RECALL",
                                title=f"Context on {base_name}",
                                message=f"Related note from earlier: {top.content[:180]}",
                                severity=0.45,
                                urgency=0.35,
                                confidence=min(1.0, float(top.score)),
                                dedup_key=f"mem:assoc:{base_name.lower()}",
                                topic=f"assoc:{base_name.lower()}",
                                ttl_s=900.0,
                                requires_breakpoint=True,
                                min_tier=ModalityTier.ORB_AURA_PULSE,
                                max_tier=resolve_max_tier("speak_memory_associations", ModalityTier.HUD_WHISPER),
                                metadata={"doc": base_name, "score": float(top.score)},
                                created_at=curr,
                            )
                        )
                except Exception:
                    pass

        # 3. Diurnal Hawkes Unusual Silence Detection (every 15 min)
        if (curr - self._last_hawkes_ts) >= 900.0 and hasattr(self._cog, "get_anomalous_absences"):
            self._last_hawkes_ts = curr
            try:
                absences = self._cog.get_anomalous_absences(now=curr) or []
                for contact_id, p_val in absences[:2]:
                    cid = str(contact_id or "").strip()
                    if not cid or cid in self._seen_absences:
                        continue
                    self._seen_absences.add(cid)
                    events.append(
                        ProactiveEvent(
                            pov=ProactivePOV.MEMORY,
                            event_type="UNUSUAL_SILENCE_DETECTED",
                            title=f"Unusual silence from {cid}",
                            message=f"Haven't heard from {cid} in longer than their usual rhythm (p={p_val:.3f}).",
                            severity=0.52,
                            urgency=0.45,
                            confidence=max(0.60, min(0.95, 1.0 - float(p_val))),
                            dedup_key=f"mem:hawkes:{cid.lower()}",
                            topic=f"hawkes:{cid.lower()}",
                            ttl_s=3600.0,
                            requires_breakpoint=True,
                            min_tier=ModalityTier.HUD_WHISPER,
                            max_tier=ModalityTier.SOFT_VOICE_NUDGE,
                            metadata={"contact": cid, "p_value": float(p_val)},
                            created_at=curr,
                        )
                    )
            except Exception:
                pass

        return events


__all__ = ["MemoryCognitiveSignals"]
