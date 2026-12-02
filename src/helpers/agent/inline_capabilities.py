"""
A.Y.U. Inline Agent Capabilities — Checklist, Working Notes & Plan Mode (inline_capabilities.py)
═══════════════════════════════════════════════════════════════════════════════════════════════
Agent-level inline tools intercepted inside `DevAgent` before external dispatch:
1. `todo_manage`: Structured task checklist (`add`, `complete`, `fail`, `list`) so
   the agent tracks multi-step work without polluting the external tool registry.
2. `scratchpad_note`: Key-value working memory scoped to the active run (`set`, `get`, `list`).
3. `build_plan_mode_directive`: Read-only planning prompt that restricts mutating tools
   when `plan_only=True` and produces a step-by-step execution blueprint.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional

MUTATING_TOOL_NAMES = frozenset({
    "write_file",
    "edit_file",
    "patch_files",
    "bash__run_script",
    "python__run_script",
    "ayu_exec_code",
    "workspace_checkpoint",
})

INLINE_TOOL_SCHEMAS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "todo_manage",
            "description": "Manage the internal task checklist for this run (actions: add, complete, fail, list).",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["add", "complete", "fail", "list"]},
                    "item": {"type": "string", "description": "Task description (for add) or item_id (for complete/fail)."},
                    "item_id": {"type": "integer", "description": "Numeric task ID to update."},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "scratchpad_note",
            "description": "Store or recall key-value working notes for this run (actions: set, get, list).",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["set", "get", "list"]},
                    "key": {"type": "string"},
                    "value": {"type": "string"},
                },
                "required": ["action"],
            },
        },
    },
]


@dataclass
class ChecklistItem:
    id: int
    text: str
    status: str = "pending"  # pending | done | failed


class AyuTaskChecklist:
    """In-memory structured checklist for an autonomous `DevAgent` run."""

    def __init__(self) -> None:
        self._items: List[ChecklistItem] = []
        self._next_id = 1

    def reset(self) -> None:
        self._items.clear()
        self._next_id = 1

    def load_items(self, raw_items: List[Dict[str, Any]]) -> None:
        self.reset()
        for entry in raw_items or []:
            if not isinstance(entry, dict):
                continue
            item = ChecklistItem(
                id=int(entry.get("id") or self._next_id),
                text=str(entry.get("text") or ""),
                status=str(entry.get("status") or "pending"),
            )
            self._items.append(item)
            self._next_id = max(self._next_id, item.id + 1)

    def to_list(self) -> List[Dict[str, Any]]:
        return [asdict(item) for item in self._items]

    def handle(self, args: Dict[str, Any]) -> Dict[str, Any]:
        action = str(args.get("action") or "list").strip().lower()
        if action == "add":
            text = str(args.get("item") or "").strip()
            if not text:
                return {"success": False, "output": "[todo_manage] 'item' text is required for add."}
            entry = ChecklistItem(id=self._next_id, text=text)
            self._items.append(entry)
            self._next_id += 1
            return {"success": True, "output": f"Added checklist item #{entry.id}: {entry.text}"}

        if action in ("complete", "fail"):
            raw_id = args.get("item_id")
            if raw_id is None and str(args.get("item") or "").isdigit():
                raw_id = int(str(args["item"]))
            target_id = int(raw_id) if raw_id is not None else -1
            new_status = "done" if action == "complete" else "failed"
            for entry in self._items:
                if entry.id == target_id:
                    entry.status = new_status
                    return {"success": True, "output": f"Marked item #{entry.id} as {new_status}."}
            return {"success": False, "output": f"[todo_manage] Item #{target_id} not found."}

        if not self._items:
            return {"success": True, "output": "Checklist is empty."}
        lines = [f"[{i.status.upper()}] #{i.id}: {i.text}" for i in self._items]
        return {"success": True, "output": "\n".join(lines)}


class AyuWorkingNotes:
    """Key-value working memory scoped to a single `DevAgent` run."""

    def __init__(self) -> None:
        self._notes: Dict[str, str] = {}

    def reset(self) -> None:
        self._notes.clear()

    def handle(self, args: Dict[str, Any]) -> Dict[str, Any]:
        action = str(args.get("action") or "list").strip().lower()
        key = str(args.get("key") or "").strip()
        if action == "set":
            if not key:
                return {"success": False, "output": "[scratchpad_note] 'key' is required for set."}
            val = str(args.get("value") or "")
            self._notes[key] = val
            return {"success": True, "output": f"Saved note '{key}' ({len(val)} chars)."}
        if action == "get":
            if key not in self._notes:
                return {"success": False, "output": f"[scratchpad_note] Key '{key}' not found."}
            return {"success": True, "output": self._notes[key]}
        if not self._notes:
            return {"success": True, "output": "No working notes recorded."}
        return {"success": True, "output": json.dumps(self._notes, indent=2)}


def build_plan_mode_directive(goal: str) -> str:
    """System addendum restricting the agent to read-only exploration and structured planning."""
    return (
        "PLANNING MODE ACTIVE (READ-ONLY):\n"
        f"Goal to plan: {goal}\n"
        "- Do NOT modify files or execute mutating shell/code commands.\n"
        "- Inspect relevant files using read_file / search_files first.\n"
        "- Emit a concise, step-by-step implementation & verification plan prefixed with [GOAL_ACHIEVED]."
    )


def execute_inline_tool(
    name: str,
    args: Dict[str, Any],
    *,
    checklist: AyuTaskChecklist,
    notes: AyuWorkingNotes,
) -> Optional[Dict[str, Any]]:
    """Dispatch inline agent tools, returning None if `name` is not an inline tool."""
    clean = name.strip().lower()
    if clean == "todo_manage":
        return checklist.handle(args)
    if clean == "scratchpad_note":
        return notes.handle(args)
    return None


__all__ = [
    "AyuTaskChecklist",
    "AyuWorkingNotes",
    "ChecklistItem",
    "INLINE_TOOL_SCHEMAS",
    "MUTATING_TOOL_NAMES",
    "build_plan_mode_directive",
    "execute_inline_tool",
]

