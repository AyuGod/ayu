"""
AYU FTS5 Session Search Engine (session_search.py).

Provides fast SQLite FTS5 full-text search across saved `DevAgent` run journals
and conversation transcripts, with BM25 ranking and snippet extraction.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from core.config import AGENT_SESSION_SEARCH_DB_PATH

DEFAULT_SESSION_SEARCH_DB = AGENT_SESSION_SEARCH_DB_PATH


class SessionSearchIndex:
    """SQLite FTS5 index for past `DevAgent` and conversation sessions."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path else DEFAULT_SESSION_SEARCH_DB
        self._fts_available = True
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        conn = self._connect()
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS session_docs (
                    session_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    updated_at REAL DEFAULT (strftime('%s', 'now'))
                )
                """
            )
            try:
                conn.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS session_fts
                    USING fts5(session_id UNINDEXED, title, content)
                    """
                )
            except sqlite3.OperationalError:
                self._fts_available = False
            conn.commit()
        finally:
            conn.close()

    def index_session(self, session_id: str, title: str, content: str) -> None:
        """Insert or update a session document in the search index."""
        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT INTO session_docs(session_id, title, content, updated_at)
                VALUES (?, ?, ?, strftime('%s', 'now'))
                ON CONFLICT(session_id) DO UPDATE SET
                    title=excluded.title,
                    content=excluded.content,
                    updated_at=excluded.updated_at
                """,
                (session_id, title, content),
            )
            if self._fts_available:
                conn.execute("DELETE FROM session_fts WHERE session_id = ?", (session_id,))
                conn.execute(
                    "INSERT INTO session_fts(session_id, title, content) VALUES (?, ?, ?)",
                    (session_id, title, content),
                )
            conn.commit()
        finally:
            conn.close()

    def sync_from_journal_db(self, journal_db_path: Path) -> int:
        """Index any runs persisted in `AgentRunJournal`'s SQLite DB."""
        if not journal_db_path.is_file():
            return 0
        count = 0
        src = sqlite3.connect(str(journal_db_path), timeout=5.0)
        src.row_factory = sqlite3.Row
        try:
            rows = src.execute("SELECT run_id, goal, status, transcript_json FROM agent_runs").fetchall()
            for r in rows:
                transcript = json.loads(r["transcript_json"] or "[]")
                text_parts = [
                    f"{m.get('role', '')}: {str(m.get('content') or '')[:600]}"
                    for m in transcript
                    if isinstance(m, dict) and m.get("content")
                ]
                self.index_session(
                    str(r["run_id"]),
                    f"[{r['status']}] {r['goal']}",
                    "\n".join(text_parts),
                )
                count += 1
        except sqlite3.OperationalError:
            return 0
        finally:
            src.close()
        return count

    def search(self, query: str, *, limit: int = 5) -> list[dict[str, Any]]:
        """Search indexed sessions by query and return ranked snippets."""
        clean = (query or "").strip()
        if not clean:
            return []
        conn = self._connect()
        try:
            if self._fts_available:
                # Escape quotes and join terms for safe FTS5 MATCH
                terms = [t.replace('"', "") for t in clean.split() if t.strip()]
                fts_q = " ".join(f'"{t}"' for t in terms)
                if fts_q:
                    rows = conn.execute(
                        """
                        SELECT session_id, title,
                               snippet(session_fts, 2, '[', ']', '...', 24) AS snippet,
                               bm25(session_fts) AS rank
                        FROM session_fts
                        WHERE session_fts MATCH ?
                        ORDER BY rank
                        LIMIT ?
                        """,
                        (fts_q, max(1, int(limit))),
                    ).fetchall()
                    return [
                        {
                            "session_id": r["session_id"],
                            "title": r["title"],
                            "snippet": r["snippet"],
                            "score": round(-float(r["rank"]), 4),
                        }
                        for r in rows
                    ]
            like_q = f"%{clean}%"
            rows = conn.execute(
                """
                SELECT session_id, title, substr(content, 1, 240) AS snippet
                FROM session_docs
                WHERE title LIKE ? OR content LIKE ?
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (like_q, like_q, max(1, int(limit))),
            ).fetchall()
            return [
                {"session_id": r["session_id"], "title": r["title"], "snippet": r["snippet"], "score": 1.0}
                for r in rows
            ]
        finally:
            conn.close()

