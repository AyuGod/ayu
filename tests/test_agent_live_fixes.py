"""Regression tests verifying live-test fixes in micro_reflection, dispatcher, and DevAgent."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from helpers.agent.core.autonomous_runner import DevAgent
from helpers.ai.micro_reflection import micro_reflect_and_heal
from tools.registry.dispatcher import _coerce_llm_args, dispatch_tool


def test_micro_reflection_does_not_truncate_dev_scope() -> None:
    long_file = "\n".join(f"{i:4d}: line {i} of calc.py" for i in range(1, 30))
    res = {"success": True, "output": long_file}
    asyncio.run(
        micro_reflect_and_heal(
            name="read_file",
            args={"path": "calc.py"},
            initial_result=res,
            context={"tool_scope": "dev"},
        )
    )
    assert res["output"] == long_file
    assert "more items]" not in res["output"]


def test_micro_reflection_still_distills_voice_scope() -> None:
    long_cli = "\n".join(f"item {i} " + ("x" * 40) for i in range(1, 20))
    res = {"success": True, "output": long_cli}
    asyncio.run(
        micro_reflect_and_heal(
            name="bash__run_script",
            args={"command": "dir"},
            initial_result=res,
            context={"tool_scope": "voice"},
        )
    )
    assert "more items]" in res["output"]


def test_dispatcher_coerces_non_native_string_args() -> None:
    coerced = _coerce_llm_args({
        "append": "false",
        "background": "TRUE",
        "watch_patterns": "null",
        "start_line": "1",
        "timeout": "60",
        "options": '["yes", "no"]',
        "text": "keep me",
    })
    assert coerced["append"] is False
    assert coerced["background"] is True
    assert coerced["watch_patterns"] is None
    assert coerced["start_line"] == 1
    assert coerced["timeout"] == 60
    assert coerced["options"] == ["yes", "no"]
    assert coerced["text"] == "keep me"


def test_dispatcher_exempts_dev_and_clarify_from_cognitive_gate() -> None:
    with patch("core.guardrails.authorize_tool_safe") as mock_auth:
        mock_auth.return_value = {
            "allowed": False,
            "verdict": "CLAMPED_DEFER_TO_BREAKPOINT",
            "reason": "focus",
            "requires_confirmation": True,
            "why_card": None,
        }
        # clarify is exempt regardless of scope
        r1 = asyncio.run(
            dispatch_tool("clarify", {"question": "Proceed?"}, context={"tool_scope": "voice"})
        )
        assert not r1.get("blocked_by_cognitive_gate")
        mock_auth.assert_not_called()

        # dev scope is exempt from CognitiveGate focus deferral
        r2 = asyncio.run(
            dispatch_tool("read_file", {"path": "missing_xyz.py"}, context={"tool_scope": "dev"})
        )
        assert not r2.get("blocked_by_cognitive_gate")
        mock_auth.assert_not_called()


def test_dev_agent_return_dict_includes_telemetry_and_hides_unattached_goal_manage(tmp_path: Path) -> None:
    agent = DevAgent(workspace_root=tmp_path, include_mcp=False, deferred_tools=False, max_turns=2)
    seen_prompt: list[str] = []

    async def _fake_llm(**kwargs):
        seen_prompt.append(kwargs["messages"][0]["content"])
        return type(
            "Resp",
            (),
            {
                "content": "[GOAL_ACHIEVED] All done.",
                "tool_calls": [],
                "finish_reason": "stop",
                "provider_name": "test_prov",
                "model_name": "test_model",
                "usage_tokens": {"prompt_tokens": 120, "completion_tokens": 10},
            },
        )()

    with patch("helpers.agent.core.autonomous_runner.dispatch_llm_completion", new=AsyncMock(side_effect=_fake_llm)):
        out = asyncio.run(agent.run("Quick smoke test"))

    assert out["success"] is True
    assert out["provider"] == "test_prov"
    assert out["model"] == "test_model"
    assert out["token_usage"]["total_prompt_tokens"] == 120
    assert out["token_usage"]["total_completion_tokens"] == 10
    assert "goal_manage" not in seen_prompt[0]

