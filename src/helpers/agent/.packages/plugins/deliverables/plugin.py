"""Turn deliverables tracker plugin for DevAgent.

Records created and modified workspace files across a run so handoffs,
summaries, and follow-up turns know every concrete artifact produced.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class DeliverableRecord:
    path: str
    action: str  # "created" | "modified" | "deleted"
    tool: str = ""
    summary: str = ""
    timestamp: float = field(default_factory=time.time)


class DeliverablesTracker:
    """Thread-safe registry of files produced during a DevAgent run."""

    def __init__(self, workspace_root: Path | None = None) -> None:
        self.workspace_root = Path(workspace_root).resolve() if workspace_root else None
        self._lock = threading.Lock()
        self._items: dict[str, DeliverableRecord] = {}

    def _normalize(self, raw_path: str) -> str:
        p = Path(raw_path)
        if self.workspace_root and p.is_absolute():
            try:
                return p.resolve().relative_to(self.workspace_root).as_posix()
            except ValueError:
                return p.as_posix()
        return p.as_posix()

    def record(self, path: str, *, action: str = "modified", tool: str = "", summary: str = "") -> DeliverableRecord:
        norm = self._normalize(path)
        rec = DeliverableRecord(path=norm, action=action, tool=tool, summary=summary)
        with self._lock:
            self._items[norm] = rec
        return rec

    def list_all(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {
                    "path": r.path,
                    "action": r.action,
                    "tool": r.tool,
                    "summary": r.summary,
                    "timestamp": r.timestamp,
                }
                for r in self._items.values()
            ]

    def render_summary(self) -> str:
        with self._lock:
            if not self._items:
                return "No file deliverables recorded."
            lines = [f"- [{r.action}] {r.path}" + (f" ({r.tool})" if r.tool else "") for r in self._items.values()]
            return "\n".join(lines)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

