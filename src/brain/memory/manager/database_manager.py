"""
A.Y.U. Thread-Safe SQLite Database Manager with Connection Pooling.
═══════════════════════════════════════════════════════════════════
Manages conversation turns, sessions, KV store, and FTS5 search
with proper connection lifecycle, migration support, and structured logging.
"""

from __future__ import annotations

import contextlib
import datetime
import json
import re
import sqlite3
import threading
import weakref
from pathlib import Path
from typing import Any, Dict, Generator, List, Optional, Set, Union

from core.config import MEMORY_DB_PATH as _DEFAULT_DB_PATH
from brain.memory.manager.migrations import get_current_version, run_migrations
from brain.memory.manager.structured_logger import get_logger

logger = get_logger("DatabaseManager")


class DatabaseManager:
    """Thread-safe SQLite manager for conversation turns, sessions, and FTS5 search.

    Features:
    - Thread-local connections with lifecycle tracking via WeakSet.
    - Context manager protocol for scoped connection usage.
    - Migration-based schema initialization.
    - Full-text search via FTS5 with LIKE fallback.
    """

    def __init__(self, db_path: Optional[Union[str, Path]] = None):
        self.db_path = Path(db_path) if db_path else _DEFAULT_DB_PATH
        self._lock = threading.RLock()
        self._local = threading.local()
        self._all_connections: weakref.WeakSet = weakref.WeakSet()
        self._run_migrations()

    # ── Connection Lifecycle ──────────────────────────────────────────────────

    def get_connection(self) -> sqlite3.Connection:
        """Retrieves or creates a thread-local SQLite connection."""
        conn = getattr(self._local, "conn", None)
        if conn is None:
            from core.sqlite_safe import open_resilient_sqlite

            conn = open_resilient_sqlite(
                self.db_path,
                timeout=30.0,
                check_same_thread=False,
                row_factory=sqlite3.Row,
                label="memory.db",
            )
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.execute("PRAGMA busy_timeout = 5000;")
            self._local.conn = conn
            self._register_connection(conn)
        return conn

    def _register_connection(self, conn: sqlite3.Connection) -> None:
        """Tracks a connection in the WeakSet for lifecycle management."""
        try:
            self._all_connections.add(conn)
        except TypeError:
            # sqlite3.Connection may not be weakly referenceable on all platforms
            pass

    @contextlib.contextmanager
    def connection(self) -> Generator[sqlite3.Connection, None, None]:
        """Context manager that yields a connection within an implicit transaction.

        Usage:
            with db.connection() as conn:
                conn.execute("INSERT INTO ...")
        """
        conn = self.get_connection()
        with conn:
            yield conn

    def close(self) -> None:
        """Closes the calling thread's local connection."""
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
            self._local.conn = None

    def close_all(self) -> None:
        """Closes ALL tracked connections across all threads.

        Call this during application shutdown for clean resource release.
        """
        closed = 0
        for conn in list(self._all_connections):
            try:
                conn.close()
                closed += 1
            except Exception:
                pass
        self._all_connections = weakref.WeakSet()

        # Also clear the calling thread's local reference
        self._local.conn = None

        logger.info("Closed %d tracked database connection(s)", closed)

    def __enter__(self) -> "DatabaseManager":
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close_all()

    # ── Migration-Based Schema Initialization ─────────────────────────────────

    def _run_migrations(self) -> None:
        """Initializes the database schema via the migration system."""
        with self._lock:
            conn = self.get_connection()
            applied = run_migrations(conn, logger=logger)
            if applied:
                logger.info(
                    "Database ready at %s (applied %d migration(s))",
                    self.db_path,
                    len(applied),
                )
            else:
                version = get_current_version(conn)
                logger.debug(
                    "Database at %s already at v%s", self.db_path, version
                )

    # ── Session & Conversation Management ─────────────────────────────────────

    def start_conversation(
        self,
        conversation_id: Optional[str] = None,
        title: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Creates or registers a new conversation session."""
        if not conversation_id:
            now_str = datetime.datetime.now(datetime.timezone.utc).strftime(
                "%Y%m%d_%H%M%S"
            )
            conversation_id = f"session_{now_str}"

        meta_json = json.dumps(metadata or {})
        with self._lock:
            conn = self.get_connection()
            with conn:
                conn.execute(
                    """
                    INSERT INTO conversations (id, title, started_at, status, metadata)
                    VALUES (?, ?, datetime('now'), 'active', ?)
                    ON CONFLICT(id) DO UPDATE SET
                        status = 'active',
                        title = coalesce(?, title),
                        metadata = ?
                    """,
                    (
                        conversation_id,
                        title or conversation_id,
                        meta_json,
                        title,
                        meta_json,
                    ),
                )
        return conversation_id

    def end_conversation(
        self, conversation_id: str, status: str = "archived"
    ) -> None:
        """Closes out a conversation session."""
        with self._lock:
            conn = self.get_connection()
            with conn:
                conn.execute(
                    """
                    UPDATE conversations
                    SET status = ?, ended_at = datetime('now')
                    WHERE id = ?
                    """,
                    (status, conversation_id),
                )

    def list_conversations(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Returns recent conversation sessions."""
        with self._lock:
            conn = self.get_connection()
            cursor = conn.execute(
                """
                SELECT id, title, started_at, ended_at, status, metadata
                FROM conversations
                ORDER BY started_at DESC
                LIMIT ?
                """,
                (limit,),
            )
            return [dict(row) for row in cursor.fetchall()]

    # ── Turn-by-Turn Message Logging ──────────────────────────────────────────

    def log_message(
        self,
        conversation_id: str,
        role: str,
        content: str,
        tokens: int = 0,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> int:
        """Logs a single message into the conversation transcript."""
        if role not in ("user", "assistant", "system", "tool"):
            role = "system"

        meta_json = json.dumps(metadata) if metadata else None

        with self._lock:
            conn = self.get_connection()
            with conn:
                # Ensure parent conversation exists
                conn.execute(
                    """
                    INSERT OR IGNORE INTO conversations (id, title, started_at, status)
                    VALUES (?, ?, datetime('now'), 'active')
                    """,
                    (conversation_id, f"Session {conversation_id}"),
                )

                cursor = conn.execute(
                    """
                    INSERT INTO messages
                        (conversation_id, role, content, timestamp, tokens, metadata)
                    VALUES (?, ?, ?, datetime('now'), ?, ?)
                    """,
                    (conversation_id, role, content, tokens, meta_json),
                )
                return cursor.lastrowid or 0

    def get_messages(
        self, conversation_id: Optional[str] = None, limit: int = 50
    ) -> List[Dict[str, Any]]:
        """Retrieves recent messages from a specific conversation or globally."""
        with self._lock:
            conn = self.get_connection()
            if conversation_id:
                cursor = conn.execute(
                    """
                    SELECT id, conversation_id, role, content, timestamp,
                           tokens, metadata
                    FROM messages
                    WHERE conversation_id = ?
                    ORDER BY id ASC
                    LIMIT ?
                    """,
                    (conversation_id, limit),
                )
            else:
                cursor = conn.execute(
                    """
                    SELECT id, conversation_id, role, content, timestamp,
                           tokens, metadata
                    FROM messages
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (limit,),
                )
                rows = cursor.fetchall()
                return [dict(r) for r in reversed(rows)]
            return [dict(row) for row in cursor.fetchall()]

    def search_messages(
        self, query: str, limit: int = 10
    ) -> List[Dict[str, Any]]:
        """Full-text search across dialogue history using SQLite FTS5."""
        clean_q = query.strip()
        if not clean_q:
            return []

        with self._lock:
            conn = self.get_connection()
            # Try FTS5 match query first
            try:
                fts_query = f'"{clean_q.replace(chr(34), chr(34) + chr(34))}"'
                cursor = conn.execute(
                    """
                    SELECT m.id, m.conversation_id, m.role, m.content,
                           m.timestamp,
                           snippet(messages_fts, 0, '<b>', '</b>', '...', 12)
                               AS snippet
                    FROM messages m
                    JOIN messages_fts ON m.id = messages_fts.rowid
                    WHERE messages_fts MATCH ?
                    ORDER BY rank
                    LIMIT ?
                    """,
                    (fts_query, limit),
                )
                results = [dict(row) for row in cursor.fetchall()]
                if results:
                    return results
            except Exception:
                pass

            # Fallback to standard LIKE if FTS fails or yields no matches
            like_query = f"%{clean_q}%"
            cursor = conn.execute(
                """
                SELECT id, conversation_id, role, content, timestamp,
                       content AS snippet
                FROM messages
                WHERE content LIKE ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (like_query, limit),
            )
            return [dict(row) for row in cursor.fetchall()]

    # ── Key-Value Storage (KV) ────────────────────────────────────────────────

    def kv_set(self, category: str, key: str, value: Any) -> None:
        """Stores a persistent key-value item."""
        val_str = json.dumps(value) if not isinstance(value, str) else value
        with self._lock:
            conn = self.get_connection()
            with conn:
                conn.execute(
                    """
                    INSERT INTO memory_kv (category, key, value, updated_at)
                    VALUES (?, ?, ?, datetime('now'))
                    ON CONFLICT(category, key) DO UPDATE SET
                        value = excluded.value,
                        updated_at = datetime('now')
                    """,
                    (category.strip().lower(), key.strip(), val_str),
                )

    def kv_get(self, category: str, key: str, default: Any = None) -> Any:
        """Retrieves a persistent key-value item."""
        with self._lock:
            conn = self.get_connection()
            cursor = conn.execute(
                """
                SELECT value FROM memory_kv
                WHERE category = ? AND key = ?
                """,
                (category.strip().lower(), key.strip()),
            )
            row = cursor.fetchone()
            if not row:
                return default
            raw = row["value"]
            try:
                return json.loads(raw)
            except Exception:
                return raw

    def kv_search(self, query: str, limit: int = 10) -> List[Dict[str, Any]]:
        """Searches persistent KV entries by key or value."""
        q_norm = f"%{query.strip().lower()}%"
        with self._lock:
            conn = self.get_connection()
            cursor = conn.execute(
                """
                SELECT category, key, value, updated_at
                FROM memory_kv
                WHERE lower(key) LIKE ?
                   OR lower(value) LIKE ?
                   OR lower(category) LIKE ?
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (q_norm, q_norm, q_norm, limit),
            )
            return [dict(row) for row in cursor.fetchall()]

    def kv_get_all(self) -> Dict[str, Dict[str, Any]]:
        """Returns all KV pairs grouped by category."""
        with self._lock:
            conn = self.get_connection()
            cursor = conn.execute(
                "SELECT category, key, value FROM memory_kv "
                "ORDER BY category, key"
            )
            data: Dict[str, Dict[str, Any]] = {}
            for row in cursor.fetchall():
                cat = row["category"]
                k = row["key"]
                raw_v = row["value"]
                try:
                    val = json.loads(raw_v)
                except Exception:
                    val = raw_v

                if cat not in data:
                    data[cat] = {}
                data[cat][k] = {"value": val}
            return data

