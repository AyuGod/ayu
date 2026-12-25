"""
A.Y.U. Durable Cross-Session Goal Store & Auto-Round Driver (goal_tracker.py)
═════════════════════════════════════════════════════════════════════════════
Decouples long-running objectives from a single `DevAgent.run()` turn budget:
1. `AgentGoalStore`: Persists goals (`active | paused | completed | blocked`) in
   SQLite (`agent_goals` table inside `agent_runs.db` by default).
2. `goal_manage`: Inline tool letting the agent report progress or mark a goal
   completed/blocked/paused across rounds.
3. `GoalRoundDriver`: Executes sequential fresh-context `DevAgent` rounds with
   compact handoff briefs until the goal completes, blocks, pauses, or hits
   `max_rounds`.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.sqlite_safe import open_resilient_sqlite
from helpers.agent.memory.session_journal import DEFAULT_JOURNAL_DB
from helpers.agent.orchestration.task_board import SharedTaskBoard

logger = logging.getLogger("AYU.Agent.GoalTracker")

VALID_GOAL_STATUSES = frozenset({"active", "paused", "completed", "blocked"})

_CREATE_GOALS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS agent_goals (
    goal_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    objective TEXT NOT NULL,
    status TEXT NOT NULL,
    progress_summary TEXT NOT NULL DEFAULT '',
    rounds_completed INTEGER NOT NULL DEFAULT 0,
    max_rounds INTEGER NOT NULL DEFAULT 5,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
)
"""

GOAL_MANAGE_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "goal_manage",
        "description": (
            "Read or update the active multi-round goal "
            "(actions: get, update, pause, complete, block)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["get", "update", "pause", "complete", "block"],
                },
                "progress_summary": {
                    "type": "string",
                    "description": "Concise handoff summary for the next round or final result.",
                },
            },
            "required": ["action"],
        },
    },
}


@dataclass(frozen=True)
class GoalRecord:
    goal_id: str
    title: str
    objective: str
    status: str
    progress_summary: str
    rounds_completed: int
    max_rounds: int
    created_at: float
    updated_at: float


