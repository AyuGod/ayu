"""Regression tests for all P0 / P1 / P2 audit fixes in `helpers.agent`."""

from __future__ import annotations

import asyncio
import sqlite3
import sys
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from helpers.agent.core.autonomous_runner import _DESTRUCTIVE_PATTERN, DevAgent
from helpers.agent.context.context_engine import AyuContextCompactor, salvage_if_grown
from helpers.agent.guards.cycle_breaker import PROGRESS_TOOL_ALLOWLIST
from helpers.agent.memory.goal_tracker import AgentGoalStore, GoalRoundDriver
from helpers.agent.core.profiles import RESEARCH_TOOLS
from helpers.agent.memory.session_journal import AgentRunJournal
from helpers.agent.orchestration.subagent_spawner import _READ_ONLY_ALLOWED_TOOLS
from helpers.agent.context.token_window import AyuTokenWindow
from helpers.agent.tools.diagnostics.security_scanner import CodeRiskScanner
from helpers.agent.tools.editing.bundle_patcher import dry_run_patch_bundle, parse_patch_bundle
from helpers.agent.tools.file_workspace import (
    execute_edit_file,
    execute_read_file,
    execute_search_files,
    execute_write_file,
)
from helpers.agent.guards.watchdog import WallClockQuota


def test_p0_file_workspace_blocks_path_traversal(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP_SECRET", encoding="utf-8")

    r_read = execute_read_file("../secret.txt", workspace_root=ws)
    assert r_read["success"] is False
    assert r_read.get("needs_clarification") is True
    assert "clarify" in r_read["output"]
    assert "escapes workspace root" in r_read["output"]

    # Explicit user-approved opt-in succeeds
    r_read_ok = execute_read_file("../secret.txt", workspace_root=ws, allow_outside_workspace=True)
    assert r_read_ok["success"] is True
    assert "TOP_SECRET" in r_read_ok["output"]

    r_write = execute_write_file("../evil.txt", "boom", workspace_root=ws)
    assert r_write["success"] is False
    assert not (tmp_path / "evil.txt").exists()

    r_edit = execute_edit_file("../secret.txt", "TOP_SECRET", "HACKED", workspace_root=ws)
    assert r_edit["success"] is False
    assert secret.read_text(encoding="utf-8") == "TOP_SECRET"

    r_search = execute_search_files("TOP_SECRET", path="..", workspace_root=ws)
    assert r_search["success"] is False


def test_p0_bundle_patcher_blocks_path_traversal(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    secret = tmp_path / "secret.txt"
    secret.write_text("hello\n", encoding="utf-8")

    patch_text = "*** Begin Patch\n*** Update File: ../secret.txt\n@@\n-hello\n+hacked\n*** End Patch\n"
    ops, err = parse_patch_bundle(patch_text)
    assert err is None
    errors, staged = dry_run_patch_bundle(ops, ws)
    assert not staged
    assert any("CLARIFICATION REQUIRED" in e and "clarify" in e for e in errors)


def test_p0_journal_scrubs_surrogates_and_falls_back_on_empty(tmp_path: Path) -> None:
    db_path = tmp_path / "journal.db"
    j = AgentRunJournal(db_path=db_path)

    # Lone surrogate does not raise UnicodeEncodeError on save
    j.save_snapshot(
        "r_surrogate",
        goal="Handle surrogate",
        status="running",
        transcript=[{"role": "user", "content": "bad\ud800surrogate"}],
    )
    loaded = j.load_for_resume("r_surrogate")
    assert loaded is not None
    assert "\ud800" not in str(loaded["transcript"])

    # Empty write leaves last_good intact AND load_for_resume falls back
    j.save_snapshot("r_empty", goal="Keep backup", status="running", transcript=[])
    # First seed a good snapshot, then overwrite primary with []
    j.save_snapshot(
        "r_empty",
        goal="Keep backup",
        status="running",
        transcript=[{"role": "user", "content": "real content"}],
    )
    conn = sqlite3.connect(db_path)
    conn.execute("UPDATE agent_runs SET transcript_json = '[]' WHERE run_id = 'r_empty'")
    conn.commit()
    conn.close()

    recovered = j.load_for_resume("r_empty")
    assert recovered is not None
    assert recovered["recovered_from_backup"] is True
    assert recovered["transcript"] == [{"role": "user", "content": "real content"}]


def test_p0_ask_side_question_drops_dangling_assistant_tool_calls(tmp_path: Path) -> None:
    agent = DevAgent(workspace_root=tmp_path, include_mcp=False, deferred_tools=False, run_id="sq_test")
    agent._live_messages = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "run check"},
        {"role": "assistant", "content": "Running tool", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "name": "read_file", "content": "data"},
    ]
    captured: dict[str, Any] = {}

    async def _fake_llm(**kwargs: Any) -> Any:
        captured["messages"] = kwargs["messages"]
        return type("Resp", (), {"content": "Answer", "tool_calls": [], "finish_reason": "stop", "usage_tokens": {}})()

    with patch("helpers.agent.core.autonomous_runner.dispatch_llm_completion", new=AsyncMock(side_effect=_fake_llm)):
        ans = asyncio.run(agent.ask_side_question("What happened?"))

    assert ans == "Answer"
    msgs = captured["messages"]
    assert not any(m.get("tool_calls") for m in msgs)
    assert msgs[-1]["role"] == "user"
    assert agent.working_memory.path.name == "sq_test.md"


