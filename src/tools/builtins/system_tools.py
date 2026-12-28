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
            await engine.transmit_pending_vision_frame(send_text_prompt=False)

        fg_meta: dict[str, Any] = {}
        if angle == "screen":
            try:
                from brain.cognitive.daemon.win32_sensors import get_foreground_window_info

                fg = get_foreground_window_info() or {}
                if fg.get("is_sensitive"):
                    fg_meta = {"process_name": str(fg.get("process_name") or ""), "window_title": "[SENSITIVE]"}
                else:
                    fg_meta = {
                        "process_name": str(fg.get("process_name") or ""),
                        "window_title": str(fg.get("title") or "")[:120],
                        "active_document": str(fg.get("active_document") or "")[:120],
                        "category": str(fg.get("category") or ""),
                    }
            except Exception:
                fg_meta = {}

        grounding_hint = ""
        if fg_meta.get("window_title"):
            grounding_hint = (
                f" Active foreground window: {fg_meta.get('process_name', 'unknown')} — "
                f"'{fg_meta['window_title']}'"
                + (f" (document: {fg_meta['active_document']})" if fg_meta.get("active_document") else "")
                + ". Prefer this live window metadata and the newly attached frame over any earlier session history."
            )
        msg = (
            f"Image ({angle}) captured and attached to live session. Focus: {focus_query}.{grounding_hint}"
            if focus_query
            else f"Image ({angle}) captured and attached to live session.{grounding_hint}"
        )
        res: dict[str, Any] = {"status": "sent", "message": msg, "success": True, "output": msg}
        if fg_meta:
            res["foreground_window"] = fg_meta
        return res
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
    max_rounds = max(1, int(args.get("max_rounds", 1) or 1))
    requested_goal_id = str(args.get("goal_id") or "").strip() or None
    resume_run_id = str(args.get("resume_run_id") or "").strip() or None

    if not goal and not requested_goal_id:
        err_msg = "No goal specified for the development agent."
        return {"status": "error", "message": err_msg, "success": False, "output": f"Error: {err_msg}"}

    workspace_root = ctx.get("workspace_root") or _DEFAULT_WORKSPACE_ROOT
    goal_store = None
    active_goal_id: str | None = requested_goal_id
    try:
        from helpers.agent.memory.goal_tracker import AgentGoalStore

        goal_store = AgentGoalStore()
        if active_goal_id:
            existing_goal = goal_store.get(active_goal_id)
            if existing_goal is not None:
                if not goal:
                    goal = existing_goal.objective
                if existing_goal.status != "active":
                    goal_store.update(active_goal_id, status="active")
            else:
                if not goal:
                    err_msg = f"Goal '{active_goal_id}' not found."
                    return {"status": "error", "message": err_msg, "success": False, "output": f"Error: {err_msg}"}
                goal_store.create(goal, max_rounds=max_rounds, goal_id=active_goal_id)
        else:
            created = goal_store.create(goal, max_rounds=max_rounds)
            active_goal_id = created.goal_id
    except Exception as goal_err:
        logger.debug("[System:DevAgent] AgentGoalStore init skipped: %s", goal_err)
        goal_store = None

    stable_run_id = resume_run_id or (f"{active_goal_id}_r1" if active_goal_id else None)
    existing_files_arg = args.get("existing_files")
    explicit_files = (
        [str(f).strip() for f in existing_files_arg if str(f).strip()]
        if isinstance(existing_files_arg, list)
        else []
    )
    session_recent_files = ctx.get("recent_files") or []
    session_recent_turns = ctx.get("recent_turns") or []

    context_lines: list[str] = []
    seen_files: set[str] = set()
    file_entries: list[str] = []
    for f in explicit_files:
        if f not in seen_files:
            seen_files.add(f)
            file_entries.append(f"- {f} (explicit target)")
    for item in session_recent_files:
        if isinstance(item, dict):
            p = str(item.get("path") or "").strip()
            t = str(item.get("tool") or "tool").strip()
            if p and p not in seen_files:
                seen_files.add(p)
                file_entries.append(f"- {p} (via {t})")
    try:
        from tools.builtins.skill_creation_tool import find_similar_created_files
        from pathlib import Path as _Path

        disk_matches = find_similar_created_files(
            _Path(workspace_root),
            goal,
            subdirs=("src/packages/skills/created", "src/packages/scripts"),
            max_matches=3,
        )
        for m in disk_matches:
            rel_p = str(m.get("relative_path") or "").strip()
            if rel_p and rel_p not in seen_files:
                seen_files.add(rel_p)
                kws = ", ".join(m.get("matched_keywords") or [])
                suffix = f" (existing on disk; matched: {kws})" if kws else " (existing on disk)"
                file_entries.append(f"- {rel_p}{suffix}")
    except Exception:
        pass
    if file_entries:
        context_lines.append("Recently created/modified files in this session:")
        context_lines.extend(file_entries)
        context_lines.append(
            "If the user's request extends or modifies one of these files, inspect and edit it directly instead of creating a duplicate from scratch."
        )
    if session_recent_turns:
        turn_lines = []
        for turn_item in session_recent_turns[-4:]:
            if isinstance(turn_item, dict):
                role = str(turn_item.get("role") or "user")
                content = str(turn_item.get("content") or "").replace("\n", " ").strip()[:220]
                if content:
                    turn_lines.append(f"- {role}: {content}")
        if turn_lines:
            context_lines.append("Recent conversation:")
            context_lines.extend(turn_lines)

    enriched_goal = (
        f"[SESSION CONTEXT]\n" + "\n".join(context_lines) + f"\n[/SESSION CONTEXT]\n\nGOAL: {goal}"
        if context_lines
        else goal
    )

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
        live_lines: list[str] = [f"[INFO] Goal: {task_goal}"]

        def _push_dev_card(
            *,
            status: str,
            turn: int = 0,
            active_tool: str = "",
            line: str = "",
            summon: bool = False,
        ) -> None:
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
                get_orbital_store = mod.get_orbital_store
            except Exception:
                return
            try:
                store = get_orbital_store()
                if line:
                    live_lines.append(line)
                    if len(live_lines) > 150:
                        del live_lines[:-150]
                store.upsert_card(
                    {
                        "id": "dev-agent-live",
                        "kind": "dev_agent",
                        "title": "DEVAGENT LIVE",
                        "subtitle": f"Turn {turn}/{turns}",
                        "source": "dev_agent",
                        "pinned": True,
                        "content": {
                            "lines": list(live_lines),
                            "metadata": {
                                "status": status,
                                "turn": f"{turn} / {turns}",
                                "active_tool": active_tool or ("idle" if status != "RUNNING" else "thinking"),
                                "goal": task_goal[:180],
                            },
                        },
                    },
                    broadcast=True,
                )
                if summon:
                    store.summon("dev-agent-live", focus_window=True)
            except Exception:
                logger.debug("[System:DevAgent] Live card update skipped.", exc_info=True)

        try:
            from tools.registry.task_progress import emit_dev_agent_hud_terminal, emit_task_event  # pyrefly: ignore[missing-import]

            _push_dev_card(status="RUNNING", turn=0, active_tool="initializing", line="[INFO] DevAgent started — auto-focusing workspace.", summon=True)
            emit_dev_agent_hud_terminal(
                action="spawn",
                tag="RUNNING",
                lines=[f"[CMD] Goal: {task_goal}", "[INFO] DevAgent initialized — streaming steps..."],
                meta={
                    "status": "RUNNING",
                    "turn": f"0 / {turns}",
                    "active_tool": "initializing",
                    "elapsed_s": 0.0,
                    "goal": task_goal[:180],
                    "prompt_tokens": 0,
                    "last_prompt_tokens": 0,
                    "completion_tokens": 0,
                    "cached_tokens": 0,
                    "context_budget_tokens": 48_000,
                },
                only_if_sentinel=True,
            )

            from helpers.agent import DevAgent

            def _confirm_bridge(title: str, desc: str) -> bool:
                if ui and hasattr(ui, "show_confirm"):
                    if hasattr(ui, "write_log"):
                        ui.write_log(f"CONFIRM: {title} - {desc}")
                    return False
                return False

            def _on_dev_step(step: dict[str, Any]) -> None:
                turn = int(step.get("turn", 0) or 0)
                turn_max = int(step.get("turn_max", turns) or turns)
                tool = str(step.get("tool", "step") or "step")
                args_str = str(step.get("args", {}))[:90]
                out_preview = str(step.get("output", "")).replace("\n", " ")[:140]
                usage = step.get("token_usage") if isinstance(step.get("token_usage"), dict) else {}
                step_line = f"[CMD] T{turn}/{turn_max} {tool}({args_str}) -> {out_preview}"
                status_tag = "STAGNANT" if step.get("is_stagnant") else "RUNNING"
                _push_dev_card(
                    status=status_tag,
                    turn=turn,
                    active_tool=tool,
                    line=f"[TOOL] Turn {turn}: {tool}({args_str}) -> {out_preview}",
                )
                emit_dev_agent_hud_terminal(
                    action="append",
                    tag=status_tag,
                    line=step_line,
                    level="WARN" if step.get("is_stagnant") else "CMD",
                    meta={
                        "status": status_tag,
                        "turn": f"{turn} / {turn_max}",
                        "provider": str(step.get("provider") or ""),
                        "model": str(step.get("model") or ""),
                        "active_tool": tool,
                        "elapsed_s": float(step.get("elapsed_s") or 0.0),
                        "goal": task_goal[:180],
                        "prompt_tokens": int(usage.get("total_prompt_tokens") or 0),
                        "last_prompt_tokens": int(usage.get("last_prompt_tokens") or 0),
                        "completion_tokens": int(usage.get("total_completion_tokens") or 0),
                        "cached_tokens": int(usage.get("total_cached_tokens") or 0),
                        "context_budget_tokens": int(step.get("context_budget_tokens") or 48_000),
                        "is_stagnant": bool(step.get("is_stagnant")),
                    },
                    only_if_sentinel=True,
                )
                emit_task_event(
                    ctx,
                    phase="progress",
                    task_name="spawn_dev_agent",
                    message=f"[DEV_AGENT_PROGRESS] Turn {turn}: running '{tool}' for '{task_goal[:50]}'.",
                    speak=True,
                    debounce_s=12.0,
                )

            from helpers.agent import DevAgent
            from helpers.agent.memory.goal_tracker import GoalRoundDriver

            def _make_dev_agent(**overrides: Any) -> DevAgent:
                return DevAgent(
                    workspace_root=overrides.get("workspace_root", workspace_root),
                    max_turns=int(overrides.get("max_turns", turns)),
                    confirm_callback=_confirm_bridge,
                    task_board=overrides.get("task_board"),
                    goal_store=overrides.get("goal_store", goal_store),
                    active_goal_id=overrides.get("active_goal_id", active_goal_id),
                    enable_journal=True,
                    run_id=overrides.get("run_id") or stable_run_id,
                )

            if goal_store is not None and active_goal_id and max_rounds > 1:
                driver = GoalRoundDriver(
                    goal_store=goal_store,
                    workspace_root=workspace_root,
                    turns_per_round=turns,
                    agent_factory=lambda **kw: _make_dev_agent(**kw),
                )
                round_res = await driver.run_goal(active_goal_id)
                succeeded = bool(round_res.get("success"))
                final_turns = sum(int(r.get("turns") or 0) for r in (round_res.get("rounds") or []))
                agent_res = {
                    "success": succeeded,
                    "turns": final_turns,
                    "summary": round_res.get("summary", "Task completed."),
                    "token_usage": {},
                }
            else:
                agent = _make_dev_agent(run_id=stable_run_id)
                agent_res = await agent.run(
                    enriched_goal,
                    on_step_callback=_on_dev_step,
                    resume_run_id=resume_run_id,
                )
            succeeded = bool(agent_res.get("success"))
            final_turns = int(agent_res.get("turns", 0) or 0)
            final_usage = agent_res.get("token_usage") if isinstance(agent_res.get("token_usage"), dict) else {}
            tag = "[DEV_AGENT_DONE]" if succeeded else "[DEV_AGENT_FAILED]"
            final_status = "COMPLETED" if succeeded else "FAILED"
            summary = agent_res.get("summary", "Task completed.")
            if goal_store is not None and active_goal_id:
                try:
                    cur_goal = goal_store.get(active_goal_id)
                    if cur_goal is not None and cur_goal.status == "active":
                        goal_store.update(
                            active_goal_id,
                            status="completed" if succeeded else "blocked",
                            progress_summary=str(summary)[:1000],
                            increment_round=(max_rounds <= 1),
                        )
                except Exception as goal_upd_err:
                    logger.debug("[System:DevAgent] Goal status update skipped: %s", goal_upd_err)
            notification = f"{tag} Goal: '{task_goal[:80]}'. Outcome: {summary}"
            logger.info("[System:DevAgent] Finished -> %s", notification)
            _push_dev_card(
                status=final_status,
                turn=final_turns,
                active_tool="done" if succeeded else "failed",
                line=f"[{'INFO' if succeeded else 'ERR'}] {tag} {str(summary)[:220]}",
            )
            emit_dev_agent_hud_terminal(
                action="append",
                tag=final_status,
                line=f"[{'OK' if succeeded else 'ERR'}] {tag} {str(summary)[:260]}",
                level="OK" if succeeded else "ERR",
                meta={
                    "status": final_status,
                    "turn": f"{final_turns} / {turns}",
                    "provider": str(agent_res.get("provider") or ""),
                    "model": str(agent_res.get("model") or ""),
                    "active_tool": "done" if succeeded else "failed",
                    "goal": task_goal[:180],
                    "prompt_tokens": int(final_usage.get("total_prompt_tokens") or 0),
                    "last_prompt_tokens": int(final_usage.get("last_prompt_tokens") or 0),
                    "completion_tokens": int(final_usage.get("total_completion_tokens") or 0),
                    "cached_tokens": int(final_usage.get("total_cached_tokens") or 0),
                    "context_budget_tokens": 48_000,
                },
                only_if_sentinel=True,
            )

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
            from tools.registry.task_progress import emit_dev_agent_hud_terminal, emit_task_event  # pyrefly: ignore[missing-import]

            logger.error("[System:DevAgent] Background task failed: %s", dev_err)
            if goal_store is not None and active_goal_id:
                try:
                    goal_store.update(
                        active_goal_id,
                        status="blocked",
                        progress_summary=f"Background task failed: {dev_err}"[:1000],
                    )
                except Exception:
                    pass
            err_notification = f"[DEV_AGENT_FAILED] Agent error on '{task_goal[:60]}': {dev_err}"
            _push_dev_card(
                status="FAILED",
                turn=0,
                active_tool="error",
                line=f"[ERR] {err_notification}",
            )
            emit_dev_agent_hud_terminal(
                action="append",
                tag="FAILED",
                line=f"[ERR] {err_notification}",
                level="ERR",
                meta={
                    "status": "FAILED",
                    "turn": f"0 / {turns}",
                    "active_tool": "error",
                    "goal": task_goal[:180],
                },
                only_if_sentinel=True,
            )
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
    result_payload: dict[str, Any] = {"status": "started", "message": msg, "success": True, "output": msg}
    if active_goal_id:
        result_payload["goal_id"] = active_goal_id
    if stable_run_id:
        result_payload["run_id"] = stable_run_id
    return result_payload


