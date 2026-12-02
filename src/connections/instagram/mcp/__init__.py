"""
connections/instagram/mcp package
═══════════════════════════════════════════════════════════════════════════════
Model Context Protocol schemas, stdio server, and Luna action handler.
"""

from .handlers import TOOL, instagram_action, instagram_mcp
from .schemas import MCP_TOOLS, TOOL_SPEC
from .server import run_mcp_stdio

__all__ = [
    "MCP_TOOLS",
    "TOOL",
    "TOOL_SPEC",
    "run_mcp_stdio",
    "instagram_action",
    "instagram_mcp",
]
