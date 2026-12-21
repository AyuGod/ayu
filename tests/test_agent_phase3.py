"""Unit tests for Phase 3 upgrades to `helpers.agent`."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from helpers.agent.context.context_engine import offload_images_on_overflow
from helpers.agent.core.profiles import MINIMAL_FRONTIER_PROMPT, resolve_profile
from helpers.agent.memory.session_journal import AgentRunJournal
from helpers.agent.memory.session_recall import SessionRecallIndex, execute_recall_tool
from helpers.agent.memory.working_memory import WorkingMemoryFile, execute_working_memory_tool


def test_resolve_profile_modes_and_invalid() -> None:
    g = resolve_profile(None)
    assert g.name == "guarded"
    assert g.verify_on_stop is True
    assert g.allowed_tools is None

    mf = resolve_profile("minimal-frontier")
    assert mf.system_prompt_override == MINIMAL_FRONTIER_PROMPT
    assert mf.verify_on_stop is False
    assert mf.enable_progress_reminders is False

    res = resolve_profile("research")
    assert res.allowed_tools is not None
    assert "read_file" in res.allowed_tools
    assert "write_file" not in res.allowed_tools
    assert "bash__run_script" not in res.allowed_tools

    ver = resolve_profile("verifier")
    assert ver.allowed_tools is not None
    assert "bash__run_script" in ver.allowed_tools
    assert "write_file" not in ver.allowed_tools
    assert ver.verify_on_stop is True

    with pytest.raises(ValueError, match="Unknown agent profile"):
        resolve_profile("does-not-exist")


def test_working_memory_file_caps_and_injection(tmp_path: Path) -> None:
    wm = WorkingMemoryFile(tmp_path / "working_memory.md", max_chars=200)
    assert wm.read() == ""
    assert wm.render_injection_block() == ""

    ok, _ = wm.write("Key file: auth.py")
    assert ok
    ok, _ = wm.append("Root cause: expired token check.")
    assert ok
    block = wm.render_injection_block()
    assert "[WORKING MEMORY" in block
    assert "auth.py" in block
    assert "expired token check" in block

    # Over-cap write and append are rejected
    ok, msg = wm.write("x" * 201)
    assert not ok
    assert "cap" in msg.lower()
    ok, _ = wm.append("y" * 200)
    assert not ok

    res = execute_working_memory_tool({"action": "read"}, memory=wm)
    assert res["success"] is True
    assert "auth.py" in res["output"]


def test_session_recall_fts5_and_journal_auto_indexing(tmp_path: Path) -> None:
    db_path = tmp_path / "runs.db"
    journal = AgentRunJournal(db_path=db_path)
    journal.save_snapshot(
        "run_alpha",
        goal="Fix pytest UnicodeDecodeError on Windows",
        status="completed",
        transcript=[
            {"role": "user", "content": "Fix UnicodeDecodeError in loader.py"},
            {"role": "assistant", "content": "Added encoding='utf-8' in loader.py and pytest passed."},
        ],
    )

    recall = SessionRecallIndex(db_path=db_path)
    hits = recall.search("UnicodeDecodeError", limit=5)
    assert len(hits) == 1
    assert hits[0]["run_id"] == "run_alpha"
    assert hits[0]["status"] == "completed"

    # Punctuation-heavy query falls back gracefully instead of crashing FTS5
    safe_hits = recall.search('encoding="utf-8" (loader.py):::', limit=5)
    assert len(safe_hits) == 1

    tool_res = execute_recall_tool({"query": "UnicodeDecodeError"}, recall=recall)
    assert tool_res["success"] is True
    assert "run_alpha" in tool_res["output"]


def test_offload_images_on_overflow_strips_images_keeps_text() -> None:
    messages = [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "Inspect this screenshot"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAA"}},
            ],
        },
        {
            "role": "user",
            "content": [
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,BBB"}},
            ],
        },
    ]
    cleaned, evicted = offload_images_on_overflow(messages)
    assert evicted == 2
    assert cleaned[0]["content"] == [{"type": "text", "text": "Inspect this screenshot"}]
    assert "image offloaded" in cleaned[1]["content"]

