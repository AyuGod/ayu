"""Unit & integration tests for DevAgent read-parallel, write-serial tool dispatch."""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from helpers.agent.core.autonomous_runner import DevAgent
from helpers.agent.core.parallel_dispatch import partition_tool_batches, run_parallel_bounded


def _mk_call(cid: str, name: str, args_json: str = "{}") -> Any:
    return SimpleNamespace(id=cid, function=SimpleNamespace(name=name, arguments=args_json))


def test_partition_tool_batches_preserves_order_and_splits_on_writes() -> None:
    calls = [
        _mk_call("1", "read_file"),
        _mk_call("2", "search_files"),
        _mk_call("3", "edit_file"),
        _mk_call("4", "read_file"),
        _mk_call("5", "locate_file"),
        _mk_call("6", "search_web"),
        _mk_call("7", "bash__run_script"),
        _mk_call("8", "read_file"),
    ]
    groups = partition_tool_batches(calls, name_fn=lambda c: c.function.name)
    shape = [(is_par, [idx for idx, _ in grp]) for is_par, grp in groups]
    assert shape == [
        (True, [0, 1]),
        (False, [2]),
        (True, [3, 4, 5]),
        (False, [6]),
        (False, [7]),
    ]


def test_run_parallel_bounded_is_concurrent_and_isolates_errors() -> None:
    active = 0
    peak = 0

    async def _worker(x: int) -> int:
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.15)
        active -= 1
        if x == 1:
            raise RuntimeError("boom")
        return x * 10

    t0 = time.monotonic()
    out = asyncio.run(run_parallel_bounded([0, 1, 2, 3], _worker, max_concurrency=2))
    elapsed = time.monotonic() - t0

    assert out[0] == 0
    assert isinstance(out[1], RuntimeError)
    assert out[2] == 20
    assert out[3] == 30
    assert peak <= 2
    assert elapsed < 0.50


def test_dev_agent_executes_parallel_reads_in_order_with_meter_on_last_only(tmp_path: Path) -> None:
    agent = DevAgent(
        workspace_root=tmp_path,
        include_mcp=False,
        deferred_tools=False,
        max_turns=3,
        enable_parallel_reads=True,
        max_parallel_reads=3,
    )
    turn_counter = 0
    captured_messages: list[dict[str, Any]] = []

    async def _fake_llm(**kwargs: Any) -> Any:
        nonlocal turn_counter
        turn_counter += 1
        if turn_counter == 1:
            return SimpleNamespace(
                content="",
                tool_calls=[
                    _mk_call("c1", "read_file", '{"path": "a.py"}'),
                    _mk_call("c2", "read_file", '{"path": "b.py"}'),
                    _mk_call("c3", "read_file", '{"path": "c.py"}'),
                ],
                finish_reason="tool_calls",
                provider_name="mock",
                model_name="mock-m",
                usage_tokens={"prompt_tokens": 100, "completion_tokens": 20},
            )
        captured_messages.extend(kwargs["messages"])
        return SimpleNamespace(
            content="[GOAL_ACHIEVED] Done",
            tool_calls=[],
            finish_reason="stop",
            provider_name="mock",
            model_name="mock-m",
            usage_tokens={"prompt_tokens": 120, "completion_tokens": 10},
        )

    async def _fake_dispatch(name: str, args: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        # Make c1 slowest so we prove output ordering still matches [c1, c2, c3]
        delay = {"a.py": 0.18, "b.py": 0.05, "c.py": 0.01}.get(args["path"], 0.0)
        await asyncio.sleep(delay)
        return {"success": True, "exit_code": 0, "output": f"CONTENT:{args['path']}"}

    t0 = time.monotonic()
    with (
        patch("helpers.agent.core.autonomous_runner.dispatch_llm_completion", new=AsyncMock(side_effect=_fake_llm)),
        patch("helpers.agent.core.autonomous_runner.dispatch_tool", new=AsyncMock(side_effect=_fake_dispatch)),
    ):
        res = asyncio.run(agent.run("Read three files"))
    elapsed = time.monotonic() - t0

    assert res["success"] is True
    tool_msgs = [m for m in captured_messages if m.get("role") == "tool"]
    assert [m["tool_call_id"] for m in tool_msgs] == ["c1", "c2", "c3"]
    assert tool_msgs[0]["content"].startswith("CONTENT:a.py")
    assert "[ayu] turn " not in tool_msgs[0]["content"]
    assert "[ayu] turn " not in tool_msgs[1]["content"]
    assert "[ayu] turn " in tool_msgs[2]["content"]
    assert elapsed < 0.35

