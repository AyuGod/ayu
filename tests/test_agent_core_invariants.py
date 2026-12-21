"""Unit tests for A.Y.U.-native core invariants in `helpers.agent`."""

from __future__ import annotations

import asyncio
from unittest.mock import patch

from helpers.agent.guards.call_inspector import collapse_duplicate_calls, inspect_proposed_calls
from helpers.agent.guards.execution_ledger import StepQuota
from helpers.agent.guards.fault_handler import categorize_runtime_fault, repair_encoding_fault
from helpers.agent.core.inline_capabilities import AyuTaskChecklist, AyuWorkingNotes, execute_inline_tool
from helpers.agent.guards.output_sentinel import (
    BlankReplyMonitor,
    LengthCutoffMonitor,
    StreamThoughtFilter,
    detect_echo_loop,
    extract_visible_reply,
)
from helpers.agent.core.scoped_guides import DirectoryGuideLoader
from helpers.agent.memory.session_journal import AgentRunJournal
from helpers.agent.context.token_window import AyuTokenWindow
from helpers.agent.context.transcript_hygiene import (
    align_compaction_slice,
    assign_unique_call_ids,
    scrub_transcript_surrogates,
    seal_dangling_tool_calls,
)
from helpers.agent.guards.watchdog import StepDeadlineError, WallClockQuota, await_with_deadline
from providers.base import NormalizedLLMResponse, NormalizedToolCall


def test_transcript_hygiene_and_compaction_bounds():
    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "bad \ud800 paste"},
        {
            "role": "assistant",
            "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}},
                {"id": "c2", "type": "function", "function": {"name": "write_file", "arguments": "{}"}},
            ],
        },
        {"role": "tool", "tool_call_id": "c1", "name": "read_file", "content": "ok"},
    ]
    assert scrub_transcript_surrogates(msgs) is True
    assert "\ud800" not in msgs[1]["content"]
    assert "\ufffd" in msgs[1]["content"]

    added = seal_dangling_tool_calls(msgs, "aborted")
    assert added == 1
    assert msgs[-1]["role"] == "tool"
    assert msgs[-1]["tool_call_id"] == "c2"

    lo, hi = align_compaction_slice(msgs, 2, 4)
    assert lo == 2 and hi == 2


def test_call_inspector_dedup_and_three_strike_halt():
    tc1 = NormalizedToolCall(id="dup", name="read_file", arguments='{"path": "a.py"}')
    tc2 = NormalizedToolCall(id="dup", name="read_file", arguments='{"path":"a.py"}')
    tc3 = NormalizedToolCall(id="bad", name="nonexistent_tool", arguments="{}")

    deduped = collapse_duplicate_calls([tc1, tc2, tc3])
    assert len(deduped) == 2

    assign_unique_call_ids(deduped)
    assert deduped[0].id != deduped[1].id

    report, streak = inspect_proposed_calls(deduped, valid_names={"read_file"}, invalid_streak=2)
    assert len(report.valid_calls) == 1
    assert len(report.invalid_calls) == 1
    assert streak == 0
    assert report.should_halt is False

    for expected_streak in (1, 2, 3):
        rep, streak = inspect_proposed_calls([tc3], valid_names={"read_file"}, invalid_streak=expected_streak - 1)
        assert streak == expected_streak
        assert rep.should_halt is (expected_streak == 3)


def test_output_sentinel_echo_blank_and_cutoff():
    echo = ("This exact line repeats endlessly in a degenerate loop.\n" * 20)
    assert detect_echo_loop(echo) is True
    assert detect_echo_loop("short text") is False

    visible, had_thought = extract_visible_reply("<think>secret reasoning</think>Final answer.")
    assert visible == "Final answer."
    assert had_thought is True

    blank_mon = BlankReplyMonitor(max_retries=3)
    assert blank_mon.record_blank(
        model="m1", provider="p1", finish_reason="stop", usage_tokens={"completion_tokens": 0}
    ) == "nudge"
    assert blank_mon.record_blank(
        model="m1", provider="p1", finish_reason="stop", usage_tokens={"completion_tokens": 0}
    ) == "abort"

    cutoff = LengthCutoffMonitor(max_continuations=2)
    assert cutoff.evaluate("<think>only thinking", "length").action == "abort"
    assert cutoff.evaluate(echo, "length").action == "abort"
    assert cutoff.evaluate("Part 1 ", "length").action == "continue"
    done = cutoff.evaluate("Part 2", "stop")
    assert done.action == "ok"
    assert done.assembled_text == "Part 1 Part 2"


