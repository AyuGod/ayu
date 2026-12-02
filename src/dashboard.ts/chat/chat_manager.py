"""
src/dashboard/chat/chat_manager.py
═══════════════════════════════════════════════════════════════════════════════
A.Y.U. Neural Chat Panel Backend Coordinator.
Coordinates speech & text transcription, centered tool invocation tracking,
and integration with the DoubtClarifier experiential learning engine.
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import logging
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger("AYU.Dashboard.Chat")


class DashboardChatManager:
    """Manages chat state, tool history, and doubt disambiguation bridging."""

    def __init__(self, emit_sink: Optional[Callable[[str, Dict[str, Any]], None]] = None):
        self._sink = emit_sink or (lambda evt, data: None)
        self._history: List[Dict[str, Any]] = []

    def set_sink(self, sink: Callable[[str, Dict[str, Any]], None]) -> None:
        self._sink = sink

    def record_message(self, speaker: str, text: str, is_final: bool = True) -> Dict[str, Any]:
        """Records a user or AI transcript utterance."""
        item = {
            "type": "message",
            "speaker": speaker.lower(),
            "text": text,
            "timestamp": time.time(),
            "final": is_final,
        }
        self._history.append(item)
        self._sink("transcript", item)
        return item

    def record_tool_call(
        self,
        name: str,
        phase: str = "running",
        args: Optional[str] = None,
        elapsed: Optional[str] = None,
        result: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Emits a centered inline tool execution event."""
        payload = {
            "type": "tool_event",
            "tool": name,
            "phase": phase,
            "args": args or "",
            "elapsed": elapsed or "",
            "result": result or "",
            "timestamp": time.time(),
        }
        self._sink("tool_event", payload)
        return payload

    def trigger_doubt_clarification(
        self,
        question: str,
        original_target: str = "",
        suggested_target: str = "",
        candidates: Optional[List[Tuple[str, float]]] = None,
        entity_type: str = "DIRECTORY",
        doubt_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Emits an AI questioning doubt event for the chat panel."""
        d_id = doubt_id or f"doubt_{int(time.time() * 1000)}"
        payload = {
            "id": d_id,
            "question": question,
            "original_target": original_target,
            "suggested_target": suggested_target,
            "candidates": candidates or [],
            "entity_type": entity_type,
            "timestamp": time.time(),
        }
        self._sink("doubt_clarify", payload)
        return payload

    def resolve_doubt(
        self,
        raw_alias: str,
        confirmed_target: str,
        entity_type: str = "DIRECTORY",
    ) -> str:
        """Vaccinates user's clarification answer into learning.db permanently."""
        try:
            from helpers.ai.learning import LearningEngine
            le = LearningEngine.get_instance()
            res = le.resolve_doubt(
                raw_alias=raw_alias,
                confirmed_target=confirmed_target,
                entity_type=entity_type,
            )
            logger.info(
                "[DashboardChat] Successfully resolved and vaccinated doubt '%s' -> '%s' (type=%s)",
                raw_alias,
                confirmed_target,
                entity_type,
            )
            return res
        except Exception as e:
            logger.warning("[DashboardChat] Could not record resolved doubt into learning engine: %s", e)
            return confirmed_target

