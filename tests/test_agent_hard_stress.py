"""
Comprehensive Hard-Stress Test Suite for ALL modules in `src/helpers/agent/`:
- Core runner & invariants: `autonomous_runner`, `token_window`, `cycle_breaker`,
  `transcript_hygiene`, `call_inspector`, `output_sentinel`, `execution_ledger`,
  `fault_handler`, `watchdog`, `scoped_guides`, `inline_capabilities`,
  `subagent_spawner`, `session_journal`.
- Tool suite: `file_workspace`, `checkpoints/git_snapshot`, `diagnostics/verification_ledger`,
  `diagnostics/ast_delta_probe`, `diagnostics/security_scanner`, `editing/concurrent_file_lock`,
  `editing/smart_replacer`, `editing/bundle_patcher`, `execution/stateful_kernel`.
"""

from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock, patch

from helpers.agent import ActionCycleBreaker, DevAgent
from helpers.agent.tools.checkpoints import execute_workspace_checkpoint
from helpers.agent.tools.diagnostics import (
    PrePostDiagnosticTracker,
    get_verification_ledger,
    inspect_written_content,
)
from helpers.agent.tools.editing import (
    WorkspaceFileGuard,
    surgical_replace,
)
from helpers.agent.tools.execution import execute_in_ayu_kernel
from providers.base import NormalizedLLMResponse, NormalizedToolCall


def test_hard_stress_end_to_end_all_agent_modules(tmp_path):
    svc = tmp_path / "service"
    svc.mkdir()
    (svc / "AGENTS.md").write_text("Rule: Always verify service/ with pytest.", encoding="utf-8")
    target = svc / "calc.py"
    target.write_text("def divide(a, b):\n    return a * b\n", encoding="utf-8")

    # 1. Verify checkpoint + security scanner + AST delta + file guard + smart replacer
    snap = execute_workspace_checkpoint({"action": "list"}, {"workspace_root": tmp_path})
    assert snap.get("success") is True

    sec = inspect_written_content(str(target), "def bad():\n    return eval('1+1')\n")
    assert sec

    diag = PrePostDiagnosticTracker(enable_typechecker=False)
    diag.capture_baseline(str(target))
    delta = diag.compute_new_diagnostics(str(target), content="def broken(:\n    pass\n")
    assert delta

    guard = WorkspaceFileGuard()
    guard.record_file_read("t1", str(target))
    updated, count, _, err = surgical_replace(
        target.read_text(encoding="utf-8"),
        "return a * b",
        "if b == 0:\n        raise ValueError('zero')\n    return a / b",
    )
    assert err is None and count == 1 and "ValueError" in updated

    # 2. Verify stateful Python kernel
    k_res = execute_in_ayu_kernel("x = 21 * 2\nprint(x)", workspace_root=tmp_path)
    assert k_res["success"] is True and "42" in k_res["output"]

    # 3. Adversarial multi-turn DevAgent run
    call_idx = {"i": 0}
    target_posix = str(target).replace("\\", "/")

    async def _adversarial_llm(messages, **kwargs):
        call_idx["i"] += 1
        step = call_idx["i"]
        if step == 1:
            return NormalizedLLMResponse(
                content="Reading \ud800 file...",
                tool_calls=[
                    NormalizedToolCall(id="r1", name="read_file", arguments=f'{{"path": "{target_posix}"}}'),
                    NormalizedToolCall(id="r1_dup", name="read_file", arguments=f'{{"path": "{target_posix}"}}'),
                    NormalizedToolCall(id="bad", name="hallucinated_tool", arguments="{}"),
                ],
            )
        if step == 2:
            raise RuntimeError("This model's maximum context length exceeded")
        if step == 3:
            return NormalizedLLMResponse(
                content=None,
                tool_calls=[
                    NormalizedToolCall(
                        id="e1",
                        name="edit_file",
                        arguments=json.dumps({
                            "path": target_posix,
                            "target": "return a * b",
                            "replacement": "if b == 0:\n        raise ValueError('zero')\n    return a / b",
                        }),
                    )
                ],
            )
        if step == 4:
            return NormalizedLLMResponse(content="[GOAL_ACHIEVED] Fixed!", tool_calls=[])
        if step == 5:
            return NormalizedLLMResponse(
                content=None,
                tool_calls=[
                    NormalizedToolCall(
                        id="v1",
                        name="bash__run_script",
                        arguments='{"command": "python -m py_compile service/calc.py"}',
                    )
                ],
            )
        return NormalizedLLMResponse(content="[GOAL_ACHIEVED] Fixed and verified!", tool_calls=[])

    agent = DevAgent(
        workspace_root=tmp_path,
        max_turns=8,
        include_mcp=False,
        deferred_tools=False,
        verify_on_stop=True,
    )
    assert isinstance(agent.cycle_breaker, ActionCycleBreaker)
    fake_provider = type("_Prov", (), {"name": "fake", "is_configured": lambda self: True})()

    with (
        patch.object(agent.registry, "get_active_providers", return_value=[fake_provider]),
        patch("helpers.agent.core.autonomous_runner.dispatch_llm_completion", side_effect=_adversarial_llm),
        patch.object(agent.sandbox, "execute_bash", new=AsyncMock(return_value={"success": True, "exit_code": 0, "output": "ok"})),
    ):
        res = asyncio.run(agent.run("Fix divide() in service/calc.py and verify"))

    assert res["success"] is True
    assert "Fixed and verified!" in res["summary"]
    assert "raise ValueError('zero')" in target.read_text(encoding="utf-8")
    get_verification_ledger().reset_task(agent.task_id, tmp_path)