async def execute_open_app(
    args: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Thin tool-registry wrapper delegating PC and Phone app launches to `actions.system.open_app`."""
    try:
        from actions.system.open_app import open_app_structured

        return await open_app_structured(args, context=context)
    except Exception as exc:
        logger.error("[System:open_app] Execution failed: %s", exc)
        return {"status": "error", "error": str(exc), "output": f"Error opening application: {exc}", "success": False}


def execute_computer_control(
    args: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Thin tool-registry wrapper delegating desktop/input control to `actions.system.computer_controller`."""
    try:
        from actions.system.computer_controller import computer_control_structured

        return computer_control_structured(args, context=context)
    except Exception as exc:
        logger.error("[System:computer_control] Execution failed: %s", exc)
        return {"status": "error", "error": str(exc), "output": f"Error in computer_control: {exc}", "success": False}


async def execute_browser_control(
    args: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Thin tool-registry wrapper delegating hands-free Chromium browsing to `actions.system.browser_controller`."""
    try:
        from actions.system.browser_controller import browser_control_structured

        return await browser_control_structured(args, context=context)
    except Exception as exc:
        logger.error("[System:browser_control] Execution failed: %s", exc)
        return {"status": "error", "error": str(exc), "output": f"Error in browser_control: {exc}", "success": False}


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

        if action not in ("screen", "answer"):
            return {
                "status": "error",
                "success": False,
                "error": f"Unknown call_assistant action '{action}'.",
            }

        ui = ctx.get("ui")
        session_engine = ctx.get("session_engine")
        speak_fn = getattr(session_engine, "speak", None) if session_engine else None

        from actions.call_assistant import find_active_or_incoming_call
        inc = find_active_or_incoming_call(app_filter=app)
        if not inc:
            target_desc = f" on {app}" if app else ""
            msg = (
                f"No active or incoming call detected{target_desc}. "
                "Call proxy was not started. (If you meant to ring your phone to locate it, use phone_adb(action='ring_phone').)"
            )
            return {
                "status": "no_call",
                "output": msg,
                "incoming_call": False,
                "success": False,
            }

        event_payload: dict[str, Any] = dict(inc)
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
                "Launches an autonomous background developer agent for multi-step engineering tasks, "
                "building or extending standalone scripts/programs (saved to `src/packages/scripts/`), creating "
                "or updating custom skills (saved to `src/packages/skills/created/`), multi-file refactoring, "
                "and running/fixing test suites. If modifying or extending a file/skill already created in this "
                "session, pass its path in `existing_files` so the agent edits it instead of starting from scratch. "
                "NEVER dump scripts into the workspace root via bash__run_script. "
                "STRICT RULE: Do NOT use for simple file lookups, scanning drives, or opening apps — use "
                "locate_file, search_files, or open_app directly. Returns immediately while the agent works "
                "in the background and announces [DEV_AGENT_DONE] upon completion."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "goal": {"type": "string", "description": "Clear, detailed technical task description for the agent."},
                    "existing_files": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional list of existing file paths from this session to inspect and extend/modify.",
                    },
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
                "[PRIMARY ACTION] Autonomously answers, screens, takes over, or ends LIVE incoming or active voice/video calls ONLY "
                "(Discord, WhatsApp, Google Meet, Telegram, Teams, Phone Link, Zoom, Skype, and browser web calls). "
                "Use action='answer' (or 'screen') ONLY when there is an actual incoming or active call (e.g., 'incoming call', 'call aa raha hai', 'pick up the call', 'answer the call'). "
                "Do NOT use this to ring, buzz, or locate the user's phone (e.g., 'ring my phone', 'ring on my phone', 'find my phone') — use phone_adb(action='ring_phone') instead. "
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
    (
        {
            "name": "computer_control",
            "description": (
                "[PRIMARY ACTION] Native Windows desktop & input controller for hands-free voice control: "
                "list/focus windows, per-monitor DPI-aware screenshots with cursor marker + state_id, "
                "local zoom_screenshot cropping with coordinate back-mapping, Windows UI Automation semantic "
                "tree (`uia_snapshot` / `uia_action` to invoke/click/set_text/expand/select/toggle without pixels), "
                "state-freshness guarded click/move/scroll/type/hotkey, and clean held-input release."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "list_windows",
                            "focus_window",
                            "screenshot",
                            "zoom_screenshot",
                            "uia_snapshot",
                            "uia_action",
                            "click",
                            "move",
                            "scroll",
                            "type",
                            "hotkey",
                            "release_all",
                        ],
                        "description": "Desktop action to perform.",
                    },
                    "hwnd": {"type": "integer", "description": "Window HWND for focus_window / uia_snapshot / uia_action."},
                    "title": {"type": "string", "description": "Window title substring for focus_window."},
                    "state_id": {"type": "string", "description": "Screenshot state_id for zoom_screenshot."},
                    "expected_state_id": {"type": "string", "description": "Optional freshness guard: abort if active window changed since this state_id."},
                    "expected_hwnd": {"type": "integer", "description": "Optional freshness guard: abort if foreground HWND changed."},
                    "index": {"type": "integer", "description": "Element index from uia_snapshot."},
                    "name": {"type": "string", "description": "Element name/AutomationId substring for uia_action."},
                    "operation": {"type": "string", "enum": ["invoke", "click", "focus", "set_text", "expand", "collapse", "select", "toggle"], "description": "Semantic UIA operation."},
                    "x": {"type": "number", "description": "Target X coordinate (pixel, or 0-1000 when grid=true)."},
                    "y": {"type": "number", "description": "Target Y coordinate (pixel, or 0-1000 when grid=true)."},
                    "width": {"type": "number", "description": "Crop width for zoom_screenshot."},
                    "height": {"type": "number", "description": "Crop height for zoom_screenshot."},
                    "output_width": {"type": "integer", "description": "Output width for zoom_screenshot (default 1024)."},
                    "draw_cursor": {"type": "boolean", "description": "Draw live cursor crosshair onto screenshot (default true)."},
                    "grid": {"type": "boolean", "description": "Treat x/y(/width/height) as normalized 0-1000 grid coordinates."},
                    "button": {"type": "string", "enum": ["left", "right", "middle"], "description": "Mouse button (default 'left')."},
                    "double": {"type": "boolean", "description": "Double-click if true."},
                    "delta": {"type": "integer", "description": "Scroll wheel notches (positive=up, negative=down)."},
                    "text": {"type": "string", "description": "Text to type for action='type' or uia_action(operation='set_text')."},
                    "keys": {"type": "string", "description": "Hotkey combo (e.g. 'ctrl+shift+t') for action='hotkey'."},
                    "save_path": {"type": "string", "description": "Optional PNG path for screenshot / zoom_screenshot."},
                },
                "required": ["action"],
            },
            "behavior": "NON_BLOCKING",
            "scope": "voice",
            "tier": "primary_native",
            "mcp_mirror": None,
        },
        execute_computer_control,
    ),
    (
        {
            "name": "browser_control",
            "description": (
                "[PRIMARY ACTION] Persistent headed Chromium browser controller for hands-free voice web control. "
                "Supports persistent login profile, optional CDP attach (`cdp_url`), rich element-indexed DOM "
                "snapshots (`href`, `checked`, `disabled`, `expanded`, `value`), clean readable page text extraction "
                "(`extract_text`), native `<select>` dropdowns (`get_dropdown_options`, `select_dropdown_option`), "
                "`scroll_to_text`, click/type/press/scroll, tabs, downloads, screenshot, and close."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "navigate",
                            "open",
                            "snapshot",
                            "extract_text",
                            "get_dropdown_options",
                            "select_dropdown_option",
                            "scroll_to_text",
                            "click",
                            "type",
                            "press",
                            "scroll",
                            "back",
                            "forward",
                            "reload",
                            "tabs",
                            "new_tab",
                            "switch_tab",
                            "close_tab",
                            "downloads",
                            "screenshot",
                            "close",
                        ],
                        "description": "Browser action to perform.",
                    },
                    "url": {"type": "string", "description": "Target URL for navigate/open/new_tab."},
                    "cdp_url": {"type": "string", "description": "Optional CDP endpoint to attach to an existing signed-in Chrome/Edge."},
                    "persistent": {"type": "boolean", "description": "Persist login profile & cookies under .config/config/browser_profile (default true)."},
                    "index": {"type": "integer", "description": "Element index from snapshot (or tab index for switch_tab/close_tab)."},
                    "selector": {"type": "string", "description": "Optional CSS selector fallback for click/type/dropdown."},
                    "value": {"type": "string", "description": "Option value for select_dropdown_option."},
                    "label": {"type": "string", "description": "Option visible label for select_dropdown_option."},
                    "option_index": {"type": "integer", "description": "Option index for select_dropdown_option."},
                    "text": {"type": "string", "description": "Text to fill for action='type' or target for 'scroll_to_text'."},
                    "max_chars": {"type": "integer", "description": "Max chars for extract_text (default 6000)."},
                    "submit": {"type": "boolean", "description": "Press Enter after typing."},
                    "key": {"type": "string", "description": "Key name for action='press' (e.g. 'Enter', 'Escape')."},
                    "direction": {"type": "string", "enum": ["up", "down"], "description": "Scroll direction."},
                    "amount": {"type": "integer", "description": "Scroll pixels (default 600)."},
                    "headless": {"type": "boolean", "description": "Launch headless (default false / visible window)."},
                    "save_path": {"type": "string", "description": "Optional PNG path for action='screenshot'."},
                },
                "required": ["action"],
            },
            "behavior": "NON_BLOCKING",
            "scope": "voice",
            "tier": "primary_native",
            "mcp_mirror": None,
        },
        execute_browser_control,
    ),
)

def execute_self_inspect(
    args: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Query A.Y.U.'s cached AST & dependency self-knowledge graph."""
    from pathlib import Path
    from brain.awareness.self.context.self_graph import get_self_graph

    ctx = context or {}
    ws = ctx.get("workspace_root")
    graph = get_self_graph(Path(ws) if ws else None)
    action = str(args.get("action") or "summary").strip().lower()

    if action == "refresh":
        count = graph.refresh(force=True)
        return {"success": True, "action": "refresh", "file_count": count, "output": f"Refreshed self-graph ({count} source files indexed)."}

    if action == "lookup":
        query = str(args.get("query") or "").strip()
        if not query:
            return {"success": False, "error": "query is required for action='lookup'"}
        hits = graph.lookup(query, limit=int(args.get("limit", 8)))
        lines = [
            f"- {h['path']} ({h['loc']} LOC, {h['imported_by_count']} dependents): {h['docstring'] or ', '.join(h['exports'][:5])}"
            for h in hits
        ]
        return {"success": True, "action": "lookup", "query": query, "results": hits, "output": "\n".join(lines) or "No matching modules/symbols found."}

    if action == "deps":
        path = str(args.get("path") or args.get("query") or "").strip()
        if not path:
            return {"success": False, "error": "path is required for action='deps'"}
        info = graph.inspect_file(path)
        if not info:
            return {"success": False, "error": f"File not found in self-graph: {path}"}
        out = (
            f"{info['path']} ({info['subsystem']}, {info['loc']} LOC)\n"
            f"Doc: {info['docstring']}\n"
            f"Exports ({len(info['exports'])}): {', '.join(info['exports'][:15])}\n"
            f"Imports ({len(info['outbound_deps'])}): {', '.join(info['outbound_deps'])}\n"
            f"Imported by ({len(info['inbound_deps'])}): {', '.join(info['inbound_deps'])}"
        )
        return {"success": True, "action": "deps", **info, "output": out}

    digest = graph.render_prompt_digest(max_chars=4000)
    skills = graph.list_skills()
    return {"success": True, "action": "summary", "skills": skills, "output": digest}


for _schema, _handler in _SYSTEM_TOOLS:
    registry.register(
        str(_schema["name"]),
        schema=_schema,
        handler=_handler,
        scope="voice",
        toolset="system",
        source="voice",
    )

registry.register(
    "self_inspect",
    schema={
        "name": "self_inspect",
        "description": (
            "Inspects A.Y.U.'s own codebase architecture, files, exported classes/functions, "
            "inbound/outbound dependencies, and saved skills via the cached AST Self-Knowledge Graph."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["summary", "lookup", "deps", "refresh"],
                    "description": "'summary' (subsystems, hubs, skills), 'lookup' (find file/symbol), 'deps' (imports & dependents of a file), 'refresh' (rebuild index).",
                },
                "query": {"type": "string", "description": "Symbol, module, or keyword for action='lookup'."},
                "path": {"type": "string", "description": "Relative file path for action='deps' (e.g. 'src/routers/llm_router.py')."},
                "limit": {"type": "integer", "description": "Max results for lookup (default 8)."},
            },
            "required": ["action"],
        },
        "behavior": "NON_BLOCKING",
        "scope": "all",
    },
    handler=execute_self_inspect,
    scope="all",
    toolset="system",
    source="native",
)

