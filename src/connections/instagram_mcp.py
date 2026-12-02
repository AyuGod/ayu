"""
src/connections/instagram_mcp.py
═══════════════════════════════════════════════════════════════════════════════
Backward-compatible wrapper entrypoint for Instagram MCP Server.
Delegates directly to the modularized src.connections.instagram package.
"""

import sys
from src.connections.instagram.mcp.server import run_mcp_stdio

if __name__ == "__main__":
    run_mcp_stdio()

