"""
A.Y.U. SQLite Schema Migration System for memory.db.
═════════════════════════════════════════════════════
Versioned, idempotent schema migrations applied in order.
Each migration is recorded in `migrations_applied` for auditability.
"""

from __future__ import annotations

import logging
import sqlite3
from typing import Any, Dict, List, Optional


# ── Migration Definitions (applied in list order) ────────────────────────────

MIGRATIONS: List[Dict[str, str]] = [
    {
        "version": "1.0.0",
        "description": "Base schema: conversations, messages, memory_kv, FTS5, triggers, indexes",
        "sql": """
            PRAGMA journal_mode = WAL;
            PRAGMA foreign_keys = ON;

            CREATE TABLE IF NOT EXISTS schema_info (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS conversations (
                id TEXT PRIMARY KEY,
                title TEXT,
                started_at TEXT NOT NULL DEFAULT (datetime('now')),
                ended_at TEXT,
                status TEXT NOT NULL DEFAULT 'active'
                    CHECK(status IN ('active', 'archived', 'deleted')),
                metadata TEXT
            );

            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id TEXT NOT NULL
                    REFERENCES conversations(id) ON DELETE CASCADE,
                role TEXT NOT NULL
                    CHECK(role IN ('user', 'assistant', 'system', 'tool')),
                content TEXT NOT NULL,
                timestamp TEXT NOT NULL DEFAULT (datetime('now')),
                tokens INTEGER DEFAULT 0,
                metadata TEXT
            );

            CREATE TABLE IF NOT EXISTS memory_kv (
                category TEXT NOT NULL,
                key TEXT NOT NULL,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT (datetime('now')),
                PRIMARY KEY (category, key)
            );

            CREATE INDEX IF NOT EXISTS idx_messages_conversation_id
                ON messages(conversation_id);
            CREATE INDEX IF NOT EXISTS idx_messages_timestamp
                ON messages(timestamp);
            CREATE INDEX IF NOT EXISTS idx_messages_role
                ON messages(role);
            CREATE INDEX IF NOT EXISTS idx_conversations_started_at
                ON conversations(started_at);
            CREATE INDEX IF NOT EXISTS idx_memory_kv_category
                ON memory_kv(category);

            CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
                content,
                content='messages',
                content_rowid='id'
            );

            CREATE TRIGGER IF NOT EXISTS messages_ai AFTER INSERT ON messages BEGIN
                INSERT INTO messages_fts(rowid, content)
                VALUES (new.id, new.content);
            END;

            CREATE TRIGGER IF NOT EXISTS messages_ad AFTER DELETE ON messages BEGIN
                INSERT INTO messages_fts(messages_fts, rowid, content)
                VALUES('delete', old.id, old.content);
            END;

            CREATE TRIGGER IF NOT EXISTS messages_au AFTER UPDATE ON messages BEGIN
                INSERT INTO messages_fts(messages_fts, rowid, content)
                VALUES('delete', old.id, old.content);
                INSERT INTO messages_fts(rowid, content)
                VALUES (new.id, new.content);
            END;

            INSERT OR IGNORE INTO schema_info (key, value)
                VALUES ('engine', 'A.Y.U Memory Subsystem');
        """,
    },
    {
        "version": "1.1.0",
        "description": "Add migration tracking table",
        "sql": """
            CREATE TABLE IF NOT EXISTS migrations_applied (
                version TEXT PRIMARY KEY,
                applied_at TEXT NOT NULL DEFAULT (datetime('now')),
                description TEXT
            );
        """,
    },
]


# ── Migration Runner ─────────────────────────────────────────────────────────


def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    """Checks whether a table exists in the database."""
    row = conn.execute(
        "SELECT count(*) FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,),
    ).fetchone()
    return bool(row and row[0] > 0)


def _get_applied_versions(conn: sqlite3.Connection) -> set:
    """Returns the set of already-applied migration versions."""
    if not _table_exists(conn, "migrations_applied"):
        return set()
    rows = conn.execute("SELECT version FROM migrations_applied").fetchall()
    return {r[0] for r in rows}


def get_current_version(conn: sqlite3.Connection) -> str:
    """Returns the current schema version from schema_info, or '0.0.0' if unknown."""
    if not _table_exists(conn, "schema_info"):
        return "0.0.0"
    try:
        row = conn.execute(
            "SELECT value FROM schema_info WHERE key = 'version'"
        ).fetchone()
        return row[0] if row else "0.0.0"
    except Exception:
        return "0.0.0"


def run_migrations(
    conn: sqlite3.Connection,
    logger: Optional[logging.Logger] = None,
) -> List[str]:
    """Applies pending schema migrations in order.

    For backward compatibility with existing databases that predate the
    migration system, the base v1.0.0 migration uses IF NOT EXISTS on all
    DDL statements, making it safe to re-apply on an already-initialized DB.

    Args:
        conn: An open SQLite connection.
        logger: Optional logger for progress messages.

    Returns:
        List of version strings that were applied in this run.
    """
    applied_versions = _get_applied_versions(conn)
    newly_applied: List[str] = []

    # For pre-migration databases: if tables exist but migrations_applied
    # doesn't, we still need to run all migrations (they use IF NOT EXISTS)
    # but mark them as applied.
    has_legacy_tables = (
        _table_exists(conn, "conversations")
        and not _table_exists(conn, "migrations_applied")
    )

    for migration in MIGRATIONS:
        version = migration["version"]
        description = migration["description"]

        if version in applied_versions:
            continue

        if logger:
            logger.info(
                "Applying migration v%s: %s", version, description
            )

        # Execute the migration SQL
        conn.executescript(migration["sql"])

        # Ensure migrations_applied table exists before recording
        # (it will exist after v1.1.0 runs, but for v1.0.0 we skip recording
        # and let v1.1.0 create the table, then backfill below)
        if _table_exists(conn, "migrations_applied"):
            conn.execute(
                """
                INSERT OR IGNORE INTO migrations_applied (version, description)
                VALUES (?, ?)
                """,
                (version, description),
            )

        newly_applied.append(version)

    # Backfill: if we just created migrations_applied, record all migrations
    if has_legacy_tables and _table_exists(conn, "migrations_applied"):
        for migration in MIGRATIONS:
            conn.execute(
                """
                INSERT OR IGNORE INTO migrations_applied (version, description)
                VALUES (?, ?)
                """,
                (migration["version"], migration["description"]),
            )

    # Update schema_info to reflect latest version
    if newly_applied:
        latest = MIGRATIONS[-1]["version"]
        conn.execute(
            """
            INSERT INTO schema_info (key, value, updated_at)
            VALUES ('version', ?, datetime('now'))
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = datetime('now')
            """,
            (latest,),
        )
        conn.commit()

        if logger:
            logger.info(
                "Migration complete. Schema at v%s (%d applied)",
                latest,
                len(newly_applied),
            )

    return newly_applied
