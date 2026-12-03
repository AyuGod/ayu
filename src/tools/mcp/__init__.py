"""
Universal Model Context Protocol (MCP) subsystem for AYU.
Configuration-driven, 100% dynamic integration for arbitrary MCP servers and code sandbox execution.
"""

from tools.mcp.bridge import (
    GenericMCPBridge,
    MCPBridgeManager,
    MCPConfigRegistry,
    MCPServerConfig,
)
from tools.mcp.code_sandbox import CodeSandboxTool
from tools.mcp.mcp_manager import (
    MCPManager,
    execute_tool,
    execute_tool_sync,
    get_mcp_manager,
)

__all__ = [
    "MCPManager",
    "get_mcp_manager",
    "execute_tool",
    "execute_tool_sync",
    "MCPBridgeManager",
    "GenericMCPBridge",
    "CodeSandboxTool",
    "MCPServerConfig",
    "MCPConfigRegistry",
]
