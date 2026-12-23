"""Global, dynamic task progress & completion notification helpers.

Provides a unified way for any foreground tool, background process, or
autonomous sub-agent (`DevAgent`) to emit UI log updates and spoken
notifications via `session_engine.queue_speech_turn(...)` without
per-tool boilerplate.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

logger = logging.getLogger("AYU.Tools.TaskProgress")

# Per-(session_id, task_name) timestamp of last spoken progress update
_LAST_SPOKEN_PROGRESS: dict[tuple[str, str], float] = {}
_DEFAULT_PROGRESS_DEBOUNCE_S = 8.0


def _clean_task_label(task_name: str) -> str:
    return (task_name or "task").replace("_", " ").strip() or "task"


def emit_task_event(
    context: dict[str, Any] | None,
    *,
    phase: str,
    task_name: str,
    message: str,
    speak: bool = False,
    priority: str = "normal",
    debounce_s: float = _DEFAULT_PROGRESS_DEBOUNCE_S,
) -> None:
    """Emit a task lifecycle event to UI logs and (optionally) the voice queue.

    Args:
        context: Tool/agent execution context dict.
        phase: One of ``'started'``, ``'progress'``, ``'completed'``, ``'failed'``.
        task_name: Tool or task identifier.
        message: Concise human-readable status or outcome message.
        speak: Whether to also queue a spoken update on ``session_engine``.
        priority: ``'normal'`` or ``'high'``.
        debounce_s: Minimum seconds between spoken ``'progress'`` updates for
            the same ``(session_id, task_name)``. ``'completed'`` and ``'failed'``
            events are never debounced.
    """
    ctx = context if isinstance(context, dict) else {}
    clean_msg = str(message or "").strip()
    if not clean_msg:
        return

    ui = ctx.get("ui")
    if ui is not None and hasattr(ui, "write_log"):
        try:
            prefix = {
                "started": "TASK",
                "progress": "PROGRESS",
                "completed": "DONE",
                "failed": "TASK_ERR",
            }.get(phase, "TASK")
            ui.write_log(f"{prefix}: [{task_name}] {clean_msg}")
        except Exception:
            logger.debug("UI log write failed for task event.", exc_info=True)

    user_cb = ctx.get("on_task_event")
    if callable(user_cb):
        try:
            user_cb({
                "phase": phase,
                "task_name": task_name,
                "message": clean_msg,
            })
        except Exception:
            logger.debug("on_task_event callback failed.", exc_info=True)

    if not speak:
        return

    # Debounce intermediate progress chatter; never drop terminal events.
    if phase == "progress" and debounce_s > 0:
        session_key = str(ctx.get("session_id") or "default")
        key = (session_key, task_name)
        now = time.monotonic()
        last = _LAST_SPOKEN_PROGRESS.get(key, 0.0)
        if now - last < debounce_s:
            return
        _LAST_SPOKEN_PROGRESS[key] = now

    sess_eng = ctx.get("session_engine")
    if phase == "progress" and debounce_s > 0 and sess_eng is not None:
        last_turn_ack = float(getattr(sess_eng, "_last_turn_progress_ack_at", 0.0) or 0.0)
        if last_turn_ack > 0.0 and (time.monotonic() - last_turn_ack) < debounce_s:
            return

    if sess_eng is not None and hasattr(sess_eng, "queue_speech_turn"):
        try:
            sess_eng.queue_speech_turn(clean_msg, priority=priority)
            if phase == "progress" and hasattr(sess_eng, "_last_turn_progress_ack_at"):
                sess_eng._last_turn_progress_ack_at = time.monotonic()
        except TypeError:
            sess_eng.queue_speech_turn(clean_msg)
        except Exception:
            logger.debug("queue_speech_turn failed for %s.", task_name, exc_info=True)


@asynccontextmanager
async def progress_heartbeat(
    context: dict[str, Any] | None,
    *,
    task_name: str,
    interval_s: float = 6.0,
    repeat_s: float = 20.0,
    max_updates: int = 2,
) -> AsyncIterator[None]:
    """Emit bounded progress updates if an async tool takes longer than ``interval_s``."""
    ctx = context if isinstance(context, dict) else {}
    # Skip heartbeat for clarify/meta tools or when no live session/ui is attached
    if task_name in {"clarify", "tool_search", "tool_describe"} or (
        ctx.get("session_engine") is None and ctx.get("ui") is None
    ):
        yield
        return

    done_evt = asyncio.Event()
    label = _clean_task_label(task_name)

    async def _heartbeat_loop() -> None:
        try:
            await asyncio.wait_for(done_evt.wait(), timeout=interval_s)
            return
        except TimeoutError:
            pass

        elapsed = interval_s
        updates_sent = 0
        while not done_evt.is_set() and updates_sent < max_updates:
            emit_task_event(
                ctx,
                phase="progress",
                task_name=task_name,
                message=f"[TASK_PROGRESS] Still working on '{label}' ({elapsed:.0f}s elapsed). Give the user a brief one-sentence progress update.",
                speak=True,
                debounce_s=max(repeat_s - 0.5, 1.0),
            )
            updates_sent += 1
            try:
                await asyncio.wait_for(done_evt.wait(), timeout=repeat_s)
                return
            except TimeoutError:
                elapsed += repeat_s

    hb_task = asyncio.create_task(_heartbeat_loop(), name=f"hb-{task_name}")
    try:
        yield
    finally:
        done_evt.set()
        if not hb_task.done():
            hb_task.cancel()
        try:
            await hb_task
        except asyncio.CancelledError:
            pass
        except Exception:
            logger.debug("Heartbeat task cleanup note.", exc_info=True)


__all__ = [
    "emit_task_event",
    "progress_heartbeat",
    "push_dev_agent_live_card",
    "emit_dev_agent_hud_terminal",
]


def push_dev_agent_live_card(
    *,
    status: str,
    goal: str,
    turn: str = "0 / 1",
    active_tool: str = "",
    lines: list[str] | None = None,
    summon: bool = False,
    focus_window: bool = False,
) -> None:
    """Update (and optionally summon + focus) the `dev-agent-live` OrbitalCard in DashTS."""
    try:
        import importlib.util
        import sys
        from pathlib import Path

        store_path = Path(__file__).resolve().parents[2] / "dashboard.ts" / "orbital_store.py"
        if "dashboard_orbital_store" in sys.modules:
            mod = sys.modules["dashboard_orbital_store"]
        else:
            spec = importlib.util.spec_from_file_location("dashboard_orbital_store", store_path)
            if spec is None or spec.loader is None:
                return
            mod = importlib.util.module_from_spec(spec)
            sys.modules["dashboard_orbital_store"] = mod
            spec.loader.exec_module(mod)
        store = mod.get_orbital_store()
        store.upsert_card(
            {
                "id": "dev-agent-live",
                "kind": "dev_agent",
                "title": "DEVAGENT LIVE",
                "subtitle": active_tool or status,
                "source": "dev_agent",
                "pinned": True,
                "content": {
                    "lines": list(lines or []),
                    "metadata": {
                        "status": status,
                        "turn": turn,
                        "active_tool": active_tool or "working",
                        "goal": goal[:180],
                    },
                },
            },
            broadcast=True,
        )
        if summon:
            store.summon("dev-agent-live", focus_window=focus_window)
    except Exception:
        logger.debug("push_dev_agent_live_card skipped.", exc_info=True)


def emit_dev_agent_hud_terminal(
    *,
    action: str = "append",
    terminal_id: str = "dev_agent",
    title: str = "DEVAGENT · LIVE",
    side: str = "left",
    tag: str = "RUNNING",
    line: str = "",
    lines: list[str] | None = None,
    level: str | None = None,
    meta: dict[str, Any] | None = None,
    only_if_sentinel: bool = True,
    stream: bool = True,
) -> None:
    """Broadcast a `hud_terminal` event to Sentinel's holographic HUD wings.

    On `action="spawn"`, the dashboard auto-launches the chamfered terminal
    panel (only when Sentinel mode is active if `only_if_sentinel=True`),
    plays its randomized holographic flash ignition animation, and turns
    Sentinel's head toward the panel.
    """
    try:
        import importlib.util
        import sys
        from pathlib import Path

        store_path = Path(__file__).resolve().parents[2] / "dashboard.ts" / "orbital_store.py"
        if "dashboard_orbital_store" in sys.modules:
            mod = sys.modules["dashboard_orbital_store"]
        else:
            spec = importlib.util.spec_from_file_location("dashboard_orbital_store", store_path)
            if spec is None or spec.loader is None:
                return
            mod = importlib.util.module_from_spec(spec)
            sys.modules["dashboard_orbital_store"] = mod
            spec.loader.exec_module(mod)
        store = mod.get_orbital_store()
        payload: dict[str, Any] = {
            "action": action,
            "id": terminal_id,
            "title": title,
            "side": side,
            "tag": tag,
            "only_if_sentinel": only_if_sentinel,
            "stream": stream,
        }
        if line:
            payload["text"] = line
        if lines:
            payload["lines"] = list(lines)
        if level:
            payload["level"] = level
        if isinstance(meta, dict):
            payload["meta"] = meta
        store.emit_event("hud_terminal", payload)
    except Exception:
        logger.debug("emit_dev_agent_hud_terminal skipped.", exc_info=True)

