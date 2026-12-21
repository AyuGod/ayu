"""
A.Y.U. Shared Task Board for Subagent Coordination (task_board.py)
══════════════════════════════════════════════════════════════════
Thread-safe task board shared between a parent `DevAgent` and child agents
spawned through `AyuSubagentSpawner`. Supports ownership, status transitions,
and `blocked_by` dependencies so agents coordinate instead of duplicating work.
"""

from __future__ import annotations

import threading
import time
from dataclasses import asdict, dataclass, field
from typing import Any

TEAM_BOARD_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "team_board",
        "description": (
            "Coordinate shared subtasks with dependencies across parent and child agents "
            "(actions: create, claim, complete, fail, ready, list)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["create", "claim", "complete", "fail", "ready", "list"],
                },
                "title": {"type": "string", "description": "Short task title (for create)."},
                "task_id": {"type": "integer", "description": "Task ID (for claim/complete/fail)."},
                "blocked_by": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "description": "IDs of prerequisite tasks that must be done before claiming.",
                },
                "result": {"type": "string", "description": "Outcome summary (for complete/fail)."},
            },
            "required": ["action"],
        },
    },
}


@dataclass
class BoardTask:
    id: int
    title: str
    status: str = "pending"  # pending | in_progress | done | failed
    owner: str = ""
    blocked_by: list[int] = field(default_factory=list)
    result: str = ""
    updated_at: float = field(default_factory=time.time)


