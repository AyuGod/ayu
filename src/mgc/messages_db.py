"""
A.Y.U. MGC Universal Messages Database Manager
══════════════════════════════════════════════
Authoritative SQLite storage manager for `messages.db`.
Houses all external communications (WhatsApp, Instagram, Discord, Telegram, etc.)
with FTS5 full-text indexing, multi-platform querying, and compatibility views.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import mgcfile

logger = logging.getLogger("AYU.MGC.MessagesDB")

# Canonical location: .mgc/messages.db
DEFAULT_MESSAGES_DB_PATH = mgcfile.MGC_DIR / "messages.db"


class MessagesDBManager:
    """Thread-safe SQLite manager for external communication messages."""

    _instance: MessagesDBManager | None = None
    _lock = threading.Lock()

    @classmethod
    def _shared_state(cls) -> dict[str, Any]:
        import sys
        state = getattr(sys, "_ayu_mgc_messages_db_state", None)
        if state is None:
            state = {"instance": None, "lock": threading.Lock()}
            sys._ayu_mgc_messages_db_state = state  # type: ignore[attr-defined]
        return state

    @classmethod
    def get_instance(cls, db_path: Path | str | None = None) -> MessagesDBManager:
        state = cls._shared_state()
        with state["lock"]:
            inst = state["instance"]
            desired = Path(db_path) if db_path is not None else (mgcfile.MGC_DIR / "messages.db")
            if inst is None or (db_path is None and inst.db_path != desired):
                if inst is not None:
                    inst.close()
                inst = cls(db_path=desired)
                state["instance"] = inst
                cls._instance = inst
            return inst

    @classmethod
    def reset_instance(cls) -> None:
        """Resets singleton instance (useful for test isolation)."""
        state = cls._shared_state()
        with state["lock"]:
            if state["instance"] is not None:
                state["instance"].close()
                state["instance"] = None
            cls._instance = None

    def __init__(self, db_path: Path | str | None = None):
        if db_path is not None:
            self.db_path = Path(db_path)
        else:
            p = mgcfile.MGC_DIR / "messages.db"
            # Preserve test/runtime workspace switching cleanly when MGC_DIR changed
            self.db_path = p
        self._local = threading.local()
        self._init_database()

    def _get_connection(self) -> sqlite3.Connection:
        """Returns thread-local SQLite connection with resilient WAL enabled."""
        if not hasattr(self._local, "conn") or self._local.conn is None:
            from core.sqlite_safe import open_resilient_sqlite

            conn = open_resilient_sqlite(
                self.db_path,
                timeout=15.0,
                check_same_thread=False,
                row_factory=sqlite3.Row,
                label="mgc_messages.db",
            )
            self._local.conn = conn
        return self._local.conn

    def _init_database(self) -> None:
        """Creates unified messages table, runs migrations, indexes, FTS5 table, and compat view."""
        conn = self._get_connection()
        with conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    id TEXT PRIMARY KEY,
                    source TEXT DEFAULT '',
                    platform TEXT NOT NULL,
                    channel_id TEXT NOT NULL,
                    sender_id TEXT,
                    sender_name TEXT NOT NULL,
                    recipient TEXT NOT NULL DEFAULT 'owner',
                    content TEXT NOT NULL,
                    text TEXT DEFAULT '',
                    direction TEXT NOT NULL DEFAULT 'incoming',
                    timestamp REAL NOT NULL,
                    created_at TEXT NOT NULL,
                    thread TEXT,
                    attachments TEXT DEFAULT '[]',
                    raw TEXT DEFAULT '{}',
                    meta TEXT DEFAULT '{}',
                    provenance INTEGER DEFAULT 0,
                    is_read INTEGER DEFAULT 0
                );
                """
            )

            # Migration check for existing tables
            cursor = conn.cursor()
            cursor.execute("PRAGMA table_info(messages)")
            existing_cols = {row[1] for row in cursor.fetchall()}

            needed_cols = {
                "source": "TEXT DEFAULT ''",
                "channel_id": "TEXT DEFAULT ''",
                "recipient": "TEXT DEFAULT 'owner'",
                "content": "TEXT DEFAULT ''",
                "text": "TEXT DEFAULT ''",
                "direction": "TEXT DEFAULT 'incoming'",
                "timestamp": "REAL DEFAULT 0.0",
                "thread": "TEXT DEFAULT ''",
                "attachments": "TEXT DEFAULT '[]'",
                "raw": "TEXT DEFAULT '{}'",
                "meta": "TEXT DEFAULT '{}'",
                "provenance": "INTEGER DEFAULT 0",
                "is_read": "INTEGER DEFAULT 0",
            }
            for col_name, col_type in needed_cols.items():
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE messages ADD COLUMN {col_name} {col_type};")

            # Sync legacy fields if present
            if "text" in existing_cols and "content" in existing_cols:
                conn.execute("UPDATE messages SET content = text WHERE (content IS NULL OR content = '') AND text IS NOT NULL AND text != '';")
                conn.execute("UPDATE messages SET text = content WHERE (text IS NULL OR text = '') AND content IS NOT NULL AND content != '';")
            if "thread" in existing_cols and "channel_id" in existing_cols:
                conn.execute("UPDATE messages SET channel_id = thread WHERE (channel_id IS NULL OR channel_id = '') AND thread IS NOT NULL AND thread != '';")
                conn.execute("UPDATE messages SET thread = channel_id WHERE (thread IS NULL OR thread = '') AND channel_id IS NOT NULL AND channel_id != '';")

            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_messages_platform_channel ON messages(platform, channel_id);"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_messages_timestamp ON messages(timestamp);"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_messages_direction_time ON messages(direction, timestamp);"
            )

            # Full-Text Search virtual table over messages
            conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
                    content,
                    sender_name,
                    channel_id,
                    content='messages',
                    content_rowid='rowid'
                );
                """
            )

            # FTS5 Synchronization triggers
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS trg_messages_ai AFTER INSERT ON messages BEGIN
                    INSERT INTO messages_fts(rowid, content, sender_name, channel_id)
                    VALUES (new.rowid, new.content, new.sender_name, new.channel_id);
                END;
                """
            )
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS trg_messages_ad AFTER DELETE ON messages BEGIN
                    INSERT INTO messages_fts(messages_fts, rowid, content, sender_name, channel_id)
                    VALUES ('delete', old.rowid, old.content, old.sender_name, old.channel_id);
                END;
                """
            )
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS trg_messages_au AFTER UPDATE ON messages BEGIN
                    INSERT INTO messages_fts(messages_fts, rowid, content, sender_name, channel_id)
                    VALUES ('delete', old.rowid, old.content, old.sender_name, old.channel_id);
                    INSERT INTO messages_fts(rowid, content, sender_name, channel_id)
                    VALUES (new.rowid, new.content, new.sender_name, new.channel_id);
                END;
                """
            )

            # Backward-compatibility view for external_chats
            conn.execute(
                """
                CREATE VIEW IF NOT EXISTS external_chats AS
                SELECT
                    rowid AS id,
                    platform,
                    channel_id,
                    sender_name AS sender,
                    recipient,
                    content,
                    direction,
                    timestamp,
                    created_at,
                    meta AS metadata
                FROM messages;
                """
            )

        logger.info("[MessagesDB] Initialized messages store at %s", self.db_path)

    def insert_message(
        self,
        platform: str,
        channel_id: str,
        sender_name: str,
        content: str,
        sender_id: str | None = None,
        recipient: str = "owner",
        direction: str = "incoming",
        timestamp: float | None = None,
        msg_id: str | None = None,
        thread: str | None = None,
        attachments: list[Any] | None = None,
        metadata: dict[str, Any] | None = None,
        provenance: int = 0,
        source: str | None = None,
    ) -> str:
        """
        Persists a single external message into messages.db.
        Returns the message ID string.
        """
        uid = msg_id or f"msg_{uuid.uuid4().hex[:12]}"
        clean_plat = (platform or "unknown").strip().lower()
        clean_src = (source or clean_plat).strip().lower()
        clean_chan = (channel_id or sender_name or "general").strip()
        clean_snd = (sender_name or "Unknown").strip()
        clean_rec = (recipient or "owner").strip()
        clean_body = (content or "").strip()
        clean_dir = "outgoing" if direction.lower() == "outgoing" else "incoming"
        ts = timestamp if timestamp is not None else time.time()
        created_at_iso = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
        meta_json = json.dumps(metadata or {}, ensure_ascii=False)
        attach_json = json.dumps(attachments or [], ensure_ascii=False)

        conn = self._get_connection()
        with conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO messages (
                    id, source, platform, channel_id, sender_id, sender_name, recipient,
                    content, text, direction, timestamp, created_at, thread,
                    attachments, meta, provenance, is_read
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0);
                """,
                (
                    uid,
                    clean_src,
                    clean_plat,
                    clean_chan,
                    sender_id,
                    clean_snd,
                    clean_rec,
                    clean_body,
                    clean_body,
                    clean_dir,
                    ts,
                    created_at_iso,
                    thread or clean_chan,
                    attach_json,
                    meta_json,
                    provenance,
                ),
            )
        return uid

    # Backward-compatible alias matching old ChatsDB signature
    def insert_chat(
        self,
        platform: str,
        channel_id: str,
        sender: str,
        recipient: str,
        content: str,
        direction: str = "incoming",
        timestamp: float | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> int:
        """Compatibility wrapper returning integer rowid."""
        msg_id = self.insert_message(
            platform=platform,
            channel_id=channel_id,
            sender_name=sender,
            recipient=recipient,
            content=content,
            direction=direction,
            timestamp=timestamp,
            metadata=metadata,
        )
        conn = self._get_connection()
        row = conn.execute("SELECT rowid FROM messages WHERE id = ?", (msg_id,)).fetchone()
        return row[0] if row else 1

    def get_recent_messages(
        self,
        platform: str | None = None,
        channel_id: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """Retrieve recent messages chronologically."""
        conn = self._get_connection()
        query = "SELECT rowid AS row_id, * FROM messages"
        params: list[Any] = []
        clauses: list[str] = []

        if platform:
            clauses.append("platform = ?")
            params.append(platform.strip().lower())
        if channel_id:
            clauses.append("channel_id = ?")
            params.append(channel_id.strip())

        if clauses:
            query += " WHERE " + " AND ".join(clauses)

        query += " ORDER BY timestamp DESC LIMIT ?"
        params.append(max(1, min(limit, 500)))

        rows = conn.execute(query, params).fetchall()
        results: list[dict[str, Any]] = []
        for r in reversed(rows):
            results.append(self._row_to_dict(r))
        return results

    # Compatibility alias
    get_recent_chats = get_recent_messages

    def get_contact_history(
        self,
        channel_id: str,
        platform: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Retrieve recent dialogue turns exchanged with a specific contact/channel."""
        return self.get_recent_messages(platform=platform, channel_id=channel_id, limit=limit)

    def search_messages(self, query: str, limit: int = 20) -> list[dict[str, Any]]:
        """Full-text search over message content using SQLite FTS5 with LIKE fallback."""
        conn = self._get_connection()
        try:
            rows = conn.execute(
                """
                SELECT m.rowid AS row_id, m.*
                FROM messages_fts f
                JOIN messages m ON f.rowid = m.rowid
                WHERE messages_fts MATCH ?
                ORDER BY rank
                LIMIT ?;
                """,
                (query, limit),
            ).fetchall()
            return [self._row_to_dict(r) for r in rows]
        except Exception:
            rows = conn.execute(
                """
                SELECT rowid AS row_id, *
                FROM messages
                WHERE content LIKE ? OR sender_name LIKE ?
                ORDER BY timestamp DESC
                LIMIT ?;
                """,
                (f"%{query}%", f"%{query}%", limit),
            ).fetchall()
            return [self._row_to_dict(r) for r in rows]

    def get_chat_stats(self) -> dict[str, Any]:
        """Returns message volume counts grouped by platform."""
        conn = self._get_connection()
        rows = conn.execute(
            """
            SELECT platform, COUNT(*) as count, MAX(timestamp) as last_ts
            FROM messages
            GROUP BY platform;
            """
        ).fetchall()
        stats: dict[str, Any] = {}
        for r in rows:
            stats[r["platform"]] = {
                "count": r["count"],
                "last_timestamp": r["last_ts"],
            }
        return stats

    def _row_to_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        # Parse JSON fields safely
        try:
            d["metadata"] = json.loads(d.get("meta") or "{}")
        except Exception:
            d["metadata"] = {}
        try:
            d["attachments"] = json.loads(d.get("attachments") or "[]")
        except Exception:
            d["attachments"] = []

        # Provide dual-key access for seamless compatibility
        d["sender"] = d.get("sender_name")
        d["text"] = d.get("content")
        return d

    def close(self) -> None:
        """Closes thread-local connection."""
        if hasattr(self._local, "conn") and self._local.conn is not None:
            try:
                self._local.conn.close()
            except Exception:
                pass
            self._local.conn = None


def get_messages_db(db_path: Path | str | None = None) -> MessagesDBManager:
    return MessagesDBManager.get_instance(db_path=db_path)


# Backward-compatible aliases
get_chats_db = get_messages_db
ChatsDBManager = MessagesDBManager
