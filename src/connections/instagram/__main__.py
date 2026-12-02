"""Package entrypoint for python -m src.connections.instagram."""
from .mcp.server import run_mcp_stdio

if __name__ == "__main__":
    run_mcp_stdio()