class AgentGoalStore:
    """Resilient SQLite store for durable cross-session goals."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path else DEFAULT_JOURNAL_DB
        self._init_schema()

    def _connect(self):
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        return open_resilient_sqlite(self.db_path)

    def _init_schema(self) -> None:
        conn = self._connect()
        try:
            conn.execute(_CREATE_GOALS_TABLE_SQL)
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def _row_to_record(row: Any) -> GoalRecord:
        return GoalRecord(
            goal_id=str(row[0]),
            title=str(row[1]),
            objective=str(row[2]),
            status=str(row[3]),
            progress_summary=str(row[4] or ""),
            rounds_completed=int(row[5] or 0),
            max_rounds=int(row[6] or 5),
            created_at=float(row[7] or 0.0),
            updated_at=float(row[8] or 0.0),
        )

    def create(
        self,
        objective: str,
        *,
        title: str = "",
        max_rounds: int = 5,
        goal_id: str | None = None,
    ) -> GoalRecord:
        clean_obj = (objective or "").strip()
        if not clean_obj:
            raise ValueError("Goal objective must be non-empty.")
        gid = (goal_id or f"goal_{uuid.uuid4().hex[:12]}").strip()
        clean_title = (title or clean_obj[:80]).strip()
        now = time.time()
        safe_max = max(1, int(max_rounds))
        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT INTO agent_goals (
                    goal_id, title, objective, status, progress_summary,
                    rounds_completed, max_rounds, created_at, updated_at
                )
                VALUES (?, ?, ?, 'active', '', 0, ?, ?, ?)
                """,
                (gid, clean_title, clean_obj, safe_max, now, now),
            )
            conn.commit()
        finally:
            conn.close()
        return GoalRecord(
            goal_id=gid,
            title=clean_title,
            objective=clean_obj,
            status="active",
            progress_summary="",
            rounds_completed=0,
            max_rounds=safe_max,
            created_at=now,
            updated_at=now,
        )

    def get(self, goal_id: str) -> GoalRecord | None:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT goal_id, title, objective, status, progress_summary, "
                "rounds_completed, max_rounds, created_at, updated_at "
                "FROM agent_goals WHERE goal_id = ?",
                (str(goal_id),),
            ).fetchone()
            return self._row_to_record(row) if row is not None else None
        finally:
            conn.close()

    def update(
        self,
        goal_id: str,
        *,
        status: str | None = None,
        progress_summary: str | None = None,
        increment_round: bool = False,
    ) -> GoalRecord | None:
        current = self.get(goal_id)
        if current is None:
            return None
        new_status = status if status in VALID_GOAL_STATUSES else current.status
        new_summary = current.progress_summary if progress_summary is None else str(progress_summary)
        new_rounds = current.rounds_completed + (1 if increment_round else 0)
        now = time.time()
        conn = self._connect()
        try:
            conn.execute(
                """
                UPDATE agent_goals
                SET status = ?, progress_summary = ?, rounds_completed = ?, updated_at = ?
                WHERE goal_id = ?
                """,
                (new_status, new_summary, new_rounds, now, str(goal_id)),
            )
            conn.commit()
        finally:
            conn.close()
        return GoalRecord(
            goal_id=current.goal_id,
            title=current.title,
            objective=current.objective,
            status=new_status,
            progress_summary=new_summary,
            rounds_completed=new_rounds,
            max_rounds=current.max_rounds,
            created_at=current.created_at,
            updated_at=now,
        )

    def list_goals(
        self,
        *,
        status: str | None = None,
        limit: int = 20,
    ) -> list[GoalRecord]:
        safe_limit = max(1, min(200, int(limit)))
        conn = self._connect()
        try:
            if status:
                rows = conn.execute(
                    "SELECT goal_id, title, objective, status, progress_summary, "
                    "rounds_completed, max_rounds, created_at, updated_at "
                    "FROM agent_goals WHERE status = ? ORDER BY updated_at DESC LIMIT ?",
                    (str(status), safe_limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT goal_id, title, objective, status, progress_summary, "
                    "rounds_completed, max_rounds, created_at, updated_at "
                    "FROM agent_goals ORDER BY updated_at DESC LIMIT ?",
                    (safe_limit,),
                ).fetchall()
            return [self._row_to_record(r) for r in rows]
        finally:
            conn.close()


def execute_goal_manage_tool(
    args: dict[str, Any],
    *,
    goal_store: AgentGoalStore,
    goal_id: str,
) -> dict[str, Any]:
    """Dispatch `goal_manage` inline tool actions."""
    action = str(args.get("action") or "get").strip().lower()
    summary = args.get("progress_summary")
    summary_text = str(summary) if summary is not None else None

    if action == "get":
        rec = goal_store.get(goal_id)
        if rec is None:
            return {"success": False, "output": f"[goal_manage] Goal '{goal_id}' not found."}
        return {
            "success": True,
            "output": (
                f"Goal '{rec.goal_id}' [{rec.status.upper()}] "
                f"(round {rec.rounds_completed}/{rec.max_rounds}): {rec.objective}\n"
                f"Progress: {rec.progress_summary or '(none yet)'}"
            ),
        }

    status_map = {
        "update": None,
        "pause": "paused",
        "complete": "completed",
        "block": "blocked",
    }
    if action not in status_map:
        return {"success": False, "output": f"[goal_manage] Unknown action '{action}'."}

    updated = goal_store.update(
        goal_id,
        status=status_map[action],
        progress_summary=summary_text,
    )
    if updated is None:
        return {"success": False, "output": f"[goal_manage] Goal '{goal_id}' not found."}
    return {
        "success": True,
        "output": f"Goal '{updated.goal_id}' updated -> status={updated.status}.",
    }


class GoalRoundDriver:
    """Executes sequential fresh-context `DevAgent` rounds for a durable goal."""

    def __init__(
        self,
        *,
        goal_store: AgentGoalStore,
        workspace_root: Path,
        turns_per_round: int = 12,
        agent_factory: Callable[..., Any] | None = None,
    ) -> None:
        self.goal_store = goal_store
        self.workspace_root = Path(workspace_root)
        self.turns_per_round = max(1, int(turns_per_round))
        self._agent_factory = agent_factory

    @staticmethod
    def build_round_prompt(goal: GoalRecord, task_board: SharedTaskBoard) -> str:
        parts = [
            f"MULTI-ROUND GOAL [{goal.goal_id}] — Round {goal.rounds_completed + 1}/{goal.max_rounds}",
            f"Objective: {goal.objective}",
        ]
        if goal.progress_summary.strip():
            parts.append(f"Previous round handoff:\n{goal.progress_summary.strip()}")
        board_text = task_board.format_board()
        if board_text and board_text != "Shared task board is empty.":
            parts.append(f"Shared task board:\n{board_text}")
        parts.append(
            "Make concrete progress in this fresh context window. "
            "Use `goal_manage` to record progress or mark the goal `complete` / `block` / `pause`."
        )
        return "\n\n".join(parts)

    async def run_goal(
        self,
        goal_id: str,
        *,
        task_board: SharedTaskBoard | None = None,
        is_interrupted: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        board = task_board or SharedTaskBoard()
        round_results: list[dict[str, Any]] = []

        while True:
            if is_interrupted is not None and is_interrupted():
                rec = self.goal_store.update(goal_id, status="paused")
                return {
                    "success": False,
                    "status": "paused",
                    "rounds_completed": rec.rounds_completed if rec else len(round_results),
                    "summary": "Goal execution interrupted and paused.",
                    "rounds": round_results,
                }

            goal = self.goal_store.get(goal_id)
            if goal is None:
                return {
                    "success": False,
                    "status": "missing",
                    "rounds_completed": len(round_results),
                    "summary": f"Goal '{goal_id}' not found.",
                    "rounds": round_results,
                }

            if goal.status != "active":
                return {
                    "success": goal.status == "completed",
                    "status": goal.status,
                    "rounds_completed": goal.rounds_completed,
                    "summary": goal.progress_summary or f"Goal ended with status '{goal.status}'.",
                    "rounds": round_results,
                }

            if goal.rounds_completed >= goal.max_rounds:
                return {
                    "success": False,
                    "status": "max_rounds",
                    "rounds_completed": goal.rounds_completed,
                    "summary": goal.progress_summary or f"Reached max_rounds ({goal.max_rounds}) before completion.",
                    "rounds": round_results,
                }

            round_prompt = self.build_round_prompt(goal, board)
            if self._agent_factory is not None:
                agent = self._agent_factory(
                    workspace_root=self.workspace_root,
                    max_turns=self.turns_per_round,
                    task_board=board,
                    goal_store=self.goal_store,
                    active_goal_id=goal_id,
                )
            else:
                from helpers.agent.core.autonomous_runner import DevAgent

                agent = DevAgent(
                    workspace_root=self.workspace_root,
                    max_turns=self.turns_per_round,
                    task_board=board,
                    goal_store=self.goal_store,
                    active_goal_id=goal_id,
                    enable_journal=True,
                    run_id=f"{goal_id}_r{goal.rounds_completed + 1}",
                )

            try:
                res = await agent.run(round_prompt)
            except Exception as exc:
                logger.warning("[GoalRoundDriver] Round %d failed for goal '%s': %s", goal.rounds_completed + 1, goal_id, exc)
                err_summary = f"Round {goal.rounds_completed + 1} crashed: {exc}"
                updated = self.goal_store.update(
                    goal_id,
                    status="blocked",
                    progress_summary=err_summary,
                    increment_round=True,
                )
                round_results.append({
                    "round": goal.rounds_completed + 1,
                    "success": False,
                    "turns": 0,
                    "summary": err_summary,
                })
                return {
                    "success": False,
                    "status": "blocked",
                    "rounds_completed": updated.rounds_completed if updated else len(round_results),
                    "summary": err_summary,
                    "rounds": round_results,
                }
            round_summary = str(res.get("summary") or "").strip()
            round_results.append({
                "round": goal.rounds_completed + 1,
                "success": bool(res.get("success")),
                "turns": int(res.get("turns") or 0),
                "summary": round_summary,
            })

            latest = self.goal_store.get(goal_id)
            if latest is None:
                break
            summary_to_save = latest.progress_summary if latest.progress_summary != goal.progress_summary else round_summary
            self.goal_store.update(
                goal_id,
                progress_summary=summary_to_save,
                increment_round=True,
            )

            # Re-check updated status after the round finished
            after = self.goal_store.get(goal_id)
            if after is not None and after.status != "active":
                return {
                    "success": after.status == "completed",
                    "status": after.status,
                    "rounds_completed": after.rounds_completed,
                    "summary": after.progress_summary or round_summary,
                    "rounds": round_results,
                }

        return {
            "success": False,
            "status": "stopped",
            "rounds_completed": len(round_results),
            "summary": "Goal round driver stopped unexpectedly.",
            "rounds": round_results,
        }


__all__ = [
    "AgentGoalStore",
    "GOAL_MANAGE_SCHEMA",
    "GoalRecord",
    "GoalRoundDriver",
    "VALID_GOAL_STATUSES",
    "execute_goal_manage_tool",
]

