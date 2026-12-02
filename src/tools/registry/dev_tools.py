"""
Backward-compatibility shim for Developer & ReAct Agent Tools (dev_tools.py).

All developer tools now self-register in ``tools.builtins.*`` via
``tools.registry.registry``.
"""

from __future__ import annotations

import inspect
from pathlib import Path
from typing import Any, Dict, List, Optional

from tools.registry.registry import registry

registry.discover_builtin_tools()

DEV_TOOL_DEFINITIONS: List[Dict[str, Any]] = [
    entry.to_canonical_spec()
    for entry in registry.list_entries(scope="all", include_unavailable=True, source="native")
]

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
    """Compatibility router delegating developer tool execution to ``registry``."""
    registry.discover_builtin_tools()
    clean_name = name.lower().strip()
    ctx = dict(context or {})
    if sandbox is not None:
        ctx.setdefault("sandbox", sandbox)
    if workspace_root is not None:
        ctx.setdefault("workspace_root", workspace_root)

    handler = registry.get_handler(clean_name)
    if handler is not None:
        if inspect.iscoroutinefunction(handler):
            return await handler(args, ctx)
        return handler(args, ctx)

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
