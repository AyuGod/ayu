"""Self-registering workspace file, search, patch, and checkpoint tools."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Dict, Optional

from tools.registry.registry import registry
from tools.registry.runtime_utils import resolve_workspace_root


def _ctx_paths(context: Optional[Dict[str, Any]]) -> tuple[Dict[str, Any], str, Optional[Path], Optional[Path]]:
    ctx = context or {}
    task_id = str(ctx.get("task_id") or "default")
    ws = ctx.get("workspace_root")
    ws_path = Path(ws) if ws else None
    cp_dir = Path(ctx["checkpoint_root"]) if ctx.get("checkpoint_root") else None
    return ctx, task_id, ws_path, cp_dir


def _handle_read_file(args: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from helpers.agent.tools.file_workspace import execute_read_file
    _, task_id, ws_path, _ = _ctx_paths(context)
    return execute_read_file(
        path=str(args.get("path", "")),
        start_line=int(args.get("start_line", 1)),
        end_line=args.get("end_line"),
        max_lines=int(args.get("max_lines", 300)),
        workspace_root=ws_path,
        task_id=task_id,
    )


def _handle_write_file(args: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from helpers.agent.tools.file_workspace import execute_write_file
    _, task_id, ws_path, cp_dir = _ctx_paths(context)
    return execute_write_file(
        path=str(args.get("path", "")),
        content=str(args.get("content", "")),
        append=bool(args.get("append", False)),
        workspace_root=ws_path,
        task_id=task_id,
        checkpoint_dir=cp_dir,
    )


def _handle_edit_file(args: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from helpers.agent.tools.file_workspace import execute_edit_file
    _, task_id, ws_path, cp_dir = _ctx_paths(context)
    return execute_edit_file(
        path=str(args.get("path", "")),
        target=str(args.get("target", "")),
        replacement=str(args.get("replacement", "")),
        replace_all=bool(args.get("replace_all", False)),
        workspace_root=ws_path,
        task_id=task_id,
        checkpoint_dir=cp_dir,
    )


async def _handle_search_files(args: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from helpers.agent.tools.file_workspace import execute_search_files
    _, _, ws_path, _ = _ctx_paths(context)
    return await asyncio.to_thread(
        execute_search_files,
        pattern=str(args.get("pattern", "")),
        path=str(args.get("path", ".")),
        file_pattern=str(args.get("file_pattern", "*")),
        max_results=int(args.get("max_results", 50)),
        workspace_root=ws_path,
    )


async def _handle_locate_file(args: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from helpers.ai.locator import locate_file_hierarchy
    _, _, ws_path, _ = _ctx_paths(context)
    query = str(args.get("pattern") or args.get("query") or args.get("name") or "")
    search_user = bool(args.get("search_user_folders", True))
    search_root = args.get("search_root") or args.get("path") or args.get("root")
    return await asyncio.to_thread(
        locate_file_hierarchy,
        query=query,
        workspace_root=str(ws_path),
        search_user_folders=search_user,
        search_root=str(search_root) if search_root else None,
    )


async def _handle_patch_files(args: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from helpers.agent.tools.editing.bundle_patcher import apply_patch_bundle
    _, task_id, ws_path, cp_dir = _ctx_paths(context)
    ws = ws_path or resolve_workspace_root()
    return await asyncio.to_thread(
        apply_patch_bundle,
        str(args.get("patch") or ""),
        workspace_root=ws,
        task_id=task_id,
        checkpoint_dir=cp_dir or ws,
    )


async def _handle_workspace_checkpoint(args: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from helpers.agent.tools.checkpoints.git_snapshot import execute_workspace_checkpoint
    ctx = context or {}
    return await asyncio.to_thread(execute_workspace_checkpoint, args, ctx)


_FILE_TOOLS = (
    (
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
        _handle_read_file,
    ),
    (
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
        _handle_write_file,
    ),
    (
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
        _handle_edit_file,
    ),
    (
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
        _handle_search_files,
    ),
    (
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
        _handle_locate_file,
    ),
    (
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
        _handle_patch_files,
    ),
    (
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
        _handle_workspace_checkpoint,
    ),
)

for _schema, _handler in _FILE_TOOLS:
    registry.register(
        str(_schema["name"]),
        schema=_schema,
        handler=_handler,
        scope=str(_schema.get("scope", "all")),
        toolset="file",
        source="native",
    )

