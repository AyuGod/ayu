"""
A.Y.U. SQLite FTS5 Cross-Session Recall (session_recall.py)
═══════════════════════════════════════════════════════════
Zero-dependency full-text search index over persisted `AgentRunJournal` runs.
Allows `DevAgent` (when `enable_journal=True`) to search past goals, summaries,
and tool transcripts via the `recall_past_runs` inline tool.
"""

from __future__ import annotations

import logging
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

from core.sqlite_safe import open_resilient_sqlite
from helpers.agent.memory.session_journal import DEFAULT_JOURNAL_DB

logger = logging.getLogger("AYU.Agent.SessionRecall")

_MAX_INDEX_BODY_CHARS = 40_000
_TOKEN_RE = re.compile(r"[A-Za-z0-9_]{2,}")

_CREATE_FTS_SQL = """
CREATE VIRTUAL TABLE IF NOT EXISTS agent_runs_fts
USING fts5(run_id UNINDEXED, goal, status UNINDEXED, body, updated_at UNINDEXED)
"""

RECALL_PAST_RUNS_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "recall_past_runs",
        "description": "Search past journaled agent runs using full-text search (goals, summaries, tool notes).",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Keywords or error message to search for."},
                "limit": {"type": "integer", "description": "Maximum results to return (default 5, max 20)."},
            },
            "required": ["query"],
        },
    },
}


def _flatten_transcript(transcript: list[dict[str, Any]], summary: str = "") -> str:
    parts: list[str] = []
    if summary.strip():
        parts.append(summary.strip())
    for msg in transcript or []:
        if not isinstance(msg, dict):
            continue
        content = msg.get("content")
        if isinstance(content, str) and content.strip():
            parts.append(content[:1_500])
        elif isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get("type") == "text":
                    text = str(part.get("text") or "").strip()
                    if text:
                        parts.append(text[:1_000])
    joined = "\n".join(parts)
    return joined[:_MAX_INDEX_BODY_CHARS]


def _sanitize_fts_query(raw_query: str) -> str:
    tokens = _TOKEN_RE.findall(raw_query or "")
    if not tokens:
        return ""
    return " OR ".join(f'"{tok}"' for tok in tokens[:12])


class SessionRecallIndex:
    """SQLite FTS5 index for searching completed/past `DevAgent` runs."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path else DEFAULT_JOURNAL_DB
        self._init_schema()

    def _connect(self):
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        return open_resilient_sqlite(self.db_path)

    def _init_schema(self) -> None:
        conn = self._connect()
        try:
            conn.execute(_CREATE_FTS_SQL)
            conn.commit()
        finally:
            conn.close()

    def index_run(
        self,
        run_id: str,
        *,
        goal: str,
        status: str,
        transcript: list[dict[str, Any]],
        summary: str = "",
    ) -> None:
        body = _flatten_transcript(transcript, summary=summary)
        conn = self._connect()
        try:
            conn.execute("DELETE FROM agent_runs_fts WHERE run_id = ?", (str(run_id),))
            conn.execute(
                "INSERT INTO agent_runs_fts (run_id, goal, status, body, updated_at) VALUES (?, ?, ?, ?, ?)",
                (str(run_id), str(goal), str(status), body, str(time.time())),
            )
            conn.commit()
        finally:
            conn.close()

    def search(self, query: str, *, limit: int = 5) -> list[dict[str, Any]]:
        clean = (query or "").strip()
        if not clean:
            return []
        safe_limit = max(1, min(20, int(limit)))
        conn = self._connect()
        try:
            sql = (
                "SELECT run_id, goal, status, snippet(agent_runs_fts, 3, '[', ']', '...', 18), updated_at "
                "FROM agent_runs_fts WHERE agent_runs_fts MATCH ? "
                "ORDER BY rank LIMIT ?"
            )
            try:
                rows = conn.execute(sql, (clean, safe_limit)).fetchall()
            except sqlite3.OperationalError:
                fallback = _sanitize_fts_query(clean)
                if not fallback:
                    return []
                rows = conn.execute(sql, (fallback, safe_limit)).fetchall()
            return [
                {
                    "run_id": str(r[0]),
                    "goal": str(r[1]),
                    "status": str(r[2]),
                    "snippet": str(r[3] or ""),
                    "updated_at": float(r[4] or 0.0),
                }
                for r in rows
            ]
        finally:
            conn.close()


def execute_recall_tool(
    args: dict[str, Any],
    *,
    recall: SessionRecallIndex,
) -> dict[str, Any]:
    """Dispatch `recall_past_runs` inline tool actions."""
    query = str(args.get("query") or "").strip()
    if not query:
        return {"success": False, "output": "[recall_past_runs] 'query' is required."}
    limit = int(args.get("limit") or 5)
    hits = recall.search(query, limit=limit)
    if not hits:
        return {"success": True, "output": f"No past runs matched '{query}'."}
    lines = [
        f"- [{h['status'].upper()}] {h['run_id']}: {h['goal']}\n  {h['snippet']}"
        for h in hits
    ]
    return {"success": True, "output": "\n".join(lines)}


__all__ = [
    "RECALL_PAST_RUNS_SCHEMA",
    "SessionRecallIndex",
    "execute_recall_tool",
]