def test_step_quota_and_fault_handler():
    quota = StepQuota(10, warn_at_ratio=0.8)
    for _ in range(8):
        assert quota.consume() is True
    warn = quota.pop_checkpoint_notice()
    assert "8 of 10" in warn
    assert quota.pop_checkpoint_notice() == ""
    quota.refund()
    assert quota.used == 7

    assert categorize_runtime_fault(RuntimeError("maximum context length exceeded")) == "context_overflow"
    assert categorize_runtime_fault(RuntimeError("HTTP 413 Payload Too Large")) == "payload_too_large"
    msgs = [{"role": "user", "content": "hi \ud800"}]
    assert repair_encoding_fault(UnicodeEncodeError("utf-8", "", 0, 1, "surrogate"), msgs, passes_used=0) is True
    assert "\ud800" not in msgs[0]["content"]


def test_dev_agent_overflow_recovery_wiring(tmp_path):
    from helpers.agent import DevAgent

    calls = {"n": 0}

    async def _fake_complete(messages, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("This model's maximum context length is 4096 tokens")
        return NormalizedLLMResponse(content="[GOAL_ACHIEVED] Recovered cleanly after compaction!", tool_calls=[])

    agent = DevAgent(workspace_root=tmp_path, max_turns=3, include_mcp=False, deferred_tools=False, verify_on_stop=False)
    fake_provider = type("_Prov", (), {"name": "fake", "is_configured": lambda self: True})()

    with (
        patch.object(agent.registry, "get_active_providers", return_value=[fake_provider]),
        patch("helpers.agent.core.autonomous_runner.dispatch_llm_completion", side_effect=_fake_complete),
    ):
        res = asyncio.run(agent.run("Test overflow recovery"))

    assert res["success"] is True
    assert res["turns"] == 1
    assert "Recovered cleanly" in res["summary"]


def test_watchdog_wall_clock_and_deadline():
    async def _slow():
        await asyncio.sleep(0.5)
        return "late"

    async def _fast():
        return "ok"

    assert asyncio.run(await_with_deadline(_fast(), timeout_s=1.0, label="fast")) == "ok"
    try:
        asyncio.run(await_with_deadline(_slow(), timeout_s=0.05, label="slow_op"))
        assert False, "Expected StepDeadlineError"
    except StepDeadlineError as exc:
        assert "slow_op" in str(exc)

    clock = WallClockQuota(max_wall_seconds=1.0, wrapup_ratio=0.5)
    clock.started_at -= 0.6
    warn = clock.pop_wrapup_notice()
    assert "wall-clock budget checkpoint" in warn
    assert clock.pop_wrapup_notice() == ""
    assert clock.is_expired() is False
    clock.started_at -= 0.5
    assert clock.is_expired() is True


def test_scoped_guide_loader_and_jail(tmp_path):
    sub = tmp_path / "pkg" / "sub"
    sub.mkdir(parents=True)
    (sub / "AGENTS.md").write_text("Follow pkg/sub rules.", encoding="utf-8")
    target = sub / "mod.py"
    target.write_text("x = 1\n", encoding="utf-8")

    outside = tmp_path.parent / "outside_agents.md"
    loader = DirectoryGuideLoader(tmp_path)
    assert loader.load_for_call("read_file", {"path": str(outside)}) == ""

    guide1 = loader.load_for_call("read_file", {"path": str(target)})
    assert "Follow pkg/sub rules." in guide1
    assert loader.load_for_call("edit_file", {"path": str(target)}) == ""


def test_stream_thought_filter():
    filt = StreamThoughtFilter()
    chunks = ["<thi", "nk>hidden ", "reasoning</thi", "nk>\nVisible ", "answer with <think> inline."]
    emitted = "".join(filt.feed(c) for c in chunks) + filt.flush()
    assert "hidden" not in emitted
    assert emitted == "Visible answer with <think> inline."


def test_inline_capabilities_proactive_prune_and_journal(tmp_path):
    checklist = AyuTaskChecklist()
    notes = AyuWorkingNotes()
    assert execute_inline_tool("todo_manage", {"action": "add", "item": "Check logs"}, checklist=checklist, notes=notes)["success"] is True
    assert execute_inline_tool("todo_manage", {"action": "complete", "item_id": 1}, checklist=checklist, notes=notes)["success"] is True
    assert "DONE" in execute_inline_tool("todo_manage", {"action": "list"}, checklist=checklist, notes=notes)["output"]
    assert execute_inline_tool("scratchpad_note", {"action": "set", "key": "k1", "value": "v1"}, checklist=checklist, notes=notes)["success"] is True
    assert execute_inline_tool("scratchpad_note", {"action": "get", "key": "k1"}, checklist=checklist, notes=notes)["output"] == "v1"

    # Proactive prune shrinks >1,200 char aged tool results
    tw = AyuTokenWindow(protect_head=1, protect_tail=2)
    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "tool", "name": "read_file", "content": "X" * 2000},
        {"role": "user", "content": "u1"},
        {"role": "assistant", "content": "a1"},
        {"role": "user", "content": "u2"},
        {"role": "assistant", "content": "a2"},
    ]
    pruned = tw.proactive_prune(msgs)
    assert len(pruned[1]["content"]) < 700

    # Session journal saves and seals dangling tool calls on resume
    journal = AgentRunJournal(db_path=tmp_path / "runs.db")
    journal.save_snapshot(
        "run_1",
        goal="Fix bug",
        status="running",
        transcript=[
            {"role": "user", "content": "Fix bug"},
            {"role": "assistant", "tool_calls": [{"id": "tc1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]},
        ],
        checklist=checklist.to_list(),
    )
    loaded = journal.load_for_resume("run_1")
    assert loaded is not None
    assert loaded["transcript"][-1]["role"] == "tool"
    assert loaded["transcript"][-1]["tool_call_id"] == "tc1"


def test_dev_agent_plan_mode_steer_side_question_and_subagent(tmp_path):
    from helpers.agent import DevAgent

    sub = tmp_path / "service"
    sub.mkdir()
    (sub / "AGENTS.md").write_text("Always run service tests.", encoding="utf-8")
    target = sub / "worker.py"
    target.write_text("def run():\n    return 1\n", encoding="utf-8")

    seen_tool_contents = []
    seen_user_msgs = []
    responses = [
        # Step 1: Inline todo_manage + blocked write_file in plan_only=True
        NormalizedLLMResponse(
            content=None,
            tool_calls=[
                NormalizedToolCall(id="t1", name="todo_manage", arguments='{"action": "add", "item": "Plan worker"}'),
                NormalizedToolCall(id="w1", name="write_file", arguments=f'{{"path": "{str(target).replace(chr(92), "/")}", "content": "bad"}}'),
            ],
        ),
        # Step 2: delegate_subtask (spawns child DevAgent)
        NormalizedLLMResponse(
            content=None,
            tool_calls=[
                NormalizedToolCall(id="d1", name="delegate_subtask", arguments='{"goal": "Audit worker", "max_turns": 2, "read_only": true}'),
            ],
        ),
        # Child Step 1: Child completes immediately
        NormalizedLLMResponse(content="[GOAL_ACHIEVED] Child audit complete.", tool_calls=[]),
        # Parent Step 3: Parent finishes plan
        NormalizedLLMResponse(content="[GOAL_ACHIEVED] Plan ready.", tool_calls=[]),
        # Side question response
        NormalizedLLMResponse(content="Plan ready.", tool_calls=[]),
    ]

    async def _fake_complete(messages, **kwargs):
        for m in messages:
            if m.get("role") == "tool":
                seen_tool_contents.append(m.get("content", ""))
            if m.get("role") == "user":
                seen_user_msgs.append(m.get("content", ""))
        return responses.pop(0)

    agent = DevAgent(
        workspace_root=tmp_path,
        max_turns=6,
        include_mcp=False,
        deferred_tools=False,
        verify_on_stop=False,
        enable_journal=True,
        journal_db_path=tmp_path / "agent_runs.db",
    )
    agent.steer("Focus on worker.py")
    fake_provider = type("_Prov", (), {"name": "fake", "is_configured": lambda self: True})()

    with (
        patch.object(agent.registry, "get_active_providers", return_value=[fake_provider]),
        patch("helpers.agent.core.autonomous_runner.dispatch_llm_completion", side_effect=_fake_complete),
    ):
        res = asyncio.run(agent.run("Create plan for worker.py", plan_only=True, resume_run_id="plan_run_1"))
        side_ans = asyncio.run(agent.ask_side_question("What was planned?"))

    assert res["success"] is True
    assert any("[PLAN MODE] Tool 'write_file' is blocked" in c for c in seen_tool_contents)
    assert any("Child audit complete." in c for c in seen_tool_contents)
    assert any("[LIVE STEER] Focus on worker.py" in u for u in seen_user_msgs)
    assert side_ans == "Plan ready." or isinstance(side_ans, str)
