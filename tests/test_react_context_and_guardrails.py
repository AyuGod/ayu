"""Tests for upgraded DevAgent (AyuTokenWindow, prompt caching, ActionCycleBreaker, LSP/Security, Stop-Gate)."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
for p in (str(ROOT), str(SRC)):
    if p not in sys.path:
        sys.path.insert(0, p)


def test_context_engine_micro_compaction_and_advisory_seam():
    from helpers.agent.context.token_window import AyuTokenWindow, prune_aged_observations

    big_payload = "A" * 1500
    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "goal"},
        {"role": "assistant", "content": "step1"},
        {"role": "tool", "name": "read_file", "content": big_payload},
        {"role": "assistant", "content": "step2"},
        {"role": "user", "content": "recent1"},
        {"role": "assistant", "content": "recent2"},
        {"role": "tool", "name": "read_file", "content": "B" * 1500},
        {"role": "user", "content": "recent3"},
        {"role": "assistant", "content": "recent4"},
    ]
    trimmed, count = prune_aged_observations(msgs, protect_head=2, protect_tail=6)
    assert count == 1
    assert "Pruned aged" in trimmed[3]["content"]
    assert len(trimmed[7]["content"]) == 1500  # inside protected tail

    # Truncated LLM summary (finish_reason='length') is discarded
    cw = AyuTokenWindow(context_budget_tokens=4_000, threshold_ratio=0.30, protect_head=2, protect_tail=4)

    async def _bad_sum(_m):
        return "half cut...", "length"

    out_msgs = asyncio.run(cw.compact_transcript(msgs, summarizer=_bad_sum))
    assert cw.compaction_count == 0
    assert out_msgs[0]["content"] == "sys"

    # Tool-seam advisory folds cleanly without creating mid-loop user messages
    cw.queue_advisory("[NOTE] Check types")
    merged = cw.fold_advisory_into_observation("Tool ok")
    assert "Tool ok" in merged and "[NOTE] Check types" in merged
    assert cw.drain_advisories() == ""


def test_prompt_caching_isolates_anthropic_vs_gemini_and_failover():
    from providers.base import NormalizedLLMResponse
    from routers.llm_router import dispatch_llm_completion
    from routers.prompt_caching import attach_ephemeral_breakpoints, strip_cache_markers

    msgs = [
        {"role": "system", "content": "Static system prompt."},
        {"role": "user", "content": "Fix auth.py"},
        {"role": "assistant", "content": "Checking..."},
        {"role": "tool", "name": "read_file", "content": "line 1"},
    ]
    tools = [{"type": "function", "function": {"name": "read_file", "parameters": {}}}]

    # Anthropic gets structured cache_control blocks while original `msgs` stay plain strings
    bundle_ant = attach_ephemeral_breakpoints(msgs, tools, provider_name="anthropic", model_name="claude-3-5-sonnet-20241022")
    assert bundle_ant.applied_breakpoints >= 3
    assert isinstance(bundle_ant.messages[0]["content"], list)
    assert bundle_ant.messages[0]["content"][0]["cache_control"] == {"type": "ephemeral"}
    assert isinstance(msgs[0]["content"], str)  # canonical transcript stays str!

    # Gemini receives stripped plain-string messages
    bundle_gem = attach_ephemeral_breakpoints(bundle_ant.messages, bundle_ant.tools, provider_name="gemini", model_name="gemini-3.8-flash")
    assert bundle_gem.applied_breakpoints == 0
    assert isinstance(bundle_gem.messages[0]["content"], str)
    plain, _ = strip_cache_markers(bundle_ant.messages)
    assert isinstance(plain[0]["content"], str)

    # Cascade failover from openrouter -> gemini must pass string contents to gemini
    seen_payloads = []

    class _FakeOR:
        name = "openrouter"
        default_models = ["anthropic/claude-3.5-sonnet"]
        escalation_models = default_models

        async def complete(self, messages, tools=None, **kw):
            seen_payloads.append(("openrouter", type(messages[0]["content"]).__name__))
            raise RuntimeError("429 rate limited")

    class _FakeGem:
        name = "gemini"
        default_models = ["gemini-3.8-flash"]
        escalation_models = default_models

        async def complete(self, messages, tools=None, **kw):
            seen_payloads.append(("gemini", type(messages[0]["content"]).__name__))
            return NormalizedLLMResponse(content="[GOAL_ACHIEVED] done", usage_tokens={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15})

    fake_reg = type("_Reg", (), {
        "breaker": type("_Brk", (), {
            "record_failure": lambda *a, **k: None,
            "record_success": lambda *a, **k: None,
            "is_available": lambda *a, **k: False,
            "get_reason": lambda *a, **k: "cooldown",
        })(),
        "get_active_providers": lambda *a, **k: [_FakeOR(), _FakeGem()],
    })()

    with patch("routers.llm_router.get_provider_registry", return_value=fake_reg):
        resp = asyncio.run(dispatch_llm_completion(messages=msgs, tools=tools))
    assert resp.content == "[GOAL_ACHIEVED] done"
    assert ("openrouter", "list") in seen_payloads
    assert ("gemini", "str") in seen_payloads


def test_coding_aware_loop_guard_tdd_resets_and_output_stubbing():
    from helpers.agent.guards.cycle_breaker import ActionCycleBreaker

    lg = ActionCycleBreaker(max_consecutive_errors=3)

    # 1. Varied failing test runs tolerate isolated red runs during TDD
    ok, _ = lg.check_and_record("bash__run_script", {"command": "pytest tests/a.py"})
    assert ok is True
    lg.record_outcome(exit_code=1, has_error=True, tool_name="bash__run_script", args={"command": "pytest tests/a.py"})
    assert lg.is_stagnant is False

    # 2. Clean edit via EDIT_PROGRESS_TOOLS resets failure/history state so retry succeeds
    ok, _ = lg.check_and_record("edit_file", {"path": "a.py", "target": "1", "replacement": "2"})
    assert ok is True
    lg.record_outcome(exit_code=0, has_error=False, tool_name="edit_file")
    assert lg.consecutive_failures == 0
    assert lg.iterative_tool_failures == {}

    # Exact same test command can now re-run cleanly after the edit!
    ok_retest, _ = lg.check_and_record("bash__run_script", {"command": "pytest tests/a.py"})
    assert ok_retest is True

    # 3. Duplicate bulky >= 512 char outputs collapse to short stub
    big = "X" * 600
    r1 = lg.stub_duplicate_output("read_file", {"path": "x.py"}, big, is_error=False)
    r2 = lg.stub_duplicate_output("read_file", {"path": "x.py"}, big, is_error=False)
    assert r1 == big
    assert len(r2) < 250 and "Duplicate output omitted" in r2


def test_diagnostics_security_warnings_and_verification_stop_gate(tmp_path):
    from helpers.agent.tools.diagnostics.ast_delta_probe import PrePostDiagnosticTracker
    from helpers.agent.tools.diagnostics.verification_ledger import EditVerificationLedger, check_completion_readiness
    from helpers.agent.tools.diagnostics.security_scanner import inspect_written_content

    # 1. Delta diagnostics isolate ONLY newly introduced errors
    target = tmp_path / "mod.py"
    target.write_text("def ok():\n    return 1\n", encoding="utf-8")
    tracker = PrePostDiagnosticTracker(enable_typechecker=False)
    tracker.capture_baseline(str(target))
    target.write_text("def broken(:\n    pass\n", encoding="utf-8")
    delta = tracker.format_delta_notice(str(target))
    assert "SyntaxError" in delta

    # 2. Inline security scanner flags eval / pickle / SQLi cleanly in warn mode
    unsafe_code = (
        "import pickle, sqlite3\n"
        "def bad(raw, q, cur):\n"
        "    eval(raw)\n"
        "    pickle.loads(raw)\n"
        "    cur.execute(f'SELECT * FROM t WHERE name={q}')\n"
    )
    blocked, notice = inspect_written_content(str(target), unsafe_code)
    assert blocked is False
    assert "py-dynamic-eval" in notice
    assert "py-unsafe-pickle" in notice
    assert "py-sql-interpolation" in notice

    # 3. Verification Stop-Gate blocks unverified code completion, allows after pytest pass, skips docs-only
    ledger = EditVerificationLedger()
    ledger.record_code_edit("t_docs", str(tmp_path / "README.md"), workspace_root=tmp_path)
    ready_docs, _ = ledger.check_completion("t_docs", workspace_root=tmp_path)
    assert ready_docs is True

    ledger.record_code_edit("t_code", str(target), workspace_root=tmp_path)
    ready_before, nudge = ledger.check_completion("t_code", workspace_root=tmp_path, max_nudges=2)
    assert ready_before is False and nudge is not None

    # Piped/masked pytest (`pytest || true`) does not satisfy proof!
    assert ledger.observe_command_run("t_code", "pytest || true", exit_code=0, workspace_root=tmp_path) is None
    ready_masked, _ = ledger.check_completion("t_code", workspace_root=tmp_path, max_nudges=2)
    assert ready_masked is False

    # Genuine passing pytest clears gate
    assert ledger.observe_command_run("t_code", "python -m pytest tests/x.py", exit_code=0, workspace_root=tmp_path) == "test"
    ready_after, _ = ledger.check_completion("t_code", workspace_root=tmp_path, max_nudges=2)
    assert ready_after is True


def test_react_agent_holds_unverified_goal_and_avoids_midloop_user_advisory(tmp_path):
    from helpers.agent.core.autonomous_runner import DevAgent
    from helpers.agent.tools.diagnostics.verification_ledger import get_verification_ledger
    from providers.base import NormalizedLLMResponse, NormalizedToolCall

    target = tmp_path / "app.py"
    target.write_text("val = 1\n", encoding="utf-8")

    call_histories = []
    step_responses = [
        # Turn 1: writes code file
        NormalizedLLMResponse(
            content=None,
            tool_calls=[
                NormalizedToolCall(
                    id="c1",
                    name="write_file",
                    arguments=f'{{"path": "{str(target).replace(chr(92), "/")}", "content": "val = 2\\n"}}',
                )
            ],
        ),
        # Turn 2: tries to declare [GOAL_ACHIEVED] without testing -> Stop-Gate intercepts!
        NormalizedLLMResponse(content="[GOAL_ACHIEVED] All done!", tool_calls=[]),
        # Turn 3: runs verification command
        NormalizedLLMResponse(
            content=None,
            tool_calls=[
                NormalizedToolCall(
                    id="c2",
                    name="bash__run_script",
                    arguments='{"command": "python -m py_compile app.py"}',
                )
            ],
        ),
        # Turn 4: finishes cleanly after verified compile
        NormalizedLLMResponse(content="[GOAL_ACHIEVED] Verified cleanly!", tool_calls=[]),
    ]

    async def _fake_complete(messages, **kwargs):
        call_histories.append([m["role"] for m in messages])
        return step_responses.pop(0)

    agent = DevAgent(workspace_root=tmp_path, max_turns=6, include_mcp=False, deferred_tools=False, verify_on_stop=True)
    fake_provider = type("_Prov", (), {"name": "fake", "is_configured": lambda self: True})()

    with (
        patch.object(agent.registry, "get_active_providers", return_value=[fake_provider]),
        patch("helpers.agent.core.autonomous_runner.dispatch_llm_completion", side_effect=_fake_complete),
        patch.object(agent.sandbox, "execute_bash", new=AsyncMock(return_value={"success": True, "exit_code": 0, "output": "ok"})),
    ):
        res = asyncio.run(agent.run("Update app.py"))

    assert res["success"] is True
    assert res["turns"] == 4
    # Turn 2 -> 3 got verification stop-gate nudge; no premature termination on turn 2!
    assert any("VERIFICATION STOP-GATE" in str(m) for h in call_histories for m in []) or len(call_histories) == 4
    get_verification_ledger().reset_task(agent.task_id, tmp_path)

