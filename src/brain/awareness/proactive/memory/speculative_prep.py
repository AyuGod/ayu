"""
src/brain/awareness/proactive/memory/speculative_prep.py
═══════════════════════════════════════════════════════════════════════════════
Anticipatory L0/L1 Speculative Prep Engine ("I've already taken the liberty...").
While the user is AWAY or in a call/hold, silently aggregates unread messages,
recent PersonContext contradictions, and overdue commitments into a ready-to-act
brief + draft reply (strictly L0/L1 read-only; never auto-sends without ActionGate).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from brain.awareness.proactive.contracts import (
    ModalityTier,
    ProactiveEvent,
    ProactivePOV,
    SituationSnapshot,
    UserFlowState,
)


@dataclass
class SpeculativeBrief:
    """Pre-computed L0/L1 context brief & optional draft reply."""

    summary: str
    draft_reply: str = ""
    target_person: str = ""
    target_platform: str = ""
    item_count: int = 0
    action_level: str = "L1_DRAFT"
    metadata: dict[str, Any] = field(default_factory=dict)


class SpeculativePrepEngine:
    """Prepares concise away/meeting-return briefs without executing L2/L3 actions."""

    def __init__(
        self,
        cognitive_adapter: Any | None = None,
        *,
        min_gap_s: float = 300.0,
    ) -> None:
        self._cog = cognitive_adapter
        self.min_gap_s = float(min_gap_s)
        self._away_since_ts: float | None = None
        self._last_prep_ts: float = 0.0
        self._prepared_sigs: set[str] = set()

    def bind_cognitive(self, cognitive_adapter: Any) -> None:
        self._cog = cognitive_adapter

    def poll(self, sit: SituationSnapshot, now: float | None = None) -> list[ProactiveEvent]:
        curr = float(time.time() if now is None else now)

        if sit.flow_state == UserFlowState.AWAY or sit.in_call or sit.unresponsive_hold:
            if self._away_since_ts is None:
                self._away_since_ts = curr
            return []

        is_return = (
            sit.flow_state == UserFlowState.RETURNED_FROM_AWAY
            or sit.just_returned_from_hold
        )
        if not is_return:
            self._away_since_ts = None
            return []

        if (curr - self._last_prep_ts) < self.min_gap_s:
            self._away_since_ts = None
            return []

        since_ts = self._away_since_ts if self._away_since_ts is not None else (curr - max(60.0, sit.away_duration_s))
        self._away_since_ts = None

        brief = self.prepare_away_brief(since_ts=since_ts, now=curr)
        if brief is None:
            return []

        sig = f"{int(since_ts // 60)}:{brief.target_person}:{brief.item_count}"
        if sig in self._prepared_sigs:
            return []
        self._prepared_sigs.add(sig)
        if len(self._prepared_sigs) > 64:
            self._prepared_sigs.clear()
        self._last_prep_ts = curr

        msg = brief.summary
        if brief.draft_reply:
            msg += f" Drafted reply: \"{brief.draft_reply}\" — want me to send it?"

        return [
            ProactiveEvent(
                pov=ProactivePOV.MEMORY,
                event_type="SPECULATIVE_PREP_READY",
                title="Prepared while you were away",
                message=msg,
                severity=0.52,
                urgency=0.45,
                confidence=0.86,
                dedup_key=f"prep:away:{sig}",
                topic="speculative_prep",
                ttl_s=600.0,
                requires_breakpoint=False,
                min_tier=ModalityTier.HUD_WHISPER,
                max_tier=ModalityTier.SOFT_VOICE_NUDGE,
                metadata={
                    "action_level": brief.action_level,
                    "draft_reply": brief.draft_reply,
                    "target_person": brief.target_person,
                    "target_platform": brief.target_platform,
                    "item_count": brief.item_count,
                },
                created_at=curr,
            )
        ]

    def prepare_away_brief(self, *, since_ts: float, now: float) -> SpeculativeBrief | None:
        """Read-only L0/L1 aggregation of away messages & overdue commitments."""
        if self._cog is None:
            return None

        items: list[str] = []
        top_person = ""
        top_platform = ""
        draft = ""

        # 1. Recent incoming claims while away (from cognitive.db person_claims)
        conn = getattr(self._cog, "conn", None)
        if conn is not None:
            try:
                rows = conn.execute(
                    "SELECT p.display_name, pc.platform, pc.text, pc.claim_type "
                    "FROM person_claims pc JOIN persons p ON p.person_id = pc.person_id "
                    "WHERE pc.direction = 'incoming' AND pc.created_at >= ? "
                    "ORDER BY pc.created_at DESC LIMIT 5",
                    (float(since_ts),),
                ).fetchall()
                for name, plat, text, ctype in rows:
                    s_name = str(name or "Someone")
                    s_plat = str(plat or "chat")
                    s_text = str(text or "").strip()
                    if not top_person:
                        top_person = s_name
                        top_platform = s_plat
                        if ctype == "QUESTION":
                            draft = f"Hey {s_name}, just saw this — checking now and will update you shortly."
                        elif ctype in ("PROMISE", "FACT", "DENIAL"):
                            draft = f"Got it {s_name}, noted — let's sync on this in a bit."
                    items.append(f"{s_name} ({s_plat.title()}): '{s_text[:65]}'")
            except Exception:
                pass

        # 2. Overdue commitments
        try:
            exp_mon = getattr(self._cog, "expectation_monitor", None)
            if exp_mon is not None and hasattr(exp_mon, "check_overdue_expectations"):
                overdue = exp_mon.check_overdue_expectations(now=now)
                if overdue:
                    items.append(f"{len(overdue)} overdue commitment(s) pending")
        except Exception:
            pass

        if not items:
            return None

        summary = (
            f"While you were away, {len(items)} update(s) queued — "
            + "; ".join(items[:2])
            + "."
        )
        return SpeculativeBrief(
            summary=summary,
            draft_reply=draft,
            target_person=top_person,
            target_platform=top_platform,
            item_count=len(items),
            action_level="L1_DRAFT",
        )

