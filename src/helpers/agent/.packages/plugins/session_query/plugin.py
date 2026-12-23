"""Bounded session query plugin for DevAgent.

Wraps the existing `SessionRecallIndex` (SQLite FTS5) when available so
DevAgent can retrieve relevant snippets from past runs cleanly.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


def query_past_sessions(
    query: str,
    *,
    db_path: Path | None = None,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """Search past journaled runs via SessionRecallIndex; returns [] if unavailable."""
    clean = (query or "").strip()
    if not clean or db_path is None or not Path(db_path).is_file():
        return []
    try:
        from helpers.agent.memory.session_recall import SessionRecallIndex

        recall = SessionRecallIndex(db_path=Path(db_path))
        results = recall.search(clean, limit=max(1, limit))
        return results if isinstance(results, list) else []
    except Exception:
        return []

