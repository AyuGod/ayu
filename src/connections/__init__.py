"""
connections package
═══════════════════════════════════════════════════════════════════════════════
External service connectors, integrations, and tool bridges.
"""

from __future__ import annotations

import sys

from . import instagram

# Compatibility: map legacy module 'connections.instagram_mcp' to the new 'connections.instagram' package
sys.modules.setdefault("connections.instagram_mcp", instagram)

__all__ = ["instagram"]