class SharedTaskBoard:
    """Thread-safe shared task board scoped to a parent run and its children."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._tasks: dict[int, BoardTask] = {}
        self._next_id = 1

    def reset(self) -> None:
        with self._lock:
            self._tasks.clear()
            self._next_id = 1

    def create(
        self,
        title: str,
        *,
        blocked_by: list[int] | None = None,
        owner: str = "",
    ) -> BoardTask:
        clean_title = (title or "").strip()
        if not clean_title:
            raise ValueError("Task title must be non-empty.")
        deps = sorted({int(d) for d in (blocked_by or []) if int(d) > 0})
        with self._lock:
            task = BoardTask(
                id=self._next_id,
                title=clean_title,
                owner=str(owner or ""),
                blocked_by=deps,
                updated_at=time.time(),
            )
            self._tasks[task.id] = task
            self._next_id += 1
            return task

    def _unresolved_deps(self, task: BoardTask) -> list[int]:
        return [
            dep_id
            for dep_id in task.blocked_by
            if dep_id not in self._tasks or self._tasks[dep_id].status != "done"
        ]

    def claim(self, task_id: int, owner: str) -> tuple[bool, str]:
        with self._lock:
            task = self._tasks.get(int(task_id))
            if task is None:
                return False, f"[team_board] Task #{task_id} not found."
            if task.status == "done":
                return False, f"[team_board] Task #{task_id} is already done."
            if task.status == "in_progress" and task.owner and task.owner != owner:
                return False, f"[team_board] Task #{task_id} is already claimed by {task.owner}."
            unmet = self._unresolved_deps(task)
            if unmet:
                return False, f"[team_board] Task #{task_id} is blocked by incomplete task(s): {unmet}."
            task.status = "in_progress"
            task.owner = str(owner or "")
            task.updated_at = time.time()
            return True, f"Claimed task #{task.id} ({task.title}) for {task.owner}."

    def complete(self, task_id: int, result: str = "") -> tuple[bool, str]:
        with self._lock:
            task = self._tasks.get(int(task_id))
            if task is None:
                return False, f"[team_board] Task #{task_id} not found."
            task.status = "done"
            task.result = str(result or "")
            task.updated_at = time.time()
            return True, f"Completed task #{task.id}: {task.title}"

    def fail(self, task_id: int, result: str = "") -> tuple[bool, str]:
        with self._lock:
            task = self._tasks.get(int(task_id))
            if task is None:
                return False, f"[team_board] Task #{task_id} not found."
            task.status = "failed"
            task.result = str(result or "")
            task.updated_at = time.time()
            return True, f"Marked task #{task.id} as failed: {task.title}"

    def ready_tasks(self) -> list[BoardTask]:
        with self._lock:
            return [
                task
                for task in self._tasks.values()
                if task.status == "pending" and not self._unresolved_deps(task)
            ]

    def to_list(self) -> list[dict[str, Any]]:
        with self._lock:
            return [asdict(task) for task in self._tasks.values()]

    def load_items(self, raw_items: list[dict[str, Any]]) -> None:
        with self._lock:
            self._tasks.clear()
            self._next_id = 1
            for entry in raw_items or []:
                if not isinstance(entry, dict):
                    continue
                tid = int(entry.get("id") or self._next_id)
                deps = entry.get("blocked_by")
                task = BoardTask(
                    id=tid,
                    title=str(entry.get("title") or ""),
                    status=str(entry.get("status") or "pending"),
                    owner=str(entry.get("owner") or ""),
                    blocked_by=[int(d) for d in deps] if isinstance(deps, list) else [],
                    result=str(entry.get("result") or ""),
                    updated_at=float(entry.get("updated_at") or time.time()),
                )
                self._tasks[tid] = task
                self._next_id = max(self._next_id, tid + 1)

    def format_board(self) -> str:
        with self._lock:
            if not self._tasks:
                return "Shared task board is empty."
            lines: list[str] = []
            for task in self._tasks.values():
                unmet = self._unresolved_deps(task) if task.status == "pending" else []
                owner_part = f" (owner={task.owner})" if task.owner else ""
                dep_part = f" [blocked_by={unmet}]" if unmet else ""
                res_part = f" -> {task.result[:120]}" if task.result else ""
                lines.append(f"[{task.status.upper()}] #{task.id}: {task.title}{owner_part}{dep_part}{res_part}")
            return "\n".join(lines)


def execute_team_board_tool(
    args: dict[str, Any],
    *,
    board: SharedTaskBoard,
    agent_id: str,
) -> dict[str, Any]:
    """Dispatch `team_board` inline tool actions."""
    action = str(args.get("action") or "list").strip().lower()
    if action == "create":
        title = str(args.get("title") or "").strip()
        if not title:
            return {"success": False, "output": "[team_board] 'title' is required for create."}
        blocked_by = args.get("blocked_by")
        deps = [int(x) for x in blocked_by] if isinstance(blocked_by, list) else []
        task = board.create(title, blocked_by=deps)
        dep_note = f" (blocked_by={task.blocked_by})" if task.blocked_by else ""
        return {"success": True, "output": f"Created board task #{task.id}: {task.title}{dep_note}"}

    if action == "claim":
        tid = args.get("task_id")
        if tid is None:
            return {"success": False, "output": "[team_board] 'task_id' is required for claim."}
        ok, msg = board.claim(int(tid), agent_id)
        return {"success": ok, "output": msg}

    if action == "complete":
        tid = args.get("task_id")
        if tid is None:
            return {"success": False, "output": "[team_board] 'task_id' is required for complete."}
        ok, msg = board.complete(int(tid), str(args.get("result") or ""))
        return {"success": ok, "output": msg}

    if action == "fail":
        tid = args.get("task_id")
        if tid is None:
            return {"success": False, "output": "[team_board] 'task_id' is required for fail."}
        ok, msg = board.fail(int(tid), str(args.get("result") or ""))
        return {"success": ok, "output": msg}

    if action == "ready":
        ready = board.ready_tasks()
        if not ready:
            return {"success": True, "output": "No unblocked pending tasks on the board."}
        lines = [f"[READY] #{t.id}: {t.title}" for t in ready]
        return {"success": True, "output": "\n".join(lines)}

    return {"success": True, "output": board.format_board()}


__all__ = [
    "BoardTask",
    "SharedTaskBoard",
    "TEAM_BOARD_SCHEMA",
    "execute_team_board_tool",
]

