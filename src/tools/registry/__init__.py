"""
Tools registry package.
"""

from tools.registry.dispatcher import (
    DEV_TOOL_NAMES,
    VOICE_TOOL_NAMES,
    ToolDispatcher,
    dispatch_tool,
    execute_mcp_tool,
    execute_voice_tool,
    get_tool_dispatcher,
    register_tool_handler,
    unregister_tool_handler,
)
from tools.registry.catalog_index import BRIDGE_TOOL_NAMES
from tools.registry.tool import (
    BUILTIN_TOOL_SPECS,
    ensure_mcp_tools_loaded,
    fetch_active_tool_declarations,
    fetch_raw_tool_declarations,
    find_tool,
    find_tool_by_name,
    find_tool_declaration,
    get_tools,
    list_all_tool_names,
    register_tool_specification,
    render_tool_system_prompt_manifest,
    unregister_tool_by_name,
)
from tools.registry.voice_tools import VOICE_TOOL_DEFINITIONS
from tools.registry.dev_tools import DEV_TOOL_DEFINITIONS

__all__ = [
    "BRIDGE_TOOL_NAMES",
    "BUILTIN_TOOL_SPECS",
    "fetch_active_tool_declarations",
    "fetch_raw_tool_declarations",
    "find_tool_declaration",
    "ensure_mcp_tools_loaded",
    "find_tool_by_name",
    "find_tool",
    "list_all_tool_names",
    "register_tool_specification",
    "unregister_tool_by_name",
    "render_tool_system_prompt_manifest",
    "get_tools",
    "dispatch_tool",
    "execute_voice_tool",
    "execute_mcp_tool",
    "register_tool_handler",
    "unregister_tool_handler",
    "ToolDispatcher",
    "get_tool_dispatcher",
    "DEV_TOOL_NAMES",
    "VOICE_TOOL_NAMES",
    "VOICE_TOOL_DEFINITIONS",
    "DEV_TOOL_DEFINITIONS",
]
