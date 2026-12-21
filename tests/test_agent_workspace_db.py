"""Tests for isolated default agent workspace & unified SQLite DB."""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from core.config import AGENT_WORKSPACE_DIR, PROJECT_ROOT
from helpers.agent.core.autonomous_runner import DevAgent
from helpers.agent.memory.goal_tracker import AgentGoalStore
from helpers.agent.memory.session_journal import AgentRunJournal, DEFAULT_JOURNAL_DB
from helpers.agent.memory.session_recall import SessionRecallIndex
from helpers.agent.orchestration.task_board import SharedTaskBoard


def test_dev_agent_defaults_to_isolated_workspace() -> None:
    agent = DevAgent(include_mcp=False, deferred_tools=False)
    assert agent.workspace_root == AGENT_WORKSPACE_DIR
    assert agent.workspace_root != PROJECT_ROOT
    assert ".logs" in str(agent.workspace_root)
    assert agent.workspace_root.is_dir()


def test_unified_sqlite_db_stores_runs_goals_fts_and_task_board(tmp_path: Path) -> None:
    db_path = tmp_path / "agent_runs.db"

    # Simulate legacy table without task_board_json
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE agent_runs (
            run_id TEXT PRIMARY KEY,
            goal TEXT NOT NULL,
            status TEXT NOT NULL,
            transcript_json TEXT NOT NULL,
            checklist_json TEXT NOT NULL,
            step_log_json TEXT NOT NULL,
            updated_at REAL NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()

    journal = AgentRunJournal(db_path=db_path)
    goals = AgentGoalStore(db_path=db_path)
    recall = SessionRecallIndex(db_path=db_path)

    board = SharedTaskBoard()
    t1 = board.create("Analyze module")
    board.claim(t1.id, "parent")
    board.complete(t1.id, "Found issue")

    journal.save_snapshot(
        "unified_1",
        goal="Fix login timeout",
        status="completed",
        transcript=[{"role": "user", "content": "Fix login timeout"}],
        task_board=board.to_list(),
    )
    goals.create("Ship v2", max_rounds=5)

    loaded = journal.load_for_resume("unified_1")
    assert loaded is not None
    assert len(loaded["task_board"]) == 1
    assert loaded["task_board"][0]["title"] == "Analyze module"
    assert loaded["task_board"][0]["status"] == "done"

    assert len(recall.search("timeout")) == 1

    summary = journal.get_db_summary()
    assert summary["runs"] == 1
    assert summary["goals"] == 1
    assert summary["fts_docs"] == 1
    assert summary["size_bytes"] > 0
    assert DEFAULT_JOURNAL_DB.name == "agent_runs.db"

