"""
A.Y.U. Cognitive Engine v4.0 — Split-State Resolution & Commitment Integration (FIX-02)
══════════════════════════════════════════════════════════════════════════════════════
Implements the v4.0 "Knowing It Is Handled" principle with 4-state intent routing:
1. True Completion ("done", "sent") -> Resolves situation and marks linked commitment completed.
2. Deferred Promise ("I'll send it tomorrow") -> Spawns Pinned Self-Commitment with due date,
   calms accumulator, and silences immediate nagging without erasing the reminder.
3. Delegated Action ("Can you send the figures by 4 PM?") -> Spawns WAITING_ON_OTHER SLA timer.
4. Partial Ack ("ok", "looking") -> Dampens accumulator while keeping situation open.
"""

from __future__ import annotations

import logging
import time
from typing import Callable, List, Optional, Set

from brain.cognitive.attention.situations import Situation, SituationTracker
from brain.cognitive.memory.commitment_engine import (
    CommitmentRecord,
    SplitStateCommitmentEngine,
)

logger = logging.getLogger("AYU.Cognitive.Resolution")


class ResolutionEngine:
    """
    Monitors outgoing user activity to actively resolve situational threads
    or spawn tracked prospective commitments without destructive forgetting.
    """

    def __init__(
        self,
        tracker: SituationTracker,
        commitment_engine: Optional[SplitStateCommitmentEngine] = None,
    ):
        self.tracker = tracker
        self.commitment_engine = commitment_engine or SplitStateCommitmentEngine()
        self._resolution_callbacks: List[Callable[[Situation, str], None]] = []

    def on_resolution(self, callback: Callable[[Situation, str], None]):
        """Register a callback invoked when a situation is resolved."""
        self._resolution_callbacks.append(callback)

    def process_outgoing_action(
        self,
        action_type: str,            # "chat_reply" | "task_complete" | "file_save"
        channel_id: str = "",
        recipient: str = "",
        content: str = "",
        entities: Optional[Set[str]] = None,
        now: Optional[float] = None,
        has_attachment: bool = False,
    ) -> List[str]:
        """
        Inspects an outgoing action by the operator, classifies 4-state intent,
        resolves truly completed situations, and creates commitments for deferred tasks.
        Returns list of resolved situation IDs.
        """
        current_time = now if now is not None else time.time()
        resolved_ids: List[str] = []
        action_entities = set(entities) if entities else set()
        if recipient:
            action_entities.add(recipient.lower().strip())

        for sit in self.tracker.get_open_situations():
            is_match = False
            reason = ""

            # Condition 1: Same chat thread / channel
            if channel_id and sit.thread_id and channel_id == sit.thread_id:
                is_match = True
                reason = f"Operator replied in thread {channel_id}"

            # Condition 2: Entity intersection (e.g. operator messaged Rahul)
            elif action_entities and (action_entities & sit.entities):
                overlap = action_entities & sit.entities
                is_match = True
                reason = f"Operator acted on shared entities: {overlap}"

            if is_match:
                # Direct non-text actions (e.g. task checkbox, file save) are treated as done
                if action_type in ("task_complete", "file_save") or not content:
                    outcome = "RESOLVED_DONE"
                    sit.resolve(now=current_time)
                else:
                    outcome, _ = self.commitment_engine.process_outgoing_action(
                        sit=sit,
                        reply_text=content,
                        counterparty=recipient,
                        now=current_time,
                        has_attachment=has_attachment,
                    )

                if outcome == "RESOLVED_DONE":
                    logger.info("[ResolutionEngine] Auto-resolving situation '%s' (%s): %s",
                                sit.title, sit.id[:8], reason)
                    sit.resolve(now=current_time)
                    resolved_ids.append(sit.id)
                    for cb in self._resolution_callbacks:
                        try:
                            cb(sit, reason)
                        except Exception as e:
                            logger.debug("[ResolutionEngine] Callback error: %s", e)
                elif outcome == "ACKNOWLEDGED_DEFERRED":
                    logger.info("[ResolutionEngine] Situation '%s' deferred by user reply; spawned pinned commitment.",
                                sit.title)
                elif outcome == "DELEGATED_WAITING":
                    logger.info("[ResolutionEngine] Situation '%s' delegated by user reply; spawned waiting SLA.",
                                sit.title)

        return resolved_ids

    def get_open_commitments(self) -> List[CommitmentRecord]:
        """Returns all open or snoozed commitments."""
        return self.commitment_engine.get_open_commitments()
