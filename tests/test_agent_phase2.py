"""Unit tests for Phase 2 upgrades to `helpers.agent`."""

from __future__ import annotations

import asyncio
import sqlite3
import sys
from pathlib import Path
from typing import Any

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from helpers.agent.memory.goal_tracker import (
    AgentGoalStore,
    GoalRoundDriver,
    execute_goal_manage_tool,
)
from helpers.agent.memory.session_journal import AgentRunJournal
from helpers.agent.orchestration.subagent_spawner import AyuSubagentSpawner, SubtaskRequest
from helpers.agent.orchestration.task_board import SharedTaskBoard, execute_team_board_tool


def test_journal_backup_fallback_and_recovered_turn(tmp_path: Path) -> None:
    db_path = tmp_path / "runs.db"
    # Simulate legacy schema without last_good_transcript_json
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
    journal.save_snapshot(
        "run_1",
        goal="Fix auth",
        status="running",
        transcript=[{"role": "user", "content": "Fix auth"}],
        step_log=[{"turn": 1, "tool": "read_file"}, {"turn": 4, "tool": "edit_file"}],
    )

    # Corrupt primary transcript_json directly in SQLite
    conn = sqlite3.connect(db_path)
    conn.execute("UPDATE agent_runs SET transcript_json = '{broken json' WHERE run_id = 'run_1'")
    conn.commit()
    conn.close()

    loaded = journal.load_for_resume("run_1")
    assert loaded is not None
    assert loaded["recovered_from_backup"] is True
    assert loaded["recovered_turn"] == 4
    assert loaded["transcript"] == [{"role": "user", "content": "Fix auth"}]

    runs = journal.list_runs(status="running", limit=10)
    assert len(runs) == 1
    assert runs[0]["run_id"] == "run_1"


def test_shared_task_board_dependencies_and_roundtrip() -> None:
    board = SharedTaskBoard()
    t1 = board.create("Edit auth.py")
    t2 = board.create("Run pytest", blocked_by=[t1.id])

    # t2 is blocked until t1 is done
    ok, msg = board.claim(t2.id, "child_a")
    assert not ok
    assert "blocked" in msg.lower()
    assert [t.id for t in board.ready_tasks()] == [t1.id]

    ok, _ = board.claim(t1.id, "parent")
    assert ok
    ok, _ = board.complete(t1.id, "Patched login check")
    assert ok

    # Now t2 is unblocked
    assert [t.id for t in board.ready_tasks()] == [t2.id]
    ok, _ = board.claim(t2.id, "child_a")
    assert ok
    res = execute_team_board_tool(
        {"action": "complete", "task_id": t2.id, "result": "All green"},
        board=board,
        agent_id="child_a",
    )
    assert res["success"] is True

    restored = SharedTaskBoard()
    restored.load_items(board.to_list())
    formatted = restored.format_board()
    assert "[DONE] #1: Edit auth.py" in formatted
    assert "[DONE] #2: Run pytest" in formatted


def test_goal_store_and_round_driver_completes(tmp_path: Path) -> None:
    db_path = tmp_path / "goals.db"
    store1 = AgentGoalStore(db_path=db_path)
    goal = store1.create("Refactor parser", title="Parser", max_rounds=5)

    # Confirm persistence across separate store instances
    store2 = AgentGoalStore(db_path=db_path)
    fetched = store2.get(goal.goal_id)
    assert fetched is not None
    assert fetched.status == "active"

    prompts_seen: list[str] = []

    class _FakeAgent:
        def __init__(self, **kwargs: Any) -> None:
            self.kwargs = kwargs

        async def run(self, prompt: str) -> dict[str, Any]:
            prompts_seen.append(prompt)
            if len(prompts_seen) == 1:
                execute_goal_manage_tool(
                    {"action": "update", "progress_summary": "Round 1 split lexer."},
                    goal_store=self.kwargs["goal_store"],
                    goal_id=self.kwargs["active_goal_id"],
                )
                return {"success": False, "turns": 5, "summary": "Round 1 partial"}
            execute_goal_manage_tool(
                {"action": "complete", "progress_summary": "Parser refactored and tested."},
                goal_store=self.kwargs["goal_store"],
                goal_id=self.kwargs["active_goal_id"],
            )
            return {"success": True, "turns": 3, "summary": "Done"}

    board = SharedTaskBoard()
    board.create("Split lexer module")
    driver = GoalRoundDriver(
        goal_store=store2,
        workspace_root=tmp_path,
        turns_per_round=12,
        agent_factory=lambda **kw: _FakeAgent(**kw),
    )
    outcome = asyncio.run(driver.run_goal(goal.goal_id, task_board=board))
    assert outcome["success"] is True
    assert outcome["status"] == "completed"
    assert outcome["rounds_completed"] == 2
    assert "Round 1 split lexer." in prompts_seen[1]
    assert "Split lexer module" in prompts_seen[1]


def test_goal_round_driver_respects_max_rounds_and_blocked(tmp_path: Path) -> None:
    store = AgentGoalStore(db_path=tmp_path / "goals2.db")
    g1 = store.create("Never finishes", max_rounds=2)

    class _StubAgent:
        def __init__(self, **kwargs: Any) -> None:
            self.kwargs = kwargs

        async def run(self, prompt: str) -> dict[str, Any]:
            return {"success": False, "turns": 2, "summary": "Still working"}

    driver = GoalRoundDriver(
        goal_store=store,
        workspace_root=tmp_path,
        agent_factory=lambda **kw: _StubAgent(**kw),
    )
    out1 = asyncio.run(driver.run_goal(g1.goal_id))
    assert out1["success"] is False
    assert out1["status"] == "max_rounds"
    assert out1["rounds_completed"] == 2

    g2 = store.create("Blocked task", max_rounds=5)

    class _BlockingAgent:
        def __init__(self, **kwargs: Any) -> None:
            self.kwargs = kwargs

        async def run(self, prompt: str) -> dict[str, Any]:
            self.kwargs["goal_store"].update(
                self.kwargs["active_goal_id"],
                status="blocked",
                progress_summary="Missing API key",
            )
            return {"success": False, "turns": 1, "summary": "Blocked"}

    driver2 = GoalRoundDriver(
        goal_store=store,
        workspace_root=tmp_path,
        agent_factory=lambda **kw: _BlockingAgent(**kw),
    )
    out2 = asyncio.run(driver2.run_goal(g2.goal_id))
    assert out2["success"] is False
    assert out2["status"] == "blocked"
    assert out2["rounds_completed"] == 1


def test_subagent_spawner_forwards_task_board_and_allows_in_readonly(tmp_path: Path) -> None:
    board = SharedTaskBoard()
    captured: dict[str, Any] = {}

    class _FakeChild:
        def __init__(self, **kwargs: Any) -> None:
            captured["board"] = kwargs.get("task_board")
            self.tools = [
                {"function": {"name": "read_file"}},
                {"function": {"name": "write_file"}},
                {"function": {"name": "team_board"}},
            ]
            self.valid_tool_names = {"read_file", "write_file", "team_board"}

        async def run(self, goal: str) -> dict[str, Any]:
            captured["tools"] = list(self.valid_tool_names)
            return {"success": True, "turns": 1, "summary": "Checked"}

    spawner = AyuSubagentSpawner(
        workspace_root=tmp_path,
        task_board=board,
        agent_factory=lambda **kw: _FakeChild(**kw),
    )
    res = asyncio.run(spawner.spawn(SubtaskRequest(goal="Audit", read_only=True)))
    assert res["success"] is True
    assert captured["board"] is board
    assert "team_board" in captured["tools"]
    assert "write_file" not in captured["tools"]

