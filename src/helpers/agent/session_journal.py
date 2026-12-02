"""
A.Y.U. Durable Agent Run Journal & Session Resume (session_journal.py)
══════════════════════════════════════════════════════════════════════
Persists `DevAgent` task snapshots into SQLite via `core/sqlite_safe.py`
(`open_resilient_sqlite`) so long autonomous runs can be inspected or resumed:
1. Stores `(run_id, goal, status, transcript_json, checklist_json, step_log_json, updated_at)`.
2. On `load_for_resume(run_id)`: repairs lone surrogates and seals any dangling
   `assistant(tool_calls)` before returning the clean transcript.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.config import LOGS_DIR
from core.sqlite_safe import open_resilient_sqlite
from helpers.agent.transcript_hygiene import (
    scrub_transcript_surrogates,
    seal_dangling_tool_calls,
)

logger = logging.getLogger("AYU.Agent.SessionJournal")

DEFAULT_JOURNAL_DB = LOGS_DIR / "agent_runs.db"

_CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS agent_runs (
    run_id TEXT PRIMARY KEY,
    goal TEXT NOT NULL,
    status TEXT NOT NULL,
    transcript_json TEXT NOT NULL,
    checklist_json TEXT NOT NULL,
    step_log_json TEXT NOT NULL,
    updated_at REAL NOT NULL
)
"""


class AgentRunJournal:
    """Resilient SQLite journal for persisting and resuming `DevAgent` runs."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = Path(db_path) if db_path else DEFAULT_JOURNAL_DB
        self._init_schema()

    def _connect(self):
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        return open_resilient_sqlite(self.db_path)

    def _init_schema(self) -> None:
        conn = self._connect()
        try:
            conn.execute(_CREATE_TABLE_SQL)
            conn.commit()
        finally:
            conn.close()

    def save_snapshot(
        self,
        run_id: str,
        *,
        goal: str,
        status: str,
        transcript: List[Dict[str, Any]],
        checklist: Optional[List[Dict[str, Any]]] = None,
        step_log: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        """Persist current run state atomically."""
        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT INTO agent_runs (run_id, goal, status, transcript_json, checklist_json, step_log_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    goal = excluded.goal,
                    status = excluded.status,
                    transcript_json = excluded.transcript_json,
                    checklist_json = excluded.checklist_json,
                    step_log_json = excluded.step_log_json,
                    updated_at = excluded.updated_at
                """,
                (
                    str(run_id),
                    str(goal),
                    str(status),
                    json.dumps(transcript, ensure_ascii=False, default=str),
                    json.dumps(checklist or [], ensure_ascii=False, default=str),
                    json.dumps(step_log or [], ensure_ascii=False, default=str),
                    time.time(),
                ),
            )
            conn.commit()
        finally:
            conn.close()

    def load_for_resume(self, run_id: str) -> Optional[Dict[str, Any]]:
        """Load and repair a persisted run snapshot for clean continuation."""
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT run_id, goal, status, transcript_json, checklist_json, step_log_json, updated_at "
                "FROM agent_runs WHERE run_id = ?",
                (str(run_id),),
            ).fetchone()
            if row is None:
                return None
            transcript = json.loads(row[3] or "[]")
            if isinstance(transcript, list):
                scrub_transcript_surrogates(transcript)
                seal_dangling_tool_calls(transcript, "[Previous run interrupted; resuming.]")
            else:
                transcript = []
            return {
                "run_id": row[0],
                "goal": row[1],
                "status": row[2],
                "transcript": transcript,
                "checklist": json.loads(row[4] or "[]"),
                "step_log": json.loads(row[5] or "[]"),
                "updated_at": float(row[6] or 0.0),
            }
        finally:
            conn.close()


__all__ = [
    "AgentRunJournal",
    "DEFAULT_JOURNAL_DB",
]

