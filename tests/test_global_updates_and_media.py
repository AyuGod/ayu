"""Unit tests for global task progress updates, speech queue, truncation hints, and phone_adb media controls."""

from __future__ import annotations

import asyncio
from collections import deque
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from speech.frontend_engine import (
    MAX_TOOL_RESPONSE_CHARACTERS,
    LiveSessionEngine,
    _bounded_tool_result,
)
from tools.builtins.phone_adb_tool import _parse_media_session_dump, execute_phone_adb
from tools.registry.task_progress import (
    _LAST_SPOKEN_PROGRESS,
    emit_task_event,
    progress_heartbeat,
)

BRAVE_MEDIA_DUMP = """\
MEDIA SESSION SERVICE (dumpsys media_session)
User Records:
Record for full_user=0, profile_user=999
  Media button session is com.brave.browser/Brave/105 (userId=0)
  Sessions Stack - have 1 sessions:
    Brave com.brave.browser/Brave/105 (userId=0)
      ownerPid=12813, ownerUid=10114, userId=0
      package=com.brave.browser
      active=true
      state=PlaybackState {state=PAUSED(2), position=265295, buffered position=0, speed=0.0, updated=610198738, actions=334, custom actions=[], active item id=-1, error=null}
      metadata: size=4, description=Raya (Slowed), MAFIA, null
"""

BRAVE_PLAYING_DUMP = BRAVE_MEDIA_DUMP.replace("state=PAUSED(2)", "state=PLAYING(3)")


def test_parse_media_session_dump_brave_actions_334() -> None:
    parsed = _parse_media_session_dump(BRAVE_MEDIA_DUMP)
    assert parsed is not None
    assert parsed["package"] == "com.brave.browser"
    assert parsed["state"] == "PAUSED"
    assert parsed["actions_mask"] == 334
    assert parsed["supports_next"] is False
    assert parsed["supports_previous"] is False
    assert parsed["metadata"] == "Raya (Slowed), MAFIA, null"


@pytest.mark.asyncio
async def test_phone_adb_media_next_rejected_when_unsupported() -> None:
    with (
        patch("tools.builtins.phone_adb_tool.resolve_adb_binary", return_value="adb"),
        patch("tools.builtins.phone_adb_tool._get_first_online_serial", return_value="192.168.1.3:5555"),
        patch(
            "tools.builtins.phone_adb_tool._run_adb_safe",
            return_value=SimpleNamespace(returncode=0, stdout=BRAVE_MEDIA_DUMP, stderr=""),
        ) as mock_run,
    ):
        res = await execute_phone_adb({"action": "media_next", "confirmed": True})
    assert res["success"] is False
    assert res["supported"] is False
    assert "does not support skipping to next track" in res["error"]
    # Should only inspect dumpsys, never dispatch keyevent 87
    assert mock_run.call_count == 1


@pytest.mark.asyncio
async def test_phone_adb_media_play_pause_dispatches_and_verifies() -> None:
    side_effects = [
        SimpleNamespace(returncode=0, stdout=BRAVE_MEDIA_DUMP, stderr=""),     # before dumpsys
        SimpleNamespace(returncode=0, stdout="", stderr=""),                   # cmd media_session dispatch
        SimpleNamespace(returncode=0, stdout=BRAVE_PLAYING_DUMP, stderr=""),   # after dumpsys
    ]
    with (
        patch("tools.builtins.phone_adb_tool.resolve_adb_binary", return_value="adb"),
        patch("tools.builtins.phone_adb_tool._get_first_online_serial", return_value="192.168.1.3:5555"),
        patch("tools.builtins.phone_adb_tool._run_adb_safe", side_effect=side_effects) as mock_run,
    ):
        res = await execute_phone_adb({"action": "media_play_pause", "confirmed": True})
    assert res["success"] is True
    assert res["state_before"] == "PAUSED"
    assert res["state_after"] == "PLAYING"
    assert mock_run.call_args_list[1].args == (
        "adb", "192.168.1.3:5555", "shell", "cmd", "media_session", "dispatch", "play-pause"
    )


def test_bounded_tool_result_preserves_confusion_and_hint() -> None:
    huge_devices = [{"device_id": f"Dev{i}", "pad": "x" * 250} for i in range(120)]
    payload = {
        "success": True,
        "connected_count": 0,
        "devices": huge_devices,
        "tool_confusion": {"confused": True, "suggested_tool": "phone_adb"},
        "output": "some output\n[DoubtClarifier Hint] Use phone_adb(action='status').",
    }
    bounded = _bounded_tool_result(payload)
    assert bounded["truncated"] is True
    assert len(bounded["output"]) <= MAX_TOOL_RESPONSE_CHARACTERS
    assert bounded["tool_confusion"] == {"confused": True, "suggested_tool": "phone_adb"}
    assert "[DoubtClarifier Hint] Use phone_adb(action='status')." in bounded["output"]


def test_emit_task_event_debounces_progress_but_not_completion() -> None:
    _LAST_SPOKEN_PROGRESS.clear()
    sess = MagicMock()
    ui = MagicMock()
    ctx = {"session_engine": sess, "ui": ui, "session_id": "test_sess"}

    emit_task_event(ctx, phase="progress", task_name="demo", message="step 1", speak=True, debounce_s=60.0)
    emit_task_event(ctx, phase="progress", task_name="demo", message="step 2", speak=True, debounce_s=60.0)
    emit_task_event(ctx, phase="completed", task_name="demo", message="done!", speak=True, priority="high")

    assert sess.queue_speech_turn.call_count == 2
    assert sess.queue_speech_turn.call_args_list[0].args[0] == "step 1"
    assert sess.queue_speech_turn.call_args_list[1].args[0] == "done!"


@pytest.mark.asyncio
async def test_progress_heartbeat_triggers_on_slow_task() -> None:
    _LAST_SPOKEN_PROGRESS.clear()
    sess = MagicMock()
    ctx = {"session_engine": sess, "session_id": "hb_sess"}

    async with progress_heartbeat(ctx, task_name="slow_op", interval_s=0.05, repeat_s=1.0):
        await asyncio.sleep(0.12)

    assert sess.queue_speech_turn.call_count >= 1
    assert "slow op" in sess.queue_speech_turn.call_args_list[0].args[0].lower()


@pytest.mark.asyncio
async def test_frontend_engine_queue_speech_turn_drains_when_idle() -> None:
    eng = object.__new__(LiveSessionEngine)
    eng._running = True
    eng.session = object()
    eng._loop = asyncio.get_running_loop()
    eng._task_group = asyncio
    eng._speech_notification_queue = deque(maxlen=32)
    eng._speech_drainer_task = None
    eng._pending_assistant_chunks = []
    eng._tail_until = 0.0
    eng._turn_done_event = asyncio.Event()
    eng._turn_done_event.set()
    eng._is_authorized_turn = False
    eng.send_text_turn = AsyncMock()

    eng.queue_speech_turn("[DEV_AGENT_DONE] All tests passed.", priority="high")
    await asyncio.sleep(0.05)
    if eng._speech_drainer_task is not None:
        await eng._speech_drainer_task

    eng.send_text_turn.assert_awaited_once()
    sent_text = eng.send_text_turn.call_args.args[0]
    assert "[DEV_AGENT_DONE] All tests passed." in sent_text
