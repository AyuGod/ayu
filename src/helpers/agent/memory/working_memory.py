"""
A.Y.U. Model-Editable Persistent Working Memory (working_memory.py)
═══════════════════════════════════════════════════════════════════
A small, capped Markdown file (`working_memory.md`) scoped to an active run.
The agent can read, overwrite, or append concise facts/decisions/paths, and
`DevAgent` re-injects it cleanly after compaction so critical context survives
aggressive pruning.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any

DEFAULT_MAX_CHARS = 4_000

WORKING_MEMORY_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "working_memory",
        "description": (
            "Read or edit persistent working_memory.md for this run "
            "(actions: read, write, append; hard cap 4,000 chars). "
            "Survives context compaction."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["read", "write", "append"]},
                "content": {"type": "string", "description": "Markdown content (for write/append)."},
            },
            "required": ["action"],
        },
    },
}


class WorkingMemoryFile:
    """Capped, atomic-write Markdown working memory file."""

    def __init__(self, path: Path, *, max_chars: int = DEFAULT_MAX_CHARS) -> None:
        self.path = Path(path)
        self.max_chars = max(200, int(max_chars))

    def read(self) -> str:
        try:
            if not self.path.is_file():
                return ""
            return self.path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    def _atomic_write(self, text: str) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=".wm_",
            suffix=".tmp",
            dir=str(self.path.parent),
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text)
            os.replace(tmp_name, self.path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    def write(self, content: str) -> tuple[bool, str]:
        text = str(content or "")
        if len(text) > self.max_chars:
            return (
                False,
                f"[working_memory] Content exceeds cap ({len(text):,} > {self.max_chars:,} chars). Trim and retry.",
            )
        self._atomic_write(text)
        return True, f"Saved working_memory.md ({len(text):,}/{self.max_chars:,} chars)."

    def append(self, content: str) -> tuple[bool, str]:
        addition = str(content or "")
        existing = self.read()
        combined = f"{existing.rstrip()}\n\n{addition.lstrip()}" if existing.strip() else addition
        if len(combined) > self.max_chars:
            return (
                False,
                f"[working_memory] Append would exceed cap ({len(combined):,} > {self.max_chars:,} chars). Rewrite concisely instead.",
            )
        self._atomic_write(combined)
        return True, f"Appended to working_memory.md ({len(combined):,}/{self.max_chars:,} chars)."

    def render_injection_block(self) -> str:
        text = self.read().strip()
        if not text:
            return ""
        return f"[WORKING MEMORY — preserved across compaction]\n{text}"


def execute_working_memory_tool(
    args: dict[str, Any],
    *,
    memory: WorkingMemoryFile,
) -> dict[str, Any]:
    """Dispatch `working_memory` inline tool actions."""
    action = str(args.get("action") or "read").strip().lower()
    if action == "read":
        text = memory.read()
        if not text.strip():
            return {"success": True, "output": "working_memory.md is empty."}
        return {"success": True, "output": text}
    if action == "write":
        ok, msg = memory.write(str(args.get("content") or ""))
        return {"success": ok, "output": msg}
    if action == "append":
        ok, msg = memory.append(str(args.get("content") or ""))
        return {"success": ok, "output": msg}
    return {"success": False, "output": f"[working_memory] Unknown action '{action}'."}


__all__ = [
    "DEFAULT_MAX_CHARS",
    "WORKING_MEMORY_SCHEMA",
    "WorkingMemoryFile",
    "execute_working_memory_tool",
]

