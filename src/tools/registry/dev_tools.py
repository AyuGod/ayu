"""
Developer & ReAct Agent Tool Specifications and Implementations.

Provides production-grade developer tools for autonomous coding agents, swarms, and ReAct loops:
1. read_file      — Slice & inspect exact line ranges with line numbering
2. write_file     — Write full content cleanly with auto-directory creation
3. edit_file      — Targeted string/code replacement with duplicate occurrence guards
4. search_web     — Live internet and documentation search via DuckDuckGo
5. search_files   — Fast grep/regex code search across the workspace
6. bash__run_script — Subprocess shell execution in PowerShell/Bash
7. python__run_script — Asynchronous Python execution with traceback capture
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from tools.registry.runtime_utils import resolve_workspace_root

logger = logging.getLogger("AYU.Tools.DevTools")

# ── Schemas for Developer / ReAct Tools ────────────────────────────────────────

DEV_TOOL_DEFINITIONS: List[Dict[str, Any]] = [
    {
        "name": "read_file",
        "description": (
            "Reads the contents of a text file with optional line range slicing. "
            "Returns lines prefixed with line numbers (e.g. 'L10: def foo():'). "
            "Use this to inspect source code, configuration files, and documentation."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Path of the file to read (relative to workspace or absolute).",
                },
                "start_line": {
                    "type": "integer",
                    "description": "Start line number to read (1-indexed, inclusive). Default is 1.",
                },
                "end_line": {
                    "type": "integer",
                    "description": "End line number to read (inclusive). If omitted, reads up to max_lines.",
                },
                "max_lines": {
                    "type": "integer",
                    "description": "Maximum number of lines to return (default 300).",
                },
            },
            "required": ["path"],
        },
        "behavior": "NON_BLOCKING",
        "scope": "all",
        "tier": "primary_native",
        "mcp_mirror": "windows_mcp__FileSystem",
    },
    {
        "name": "write_file",
        "description": (
            "Creates a new file or completely replaces the contents of an existing file. "
            "Automatically creates any missing parent directories. "
            "Use this to write new scripts, source files, or tests."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Target file path to write to.",
                },
                "content": {
                    "type": "string",
                    "description": "Full text content to write into the file.",
                },
                "append": {
                    "type": "boolean",
                    "description": "If true, appends content to the end of the file instead of overwriting.",
                },
            },
            "required": ["path", "content"],
        },
        "behavior": "NON_BLOCKING",
        "scope": "all",
        "tier": "primary_native",
        "mcp_mirror": "windows_mcp__FileSystem",
    },
    {
        "name": "edit_file",
        "description": (
            "Performs a surgical, targeted string search-and-replace in an existing file. "
            "The target must exactly match the existing text (including indentation and newlines). "
            "Use this for modifying functions, fixing typos, and refactoring without rewriting entire files."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Path of the file to modify.",
                },
                "target": {
                    "type": "string",
                    "description": "Exact text string to find and replace.",
                },
                "replacement": {
                    "type": "string",
                    "description": "New text string to replace the target with.",
                },
                "replace_all": {
                    "type": "boolean",
                    "description": "If true, replaces every occurrence; if false (default), ensures target is unique.",
                },
            },
            "required": ["path", "target", "replacement"],
        },
        "behavior": "NON_BLOCKING",
        "scope": "all",
    },
    {
        "name": "search_web",
        "description": (
            "Searches the live internet and online documentation using DuckDuckGo. "
            "Returns titles, snippets, and URLs for queries regarding libraries, APIs, error messages, and documentation."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Search query or technical question.",
                },
                "max_results": {
                    "type": "integer",
                    "description": "Maximum number of search results to return (default 5, max 10).",
                },
            },
            "required": ["query"],
        },
        "behavior": "NON_BLOCKING",
        "scope": "all",
    },
    {
        "name": "search_files",
        "description": (
            "Searches for a text pattern or regular expression across all files in the workspace (grep). "
            "Excludes virtual environments, cache directories, and binary files. "
            "Returns matching file paths and line numbers."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "pattern": {
                    "type": "string",
                    "description": "Text substring or regex pattern to search for.",
                },
                "path": {
                    "type": "string",
                    "description": "Directory path to search in (relative to workspace). Defaults to workspace root.",
                },
                "file_pattern": {
                    "type": "string",
                    "description": "File glob pattern to match (e.g. '*.py', '*.json', '*.md'). Default is '*'.",
                },
                "max_results": {
                    "type": "integer",
                    "description": "Maximum number of matching lines to return (default 50).",
                },
            },
            "required": ["pattern"],
        },
        "behavior": "NON_BLOCKING",
        "scope": "all",
    },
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
    {
        "name": "locate_file",
        "description": (
            "Ultra-fast native filesystem locator (<15ms). Finds files and folders by name, glob, or pattern "
            "across any drive (e.g. 'Z:\\', 'C:\\'), specific directory, active workspace, or user folders. "
            "ALWAYS use this tool for finding files/folders or searching drives."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "pattern": {
                    "type": "string",
                    "description": "File or folder name, glob, or substring to locate (e.g. 'a.bat', '.mcpbignore', '*.json', 'config').",
                },
                "search_root": {
                    "type": "string",
                    "description": "Optional drive letter or folder path to search in (e.g. 'Z:\\', 'C:\\', or specific directory). If omitted, searches workspace, drives, and user folders.",
                },
                "search_user_folders": {
                    "type": "boolean",
                    "description": "Whether to also check Desktop and Downloads if not found in workspace (default true).",
                },
            },
            "required": ["pattern"],
        },
        "behavior": "NON_BLOCKING",
        "scope": "all",
    },
    {
        "name": "clarify",
        "description": (
            "Ask the user/operator a concise, structured clarifying question when an intent, target path/app, "
            "or destructive/ambiguous request cannot be resolved safely from context."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "question": {
                    "type": "string",
                    "description": "Clear question to ask the operator.",
                },
                "options": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional candidate choices to present.",
                },
                "target": {
                    "type": "string",
                    "description": "Optional unresolved path, app, or entity name for DoubtClarifier.",
                },
                "entity_type": {
                    "type": "string",
                    "enum": ["PATH", "APP", "GENERAL"],
                    "description": "Target entity type ('PATH', 'APP', or 'GENERAL').",
                },
            },
            "required": ["question"],
        },
        "behavior": "NON_BLOCKING",
        "scope": "all",
    },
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
    {
        "name": "patch_files",
        "description": (
            "Apply multi-file V4A patches atomically (*** Begin Patch ... *** End Patch with Update File, "
            "Add File, Delete File, Move File). Validates all hunks before writing."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "patch": {
                    "type": "string",
                    "description": "V4A patch bundle text.",
                },
            },
            "required": ["patch"],
        },
        "behavior": "NON_BLOCKING",
        "scope": "dev",
    },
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
    {
        "name": "workspace_checkpoint",
        "description": (
            "Manage isolated shadow-git workspace snapshots (list, snapshot, restore) without touching the repo's .git history. "
            "Safe restores preserve files manually edited by the operator after A.Y.U.'s last write."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["list", "snapshot", "restore"],
                    "description": "Checkpoint operation to execute.",
                },
                "hash": {
                    "type": "string",
                    "description": "Optional checkpoint commit hash for restore (defaults to latest).",
                },
                "reason": {
                    "type": "string",
                    "description": "Optional description when capturing a manual snapshot.",
                },
                "directory": {
                    "type": "string",
                    "description": "Optional workspace directory (defaults to active workspace_root).",
                },
                "file_path": {
                    "type": "string",
                    "description": "Optional single file path to restore.",
                },
                "safe": {
                    "type": "boolean",
                    "description": "If true (default), preserves operator manual edits recorded outside A.Y.U.'s ledger.",
                },
            },
            "required": ["action"],
        },
        "behavior": "NON_BLOCKING",
        "scope": "dev",
    },
]


# Implementations live in helpers.agent.tools (resolved lazily to avoid bootstrap cycles).

_COMPAT_WORKSPACE_EXPORTS = frozenset({
    "_detect_project_root",
    "_resolve_path",
    "execute_clarify",
    "execute_edit_file",
    "execute_read_file",
    "execute_search_files",
    "execute_search_web",
    "execute_write_file",
})


def __getattr__(name: str) -> Any:
    if name in _COMPAT_WORKSPACE_EXPORTS:
        from helpers.agent.tools import file_workspace as workspace_ops
        return getattr(workspace_ops, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


async def execute_dev_tool(
    name: str,
    args: Dict[str, Any],
    sandbox: Optional[Any] = None,
    workspace_root: Optional[Path] = None,
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Unified router for executing developer and ReAct tools."""
    clean_name = name.lower().strip()
    ctx = context or {}
    task_id = str(ctx.get("task_id") or "default")
    cp_dir = Path(ctx["checkpoint_root"]) if ctx.get("checkpoint_root") else None

    if clean_name == "clarify":
        from helpers.agent.tools.file_workspace import execute_clarify
        return execute_clarify(args, context=ctx)

    if clean_name == "manage_process":
        from tools.registry.bg_process_registry import execute_manage_process
        return await asyncio.to_thread(execute_manage_process, args, ctx)

    if clean_name == "patch_files":
        from helpers.agent.tools.editing.bundle_patcher import apply_patch_bundle
        ws = workspace_root or resolve_workspace_root()
        return await asyncio.to_thread(
            apply_patch_bundle,
            str(args.get("patch") or ""),
            workspace_root=ws,
            task_id=task_id,
            checkpoint_dir=cp_dir or ws,
        )

    if clean_name == "ayu_exec_code":
        from helpers.agent.tools.execution.stateful_kernel import execute_in_ayu_kernel
        ws = workspace_root or resolve_workspace_root()
        code_txt = str(args.get("code") or "")
        res = await asyncio.to_thread(
            execute_in_ayu_kernel,
            code_txt,
            session_id=str(ctx.get("session_id") or task_id),
            workspace_root=ws,
            enabled_tools=args.get("enabled_tools"),
            timeout=args.get("timeout"),
            reset=bool(args.get("reset", False)),
            context=ctx,
        )
        try:
            from helpers.agent.tools.diagnostics.verification_ledger import get_verification_ledger
            get_verification_ledger().observe_command_run(
                task_id,
                code_txt,
                exit_code=int(res.get("exit_code", 0 if res.get("success") else 1)),
                workspace_root=ws,
            )
        except Exception:
            pass
        return res

    if clean_name == "workspace_checkpoint":
        from helpers.agent.tools.checkpoints.git_snapshot import execute_workspace_checkpoint
        return await asyncio.to_thread(execute_workspace_checkpoint, args, ctx)

    if clean_name == "read_file":
        from helpers.agent.tools.file_workspace import execute_read_file
        return execute_read_file(
            path=str(args.get("path", "")),
            start_line=int(args.get("start_line", 1)),
            end_line=args.get("end_line"),
            max_lines=int(args.get("max_lines", 300)),
            workspace_root=workspace_root,
            task_id=task_id,
        )

    elif clean_name == "write_file":
        from helpers.agent.tools.file_workspace import execute_write_file
        return execute_write_file(
            path=str(args.get("path", "")),
            content=str(args.get("content", "")),
            append=bool(args.get("append", False)),
            workspace_root=workspace_root,
            task_id=task_id,
            checkpoint_dir=cp_dir,
        )

    elif clean_name == "edit_file":
        from helpers.agent.tools.file_workspace import execute_edit_file
        return execute_edit_file(
            path=str(args.get("path", "")),
            target=str(args.get("target", "")),
            replacement=str(args.get("replacement", "")),
            replace_all=bool(args.get("replace_all", False)),
            workspace_root=workspace_root,
            task_id=task_id,
            checkpoint_dir=cp_dir,
        )

    elif clean_name == "search_web":
        from helpers.agent.tools.file_workspace import execute_search_web
        return await asyncio.to_thread(
            execute_search_web,
            query=str(args.get("query", "")),
            max_results=int(args.get("max_results", 5)),
        )

    elif clean_name == "search_files":
        from helpers.agent.tools.file_workspace import execute_search_files
        return await asyncio.to_thread(
            execute_search_files,
            pattern=str(args.get("pattern", "")),
            path=str(args.get("path", ".")),
            file_pattern=str(args.get("file_pattern", "*")),
            max_results=int(args.get("max_results", 50)),
            workspace_root=workspace_root,
        )

    elif clean_name == "locate_file":
        from helpers.ai.locator import locate_file_hierarchy
        query = str(args.get("pattern") or args.get("query") or args.get("name") or "")
        search_user = bool(args.get("search_user_folders", True))
        search_root = args.get("search_root") or args.get("path") or args.get("root")
        return await asyncio.to_thread(
            locate_file_hierarchy,
            query=query,
            workspace_root=str(workspace_root),
            search_user_folders=search_user,
            search_root=str(search_root) if search_root else None,
        )

    elif "bash" in clean_name or "shell" in clean_name or "command" in clean_name:
        cmd = args.get("command") or args.get("script") or ""
        cwd = args.get("cwd")
        if bool(args.get("background", False)):
            from tools.registry.bg_process_registry import get_bg_process_registry

            def _default_event_cb(evt: Dict[str, Any]) -> None:
                user_cb = ctx.get("on_process_event")
                if callable(user_cb):
                    user_cb(evt)
                    return
                sess_eng = ctx.get("session_engine")
                if sess_eng and hasattr(sess_eng, "queue_speech_turn"):
                    if evt.get("type") == "watch_match":
                        sess_eng.queue_speech_turn(
                            f"[BG_WATCH {evt.get('session_id')}] Match on `{evt.get('command')}`: {evt.get('line')}"
                        )
                    elif evt.get("type") == "process_completed":
                        sess_eng.queue_speech_turn(
                            f"[BG_DONE {evt.get('session_id')}] Process exited (code={evt.get('exit_code')}): {evt.get('command')}"
                        )

            return await asyncio.to_thread(
                get_bg_process_registry().spawn,
                str(cmd),
                cwd=str(cwd or workspace_root or resolve_workspace_root()),
                owner_task_id=task_id,
                session_key=str(ctx.get("session_id") or ""),
                watch_patterns=args.get("watch_patterns"),
                notify_on_complete=bool(args.get("notify_on_complete", False)),
                event_callback=_default_event_cb,
            )

        timeout_val = args.get("timeout")
        if sandbox is not None and hasattr(sandbox, "execute_bash"):
            res = await sandbox.execute_bash(command=cmd, cwd=cwd, timeout=timeout_val)
        else:
            from tools.mcp.code_sandbox import CodeSandboxTool
            sb = CodeSandboxTool(workspace_root=workspace_root)
            res = await sb.execute_bash(command=cmd, cwd=cwd, timeout=timeout_val)
        try:
            from helpers.agent.tools.diagnostics.verification_ledger import get_verification_ledger
            get_verification_ledger().observe_command_run(
                task_id,
                str(cmd),
                exit_code=int(res.get("exit_code", 0 if res.get("success") else 1)),
                workspace_root=workspace_root,
            )
        except Exception:
            pass
        return res

    elif "python" in clean_name or "code" in clean_name:
        code_txt = str(args.get("code") or args.get("script") or "")
        if sandbox is not None and hasattr(sandbox, "execute_python"):
            res = await sandbox.execute_python(code=code_txt)
        else:
            from tools.mcp.code_sandbox import CodeSandboxTool
            sb = CodeSandboxTool(workspace_root=workspace_root)
            res = await sb.execute_python(code=code_txt)
        try:
            from helpers.agent.tools.diagnostics.verification_ledger import get_verification_ledger
            get_verification_ledger().observe_command_run(
                task_id,
                code_txt,
                exit_code=int(res.get("exit_code", 0 if res.get("success") else 1)),
                workspace_root=workspace_root,
            )
        except Exception:
            pass
        return res

    return {
        "success": False,
        "error": f"Unknown developer tool '{name}'",
        "output": f"Error: Tool '{name}' is not recognized.",
    }


__all__ = [
    "DEV_TOOL_DEFINITIONS",
    "execute_read_file",
    "execute_write_file",
    "execute_edit_file",
    "execute_search_web",
    "execute_search_files",
    "execute_clarify",
    "execute_dev_tool",
]

