"""
Central Tool Dispatcher for AYU (dispatcher.py).

Acts as the single, production-grade tool execution authority across the entire codebase.
Decouples execution routing from declaration schemas (tool.py) and UI session logic (live_session_main.py).

Unified Architecture:
1. Custom Dynamic Handlers — Registered hooks for extensions and plugins
2. Developer / ReAct Tools — read_file, write_file, edit_file, search_web, search_files, bash, python
3. Voice Live Session Tools — system_status, screen_process, save_memory, recall_memory, undo, spawn_dev_agent
4. MCP Server Tools        — External bridge actions (windows-mcp, whatsapp-mcp, etc.)
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import platform
import os
import time
from typing import Any, Callable, Dict, Optional, Set, List

from tools.registry.dev_tools import execute_dev_tool
from tools.registry.private import is_private_tool, dispatch_private_tool

logger = logging.getLogger("AYU.Tools.Dispatcher")

from core.config import (
    PROJECT_ROOT as _DEFAULT_WORKSPACE_ROOT,
)

# Tool name classifications
DEV_TOOL_NAMES: Set[str] = {
    "read_file",
    "write_file",
    "edit_file",
    "search_web",
    "search_files",
    "locate_file",
    "bash__run_script",
    "python__run_script",
    "clarify",
    "manage_process",
    "patch_files",
    "ayu_exec_code",
    "workspace_checkpoint",
}

VOICE_TOOL_NAMES: Set[str] = {
    "set_focus_mode",
    "system_status",
    "screen_process",
    "save_memory",
    "recall_memory",
    "undo",
    "spawn_dev_agent",
    "instagram_mcp",
    "open_app",
    "device_location",
    "call_assistant",
    "study_guard",
    "map_imagery",
    "open_globe",
    "track_satellites",
    "globe_control",
    "focus_satellite",
    "manage_commitment",
    "configure_env",
}

# Custom dynamically registered handlers: name -> async/sync callable(args, context)
_CUSTOM_HANDLERS: Dict[str, Callable[..., Any]] = {}

# Active background tasks to prevent garbage collection
_BACKGROUND_TASKS: Set[asyncio.Task] = set()


# ── Voice Tool Implementations ────────────────────────────────────────────────

def execute_set_focus_mode(
    args: Dict[str, Any],
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Enables or disables AI Focus Mode (neural voice isolation)."""
    ctx = context or {}
    session_engine = ctx.get("session_engine")
    enabled = bool(args.get("enabled", True))
    reason = str(args.get("reason", "")).strip()

    success = False
    if session_engine and hasattr(session_engine, "set_focus_mode"):
        try:
            session_engine.set_focus_mode(enabled)
            success = True
        except Exception as e:
            logger.warning("[Dispatcher:set_focus_mode] Error setting focus mode: %s", e)
            success = False

    state_str = "enabled" if enabled else "disabled"
    detail = (
        "Neural speech gate active: background noise, typing, and room chatter will be filtered."
        if enabled
        else "Neural speech gate inactive: open-mic mode restored."
    )
    if reason:
        detail += f" ({reason})"

    return {
        "success": success,
        "focus_mode": enabled,
        "message": f"Focus Mode {state_str}. {detail}",
    }


