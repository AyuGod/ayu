"""Self-registering shell, Python, stateful kernel, and background process tools."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from tools.registry.registry import registry
from tools.registry.runtime_utils import resolve_workspace_root


def _observe_verification(task_id: str, cmd_or_code: str, res: dict[str, Any], workspace_root: Path) -> None:
    try:
        from helpers.agent.tools.diagnostics.verification_ledger import get_verification_ledger
        get_verification_ledger().observe_command_run(
            task_id,
            cmd_or_code,
            exit_code=int(res.get("exit_code", 0 if res.get("success") else 1)),
            workspace_root=workspace_root,
        )
    except Exception:
        pass


async def _handle_bash_run_script(args: dict[str, Any], context: dict[str, Any] | None = None) -> dict[str, Any]:
    ctx = context or {}
    task_id = str(ctx.get("task_id") or "default")
    sandbox = ctx.get("sandbox")
    ws = ctx.get("workspace_root")
    workspace_root = Path(ws) if ws else resolve_workspace_root()

    cmd = args.get("command") or args.get("script") or ""
    cwd = args.get("cwd")
    if bool(args.get("background", False)):
        from tools.registry.bg_process_registry import get_bg_process_registry
        from tools.registry.task_progress import emit_task_event  # pyrefly: ignore[missing-import]

        def _default_event_cb(evt: dict[str, Any]) -> None:
            user_cb = ctx.get("on_process_event")
            if callable(user_cb):
                user_cb(evt)
                return
            etype = evt.get("type")
            if etype == "watch_match":
                emit_task_event(
                    ctx,
                    phase="progress",
                    task_name=f"bg:{evt.get('session_id')}",
                    message=f"[BG_WATCH {evt.get('session_id')}] Match on `{evt.get('command')}`: {evt.get('line')}",
                    speak=True,
                )
            elif etype == "process_completed":
                code = evt.get("exit_code")
                phase = "completed" if code == 0 else "failed"
                emit_task_event(
                    ctx,
                    phase=phase,
                    task_name=f"bg:{evt.get('session_id')}",
                    message=f"[BG_DONE {evt.get('session_id')}] Process exited (code={code}): {evt.get('command')}",
                    speak=True,
                    priority="high",
                )

        notify = (
            bool(args["notify_on_complete"])
            if "notify_on_complete" in args
            else (ctx.get("tool_scope") == "voice")
        )
        return await asyncio.to_thread(
            get_bg_process_registry().spawn,
            str(cmd),
            cwd=str(cwd or workspace_root or resolve_workspace_root()),
            owner_task_id=task_id,
            session_key=str(ctx.get("session_id") or ""),
            watch_patterns=args.get("watch_patterns"),
            notify_on_complete=notify,
            event_callback=_default_event_cb,
        )

    timeout_val = args.get("timeout")
    if sandbox is not None and hasattr(sandbox, "execute_bash"):
        res = await sandbox.execute_bash(command=cmd, cwd=cwd, timeout=timeout_val)
    else:
        from tools.mcp.code_sandbox import CodeSandboxTool
        sb = CodeSandboxTool(workspace_root=workspace_root)
        res = await sb.execute_bash(command=cmd, cwd=cwd, timeout=timeout_val)

    _observe_verification(task_id, str(cmd), res, workspace_root)
    return res


async def _handle_python_run_script(args: dict[str, Any], context: dict[str, Any] | None = None) -> dict[str, Any]:
    ctx = context or {}
    task_id = str(ctx.get("task_id") or "default")
    sandbox = ctx.get("sandbox")
    ws = ctx.get("workspace_root")
    workspace_root = Path(ws) if ws else resolve_workspace_root()

    code_txt = str(args.get("code") or args.get("script") or "")
    if sandbox is not None and hasattr(sandbox, "execute_python"):
        res = await sandbox.execute_python(code=code_txt)
    else:
        from tools.mcp.code_sandbox import CodeSandboxTool
        sb = CodeSandboxTool(workspace_root=workspace_root)
        res = await sb.execute_python(code=code_txt)

    _observe_verification(task_id, code_txt, res, workspace_root)
    return res


async def _handle_manage_process(args: dict[str, Any], context: dict[str, Any] | None = None) -> dict[str, Any]:
    from tools.registry.bg_process_registry import execute_manage_process
    return await asyncio.to_thread(execute_manage_process, args, context or {})


async def _handle_ayu_exec_code(args: dict[str, Any], context: dict[str, Any] | None = None) -> dict[str, Any]:
    from helpers.agent.tools.execution.stateful_kernel import execute_in_ayu_kernel
    ctx = context or {}
    task_id = str(ctx.get("task_id") or "default")
    ws = ctx.get("workspace_root")
    workspace_root = Path(ws) if ws else resolve_workspace_root()
    code_txt = str(args.get("code") or "")
    res = await asyncio.to_thread(
        execute_in_ayu_kernel,
        code_txt,
        session_id=str(ctx.get("session_id") or task_id),
        workspace_root=workspace_root,
        enabled_tools=args.get("enabled_tools"),
        timeout=args.get("timeout"),
        reset=bool(args.get("reset", False)),
        context=ctx,
    )
    _observe_verification(task_id, code_txt, res, workspace_root)
    return res


_EXEC_TOOLS = (
    (
        {
            "name": "bash__run_script",
            "description": (
                "Executes a shell command or script (PowerShell on Windows, Bash on Linux) "
                "in the workspace environment and returns stdout, stderr, and exit code logs. "
                "Set background=true for long-running servers/builds/watchers to monitor via manage_process."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {
                        "type": "string",
                        "description": "Shell command or script string to execute.",
                    },
                    "cwd": {
                        "type": "string",
                        "description": "Optional working directory path relative to workspace root.",
                    },
                    "background": {
                        "type": "boolean",
                        "description": "If true, runs in background and returns session_id immediately for manage_process.",
                    },
                    "timeout": {
                        "type": "integer",
                        "description": "Optional foreground execution timeout in seconds.",
                    },
                    "watch_patterns": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional regex patterns to monitor in background output (rate-limited).",
                    },
                    "notify_on_complete": {
                        "type": "boolean",
                        "description": "If true and background=true, notifies session when the process exits.",
                    },
                },
                "required": ["command"],
            },
            "behavior": "NON_BLOCKING",
            "scope": "all",
            "tier": "primary_native",
            "mcp_mirror": "windows_mcp__PowerShell",
        },
        _handle_bash_run_script,
    ),
    (
        {
            "name": "python__run_script",
            "description": (
                "Executes Python code in the active Python environment and returns stdout, "
                "stderr, return values, and execution logs for analysis or self-correction."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "code": {
                        "type": "string",
                        "description": "Executable Python source code string.",
                    },
                },
                "required": ["code"],
            },
            "behavior": "NON_BLOCKING",
            "scope": "all",
            "tier": "primary_native",
            "mcp_mirror": "windows_mcp__PowerShell",
        },
        _handle_python_run_script,
    ),
    (
        {
            "name": "manage_process",
            "description": (
                "Monitor and control background processes launched via bash__run_script(background=true): "
                "list, poll (new output), log (paged tail), wait (until exit or timeout), write/submit stdin, close stdin, kill, or handoff."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["list", "poll", "log", "wait", "kill", "write", "submit", "close", "handoff"],
                        "description": "Control operation to perform.",
                    },
                    "session_id": {
                        "type": "string",
                        "description": "Background session id returned by bash__run_script(background=true) (prefix ok). Required except for 'list'.",
                    },
                    "data": {
                        "type": "string",
                        "description": "Stdin text for 'write'/'submit', or purpose summary for 'handoff'.",
                    },
                    "timeout": {
                        "type": "integer",
                        "description": "Max seconds to block in 'wait'.",
                    },
                    "offset": {
                        "type": "integer",
                        "description": "Line offset for 'log' (defaults to tail).",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Max lines returned by 'log' (default 200).",
                    },
                },
                "required": ["action"],
            },
            "behavior": "NON_BLOCKING",
            "scope": "all",
        },
        _handle_manage_process,
    ),
    (
        {
            "name": "ayu_exec_code",
            "description": (
                "Execute Python inside a persistent stateful session kernel where variables survive across calls "
                "and `from ayu_tools import read_file, write_file, edit_file, patch_files, search_files, locate_file, search_web, bash_run, manage_process, json_parse, shell_quote, retry` "
                "is available over authenticated local RPC (up to 50 calls, 300s, >50KB stdout spilled to disk)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "code": {
                        "type": "string",
                        "description": "Python code cell to run inside the persistent session kernel.",
                    },
                    "reset": {
                        "type": "boolean",
                        "description": "If true, resets the kernel state before running this cell.",
                    },
                    "timeout": {
                        "type": "integer",
                        "description": "Optional per-cell timeout in seconds (default 300).",
                    },
                    "enabled_tools": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional subset of ayu_tools to permit in this cell.",
                    },
                },
                "required": ["code"],
            },
            "behavior": "NON_BLOCKING",
            "scope": "dev",
        },
        _handle_ayu_exec_code,
    ),
)

for _schema, _handler in _EXEC_TOOLS:
    registry.register(
        str(_schema["name"]),
        schema=_schema,
        handler=_handler,
        scope=str(_schema.get("scope", "all")),
        toolset="execution",
        source="native",
    )

