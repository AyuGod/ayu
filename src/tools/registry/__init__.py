"""
Tools registry package.

Uses lazy attribute resolution so importing ``tools.registry.registry`` stays
completely cycle-safe without eagerly importing ``tool.py`` or ``dispatcher.py``.
"""

from __future__ import annotations

import importlib
from typing import Any

from tools.registry.registry import ToolEntry, ToolRegistry, registry

_LAZY_EXPORTS = {
    # dispatcher.py
    "ToolDispatcher": "tools.registry.dispatcher",
    "dispatch_tool": "tools.registry.dispatcher",
    "execute_mcp_tool": "tools.registry.dispatcher",
    "get_tool_dispatcher": "tools.registry.dispatcher",
    "register_tool_handler": "tools.registry.dispatcher",
    "unregister_tool_handler": "tools.registry.dispatcher",
    # catalog_index.py
    "BRIDGE_TOOL_NAMES": "tools.registry.catalog_index",
    # tool.py
    "BUILTIN_TOOL_SPECS": "tools.registry.tool",
    "ensure_mcp_tools_loaded": "tools.registry.tool",
    "fetch_active_tool_declarations": "tools.registry.tool",
    "fetch_raw_tool_declarations": "tools.registry.tool",
    "find_tool": "tools.registry.tool",
    "find_tool_by_name": "tools.registry.tool",
    "find_tool_declaration": "tools.registry.tool",
    "get_tools": "tools.registry.tool",
    "list_all_tool_names": "tools.registry.tool",
    "register_tool_specification": "tools.registry.tool",
    "render_tool_system_prompt_manifest": "tools.registry.tool",
    "unregister_tool_by_name": "tools.registry.tool",
}


def __getattr__(name: str) -> Any:
    mod_path = _LAZY_EXPORTS.get(name)
    if mod_path is not None:
        return getattr(importlib.import_module(mod_path), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "ToolEntry",
    "ToolRegistry",
    "registry",
    "ToolDispatcher",
    "dispatch_tool",
    "execute_mcp_tool",
    "get_tool_dispatcher",
    "register_tool_handler",
    "unregister_tool_handler",
    "BRIDGE_TOOL_NAMES",
    "BUILTIN_TOOL_SPECS",
    "ensure_mcp_tools_loaded",
    "fetch_active_tool_declarations",
    "fetch_raw_tool_declarations",
    "find_tool",
    "find_tool_by_name",
    "find_tool_declaration",
    "get_tools",
    "list_all_tool_names",
    "register_tool_specification",
    "render_tool_system_prompt_manifest",
    "unregister_tool_by_name",
]