def execute_system_status(
    args: Dict[str, Any],
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Inspects host machine resources (CPU load, RAM usage, platform)."""
    cpu_percent = 0.0
    ram_percent = 0.0
    ram_used_gb = 0.0
    ram_total_gb = 0.0

    try:
        import psutil
        cpu_percent = psutil.cpu_percent(interval=None)
        vmem = psutil.virtual_memory()
        ram_percent = vmem.percent
        ram_used_gb = round(vmem.used / (1024**3), 1)
        ram_total_gb = round(vmem.total / (1024**3), 1)
    except Exception as exc:
        logger.warning("[Dispatcher:system_status] psutil query fallback: %s", exc)

    daemons: Dict[str, Dict[str, Any]] = {}
    daemon_parts: List[str] = []
    try:
        from core.daemon_manager import ProcessManager
        mgr = ProcessManager()
        for d_name in mgr.specs:
            st = mgr.get_status(d_name, sync_files=False)
            daemons[d_name] = {
                "state": st.state,
                "status": st.status,
                "pid": st.pid,
                "port": st.port,
                "port_open": st.port_open,
                "working_condition": st.working_condition,
            }
            extra = f"PID {st.pid}" if st.pid else "no PID"
            if st.port:
                extra += f", port {st.port} {'OPEN' if st.port_open else 'CLOSED'}"
            daemon_parts.append(f"{d_name}={st.state} ({extra})")
    except Exception as exc:
        logger.debug("[Dispatcher:system_status] Daemon status fallback: %s", exc)

    plat_info = platform.platform()
    py_ver = platform.python_version()
    summary = (
        f"Host Status: CPU {cpu_percent}%, "
        f"RAM {ram_percent}% ({ram_used_gb}/{ram_total_gb} GB), "
        f"OS: {plat_info}, Python: {py_ver}"
    )
    if daemon_parts:
        summary += " | Daemons: " + "; ".join(daemon_parts)

    return {
        "cpu_percent": cpu_percent,
        "ram_percent": ram_percent,
        "ram_used_gb": ram_used_gb,
        "ram_total_gb": ram_total_gb,
        "platform": plat_info,
        "python_version": py_ver,
        "daemons": daemons,
        "success": True,
        "output": summary,
    }


async def execute_screen_process(
    args: Dict[str, Any],
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Captures desktop screenshot or webcam snapshot and queues it for visual analysis.
    Utilizes live session engine hooks passed via context.
    """
    ctx = context or {}
    engine = ctx.get("session_engine")
    angle = str(args.get("angle", "screen")).lower().strip()
    focus_query = str(args.get("text", "Describe what is visible.")).strip()

    if engine is None:
        msg = "No live visual session engine is active in the current context."
        logger.info("[Dispatcher:screen_process] %s", msg)
        return {
            "status": "unavailable",
            "message": msg,
            "success": False,
            "output": msg,
        }

    now = time.monotonic()
    busy = getattr(engine, "_vision_busy", False)
    last_time = getattr(engine, "_vision_last_time", 0.0)

    if busy or (now - last_time) < 3.0:
        msg = "Vision is currently processing a frame. Please await analysis."
        return {
            "status": "rate_limited",
            "message": msg,
            "success": False,
            "output": msg,
        }

    setattr(engine, "_vision_busy", True)
    setattr(engine, "_vision_last_time", now)

    try:
        if angle == "camera" and hasattr(engine, "capture_webcam_frame_bytes"):
            frame_data = await asyncio.to_thread(engine.capture_webcam_frame_bytes)
        elif hasattr(engine, "capture_desktop_screenshot_bytes"):
            frame_data = await asyncio.to_thread(engine.capture_desktop_screenshot_bytes)
        else:
            frame_data = b""

        engine._pending_vision = (frame_data, "image/jpeg", focus_query, angle)
        if hasattr(engine, "transmit_pending_vision_frame"):
            task = asyncio.create_task(engine.transmit_pending_vision_frame())
            _track_background_task(task)

        msg = f"Image ({angle}) captured and queued for live analysis."
        return {
            "status": "queued",
            "message": msg,
            "success": True,
            "output": msg,
        }
    except Exception as exc:
        setattr(engine, "_vision_busy", False)
        err_msg = f"Failed to capture frame: {exc}"
        logger.error("[Dispatcher:screen_process] %s", err_msg)
        return {
            "status": "error",
            "error": err_msg,
            "success": False,
            "output": err_msg,
        }


def execute_save_memory(
    args: Dict[str, Any],
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Stores key-value memory into persistent memory vaults (USER.md / MEMORIES.md)."""
    ctx = context or {}
    target = args.get("target") or args.get("category", "operator")
    section = args.get("section") or args.get("category", "")
    key = str(args.get("key", "")).strip()
    val = str(args.get("value", "")).strip()

    if not key or not val:
        return {
            "status": "error",
            "error": "Both 'key' and 'value' parameters are required for save_memory.",
            "success": False,
            "output": "Error: Both 'key' and 'value' parameters are required for save_memory.",
        }

    memory = ctx.get("memory")
    if not memory and ctx.get("session_engine"):
        memory = getattr(ctx["session_engine"], "_memory", None)

    if memory is None:
        try:
            from brain.memory.manager import get_memory_manager
            memory = get_memory_manager()
        except Exception:
            memory = None

    if memory is not None:
        try:
            if hasattr(memory, "save_memory"):
                res = memory.save_memory(
                    key=key,
                    value=val,
                    target=target,
                    section=section,
                    category=args.get("category", target),
                )
                saved_loc = f"{target}/{key}"
                return {
                    "status": "ok",
                    "saved": saved_loc,
                    "details": res,
                    "success": True,
                    "output": f"Memory saved successfully: {saved_loc} = {val}",
                }
            else:
                if hasattr(memory, "update"):
                    memory.update({section or "general": {key: {"value": val}}})
                return {
                    "status": "ok",
                    "saved": f"{target}/{key}",
                    "success": True,
                    "output": f"Memory saved: {target}/{key}",
                }
        except Exception as exc:
            logger.error("[Dispatcher:save_memory] Failed to save: %s", exc)
            return {
                "status": "error",
                "error": str(exc),
                "success": False,
                "output": f"Failed to save memory: {exc}",
            }

    return {
        "status": "error",
        "error": "No memory vault subsystem is available.",
        "success": False,
        "output": "Error: Memory vault subsystem is not initialized.",
    }


def execute_recall_memory(
    args: Dict[str, Any],
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Retrieves relevant facts and preferences matching query across memory vaults."""
    ctx = context or {}
    query = str(args.get("query", "")).strip()

    if not query:
        return {
            "status": "error",
            "query": "",
            "matches": "",
            "success": False,
            "output": "Error: 'query' parameter is required for recall_memory.",
        }

    memory = ctx.get("memory")
    if not memory and ctx.get("session_engine"):
        memory = getattr(ctx["session_engine"], "_memory", None)

    if memory is None:
        try:
            from brain.memory.manager import get_memory_manager
            memory = get_memory_manager()
        except Exception:
            memory = None

    matches_text = ""
    if memory is not None:
        try:
            if hasattr(memory, "recall_memory"):
                mem_res = memory.recall_memory(query)
                if isinstance(mem_res, dict):
                    matches_text = mem_res.get("matches", "")
                else:
                    matches_text = str(mem_res)
            elif hasattr(memory, "search"):
                matches_text = str(memory.search(query))
        except Exception as exc:
            logger.warning("[Dispatcher:recall_memory] Error: %s", exc)
            matches_text = f"Error during memory recall: {exc}"

    output_str = matches_text if matches_text else f"No memory entries found matching '{query}'."
    return {
        "status": "ok",
        "query": query,
        "matches": matches_text,
        "success": True,
        "output": output_str,
    }


def execute_undo(
    args: Dict[str, Any],
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Inspect or restore the previous reversible workspace snapshot via shadow-git checkpoints."""
    ctx = context or {}
    action = str(args.get("action", "undo")).strip().lower()
    ws = str(args.get("directory") or ctx.get("workspace_root") or _DEFAULT_WORKSPACE_ROOT)

    try:
        from helpers.agent.tools.checkpoints import get_checkpoint_store
        store = get_checkpoint_store()
        snaps = store.list_checkpoints(ws)
        if action == "list":
            msg = (
                f"Found {len(snaps)} workspace checkpoint(s): "
                + ", ".join(f"{s['short_hash']} ({s['reason']})" for s in snaps[:5])
                if snaps
                else "Undo history checked; no workspace checkpoints recorded yet."
            )
            return {
                "status": "ok",
                "action": action,
                "checkpoints": snaps,
                "message": msg,
                "success": True,
                "output": msg,
            }

        if not snaps:
            msg = "Undo history checked; no reversible operation pending."
            return {
                "status": "ok",
                "action": action,
                "message": msg,
                "success": True,
                "output": msg,
            }

        res = store.restore_checkpoint(ws, commit_hash=snaps[0]["hash"], safe=True)
        res.setdefault("status", "ok" if res.get("success") else "error")
        res["action"] = action
        return res
    except Exception as exc:
        logger.debug("[Dispatcher:undo] Fallback notice: %s", exc)
        msg = "Undo history checked; no reversible operation pending."
        return {
            "status": "ok",
            "action": action,
            "message": msg,
            "success": True,
            "output": msg,
        }


async def execute_spawn_dev_agent(
    args: Dict[str, Any],
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Launches an autonomous background ReAct developer agent for complex coding tasks."""
    ctx = context or {}
    goal = str(args.get("goal") or "").strip()
    max_turns = int(args.get("max_turns", 15))

    if not goal:
        err_msg = "No goal specified for the development agent."
        return {
            "status": "error",
            "message": err_msg,
            "success": False,
            "output": f"Error: {err_msg}",
        }

    workspace_root = ctx.get("workspace_root") or _DEFAULT_WORKSPACE_ROOT

    # Defense-in-depth: Dynamic Intent & Task Scope Evaluation
    try:
        from helpers.ai.interceptor import dynamic_classify_agent_goal
        classification = dynamic_classify_agent_goal(goal=goal, workspace_root=str(workspace_root), context=ctx)
        if classification.get("is_overkill"):
            from helpers.ai.locator import locate_file_hierarchy
            logger.info("[Dispatcher:DevAgent] Overkill prevented dynamically: Rerouting search goal '%s' directly to native locator.", goal)
            return locate_file_hierarchy(query=goal, workspace_root=str(workspace_root))
    except Exception as class_err:
        logger.debug("[Dispatcher:DevAgent] Dynamic classification notice: %s", class_err)
    ui = ctx.get("ui")
    session_engine = ctx.get("session_engine")

    async def _background_agent_runner(task_goal: str, turns: int) -> None:
        try:
            from helpers.agent import DevAgent

            def _confirm_bridge(title: str, desc: str) -> bool:
                if ui and hasattr(ui, "show_confirm"):
                    if hasattr(ui, "write_log"):
                        ui.write_log(f"CONFIRM: {title} - {desc}")
                    return False
                return False

            agent = DevAgent(
                workspace_root=workspace_root,
                max_turns=turns,
                confirm_callback=_confirm_bridge,
            )
            agent_res = await agent.run(task_goal)
            tag = "[DEV_AGENT_DONE]" if agent_res.get("success") else "[DEV_AGENT_FAILED]"
            summary = agent_res.get("summary", "Task completed.")
            notification = f"{tag} Goal: '{task_goal[:80]}'. Outcome: {summary}"
            logger.info("[Dispatcher:DevAgent] Finished -> %s", notification)

            if session_engine and hasattr(session_engine, "queue_speech_turn"):
                session_engine.queue_speech_turn(notification)
            elif "on_dev_agent_complete" in ctx and callable(ctx["on_dev_agent_complete"]):
                ctx["on_dev_agent_complete"](notification)
        except Exception as dev_err:
            logger.error("[Dispatcher:DevAgent] Background task failed: %s", dev_err)
            err_notification = f"[DEV_AGENT_FAILED] Agent error on '{task_goal[:60]}': {dev_err}"
            if session_engine and hasattr(session_engine, "queue_speech_turn"):
                session_engine.queue_speech_turn(err_notification)
            elif "on_dev_agent_complete" in ctx and callable(ctx["on_dev_agent_complete"]):
                ctx["on_dev_agent_complete"](err_notification)

    runner_task = asyncio.create_task(_background_agent_runner(goal, max_turns))
    _track_background_task(runner_task)

    msg = f"Autonomous developer agent launched in background for goal: '{goal}'. Result will be announced via [DEV_AGENT_DONE]."
    return {
        "status": "started",
        "message": msg,
        "success": True,
        "output": msg,
    }


async def execute_instagram_mcp(
    args: Dict[str, Any],
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Executes an Instagram action via instagram_action dispatcher.
    Ensures Playwright Chromium browser is installed before proceeding.
    """
    ctx = context or {}
    # Do not bind speak to session_engine.queue_speech_turn.
    # In live bidirectional sessions, queue_speech_turn injects an artificial client
    # user prompt turn into the WebSocket, which triggers an extra spoken response from
    # Gemini alongside the tool's send_tool_response, causing duplicate/double replies.
    speak = None

    # ---------- Safeguard: ensure Chromium binary exists ----------
    from pathlib import Path
    import subprocess
    import sys

    chromium_path = Path(os.getenv("LOCALAPPDATA", "")) / "ms-playwright" / "chromium-1248" / "chrome-win64" / "chrome.exe"
    if not chromium_path.is_file():
        logger.info("[Dispatcher:instagram_mcp] Chromium not found, installing Playwright browsers.")
        try:
            # Run playwright install for Chromium synchronously
            result = subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"],
                                    stdin=subprocess.DEVNULL, check=True, capture_output=True, text=True)
            logger.info("[Dispatcher:instagram_mcp] Playwright install output: %s", result.stdout)
        except subprocess.CalledProcessError as cpe:
            logger.error("[Dispatcher:instagram_mcp] Playwright install failed: %s", cpe.stderr)
            return {
                "success": False,
                "error": "Playwright install failed",
                "output": f"Failed to install Chromium: {cpe.stderr}",
            }
    # ------------------------------------------------------------

    try:
        from connections.instagram import instagram_action
        result = await asyncio.to_thread(
            instagram_action,
            parameters=args,
            speak=speak,
        )
        return {
            "success": True,
            "output": result if isinstance(result, str) else str(result),
            "result": result,
        }
    except Exception as exc:
        logger.error("[Dispatcher:instagram_mcp] Execution failed: %s", exc)
        return {
            "success": False,
            "error": str(exc),
            "output": f"Instagram action failed: {exc}",
        }

def execute_open_app(
    args: Dict[str, Any],
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Launches an application via actions.system.open_app."""
    try:
        from actions.system.open_app import open_app
        res = open_app(parameters=args)
        success = not res.lower().startswith("could not") and not res.lower().startswith("failed")
        return {
            "status": "success" if success else "warning",
            "output": res,
            "success": success,
        }
    except Exception as exc:
        logger.error("[Dispatcher:open_app] Execution failed: %s", exc)
        return {
            "status": "error",
            "error": str(exc),
            "output": f"Error opening application: {exc}",
            "success": False,
        }


def execute_device_location(
    args: Dict[str, Any],
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Retrieves device physical/IP geolocation via actions.system.device_location."""
    try:
        from actions.system.device_location import get_device_location
        force_refresh = bool(args.get("force_refresh", False))
        loc = get_device_location(force_refresh=force_refresh)
        city = loc.get("city", "Unknown")
        region = loc.get("region", "")
        country = loc.get("country", "")
        tz = loc.get("timezone", "")
        ip = loc.get("ip", "")
        summary = f"Device Location: {city}, {region}, {country} (Timezone: {tz}, IP: {ip})"
        return {
            "status": "success",
            "success": True,
            "output": summary,
            "location": loc,
        }
    except Exception as exc:
        logger.error("[Dispatcher:device_location] Execution failed: %s", exc)
        return {
            "status": "error",
            "error": str(exc),
            "output": f"Error querying device location: {exc}",
            "success": False,
        }


def execute_call_assistant(
    args: Dict[str, Any],
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Manages AI call screening proxy operations (answer/screen, take over, hang up)."""
    ctx = context or {}
    action = str(args.get("action", "screen")).lower().strip()
    app = str(args.get("app", "")).strip()
    caller = str(args.get("caller", "")).strip()
    message = args.get("message")

    try:
        from actions.call_assistant import (
            get_active_call_assistant,
            hang_up_active_call,
            start_call_proxy,
            take_over_active_call,
        )

        if action in ("take_over", "takeover"):
            ok = take_over_active_call()
            msg = "Operator took over the call." if ok else "No active call screening session to take over."
            return {"status": "ok" if ok else "warning", "output": msg, "success": ok}

        elif action in ("hang_up", "hangup", "end", "cut", "decline"):
            ok = hang_up_active_call(message=message)
            msg = "Screened call ended and briefing card generated." if ok else "No active call session to hang up."
            return {"status": "ok" if ok else "warning", "output": msg, "success": ok}

        elif action in ("start_auto_pickup", "enable_auto_pickup", "start_watcher"):
            from actions.call_assistant import start_call_watcher
            ui = ctx.get("ui")
            session_engine = ctx.get("session_engine")
            speak_fn = getattr(session_engine, "speak", None) if session_engine else None
            delay = float(args.get("delay", 10.0))
            start_call_watcher(auto_pickup_seconds=delay, ui=ui, speak_fn=speak_fn)
            msg = f"Auto-pickup watcher online. Calls unanswered within {int(delay)}s will be screened automatically by AYU."
            return {"status": "ok", "output": msg, "success": True, "delay": delay}

        elif action in ("stop_auto_pickup", "disable_auto_pickup", "stop_watcher"):
            from actions.call_assistant import stop_call_watcher
            stop_call_watcher()
            msg = "Auto-pickup watcher stopped."
            return {"status": "ok", "output": msg, "success": True}

        elif action in ("status", "check"):
            from actions.call_assistant import (
                find_active_or_incoming_call,
                is_call_watcher_active,
            )
            active_ast = get_active_call_assistant()
            watcher_on = is_call_watcher_active()
            in_call = bool(active_ast and active_ast.is_active)

            inc = find_active_or_incoming_call(app_filter=app)
            if inc:
                target_caller = inc.get("caller", "Caller")
                target_app = inc.get("app", "Phone Call")
                msg = (
                    f"Incoming call detected from {target_caller} on {target_app}. "
                    f"AYU can screen or answer it immediately, or auto-pickup will answer it shortly."
                )
                return {
                    "status": "ok",
                    "output": msg,
                    "in_call": in_call,
                    "incoming_call": True,
                    "caller": target_caller,
                    "app": target_app,
                    "hwnd": inc.get("hwnd"),
                    "watcher_online": watcher_on,
                    "success": True,
                }

            msg = f"Call Assistant Status: in_call={in_call}, incoming_call=False, auto_pickup_watcher_online={watcher_on}"
            return {
                "status": "ok",
                "output": msg,
                "in_call": in_call,
                "incoming_call": False,
                "watcher_online": watcher_on,
                "success": True,
            }

        else:
            # "screen" / "start" / "answer" / "pick_up"
            ui = ctx.get("ui")
            session_engine = ctx.get("session_engine")
            speak_fn = getattr(session_engine, "speak", None) if session_engine else None

            from actions.call_assistant import find_active_or_incoming_call
            inc = find_active_or_incoming_call(app_filter=app)
            event_payload: Dict[str, Any] = dict(inc or {})
            if app:
                event_payload["app"] = app
            if caller:
                event_payload["caller"] = caller

            target_app = event_payload.get("app") or app or "Phone Call"
            target_caller = event_payload.get("caller") or caller or "Caller"

            start_call_proxy(
                event=event_payload,
                app_name=target_app,
                caller_name=target_caller,
                ui=ui,
                speak_fn=speak_fn,
            )
            msg = f"AYU Call Assistant activated as AI Proxy for {target_caller} on {target_app}."
            return {"status": "started", "output": msg, "success": True, "caller": target_caller, "app": target_app}

    except Exception as exc:
        logger.error("[Dispatcher:call_assistant] Execution failed: %s", exc)
        return {
            "status": "error",
            "error": str(exc),
            "output": f"Call Assistant failed: {exc}",
            "success": False,
        }


def execute_study_guard(
    args: Dict[str, Any],
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Manages AI study & deep work supervision sessions (start, stop, pause, resume, status)."""
    ctx = context or {}
    action = str(args.get("action", "start")).lower().strip()
    duration = int(args.get("duration", args.get("duration_minutes", 25)))
    subject = str(args.get("subject", "Deep Focus Sprint")).strip()
    timer_only = bool(args.get("timer_only", False))
    lofi = bool(args.get("lofi", args.get("play_lofi", False)))

    try:
        from actions.study_guard import (
            check_camera,
            get_study_status,
            pause_study_session,
            resume_study_session,
            start_study_session,
            stop_study_session,
        )

        if action in ("stop", "end", "finish", "cancel"):
            res = stop_study_session()
            return {
                "status": "ok" if res.get("success") else "warning",
                "output": res.get("summary", res.get("message")),
                "result": res,
                "success": res.get("success", False),
            }

        elif action in ("pause", "hold"):
            res = pause_study_session()
            return {
                "status": "ok" if res.get("success") else "warning",
                "output": res.get("message"),
                "result": res,
                "success": res.get("success", False),
            }

        elif action in ("resume", "continue", "unpause"):
            res = resume_study_session()
            return {
                "status": "ok" if res.get("success") else "warning",
                "output": res.get("message"),
                "result": res,
                "success": res.get("success", False),
            }

        elif action in ("status", "check", "remaining", "score"):
            res = get_study_status()
            return {
                "status": "ok",
                "output": res.get("message", "No active session in progress."),
                "result": res,
                "success": True,
            }

        elif action in ("check_camera", "camera", "test_cam"):
            avail, idx, msg = check_camera()
            return {
                "status": "ok",
                "output": msg,
                "camera_available": avail,
                "camera_index": idx,
                "success": avail,
            }

        else:
            # "start" / "begin"
            session_engine = ctx.get("session_engine")
            speak_fn = getattr(session_engine, "speak", None) if session_engine else None
            res = start_study_session(
                duration_minutes=duration,
                subject=subject,
                play_lofi=lofi,
                timer_only=timer_only,
                speak_cb=speak_fn,
            )
            return {
                "status": "ok" if res.get("success") else "error",
                "output": res.get("message", "Failed to start study session."),
                "result": res,
                "success": res.get("success", False),
            }

    except Exception as exc:
        logger.error("[Dispatcher:study_guard] Execution failed: %s", exc)
        return {
            "status": "error",
            "error": str(exc),
            "output": f"StudyGuard failed: {exc}",
            "success": False,
        }


async def execute_map_imagery(
    args: Dict[str, Any],
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Fetches sub-meter satellite / street imagery via Mapbox and persists it to .config/.mcp."""
    try:
        from actions.map import fetch_map_image

        return await fetch_map_image(
            location=args.get("location"),
            latitude=args.get("latitude"),
            longitude=args.get("longitude"),
            style=str(args.get("style", "satellite_streets")),
            zoom=args.get("zoom"),
            width=int(args.get("width", 800)),
            height=int(args.get("height", 800)),
            retina=bool(args.get("retina", True)),
            bearing=float(args.get("bearing", 0.0)),
            pitch=float(args.get("pitch", 0.0)),
            marker=bool(args.get("marker", True)),
            show_image=bool(args.get("show_image", False)),
        )
    except Exception as exc:
        logger.error("[Dispatcher:map_imagery] Execution failed: %s", exc)
        return {
            "status": "error",
            "error": str(exc),
            "output": f"Map imagery failed: {exc}",
            "success": False,
        }


def execute_open_globe(
    args: Dict[str, Any],
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Opens the A.Y.U. WebGL 2 3D/2D Globe window."""
    try:
        from actions.globe import open_globe

        res = open_globe(satellites=args.get("satellites"))
        return {"status": "ok", "success": bool(res.get("ok", True)), **res}
    except Exception as exc:
        logger.error("[Dispatcher:open_globe] Execution failed: %s", exc)
        return {"status": "error", "success": False, "error": str(exc), "output": f"Failed to open globe: {exc}"}


def execute_track_satellites(
    args: Dict[str, Any],
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Tracks up to 5 real-time NASA satellites on the Globe or lists the catalog."""
    try:
        from actions.globe import open_globe
        from actions.globe_satellites import (
            find_night_hemisphere_satellite,
            find_satellites_near_location,
            list_satellites,
            track_satellites,
        )

        if args.get("location") and args.get("list_only", True):
            req_sats = args.get("satellites") or args.get("query") or None
            res = find_satellites_near_location(str(args["location"]), satellites=req_sats)
            if not res.get("ok"):
                return {"status": "error", "success": False, **res}
            parts = []
            for s in res.get("satellites", [])[:5]:
                eta_txt = f"in ~{s['eta_min']} min ({s['eta_local']} local)" if s.get("eta_local") else "now"
                pass_txt = "passes over/near target" if s.get("passes_over") else "does not pass directly overhead in next 45 min"
                parts.append(
                    f"{s['name']} (now {int(s['distance_km'])} km away; closest approach {int(s['closest_upcoming_km'])} km {eta_txt}, {pass_txt})"
                )
            summary = "; ".join(parts)
            return {
                "status": "ok",
                "success": True,
                "output": f"Satellite pass prediction for {res['location']}: {summary}",
                **res,
            }

        if str(args.get("hemisphere", "")).lower() == "night":
            if args.get("list_only"):
                res = find_night_hemisphere_satellite(list_all=True)
                names = ", ".join(f"{s['name']} ({s['lat']}°, {s['lon']}°)" for s in res.get("satellites", [])[:8])
                return {
                    "status": "ok" if res.get("ok") else "warning",
                    "success": bool(res.get("ok")),
                    "output": f"Found {res.get('count', 0)} satellites currently in the night hemisphere: {names}" if names else "No LEO satellites found in the night hemisphere right now.",
                    **res,
                }
            res = find_night_hemisphere_satellite(list_all=False)
            if res.get("ok") and args.get("open_window", True):
                open_globe()
            return {"status": "ok" if res.get("ok") else "error", "success": bool(res.get("ok")), **res}

        if args.get("list_only"):
            res = list_satellites(query=str(args.get("query", "")))
            return {"status": "ok", "success": True, "output": f"Found {res['matched']} of {res['total']} satellites.", **res}

        sats = args.get("satellites") or args.get("query") or []
        res = track_satellites(sats)
        if res.get("ok"):
            from actions.globe import _get_live_port, _http_json
            port = _get_live_port()
            if port is not None:
                _http_json(f"http://127.0.0.1:{port}/api/control", method="POST", payload={"action": "refresh_satellites"})
            if args.get("open_window", True):
                open_globe()
        summary = ", ".join(
            f"{s['name']} ({s['lat']}°, {s['lon']}°, {s['alt_km']} km)"
            for s in res.get("satellites", [])
        )
        return {
            "status": "ok" if res.get("ok") else "error",
            "success": bool(res.get("ok")),
            "output": summary or res.get("error", "No satellites tracked."),
            **res,
        }
    except Exception as exc:
        logger.error("[Dispatcher:track_satellites] Execution failed: %s", exc)
        return {"status": "error", "success": False, "error": str(exc), "output": f"Satellite tracking failed: {exc}"}


def execute_globe_control(
    args: Dict[str, Any],
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Executes any full-window control command on the A.Y.U. WebGL 2 Globe."""
    try:
        from actions.globe import control_globe

        res = control_globe(
            action=str(args.get("action", "get_state")),
            location=args.get("location"),
            lat=args.get("lat"),
            lon=args.get("lon"),
            zoom=args.get("zoom"),
            style=args.get("style"),
            mode=args.get("mode"),
            grid=args.get("grid"),
            atmosphere=args.get("atmosphere"),
            spin=args.get("spin"),
            fullscreen=args.get("fullscreen"),
            satellites_panel=args.get("satellites_panel"),
            satellites=args.get("satellites"),
            cache_style=args.get("cache_style"),
            vision=args.get("vision"),
            flights=args.get("flights"),
            hazards=args.get("hazards"),
            place_name=args.get("place_name"),
            real_earth=args.get("real_earth"),
            origin=args.get("origin"),
            country=args.get("country"),
        )
        return {"status": "ok" if res.get("ok") else "error", "success": bool(res.get("ok")), **res}
    except Exception as exc:
        logger.error("[Dispatcher:globe_control] Execution failed: %s", exc)
        return {"status": "error", "success": False, "error": str(exc), "output": f"Globe control failed: {exc}"}


def execute_focus_satellite(
    args: Dict[str, Any],
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Focuses (2D lock) or chases (3D cockpit cam) a specific NASA satellite."""
    try:
        from actions.globe import control_globe, focus_satellite_on_globe

        mode = str(args.get("mode", "2d_lock")).lower().strip()
        sat = args.get("satellite") or args.get("name")
        if args.get("exit"):
            res = focus_satellite_on_globe(clear=True)
        elif mode == "3d_chase" or "chase" in mode:
            res = control_globe(action="chase_satellite", satellites=[sat] if sat else None)
        else:
            res = focus_satellite_on_globe(satellite=sat, clear=False)
        return {"status": "ok" if res.get("ok") else "error", "success": bool(res.get("ok")), **res}
    except Exception as exc:
        logger.error("[Dispatcher:focus_satellite] Execution failed: %s", exc)
        return {"status": "error", "success": False, "error": str(exc), "output": f"Focus satellite failed: {exc}"}


# ── Dynamic Tool Route Integration ───────────────────────────────────────────

from tools.registry.toolroute import (
    auto_discover_mirror_routes,
    get_fallback_route,
    handle_no_tool_available,
)

auto_discover_mirror_routes()


def execute_manage_commitment(
    args: Dict[str, Any],
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Updates, reschedules, completes, or lists cognitive commitments."""
    try:
        from core.cognitive_bridge import get_cognitive_bridge

        bridge = get_cognitive_bridge()
        ledger = getattr(getattr(bridge.cognitive, "engine", None), "ledger", None)
        if ledger is None or not hasattr(ledger, "manage_commitment"):
            return {"success": False, "error": "Commitment ledger unavailable."}

        raw_off = args.get("offset_hours")
        offset_h = float(raw_off) if raw_off is not None else None
        res = ledger.manage_commitment(
            action=str(args.get("action") or "list"),
            commitment_id=str(args.get("commitment_id") or ""),
            new_due=str(args.get("new_due") or ""),
            offset_hours=offset_h,
            reason=str(args.get("reason") or ""),
        )
        if res.get("success") and res.get("cid") and bridge.proactive is not None:
            key = f"mem:sla:{res['cid']}"
            next_ts = res.get("next_eval_ts")
            if isinstance(next_ts, (int, float)) and next_ts > time.time():
                bridge.proactive.policy._cooldown_until[key] = float(next_ts)
            elif res.get("action") in ("complete", "dismiss"):
                bridge.proactive.policy._cooldown_until.pop(key, None)
        res.setdefault("output", json.dumps(res, ensure_ascii=False, default=str))
        return res
    except Exception as exc:
        return {"success": False, "error": str(exc), "output": f"Commitment action failed: {exc}"}


async def execute_voice_tool(
    name: str,
    args: Dict[str, Any],
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Routes voice session tools to their respective handler functions."""
    clean_name = name.strip()

    if clean_name == "set_focus_mode":
        return execute_set_focus_mode(args, context)
    elif clean_name == "system_status":
        return execute_system_status(args, context)
    elif clean_name == "screen_process":
        return await execute_screen_process(args, context)
    elif clean_name == "save_memory":
        return execute_save_memory(args, context)
    elif clean_name == "recall_memory":
        return execute_recall_memory(args, context)
    elif clean_name == "undo":
        return execute_undo(args, context)
    elif clean_name == "spawn_dev_agent":
        return await execute_spawn_dev_agent(args, context)
    elif clean_name == "instagram_mcp":
        return await execute_instagram_mcp(args, context)
    elif clean_name == "open_app":
        return execute_open_app(args, context)
    elif clean_name == "device_location":
        return execute_device_location(args, context)
    elif clean_name == "call_assistant":
        return execute_call_assistant(args, context)
    elif clean_name == "study_guard":
        return execute_study_guard(args, context)
    elif clean_name == "map_imagery":
        return await execute_map_imagery(args, context)
    elif clean_name == "open_globe":
        return execute_open_globe(args, context)
    elif clean_name == "track_satellites":
        return execute_track_satellites(args, context)
    elif clean_name == "globe_control":
        return execute_globe_control(args, context)
    elif clean_name == "focus_satellite":
        return execute_focus_satellite(args, context)
    elif clean_name == "manage_commitment":
        return execute_manage_commitment(args, context)
    elif clean_name == "configure_env":
        from tools.registry.env_config_tool import execute_configure_env

        return await execute_configure_env(args, context)

    return handle_no_tool_available(clean_name, error_detail=f"Voice tool '{clean_name}' is not recognized.")


# ── External MCP Server Dispatcher ────────────────────────────────────────────

async def execute_mcp_tool(
    name: str,
    args: Dict[str, Any],
) -> Dict[str, Any]:
    """Routes execution to external MCP bridges (Windows-MCP, WhatsApp-MCP, etc.)."""
    clean_name = name.strip()
    try:
        from tools.mcp.mcp_manager import get_mcp_manager
        mgr = get_mcp_manager()
        mcp_res = await mgr.execute_tool(clean_name, args)

        if isinstance(mcp_res, dict):
            if "success" not in mcp_res:
                mcp_res["success"] = True
            if "output" not in mcp_res:
                mcp_res["output"] = json.dumps(mcp_res)

            # Check for missing tool / no bridge handler to return clean no_tool_available
            err_text = str(mcp_res.get("error") or mcp_res.get("output") or "").lower()
            if not mcp_res.get("success", False) and (
                "no registered bridge handler" in err_text
                or "not found" in err_text
                or "unknown tool" in err_text
                or "not recognized" in err_text
            ):
                return handle_no_tool_available(clean_name, error_detail=mcp_res.get("output"))

            return mcp_res

        return {
            "success": True,
            "output": str(mcp_res),
            "result": mcp_res,
        }
    except Exception as exc:
        logger.error("[Dispatcher:MCP] Execution failed for '%s': %s", clean_name, exc)
        return {
            "success": False,
            "error": str(exc),
            "output": f"MCP tool execution failed for '{clean_name}': {exc}",
        }


# ── Custom Handlers Registration ──────────────────────────────────────────────

def register_tool_handler(name: str, handler: Callable[..., Any]) -> None:
    """Registers a dynamic or plugin tool handler function."""
    _CUSTOM_HANDLERS[name.strip()] = handler
    logger.info("[Dispatcher] Registered custom handler for '%s'", name.strip())


def unregister_tool_handler(name: str) -> bool:
    """Removes a previously registered dynamic tool handler."""
    removed = _CUSTOM_HANDLERS.pop(name.strip(), None) is not None
    if removed:
        logger.info("[Dispatcher] Unregistered custom handler for '%s'", name.strip())
    return removed


def _track_background_task(task: asyncio.Task) -> None:
    """Retains reference to background asyncio tasks to prevent premature garbage collection."""
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)


# ── Central Dispatch Function ─────────────────────────────────────────────────

async def dispatch_tool(
    name: str,
    args: Optional[Dict[str, Any]] = None,
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Central dispatcher routing any tool execution across the AYU architecture.
    Empowered with Pre-Flight Semantic Interception and In-Flight Micro-Reflection.

    Resolution Pipeline:
    1. Pre-Flight Semantic Interceptor — Path auto-anchoring, CWD injection, scan scoping
    2. Execution Core:
       - Custom Handlers Override
       - Developer / ReAct Tools
       - Voice Live Session Tools
       - External MCP Tools
    3. In-Flight Micro-Reflection Loop — Sub-80ms recovery & output distillation
    """
    ctx = context or {}
    clean_name = (name or "").strip()
    clean_args = dict(args or {})

    # 0. Deferred Tool Discovery & Execution Bridge (tool_search / tool_describe / tool_call)
    from tools.registry.catalog_index import (
        BRIDGE_TOOL_NAMES,
        TOOL_CALL_NAME,
        TOOL_DESCRIBE_NAME,
        TOOL_SEARCH_NAME,
    )
    if clean_name in BRIDGE_TOOL_NAMES:
        from tools.registry.deferred_router import (
            handle_tool_describe,
            handle_tool_search,
            load_deferral_config,
            partition_tool_specs,
            resolve_bridge_calls,
        )
        from tools.registry.tool import find_tool_declaration, get_tools

        scope = str(ctx.get("tool_scope") or ("voice" if ctx.get("session_engine") else "all")).lower().strip()
        raw_defs = get_tools(scope=scope, format_type="canonical", include_mcp=True, deferred=False)
        cfg = load_deferral_config()
        visible_defs, deferrable_defs = partition_tool_specs(raw_defs, scope=scope, config=cfg)

        if clean_name == TOOL_SEARCH_NAME:
            return handle_tool_search(clean_args, deferrable_defs=deferrable_defs, scope=scope, config=cfg)

        if clean_name == TOOL_DESCRIBE_NAME:
            return handle_tool_describe(clean_args, deferrable_defs=deferrable_defs, visible_defs=visible_defs)

        if clean_name == TOOL_CALL_NAME:
            if ctx.get("_via_tool_call"):
                err = "Nested tool_call recursion is not permitted."
                return {"success": False, "error": err, "output": err}

            allowed_names = {str(d.get("name") or "") for d in deferrable_defs if d.get("name")}
            vis_names = {str(d.get("name") or "") for d in visible_defs if d.get("name")}
            entries, resolve_err = resolve_bridge_calls(
                clean_args,
                allowed_deferrable_names=allowed_names,
                schema_lookup=lambda n: find_tool_declaration(n, include_mcp=True),
                visible_names=vis_names,
            )
            if resolve_err:
                return {"success": False, "error": resolve_err, "output": resolve_err}

            inner_ctx = {**ctx, "_via_tool_call": True}
            if len(entries) == 1:
                ent = entries[0]
                res = await dispatch_tool(name=ent["name"], args=ent["arguments"], context=inner_ctx)
                if isinstance(res, dict):
                    res.setdefault("bridged_tool", ent["name"])
                return res

            results_batch = []
            for ent in entries:
                r = await dispatch_tool(name=ent["name"], args=ent["arguments"], context=inner_ctx)
                results_batch.append({"name": ent["name"], **r})
            return {
                "success": all(bool(item.get("success", False)) for item in results_batch),
                "results": results_batch,
                "output": json.dumps(results_batch, ensure_ascii=False, default=str),
            }

    # 1. Pre-Flight Semantic Interception
    try:
        from helpers.ai.interceptor import pre_flight_intercept
        clean_name, clean_args = pre_flight_intercept(clean_name, clean_args, context=ctx)
    except Exception as intercept_err:
        logger.warning("[Dispatcher:PreFlight] Interceptor notice: %s", intercept_err)

    # 1.1 Pre-Flight Experiential Grounding & Mistake Immunity
    try:
        from helpers.ai.learning import LearningEngine, GroundingDecision
        learning_engine = LearningEngine.get_instance()
        target_path = clean_args.get("path") or clean_args.get("file_path")
        if target_path and isinstance(target_path, str) and len(target_path.strip()) > 2:
            grounding_res = learning_engine.ground_target(target_path, entity_type="PATH")
            if grounding_res.decision == GroundingDecision.AUTO_CORRECT:
                logger.info(
                    "[Dispatcher:Learning] Auto-grounded path '%s' -> '%s'",
                    target_path,
                    grounding_res.resolved_target,
                )
                if "path" in clean_args:
                    clean_args["path"] = grounding_res.resolved_target
                if "file_path" in clean_args:
                    clean_args["file_path"] = grounding_res.resolved_target
            elif grounding_res.decision == GroundingDecision.DOUBT:
                prompt = learning_engine.clarify_doubt(grounding_res)
                logger.warning(
                    "[Dispatcher:Learning] Doubt encountered for target '%s': %s",
                    target_path,
                    prompt.spoken_text,
                )
                clean_args["_learning_doubt"] = {
                    "spoken_question": prompt.spoken_text,
                    "suggested_target": prompt.suggested_target,
                    "candidates": prompt.candidates,
                }
                # Dispatch doubt clarification event to Dashboard UI if present
                ui = ctx.get("ui") if isinstance(ctx, dict) else None
                if ui and hasattr(ui, "doubt_clarify"):
                    ui.doubt_clarify(
                        question=prompt.spoken_text,
                        original_target=prompt.original_target,
                        suggested_target=prompt.suggested_target,
                        candidates=prompt.candidates,
                        entity_type=prompt.entity_type,
                    )
    except Exception as learn_err:
        logger.debug("[Dispatcher:Learning] Pre-flight grounding pass notice: %s", learn_err)

    # 1.2 Cognitive Security & Provenance ActionGate (Stage P-28 / P-29)
    _cog_bridge = None
    try:
        from core.cognitive_bridge import get_cognitive_bridge
        _cog_bridge = get_cognitive_bridge()
        auth_dec = _cog_bridge.authorize_tool(clean_name, clean_args, context=ctx)
        if not auth_dec.allowed:
            logger.warning(
                "[Dispatcher:CognitiveGate] Blocked '%s' (verdict=%s, reason=%s)",
                clean_name,
                auth_dec.verdict,
                auth_dec.reason,
            )
            return {
                "success": False,
                "blocked_by_cognitive_gate": True,
                "verdict": auth_dec.verdict,
                "requires_confirmation": auth_dec.requires_confirmation,
                "why_card": auth_dec.why_card,
                "error": f"Blocked by Cognitive Security Gate ({auth_dec.verdict}): {auth_dec.reason}",
                "output": f"Action '{clean_name}' blocked pending confirmation ({auth_dec.verdict}): {auth_dec.reason}",
            }
    except Exception as gate_err:
        logger.debug("[Dispatcher:CognitiveGate] Pre-flight gate note: %s", gate_err)

    # 2. Execution Routine
    async def _execute_raw(t_name: str, t_args: Dict[str, Any]) -> Dict[str, Any]:
        # A. Custom Handlers Override
        if t_name in _CUSTOM_HANDLERS:
            handler = _CUSTOM_HANDLERS[t_name]
            try:
                if inspect.iscoroutinefunction(handler):
                    res = await handler(t_args, ctx)
                else:
                    res = handler(t_args, ctx)
                if isinstance(res, dict):
                    return res
                return {"success": True, "output": str(res), "result": res}
            except Exception as exc:
                logger.error("[Dispatcher] Custom handler '%s' failed: %s", t_name, exc)
                return {
                    "success": False,
                    "error": str(exc),
                    "output": f"Custom handler for '{t_name}' failed: {exc}",
                }

        # B. Developer / ReAct Tools
        if t_name in DEV_TOOL_NAMES or "bash" in t_name or "python" in t_name:
            sandbox = ctx.get("sandbox")
            workspace_root = ctx.get("workspace_root") or _DEFAULT_WORKSPACE_ROOT
            return await execute_dev_tool(
                name=t_name,
                args=t_args,
                sandbox=sandbox,
                workspace_root=workspace_root,
                context=ctx,
            )

        # C. Voice Live Session Tools
        if t_name in VOICE_TOOL_NAMES:
            return await execute_voice_tool(name=t_name, args=t_args, context=ctx)

        # D. Dynamic Private Extension Tools (Auto-Discovered)
        if is_private_tool(t_name):
            return await dispatch_private_tool(tool_name=t_name, args=t_args, context=ctx)

        # E. External MCP Tools
        return await execute_mcp_tool(name=t_name, args=t_args)

    raw_res = await _execute_raw(clean_name, clean_args)

    # 2.5 Dynamic Strict Mirror Fallback Engine
    # If a native primary tool failed, dynamically trigger its registered MCP mirror fallback
    is_success = raw_res.get("success", True)
    if not is_success:
        fallback_route = get_fallback_route(clean_name)
        if fallback_route and fallback_route.should_fallback(raw_res, clean_args):
            mcp_tool_name = fallback_route.mcp_mirror
            fallback_args = fallback_route.adapt_to_mcp(clean_args)
            logger.info(
                "[Dispatcher:Fallback] Native primary '%s' failed. Dynamically triggering MCP mirror '%s' with args %s",
                clean_name,
                mcp_tool_name,
                fallback_args,
            )
            try:
                mcp_res = await execute_mcp_tool(name=mcp_tool_name, args=fallback_args)
                if mcp_res.get("success", False):
                    mcp_res["fallback_applied"] = True
                    mcp_res["primary_tool"] = clean_name
                    mcp_res["fallback_tool"] = mcp_tool_name
                    mcp_res["primary_error"] = raw_res.get("error") or raw_res.get("output")
                    logger.info("[Dispatcher:Fallback] Dynamic MCP mirror '%s' succeeded as fallback!", mcp_tool_name)
                    raw_res = mcp_res
                else:
                    logger.warning("[Dispatcher:Fallback] Dynamic MCP mirror '%s' also failed: %s", mcp_tool_name, mcp_res.get("error"))
            except Exception as fb_err:
                logger.error("[Dispatcher:Fallback] Exception during dynamic fallback to '%s': %s", mcp_tool_name, fb_err)

    # 2.6 Sync outgoing messaging tools back into MGC & CognitiveAdapter (closes commitments)
    if _cog_bridge is not None and isinstance(raw_res, dict):
        try:
            _cog_bridge.sync_tool_outbound(clean_name, clean_args, raw_res)
        except Exception as sync_err:
            logger.debug("[Dispatcher:CognitiveSync] Outbound sync note: %s", sync_err)

    # 3. In-Flight Micro-Reflection & Self-Healing Loop (<80ms)
    try:
        from helpers.ai.micro_reflection import micro_reflect_and_heal
        healed = await micro_reflect_and_heal(
            name=clean_name,
            args=clean_args,
            initial_result=raw_res,
            context=ctx,
            tool_executor=_execute_raw,
        )
        if healed:
            return healed
    except Exception as heal_err:
        logger.debug("[Dispatcher:MicroReflection] Self-healing notice: %s", heal_err)

    return raw_res


# ── OOP Dispatcher Interface ──────────────────────────────────────────────────

class ToolDispatcher:
    """Production tool execution coordinator."""

    def __init__(self) -> None:
        self._custom_handlers = _CUSTOM_HANDLERS

    def register(self, name: str, handler: Callable[..., Any]) -> None:
        register_tool_handler(name, handler)

    def unregister(self, name: str) -> bool:
        return unregister_tool_handler(name)

    async def dispatch(
        self,
        name: str,
        args: Optional[Dict[str, Any]] = None,
        context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        return await dispatch_tool(name=name, args=args, context=context)


_DISPATCHER_INSTANCE: Optional[ToolDispatcher] = None


def get_tool_dispatcher() -> ToolDispatcher:
    """Returns the singleton ToolDispatcher instance."""
    global _DISPATCHER_INSTANCE
    if _DISPATCHER_INSTANCE is None:
        _DISPATCHER_INSTANCE = ToolDispatcher()
    return _DISPATCHER_INSTANCE


__all__ = [
    "dispatch_tool",
    "execute_voice_tool",
    "execute_mcp_tool",
    "execute_system_status",
    "execute_screen_process",
    "execute_save_memory",
    "execute_recall_memory",
    "execute_undo",
    "execute_spawn_dev_agent",
    "execute_open_app",
    "execute_study_guard",
    "execute_map_imagery",
    "execute_open_globe",
    "execute_track_satellites",
    "execute_globe_control",
    "execute_focus_satellite",
    "register_tool_handler",
    "unregister_tool_handler",
    "ToolDispatcher",
    "get_tool_dispatcher",
    "DEV_TOOL_NAMES",
    "VOICE_TOOL_NAMES",
]
