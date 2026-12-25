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
from typing import Any

from core.config import AGENT_ARCHIVE_DIR, AGENT_DB_PATH
from core.sqlite_safe import open_resilient_sqlite
from helpers.agent.context.transcript_hygiene import (
    scrub_transcript_surrogates,
    seal_dangling_tool_calls,
)

logger = logging.getLogger("AYU.Agent.SessionJournal")

DEFAULT_JOURNAL_DB = AGENT_DB_PATH

_CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS agent_runs (
    run_id TEXT PRIMARY KEY,
    goal TEXT NOT NULL,
    status TEXT NOT NULL,
    transcript_json TEXT NOT NULL,
    last_good_transcript_json TEXT NOT NULL DEFAULT '[]',
    checklist_json TEXT NOT NULL,
    task_board_json TEXT NOT NULL DEFAULT '[]',
    step_log_json TEXT NOT NULL,
    updated_at REAL NOT NULL
)
"""


def _is_valid_transcript_list(obj: Any) -> bool:
    return isinstance(obj, list) and all(isinstance(item, dict) for item in obj)


def _infer_recovered_turn(step_log: Any) -> int:
    if not isinstance(step_log, list):
        return 0
    best = 0
    for entry in step_log:
        if isinstance(entry, dict):
            try:
                best = max(best, int(entry.get("turn") or 0))
            except (TypeError, ValueError):
                continue
    return best


class AgentRunJournal:
    """Resilient SQLite journal for persisting and resuming `DevAgent` runs."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path else DEFAULT_JOURNAL_DB
        self._init_schema()

    def _connect(self):
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        return open_resilient_sqlite(self.db_path)

    def _init_schema(self) -> None:
        conn = self._connect()
        try:
            conn.execute(_CREATE_TABLE_SQL)
            cols = {row[1] for row in conn.execute("PRAGMA table_info(agent_runs)").fetchall()}
            if "last_good_transcript_json" not in cols:
                conn.execute(
                    "ALTER TABLE agent_runs ADD COLUMN last_good_transcript_json TEXT NOT NULL DEFAULT '[]'"
                )
            if "task_board_json" not in cols:
                conn.execute(
                    "ALTER TABLE agent_runs ADD COLUMN task_board_json TEXT NOT NULL DEFAULT '[]'"
                )
            conn.commit()
        finally:
            conn.close()

    def save_snapshot(
        self,
        run_id: str,
        *,
        goal: str,
        status: str,
        transcript: list[dict[str, Any]],
        checklist: list[dict[str, Any]] | None = None,
        task_board: list[dict[str, Any]] | None = None,
        step_log: list[dict[str, Any]] | None = None,
        summary: str = "",
        prune_on_complete: bool = True,
    ) -> None:
        """Persist current run state atomically, preserving the last validated transcript.

        When ``status == 'completed'`` and ``prune_on_complete`` is True, the full
        transcript is indexed into FTS5 first and then the heavy JSON blobs
        (``transcript_json``, ``last_good_transcript_json``, ``step_log_json``) are
        cleared so only the compact archive + run metadata remain.
        """
        safe_transcript: list[dict[str, Any]] = []
        if isinstance(transcript, list):
            import copy
            safe_transcript = copy.deepcopy(transcript)
            scrub_transcript_surrogates(safe_transcript)
        valid = _is_valid_transcript_list(safe_transcript) and len(safe_transcript) > 0
        encoded_transcript = json.dumps(safe_transcript, ensure_ascii=False, default=str)
        encoded_checklist = json.dumps(checklist or [], ensure_ascii=False, default=str)
        encoded_board = json.dumps(task_board or [], ensure_ascii=False, default=str)
        encoded_steps = json.dumps(step_log or [], ensure_ascii=False, default=str)
        conn = self._connect()
        try:
            if valid:
                conn.execute(
                    """
                    INSERT INTO agent_runs (
                        run_id, goal, status, transcript_json, last_good_transcript_json,
                        checklist_json, task_board_json, step_log_json, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(run_id) DO UPDATE SET
                        goal = excluded.goal,
                        status = excluded.status,
                        transcript_json = excluded.transcript_json,
                        last_good_transcript_json = excluded.last_good_transcript_json,
                        checklist_json = excluded.checklist_json,
                        task_board_json = excluded.task_board_json,
                        step_log_json = excluded.step_log_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        str(run_id),
                        str(goal),
                        str(status),
                        encoded_transcript,
                        encoded_transcript,
                        encoded_checklist,
                        encoded_board,
                        encoded_steps,
                        time.time(),
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO agent_runs (
                        run_id, goal, status, transcript_json, last_good_transcript_json,
                        checklist_json, task_board_json, step_log_json, updated_at
                    )
                    VALUES (?, ?, ?, ?, '[]', ?, ?, ?, ?)
                    ON CONFLICT(run_id) DO UPDATE SET
                        goal = excluded.goal,
                        status = excluded.status,
                        transcript_json = excluded.transcript_json,
                        checklist_json = excluded.checklist_json,
                        task_board_json = excluded.task_board_json,
                        step_log_json = excluded.step_log_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        str(run_id),
                        str(goal),
                        str(status),
                        encoded_transcript,
                        encoded_checklist,
                        encoded_board,
                        encoded_steps,
                        time.time(),
                    ),
                )
            conn.commit()
            if status in ("completed", "failed", "exhausted", "timeout", "interrupted"):
                try:
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                except Exception:
                    pass
        finally:
            conn.close()

        indexed = False
        if status in ("completed", "failed", "exhausted", "timeout") and valid:
            try:
                from helpers.agent.memory.session_recall import SessionRecallIndex

                SessionRecallIndex(db_path=self.db_path).index_run(
                    run_id,
                    goal=goal,
                    status=status,
                    transcript=transcript,
                    summary=summary,
                )
                indexed = True
            except Exception as exc:
                logger.debug("[SessionJournal] FTS5 index skipped: %s", exc)

        if status == "completed" and prune_on_complete and indexed:
            try:
                archive_dir = self.db_path.parent / "archives" if self.db_path != DEFAULT_JOURNAL_DB else AGENT_ARCHIVE_DIR
                archive_dir.mkdir(parents=True, exist_ok=True)
                safe_name = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in str(run_id))[:120] or "run"
                archive_payload = {
                    "run_id": str(run_id),
                    "goal": str(goal),
                    "status": str(status),
                    "summary": str(summary or ""),
                    "checklist": checklist or [],
                    "task_board": task_board or [],
                    "archived_at": time.time(),
                }
                (archive_dir / f"{safe_name}.json").write_text(
                    json.dumps(archive_payload, indent=2, ensure_ascii=False, default=str),
                    encoding="utf-8",
                )
            except Exception as exc:
                logger.debug("[SessionJournal] Compact archive write skipped: %s", exc)

            prune_conn = self._connect()
            try:
                prune_conn.execute(
                    """
                    UPDATE agent_runs
                    SET transcript_json = '[]',
                        last_good_transcript_json = '[]',
                        step_log_json = '[]'
                    WHERE run_id = ?
                    """,
                    (str(run_id),),
                )
                prune_conn.commit()
                try:
                    prune_conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                except Exception:
                    pass
            except Exception as exc:
                logger.debug("[SessionJournal] Post-completion prune skipped: %s", exc)
            finally:
                prune_conn.close()

    def load_for_resume(self, run_id: str) -> dict[str, Any] | None:
        """Load and repair a persisted run snapshot, falling back to `last_good_transcript_json`."""
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT run_id, goal, status, transcript_json, last_good_transcript_json, "
                "checklist_json, task_board_json, step_log_json, updated_at "
                "FROM agent_runs WHERE run_id = ?",
                (str(run_id),),
            ).fetchone()
            if row is None:
                return None

            recovered_from_backup = False
            try:
                transcript = json.loads(row[3] or "[]")
                if not _is_valid_transcript_list(transcript):
                    raise ValueError("transcript is not a list of dicts")
                if len(transcript) == 0:
                    backup_candidate = json.loads(row[4] or "[]")
                    if _is_valid_transcript_list(backup_candidate) and len(backup_candidate) > 0:
                        logger.warning(
                            "[SessionJournal] Empty primary transcript for run '%s'; falling back to last_good snapshot.",
                            run_id,
                        )
                        transcript = backup_candidate
                        recovered_from_backup = True
            except (ValueError, TypeError) as exc:
                logger.warning(
                    "[SessionJournal] Corrupt transcript for run '%s' (%s); falling back to last_good snapshot.",
                    run_id,
                    exc,
                )
                recovered_from_backup = True
                try:
                    transcript = json.loads(row[4] or "[]")
                except (ValueError, TypeError):
                    transcript = []
                if not _is_valid_transcript_list(transcript):
                    transcript = []

            scrub_transcript_surrogates(transcript)
            seal_dangling_tool_calls(transcript, "[Previous run interrupted; resuming.]")

            try:
                checklist = json.loads(row[5] or "[]")
            except (ValueError, TypeError):
                checklist = []
            try:
                task_board = json.loads(row[6] or "[]")
            except (ValueError, TypeError):
                task_board = []
            try:
                step_log = json.loads(row[7] or "[]")
            except (ValueError, TypeError):
                step_log = []

            return {
                "run_id": row[0],
                "goal": row[1],
                "status": row[2],
                "transcript": transcript,
                "checklist": checklist if isinstance(checklist, list) else [],
                "task_board": task_board if isinstance(task_board, list) else [],
                "step_log": step_log if isinstance(step_log, list) else [],
                "recovered_turn": _infer_recovered_turn(step_log),
                "recovered_from_backup": recovered_from_backup,
                "updated_at": float(row[8] or 0.0),
            }
        finally:
            conn.close()

    def list_runs(
        self,
        *,
        status: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """List recent run summaries without loading full transcripts."""
        safe_limit = max(1, min(200, int(limit)))
        conn = self._connect()
        try:
            if status:
                rows = conn.execute(
                    "SELECT run_id, goal, status, updated_at FROM agent_runs "
                    "WHERE status = ? ORDER BY updated_at DESC LIMIT ?",
                    (str(status), safe_limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT run_id, goal, status, updated_at FROM agent_runs "
                    "ORDER BY updated_at DESC LIMIT ?",
                    (safe_limit,),
                ).fetchall()
            return [
                {
                    "run_id": r[0],
                    "goal": r[1],
                    "status": r[2],
                    "updated_at": float(r[3] or 0.0),
                }
                for r in rows
            ]
        finally:
            conn.close()


    def get_db_summary(self) -> dict[str, Any]:
        """Return row counts across the unified SQLite DB and file size in bytes."""
        conn = self._connect()
        try:
            def _safe_count(table: str) -> int:
                try:
                    row = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
                    return int(row[0] or 0) if row else 0
                except Exception:
                    return 0

            size_bytes = self.db_path.stat().st_size if self.db_path.is_file() else 0
            return {
                "db_path": str(self.db_path),
                "size_bytes": size_bytes,
                "runs": _safe_count("agent_runs"),
                "goals": _safe_count("agent_goals"),
                "fts_docs": _safe_count("agent_runs_fts"),
            }
        finally:
            conn.close()


__all__ = [
    "AgentRunJournal",
    "DEFAULT_JOURNAL_DB",
]

