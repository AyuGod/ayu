"""Unit tests for Tier 1 upgrades to `helpers.agent`."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from helpers.agent.context.cache_keepalive import run_with_cache_keepalive
from helpers.agent.guards.progress_monitor import PROGRESS_REMINDER_TEXT, SilenceProgressMonitor
from helpers.agent.context.token_window import AyuTokenWindow


def test_token_window_record_usage_and_meter_openai_shape() -> None:
    tw = AyuTokenWindow(context_budget_tokens=48_000)
    tw.record_usage({
        "prompt_tokens": 12_000,
        "completion_tokens": 450,
        "total_tokens": 12_450,
        "prompt_tokens_details": {"cached_tokens": 9_000},
    })
    assert tw.last_prompt_tokens == 12_000
    assert tw.last_cached_tokens == 9_000
    assert tw.total_prompt_tokens == 12_000
    assert tw.total_cached_tokens == 9_000
    assert tw.total_completion_tokens == 450

    meter = tw.format_meter_line(turn=3, max_turns=15, elapsed_s=90.0)
    assert "[ayu] turn 3/15" in meter
    assert "ctx 12,000/48,000 (25%)" in meter
    assert "cached 75%" in meter
    assert "total in 12,000" in meter
    assert "out 450" in meter
    assert "1.5 min" in meter


def test_token_window_record_usage_anthropic_and_empty() -> None:
    tw = AyuTokenWindow(context_budget_tokens=10_000)
    tw.record_usage(None)
    tw.record_usage({})
    tw.record_usage({
        "prompt_tokens": 2_000,
        "completion_tokens": 100,
        "cache_read_input_tokens": 1_000,
    })
    assert tw.total_cached_tokens == 1_000
    meter = tw.format_meter_line(turn=1, max_turns=10, elapsed_s=0.0)
    assert "cached 50%" in meter


def test_silence_progress_monitor_turns_time_and_cap() -> None:
    now = [100.0]
    mon = SilenceProgressMonitor(
        silent_turns=3,
        silent_seconds=60.0,
        max_reminders=2,
        clock=lambda: now[0],
    )
    mon.observe("")
    mon.observe("")
    assert mon.pop_reminder() == ""

    # 3rd silent turn triggers reminder #1 and re-arms
    mon.observe("   ")
    assert mon.pop_reminder() == PROGRESS_REMINDER_TEXT
    assert mon.pop_reminder() == ""

    # Visible text resets silence counter and cap
    mon.observe("Checked auth.py; updating tests next.")
    assert mon.pop_reminder() == ""

    # Time-based trigger
    mon.observe("")
    now[0] += 65.0
    assert mon.pop_reminder() == PROGRESS_REMINDER_TEXT

    # Trigger #2 hits max_reminders cap
    now[0] += 65.0
    mon.observe("")
    assert mon.pop_reminder() == PROGRESS_REMINDER_TEXT

    # Further silence stays suppressed
    now[0] += 120.0
    mon.observe("")
    assert mon.pop_reminder() == ""


def test_cache_keepalive_skips_unsupported_and_short_calls() -> None:
    pings = 0

    async def _ping() -> None:
        nonlocal pings
        pings += 1

    async def _fast_tool() -> str:
        await asyncio.sleep(0.01)
        return "ok"

    # Unsupported provider never pings
    res1 = asyncio.run(run_with_cache_keepalive(
        _fast_tool(),
        enabled=True,
        provider_name="ollama",
        model_name="qwen2.5",
        ping_fn=_ping,
        interval_s=1.0,
    ))
    assert res1 == "ok"
    assert pings == 0

    # Supported provider but fast call does not ping
    res2 = asyncio.run(run_with_cache_keepalive(
        _fast_tool(),
        enabled=True,
        provider_name="anthropic",
        model_name="claude-sonnet-4-6",
        ping_fn=_ping,
        interval_s=1.0,
    ))
    assert res2 == "ok"
    assert pings == 0


def test_cache_keepalive_pings_and_swallows_ping_errors() -> None:
    pings = 0

    async def _flaky_ping() -> None:
        nonlocal pings
        pings += 1
        raise RuntimeError("transient network error")

    async def _slow_tool() -> str:
        await asyncio.sleep(1.3)
        return "done"

    res = asyncio.run(run_with_cache_keepalive(
        _slow_tool(),
        enabled=True,
        provider_name="openrouter",
        model_name="anthropic/claude-opus-4",
        ping_fn=_flaky_ping,
        interval_s=1.0,
    ))
    assert res == "done"
    assert pings == 1


def test_prompt_mentions_deferred_mcp_bridge() -> None:
    runner_src = (SRC_DIR / "helpers" / "agent" / "core" / "autonomous_runner.py").read_text(encoding="utf-8")
    assert "tool_search" in runner_src
    assert "tool_describe" in runner_src
    assert "tool_call" in runner_src

