"""
A.Y.U. Bounded Subagent Spawner & Delegation Lifecycle (subagent_spawner.py)
════════════════════════════════════════════════════════════════════════════
Allows `DevAgent` to spawn scoped child `DevAgent` instances via `delegate_subtask`:
1. Enforces bounded `max_turns`, `max_wall_seconds`, and `depth` limits.
2. Supports `read_only` mode (restricts mutating tools for research subtasks).
3. Propagates parent `request_interrupt()` to all active child agents.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger("AYU.Agent.SubagentSpawner")

MAX_DELEGATION_DEPTH = 2
from helpers.agent.core.profiles import RESEARCH_TOOLS as _READ_ONLY_ALLOWED_TOOLS

DELEGATE_SUBTASK_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "delegate_subtask",
        "description": (
            "Delegate a self-contained subtask to a bounded child DevAgent. "
            "Set read_only=true for codebase research/audits."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "goal": {"type": "string", "description": "Clear, self-contained objective for the child agent."},
                "max_turns": {"type": "integer", "description": "Max turns for child (default 6, max 12)."},
                "read_only": {"type": "boolean", "description": "If true, child only gets read/search tools."},
            },
            "required": ["goal"],
        },
    },
}


@dataclass(frozen=True)
class SubtaskRequest:
    goal: str
    max_turns: int = 6
    read_only: bool = False
    max_wall_seconds: float | None = 90.0


@dataclass(frozen=True)
class SubtaskOutcome:
    success: bool
    turns: int
    summary: str


class AyuSubagentSpawner:
    """Manages child `DevAgent` creation, depth caps, and parent interrupt propagation."""

    def __init__(
        self,
        *,
        workspace_root: Path,
        depth: int = 0,
        preferred_provider: str | None = None,
        preferred_model: str | None = None,
        agent_factory: Callable[..., Any] | None = None,
        task_board: Any | None = None,
    ) -> None:
        self.workspace_root = Path(workspace_root)
        self.depth = int(depth)
        self.preferred_provider = preferred_provider
        self.preferred_model = preferred_model
        self._agent_factory = agent_factory
        self.task_board = task_board
        self._active_children: list[Any] = []

    def interrupt_all(self) -> None:
        for child in list(self._active_children):
            try:
                child.request_interrupt()
            except Exception:
                pass

    async def spawn(self, req: SubtaskRequest) -> dict[str, Any]:
        if self.depth >= MAX_DELEGATION_DEPTH:
            return {
                "success": False,
                "output": f"[delegate_subtask] Delegation depth limit ({MAX_DELEGATION_DEPTH}) reached; execute directly.",
            }
        goal = (req.goal or "").strip()
        if not goal:
            return {"success": False, "output": "[delegate_subtask] 'goal' must be non-empty."}

        turns = max(1, min(12, int(req.max_turns)))
        if self._agent_factory is not None:
            child = self._agent_factory(
                workspace_root=self.workspace_root,
                max_turns=turns,
                preferred_provider=self.preferred_provider,
                preferred_model=self.preferred_model,
                delegation_depth=self.depth + 1,
                max_wall_seconds=req.max_wall_seconds,
                task_board=self.task_board,
            )
        else:
            from helpers.agent.core.autonomous_runner import DevAgent

            child = DevAgent(
                workspace_root=self.workspace_root,
                max_turns=turns,
                preferred_provider=self.preferred_provider,
                preferred_model=self.preferred_model,
                include_mcp=False,
                deferred_tools=False,
                verify_on_stop=not req.read_only,
                delegation_depth=self.depth + 1,
                max_wall_seconds=req.max_wall_seconds,
                task_board=self.task_board,
            )

        if req.read_only and hasattr(child, "tools") and isinstance(child.tools, list):
            child.tools = [
                t
                for t in child.tools
                if ((t.get("function") or {}).get("name") or t.get("name")) in _READ_ONLY_ALLOWED_TOOLS
            ]
            if hasattr(child, "valid_tool_names"):
                child.valid_tool_names = set(_READ_ONLY_ALLOWED_TOOLS)

        self._active_children.append(child)
        try:
            res = await child.run(goal)
            outcome = SubtaskOutcome(
                success=bool(res.get("success")),
                turns=int(res.get("turns") or 0),
                summary=str(res.get("summary") or ""),
            )
            status = "SUCCEEDED" if outcome.success else "FAILED"
            return {
                "success": outcome.success,
                "output": f"[Subagent {status} in {outcome.turns} turns]\n{outcome.summary}",
            }
        except Exception as exc:
            logger.warning("[SubagentSpawner] Child run failed: %s", exc)
            return {"success": False, "output": f"[Subagent ERROR] {exc}"}
        finally:
            if child in self._active_children:
                self._active_children.remove(child)


__all__ = [
    "AyuSubagentSpawner",
    "DELEGATE_SUBTASK_SCHEMA",
    "MAX_DELEGATION_DEPTH",
    "SubtaskOutcome",
    "SubtaskRequest",
]

