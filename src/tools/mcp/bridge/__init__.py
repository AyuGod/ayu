"""
Universal & Dynamic Model Context Protocol (MCP) Bridge Package for AYU.
Provides configuration-driven, 100% dynamic connectivity to any MCP server
on GitHub or locally, with tool aggregation and code sandbox execution.
"""

from .bridge_manager import MCPBridgeManager
from .config import (
    DEFAULT_CONFIG_PATH,
    PROJECT_ROOT,
    TOOLS_MCP_DIR,
    MCPConfigRegistry,
    MCPServerConfig,
    resolve_executable,
)
from .gemini_converter import (
    build_tool_manifest_line,
    convert_mcp_schema_to_gemini,
    mcp_tool_to_anthropic_declaration,
    mcp_tool_to_gemini_declaration,
    mcp_tool_to_openai_declaration,
    sanitize_identifier,
)
from .process_reaper import ProcessReaper, get_process_reaper
from .storage import DEFAULT_MCP_STORAGE_DIR, MCPStorage
from .universal_bridge import GenericMCPBridge

__all__ = [
    "GenericMCPBridge",
    "MCPBridgeManager",
    "MCPServerConfig",
    "MCPConfigRegistry",
    "MCPStorage",
    "DEFAULT_MCP_STORAGE_DIR",
    "ProcessReaper",
    "get_process_reaper",
    "resolve_executable",
    "PROJECT_ROOT",
    "TOOLS_MCP_DIR",
    "DEFAULT_CONFIG_PATH",
    "convert_mcp_schema_to_gemini",
    "mcp_tool_to_gemini_declaration",
    "mcp_tool_to_openai_declaration",
    "mcp_tool_to_anthropic_declaration",
    "build_tool_manifest_line",
    "sanitize_identifier",
]