def test_p0_destructive_pattern_expanded() -> None:
    assert _DESTRUCTIVE_PATTERN.search("rm -r -f /tmp/dir")
    assert _DESTRUCTIVE_PATTERN.search("python -c 'import shutil; shutil.rmtree(\"x\")'")
    assert _DESTRUCTIVE_PATTERN.search("Remove-Item foo.txt -Force")


def test_p1_context_engine_salvage_and_length_truncation_and_threshold() -> None:
    # salvage_if_grown never duplicates on small transcripts
    small = [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}]
    orig = [{"role": "user", "content": "x" * 100}, {"role": "assistant", "content": "y" * 100}]
    salvaged = salvage_if_grown(orig, small, protect_head=2, protect_tail=2)
    assert len(salvaged) == 2

    # compact_transcript discards truncated digest and respects custom threshold_ratio
    comp = AyuContextCompactor(context_budget_tokens=4_000)
    comp.threshold_ratio = 0.50

    async def _trunc_summarizer(_msgs: list[dict[str, Any]]) -> tuple[str, str]:
        return ("TRUNCATED HALF SUMMARY", "length")

    big_msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "u" * 4_500},
        {"role": "assistant", "content": "a" * 4_500},
        {"role": "user", "content": "tail"},
    ]
    out = asyncio.run(comp.compact_transcript(big_msgs, summarizer=_trunc_summarizer, force=True, protect_head=1, protect_tail=1))
    joined = "\n".join(str(m.get("content") or "") for m in out)
    assert "TRUNCATED HALF SUMMARY" not in joined


def test_p1_security_scanner_os_system_aliases_and_js_comments() -> None:
    sc = CodeRiskScanner()

    # os.system() is now detected
    f_os = sc.scan("a.py", "import os\nos.system('dir')\n")
    assert any(f.rule_id == "py-shell-injection" for f in f_os)

    # from os import system and import pickle as p
    f_from = sc.scan("b.py", "from os import system\nsystem('ls')\n")
    assert any(f.rule_id == "py-shell-injection" for f in f_from)

    f_alias = sc.scan("c.py", "import pickle as p\np.loads(data)\n")
    assert any(f.rule_id == "py-unsafe-pickle" for f in f_alias)

    f_from_pickle = sc.scan("d.py", "from pickle import loads\nloads(data)\n")
    assert any(f.rule_id == "py-unsafe-pickle" for f in f_from_pickle)

    # JS comments ignored, real eval reports line > 0
    f_js_comment = sc.scan("e.js", "// el.innerHTML = x; eval(y)\nconst ok = 1;\n")
    assert f_js_comment == []

    f_js_real = sc.scan("f.js", "const a = 1;\nconst b = eval(str);\n")
    eval_hits = [f for f in f_js_real if f.rule_id == "js-eval"]
    assert len(eval_hits) == 1
    assert eval_hits[0].line == 2


def test_p2_hardening_checks(tmp_path: Path) -> None:
    # watchdog uses configured wrapup_ratio percentage
    wq = WallClockQuota(max_wall_seconds=10.0, wrapup_ratio=0.70)
    wq.started_at -= 7.5
    notice = wq.pop_wrapup_notice()
    assert "Over 70%" in notice

    # unified read-only tools set
    assert _READ_ONLY_ALLOWED_TOOLS is RESEARCH_TOOLS

    # cycle breaker narrowed progress allowlist
    assert "bash__run_script" not in PROGRESS_TOOL_ALLOWLIST
    assert "ayu_exec_code" not in PROGRESS_TOOL_ALLOWLIST

    # token_window meter survives post-init zero budget
    tw = AyuTokenWindow(context_budget_tokens=10_000)
    tw.context_budget_tokens = 0
    assert "[ayu] turn 1/5" in tw.format_meter_line(turn=1, max_turns=5, elapsed_s=1.0)

    # GoalRoundDriver catches agent crash and marks goal blocked
    store = AgentGoalStore(db_path=tmp_path / "goals.db")
    goal = store.create("Crash test", max_rounds=3)

    class _CrashingAgent:
        def __init__(self, **_kw: Any) -> None:
            pass

        async def run(self, _prompt: str) -> dict[str, Any]:
            raise RuntimeError("boom")

    driver = GoalRoundDriver(
        goal_store=store,
        workspace_root=tmp_path,
        agent_factory=lambda **kw: _CrashingAgent(**kw),
    )
    out = asyncio.run(driver.run_goal(goal.goal_id))
    assert out["success"] is False
    assert out["status"] == "blocked"
    assert "boom" in out["summary"]
    assert out["rounds_completed"] == 1
