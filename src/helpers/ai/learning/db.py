"""
src/helpers/ai/learning/db.py
═══════════════════════════════════════════════════════════════════════════════
Dedicated SQLite Connection Manager & Migration Engine for Learning & Doubts.
Database file: src/helpers/ai/learning/.db/learning.db

Ensures:
- Thread-safe thread-local connections with WAL mode.
- Automatic schema creation and versioned migrations.
- Complete isolation from cognitive.db and memory.db.
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import contextlib
import logging
import sqlite3
import threading
from collections.abc import Generator
from pathlib import Path

try:
    from core.config import LEARNING_DB_PATH
except ImportError:
    LEARNING_DB_PATH = (
        Path(__file__).resolve().parents[3]
        / "helpers"
        / "ai"
        / "learning"
        / ".db"
        / "learning.db"
    )

logger = logging.getLogger("AYU.Helpers.AI.Learning.DB")


class LearningDBManager:
    """Thread-safe SQLite manager for the isolated Learning & Mistake Vault."""

    _instance: LearningDBManager | None = None
    _singleton_lock = threading.RLock()

    def __init__(self, db_path: str | Path | None = None):
        self.db_path = Path(db_path) if db_path else LEARNING_DB_PATH
        self._lock = threading.RLock()
        self._local = threading.local()
        self._initialize_database()

    @classmethod
    def get_instance(cls, db_path: str | Path | None = None) -> LearningDBManager:
        with cls._singleton_lock:
            if cls._instance is None:
                cls._instance = cls(db_path)
            return cls._instance

    def get_connection(self) -> sqlite3.Connection:
        """Retrieves or creates a thread-local SQLite connection with resilient WAL mode."""
        conn = getattr(self._local, "conn", None)
        if conn is None:
            try:
                from core.sqlite_safe import open_resilient_sqlite

                conn = open_resilient_sqlite(
                    self.db_path,
                    timeout=30.0,
                    check_same_thread=False,
                    row_factory=sqlite3.Row,
                    label="ai_learning.db",
                )
            except ImportError:
                conn = sqlite3.connect(
                    str(self.db_path),
                    timeout=30.0,
                    check_same_thread=False,
                )
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA journal_mode = WAL;")
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.execute("PRAGMA busy_timeout = 30000;")
            self._local.conn = conn
        return conn

    @contextlib.contextmanager
    def cursor(self) -> Generator[sqlite3.Cursor, None, None]:
        """Context manager providing a transactional cursor."""
        conn = self.get_connection()
        cur = conn.cursor()
        try:
            yield cur
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cur.close()

    def _initialize_database(self) -> None:
        """Runs initial schema migration to establish tables and indexes."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            conn = self.get_connection()
            with conn:
                conn.executescript("""
                    -- Master Canonical Entities
                    CREATE TABLE IF NOT EXISTS canonical_entities (
                        entity_id TEXT PRIMARY KEY,
                        canonical_value TEXT NOT NULL,
                        entity_type TEXT NOT NULL,
                        description TEXT,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    );

                    -- Dynamic Learned Aliases
                    CREATE TABLE IF NOT EXISTS entity_aliases (
                        alias_id INTEGER PRIMARY KEY AUTOINCREMENT,
                        entity_id TEXT NOT NULL,
                        raw_alias TEXT NOT NULL COLLATE NOCASE,
                        confidence REAL DEFAULT 1.0,
                        source TEXT NOT NULL,
                        trust_tier TEXT DEFAULT 'PROVISIONAL',
                        usage_count INTEGER DEFAULT 1,
                        success_count INTEGER DEFAULT 0,
                        penalty_count INTEGER DEFAULT 0,
                        last_used_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        last_penalized_at TIMESTAMP,
                        FOREIGN KEY(entity_id) REFERENCES canonical_entities(entity_id) ON DELETE CASCADE,
                        UNIQUE(raw_alias, entity_id)
                    );

                    CREATE INDEX IF NOT EXISTS idx_aliases_raw
                    ON entity_aliases(raw_alias COLLATE NOCASE);

                    -- Failure & Post-Mortem Incident Log
                    CREATE TABLE IF NOT EXISTS learning_failures (
                        failure_id TEXT PRIMARY KEY,
                        timestamp REAL NOT NULL,
                        trigger_intent TEXT NOT NULL,
                        faulty_target TEXT NOT NULL,
                        error_type TEXT NOT NULL,
                        actual_target TEXT,
                        root_cause TEXT,
                        resolved_via TEXT NOT NULL,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    );

                    CREATE INDEX IF NOT EXISTS idx_failures_target
                    ON learning_failures(faulty_target);

                    -- Dynamic Preventive Guard Rules
                    CREATE TABLE IF NOT EXISTS learning_rules (
                        rule_id TEXT PRIMARY KEY,
                        rule_type TEXT NOT NULL,
                        match_pattern TEXT NOT NULL,
                        action_payload TEXT NOT NULL,
                        active BOOLEAN DEFAULT 1,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    );

                    CREATE INDEX IF NOT EXISTS idx_rules_type
                    ON learning_rules(rule_type, active);
                """)

                # Automatic dynamic column migration for existing databases
                try:
                    columns = {
                        row["name"]
                        for row in conn.execute("PRAGMA table_info(entity_aliases)").fetchall()
                    }
                    if "trust_tier" not in columns:
                        conn.execute("ALTER TABLE entity_aliases ADD COLUMN trust_tier TEXT DEFAULT 'PROVISIONAL'")
                    if "success_count" not in columns:
                        conn.execute("ALTER TABLE entity_aliases ADD COLUMN success_count INTEGER DEFAULT 0")
                    if "penalty_count" not in columns:
                        conn.execute("ALTER TABLE entity_aliases ADD COLUMN penalty_count INTEGER DEFAULT 0")
                    if "last_penalized_at" not in columns:
                        conn.execute("ALTER TABLE entity_aliases ADD COLUMN last_penalized_at TIMESTAMP")
                except Exception as mig_err:
                    logger.debug("[LearningDB] Migration verification note: %s", mig_err)
        logger.info("[LearningDB] Initialized dedicated learning database at: %s", self.db_path)


__all__ = [
    "LEARNING_DB_PATH",
    "LearningDBManager",
]
