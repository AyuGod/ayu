"""Self-registering host, voice session, app, call, study, and dev-agent tools."""

from __future__ import annotations

import asyncio
import logging
import platform
import time
from typing import Any

from core.config import PROJECT_ROOT as _DEFAULT_WORKSPACE_ROOT
from tools.registry.registry import registry

logger = logging.getLogger("AYU.Tools.System")

_BACKGROUND_TASKS: set[asyncio.Task] = set()


def _track_background_task(task: asyncio.Task) -> None:
    """Retains reference to background asyncio tasks to prevent premature garbage collection."""
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)


def execute_set_focus_mode(
    args: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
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
        except Exception as exc:
            logger.warning("[System:set_focus_mode] Error setting focus mode: %s", exc)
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
    args: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Inspects host machine resources (CPU load, RAM usage, platform)."""
    cpu_percent = 0.0
    ram_percent = 0.0
    ram_used_gb = 0.0
    ram_total_gb = 0.0

    try:
        import psutil  # pyrefly: ignore[untyped-import]
        cpu_percent = psutil.cpu_percent(interval=None)
        vmem = psutil.virtual_memory()
        ram_percent = vmem.percent
        ram_used_gb = round(vmem.used / (1024**3), 1)
        ram_total_gb = round(vmem.total / (1024**3), 1)
    except Exception as exc:
        logger.warning("[System:system_status] psutil query fallback: %s", exc)

    daemons: dict[str, dict[str, Any]] = {}
    daemon_parts: list[str] = []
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
        logger.debug("[System:system_status] Daemon status fallback: %s", exc)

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
    args: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Captures desktop screenshot or webcam snapshot and queues it for visual analysis."""
    ctx = context or {}
    engine = ctx.get("session_engine")
    angle = str(args.get("angle", "screen")).lower().strip()
    focus_query = str(args.get("text", "Describe what is visible.")).strip()

    if engine is None:
        msg = "No live visual session engine is active in the current context."
        logger.info("[System:screen_process] %s", msg)
        return {"status": "unavailable", "message": msg, "success": False, "output": msg}

    now = time.monotonic()
    busy = getattr(engine, "_vision_busy", False)
    last_time = getattr(engine, "_vision_last_time", 0.0)

    if busy or (now - last_time) < 3.0:
        msg = "Vision is currently processing a frame. Please await analysis."
        return {"status": "rate_limited", "message": msg, "success": False, "output": msg}

    engine._vision_busy = True
    engine._vision_last_time = now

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
        return {"status": "queued", "message": msg, "success": True, "output": msg}
    except Exception as exc:
        engine._vision_busy = False
        err_msg = f"Failed to capture frame: {exc}"
        logger.error("[System:screen_process] %s", err_msg)
        return {"status": "error", "error": err_msg, "success": False, "output": err_msg}


def execute_undo(
    args: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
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
            return {"status": "ok", "action": action, "message": msg, "success": True, "output": msg}

        res = store.restore_checkpoint(ws, commit_hash=snaps[0]["hash"], safe=True)
        res.setdefault("status", "ok" if res.get("success") else "error")
        res["action"] = action
        return res
    except Exception as exc:
        logger.debug("[System:undo] Fallback notice: %s", exc)
        msg = "Undo history checked; no reversible operation pending."
        return {"status": "ok", "action": action, "message": msg, "success": True, "output": msg}


async def execute_spawn_dev_agent(
    args: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Launches an autonomous background ReAct developer agent for complex coding tasks."""
    ctx = context or {}
    goal = str(args.get("goal") or "").strip()
    max_turns = int(args.get("max_turns", 15))

    if not goal:
        err_msg = "No goal specified for the development agent."
        return {"status": "error", "message": err_msg, "success": False, "output": f"Error: {err_msg}"}

    workspace_root = ctx.get("workspace_root") or _DEFAULT_WORKSPACE_ROOT

    try:
        from helpers.ai.interceptor import dynamic_classify_agent_goal
        classification = dynamic_classify_agent_goal(goal=goal, workspace_root=str(workspace_root), context=ctx)
        if classification.get("is_overkill"):
            from helpers.ai.locator import locate_file_hierarchy
            logger.info("[System:DevAgent] Overkill prevented dynamically: Rerouting search goal '%s' directly to native locator.", goal)
            return locate_file_hierarchy(query=goal, workspace_root=str(workspace_root))
    except Exception as class_err:
        logger.debug("[System:DevAgent] Dynamic classification notice: %s", class_err)

    ui = ctx.get("ui")
    session_engine = ctx.get("session_engine")

    async def _background_agent_runner(task_goal: str, turns: int) -> None:
        try:
            from helpers.agent import DevAgent
            from tools.registry.task_progress import emit_task_event  # pyrefly: ignore[missing-import]

            def _confirm_bridge(title: str, desc: str) -> bool:
                if ui and hasattr(ui, "show_confirm"):
                    if hasattr(ui, "write_log"):
                        ui.write_log(f"CONFIRM: {title} - {desc}")
                    return False
                return False

            def _on_dev_step(step: dict[str, Any]) -> None:
                turn = step.get("turn", 0)
                tool = step.get("tool", "step")
                emit_task_event(
                    ctx,
                    phase="progress",
                    task_name="spawn_dev_agent",
                    message=f"[DEV_AGENT_PROGRESS] Turn {turn}: running '{tool}' for '{task_goal[:50]}'.",
                    speak=True,
                    debounce_s=12.0,
                )

            agent = DevAgent(
                workspace_root=workspace_root,
                max_turns=turns,
                confirm_callback=_confirm_bridge,
            )
            agent_res = await agent.run(task_goal, on_step_callback=_on_dev_step)
            succeeded = bool(agent_res.get("success"))
            tag = "[DEV_AGENT_DONE]" if succeeded else "[DEV_AGENT_FAILED]"
            summary = agent_res.get("summary", "Task completed.")
            notification = f"{tag} Goal: '{task_goal[:80]}'. Outcome: {summary}"
            logger.info("[System:DevAgent] Finished -> %s", notification)

            emit_task_event(
                ctx,
                phase="completed" if succeeded else "failed",
                task_name="spawn_dev_agent",
                message=notification,
                speak=True,
                priority="high",
            )
            if "on_dev_agent_complete" in ctx and callable(ctx["on_dev_agent_complete"]):
                ctx["on_dev_agent_complete"](notification)
        except Exception as dev_err:
            from tools.registry.task_progress import emit_task_event  # pyrefly: ignore[missing-import]

            logger.error("[System:DevAgent] Background task failed: %s", dev_err)
            err_notification = f"[DEV_AGENT_FAILED] Agent error on '{task_goal[:60]}': {dev_err}"
            emit_task_event(
                ctx,
                phase="failed",
                task_name="spawn_dev_agent",
                message=err_notification,
                speak=True,
                priority="high",
            )
            if "on_dev_agent_complete" in ctx and callable(ctx["on_dev_agent_complete"]):
                ctx["on_dev_agent_complete"](err_notification)

    runner_task = asyncio.create_task(_background_agent_runner(goal, max_turns))
    _track_background_task(runner_task)

    msg = f"Autonomous developer agent launched in background for goal: '{goal}'. Result will be announced via [DEV_AGENT_DONE]."
    return {"status": "started", "message": msg, "success": True, "output": msg}


_CROSS_PLATFORM_APPS: frozenset[str] = frozenset({
    "whatsapp",
    "whatsapp business",
    "instagram",
    "telegram",
    "youtube",
    "chrome",
    "gmail",
    "maps",
    "spotify",
    "settings",
    "camera",
    "discord",
})


def _is_phone_adb_online(context: dict[str, Any] | None = None) -> bool:
    try:
        from brain.cognitive.sensory.adb_phone_daemon import AdbPhoneDaemon

        daemon = AdbPhoneDaemon.get_active_instance()
        if daemon is not None and daemon.active_serial:
            return True
    except Exception:
        pass
    try:
        from tools.registry.toolroute import _has_online_local_adb

        online, _ = _has_online_local_adb(context)
        return bool(online)
    except Exception:
        return False


async def execute_open_app(
    args: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Launches an application on PC (`actions.system.open_app`) or connected Android phone (`phone_adb`)."""
    raw_target = str(args.get("target") or "").strip().lower()
    app_name = str(args.get("app_name") or args.get("app") or "").strip()

    if (not raw_target or raw_target == "auto") and app_name:
        on_pc = True
        try:
            from actions.system.open_app import is_app_installed_windows
            on_pc = is_app_installed_windows(app_name)
        except Exception as pc_exc:
            logger.warning("[System:open_app] Windows install check failed: %s", pc_exc)
        on_phone = _is_phone_adb_online(context)
        logger.info(
            "[System:open_app] Resolving '%s': raw_target=%r, on_pc=%s, on_phone=%s",
            app_name,
            raw_target or "auto",
            on_pc,
            on_phone,
        )

        if app_name.lower() in _CROSS_PLATFORM_APPS:
            if on_pc and on_phone:
                question = f"Do you want me to open {app_name} on your PC or on your phone?"
                try:
                    from brain.cognitive.doubts import DoubtEngine, detect_locale  # pyrefly: ignore[missing-module-attribute]

                    ctx = context if isinstance(context, dict) else {}
                    utt = str(ctx.get("user_utterance") or "")
                    lang = detect_locale(utt) if utt else "en"
                    DoubtEngine.get_instance().clarify_any(
                        raw_target=app_name,
                        entity_type="DEVICE",
                        candidates=["PC", "Phone (ADB)"],
                        language=lang,
                    )
                except Exception as doubt_exc:
                    logger.warning("[System:open_app] DoubtEngine note: %s", doubt_exc)
                return {
                    "success": False,
                    "needs_clarification": True,
                    "spoken_question": question,
                    "candidates": ["PC", "Phone (ADB)"],
                    "output": question,
                }
            elif on_phone and not on_pc:
                raw_target = "phone"
            elif not on_pc and not on_phone:
                return {
                    "status": "error",
                    "success": False,
                    "app_not_installed": True,
                    "output": f"'{app_name}' is not installed on this PC and no phone (ADB) is connected.",
                }

    target = raw_target or "pc"
    if target in ("phone", "mobile", "android"):
        try:
            from tools.builtins.phone_adb_tool import execute_phone_adb

            app_name = str(args.get("app_name") or args.get("app") or "").strip()
            pkg_map = {
                "whatsapp": "com.whatsapp",
                "whatsapp business": "com.whatsapp.w4b",
                "instagram": "com.instagram.android",
                "telegram": "org.telegram.messenger",
                "youtube": "com.google.android.youtube",
                "chrome": "com.android.chrome",
                "gmail": "com.google.android.gm",
                "maps": "com.google.android.apps.maps",
                "spotify": "com.spotify.music",
                "camera": "com.android.camera",
                "settings": "com.android.settings",
            }
            pkg = pkg_map.get(app_name.lower(), app_name)
            if "." not in pkg and app_name:
                pkgs_res = await execute_phone_adb({"action": "list_packages"}, context=context)
                for p in pkgs_res.get("packages") or []:
                    if app_name.lower().replace(" ", "") in p.lower():
                        pkg = p
                        break
            res = await execute_phone_adb(
                {"action": "open_app", "arg": pkg, "confirmed": True},
                context=context,
            )
            out_phone: dict[str, Any] = {
                "status": "success" if res.get("success") else "error",
                "output": res.get("output") or res.get("error", ""),
                "success": bool(res.get("success")),
            }
            if not out_phone["success"]:
                out_phone["error"] = res.get("error") or res.get("output") or "Phone ADB open_app failed."
            return out_phone
        except Exception as exc:
            logger.error("[System:open_app:phone] Execution failed: %s", exc)
            return {"status": "error", "error": str(exc), "output": f"Error opening phone app: {exc}", "success": False}

    try:
        from actions.system.open_app import is_app_installed_windows, open_app
        res = open_app(parameters=args)
        success = not res.lower().startswith("could not") and not res.lower().startswith("failed")
        out: dict[str, Any] = {"status": "success" if success else "warning", "output": res, "success": success}
        if not success and app_name and not is_app_installed_windows(app_name):
            out["app_not_installed"] = True
        return out
    except Exception as exc:
        logger.error("[System:open_app] Execution failed: %s", exc)
        return {"status": "error", "error": str(exc), "output": f"Error opening application: {exc}", "success": False}


def execute_device_location(
    args: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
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
        return {"status": "success", "success": True, "output": summary, "location": loc}
    except Exception as exc:
        logger.error("[System:device_location] Execution failed: %s", exc)
        return {"status": "error", "error": str(exc), "output": f"Error querying device location: {exc}", "success": False}


def execute_call_assistant(
    args: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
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

        if action in ("hang_up", "hangup", "end", "cut", "decline"):
            ok = hang_up_active_call(message=message)
            msg = "Screened call ended and briefing card generated." if ok else "No active call session to hang up."
            return {"status": "ok" if ok else "warning", "output": msg, "success": ok}

        if action in ("start_auto_pickup", "enable_auto_pickup", "start_watcher"):
            from actions.call_assistant import start_call_watcher
            ui = ctx.get("ui")
            session_engine = ctx.get("session_engine")
            speak_fn = getattr(session_engine, "speak", None) if session_engine else None
            delay = float(args.get("delay", 10.0))
            start_call_watcher(auto_pickup_seconds=delay, ui=ui, speak_fn=speak_fn)
            msg = f"Auto-pickup watcher online. Calls unanswered within {int(delay)}s will be screened automatically by AYU."
            return {"status": "ok", "output": msg, "success": True, "delay": delay}

        if action in ("stop_auto_pickup", "disable_auto_pickup", "stop_watcher"):
            from actions.call_assistant import stop_call_watcher
            stop_call_watcher()
            return {"status": "ok", "output": "Auto-pickup watcher stopped.", "success": True}

        if action in ("status", "check"):
            from actions.call_assistant import find_active_or_incoming_call, is_call_watcher_active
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

        ui = ctx.get("ui")
        session_engine = ctx.get("session_engine")
        speak_fn = getattr(session_engine, "speak", None) if session_engine else None

        from actions.call_assistant import find_active_or_incoming_call
        inc = find_active_or_incoming_call(app_filter=app)
        event_payload: dict[str, Any] = dict(inc or {})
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
        logger.error("[System:call_assistant] Execution failed: %s", exc)
        return {"status": "error", "error": str(exc), "output": f"Call Assistant failed: {exc}", "success": False}


def execute_study_guard(
    args: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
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

        if action in ("pause", "hold"):
            res = pause_study_session()
            return {
                "status": "ok" if res.get("success") else "warning",
                "output": res.get("message"),
                "result": res,
                "success": res.get("success", False),
            }

        if action in ("resume", "continue", "unpause"):
            res = resume_study_session()
            return {
                "status": "ok" if res.get("success") else "warning",
                "output": res.get("message"),
                "result": res,
                "success": res.get("success", False),
            }

        if action in ("status", "check", "remaining", "score"):
            res = get_study_status()
            return {
                "status": "ok",
                "output": res.get("message", "No active session in progress."),
                "result": res,
                "success": True,
            }

        if action in ("check_camera", "camera", "test_cam"):
            avail, idx, msg = check_camera()
            return {"status": "ok", "output": msg, "camera_available": avail, "camera_index": idx, "success": avail}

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
        logger.error("[System:study_guard] Execution failed: %s", exc)
        return {"status": "error", "error": str(exc), "output": f"StudyGuard failed: {exc}", "success": False}


_SYSTEM_TOOLS = (
    (
        {
            "name": "set_focus_mode",
            "description": (
                "Enables or disables AI Focus Mode (neural voice isolation). "
                "When enabled, the system uses deep neural VAD to filter out all mechanical keyboard typing, "
                "background chatter, and room noise, reacting only to clean high-confidence speech. "
                "Call this when the user asks to enter, enable, switch to, exit, leave, or turn off focus mode."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "enabled": {"type": "boolean", "description": "True to activate Focus Mode, False to deactivate."},
                    "reason": {"type": "string", "description": "Optional context or user request explanation."},
                },
                "required": ["enabled"],
            },
            "behavior": "NON_BLOCKING",
            "scope": "voice",
        },
        execute_set_focus_mode,
    ),
    (
        {
            "name": "system_status",
            "description": (
                "Returns current host machine resource metrics (CPU load, RAM usage, platform) AND live status "
                "(running/stopped/crashed, PID, port) of all A.Y.U. managed daemons "
                "(whatsapp-mcp / WhatsApp daemon, run_mgc / MGC gateway, instagram-mcp, pc-monitor, ayu-boot). "
                "ALWAYS call this tool when asked whether WhatsApp daemon, MGC, Instagram MCP, or PC monitor is running; "
                "do NOT use windows_mcp__Process(mode='list') for daemon checks because it only shows the top 20 processes by memory."
            ),
            "parameters": {"type": "object", "properties": {}},
            "behavior": "NON_BLOCKING",
            "scope": "voice",
        },
        execute_system_status,
    ),
    (
        {
            "name": "screen_process",
            "description": (
                "Captures the desktop screen or webcam snapshot for visual analysis. "
                "Must be called when the user asks what is on screen, look at camera, or check display."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "angle": {"type": "string", "description": "'screen' to capture desktop display, 'camera' for webcam snapshot."},
                    "text": {"type": "string", "description": "Specific question or visual inspection focus."},
                },
            },
            "behavior": "NON_BLOCKING",
            "scope": "voice",
        },
        execute_screen_process,
    ),
    (
        {
            "name": "undo",
            "description": "Reverses the previous reversible system or file modification where supported.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "'list' to view history, 'undo' to revert."},
                },
            },
            "behavior": "NON_BLOCKING",
            "scope": "voice",
        },
        execute_undo,
    ),
    (
        {
            "name": "spawn_dev_agent",
            "description": (
                "Launches an autonomous background developer agent ONLY for complex, multi-step engineering tasks "
                "(e.g. building whole features, multi-file architectural refactoring, running and fixing test suites). "
                "STRICT RULE: NEVER use for simple single-turn tasks, finding or locating files, scanning drives, "
                "running shell commands, or opening apps — use locate_file, search_files, or open_app directly. "
                "Returns immediately while the agent works in the background and announces [DEV_AGENT_DONE] upon completion."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "goal": {"type": "string", "description": "Clear, detailed technical task description for the agent."},
                    "max_turns": {"type": "integer", "description": "Maximum number of iterations before timing out (default 15)."},
                },
                "required": ["goal"],
            },
            "behavior": "NON_BLOCKING",
            "scope": "voice",
        },
        execute_spawn_dev_agent,
    ),
    (
        {
            "name": "open_app",
            "description": (
                "[PRIMARY SOVEREIGN ACTION] Opens, starts, launches, or switches to any desktop application on the computer "
                "or mobile app on connected Android phone (e.g. 'Brave', 'Chrome', 'Spotify', 'Settings', 'VS Code'). "
                "Uses ultra-fast local Win32 execution, 58+ aliases, and app.map caching. Call once per user launch request."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "app_name": {
                        "type": "string",
                        "description": "Exact name or alias of the application (e.g. 'WhatsApp', 'Chrome', 'Spotify', 'Settings', 'VS Code', 'Notepad', 'Calculator').",
                    },
                    "target": {
                        "type": "string",
                        "description": "Target device environment: 'pc' (desktop computer) or 'phone' (connected smartphone). Defaults to 'auto'.",
                        "enum": ["pc", "phone", "auto"],
                    },
                },
                "required": ["app_name"],
            },
            "behavior": "NON_BLOCKING",
            "scope": "voice",
            "tier": "primary_native",
            "mcp_mirror": "windows_mcp__App",
        },
        execute_open_app,
    ),
    (
        {
            "name": "device_location",
            "description": (
                "[PRIMARY ACTION] Returns current physical device geolocation (city, region, country, timezone, IP) "
                "using Wi-Fi and IP hardware geolocation with local caching and manual override support. "
                "Use when the user asks where the device/operator is located, current city, or timezone."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "force_refresh": {
                        "type": "boolean",
                        "description": "Force fresh network lookup bypassing disk cache (default: False).",
                    },
                },
            },
            "behavior": "NON_BLOCKING",
            "scope": "voice",
            "tier": "primary_native",
            "mcp_mirror": None,
        },
        execute_device_location,
    ),
    (
        {
            "name": "call_assistant",
            "description": (
                "[PRIMARY ACTION] Autonomously answers, screens, takes over, or ends live incoming or active voice/video calls "
                "(Discord, WhatsApp, Google Meet, Telegram, Teams, Phone Link, Zoom, Skype, and browser web calls). "
                "Use action='answer' (or 'screen') whenever the user says 'incoming call', 'call aa raha hai', 'pick up', 'answer', or mentions an incoming call (e.g. from Discord, WhatsApp). "
                "Use action='check' or 'status' to verify if a call is currently incoming or ringing. "
                "Use action='take_over' when operator intervenes. "
                "Use action='hang_up' to conclude and disconnect."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "description": "Action to perform: 'answer' / 'screen' (to pick up and talk to caller as AI proxy), 'check' / 'status' (to check if a call is currently incoming or active), 'take_over' (hand call back to operator), 'hang_up' (courteously conclude and disconnect), 'start_auto_pickup' (enable background 10s auto-pickup watcher), or 'stop_auto_pickup'. Defaults to 'answer'.",
                        "enum": ["screen", "answer", "check", "status", "take_over", "hang_up", "start_auto_pickup", "stop_auto_pickup"],
                    },
                    "delay": {"type": "number", "description": "Seconds to wait before auto-pickup triggers when auto-pickup watcher is enabled (default: 10.0)."},
                    "app": {"type": "string", "description": "Target call application (e.g. 'Discord', 'WhatsApp', 'Google Meet', 'Teams', 'Phone Link', 'Zoom', 'Skype')."},
                    "caller": {"type": "string", "description": "Caller name or phone number if available."},
                    "message": {"type": "string", "description": "Optional closing message if ending the call."},
                },
                "required": ["action"],
            },
            "behavior": "NON_BLOCKING",
            "scope": "voice",
            "tier": "primary_native",
            "mcp_mirror": None,
        },
        execute_call_assistant,
    ),
    (
        {
            "name": "study_guard",
            "description": (
                "[PRIMARY ACTION] Manages AI StudyGuard & Focus Sentinel study sessions. "
                "Supervises deep work sprints using real-time webcam vision (MediaPipe Face Mesh & Hands) "
                "to detect drowsiness/sleep (Eye Aspect Ratio), anti-doomscroll phone distractions, and desk absence, "
                "or pure Pomodoro timers without camera. "
                "Use action='start' when user asks to study, start a study sprint/session, focus session, or Pomodoro timer. "
                "Use action='stop' to finish session and generate interactive HTML focus report. "
                "Use action='status' to check remaining time or focus efficiency score. "
                "Use action='pause' or 'resume' to pause or resume."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "description": "Action to perform: 'start' (begin sprint), 'stop' (end & generate report), 'status' (check time/score), 'pause', 'resume', 'check_camera'. Defaults to 'start'.",
                        "enum": ["start", "stop", "status", "pause", "resume", "check_camera"],
                    },
                    "duration": {"type": "integer", "description": "Target duration in minutes (default: 25)."},
                    "subject": {"type": "string", "description": "Subject, topic, or task being studied (default: 'Deep Focus Sprint')."},
                    "timer_only": {"type": "boolean", "description": "If true, runs a pure camera-free Pomodoro timer without webcam tracking (default: false)."},
                    "lofi": {"type": "boolean", "description": "Whether to launch background Lofi focus music stream (default: false)."},
                },
                "required": ["action"],
            },
            "behavior": "NON_BLOCKING",
            "scope": "voice",
            "tier": "primary_native",
            "mcp_mirror": None,
        },
        execute_study_guard,
    ),
)

for _schema, _handler in _SYSTEM_TOOLS:
    registry.register(
        str(_schema["name"]),
        schema=_schema,
        handler=_handler,
        scope="voice",
        toolset="system",
        source="voice",
    )

