"""
Backward-compatibility shim for Voice Tool Specifications (voice_tools.py).

All voice tools now self-register in ``tools.builtins.*`` and
``tools.registry.env_config_tool`` via ``tools.registry.registry``.
"""

from __future__ import annotations

from typing import Any, Dict, List

from tools.registry.registry import registry

registry.discover_builtin_tools()

VOICE_TOOL_DEFINITIONS: List[Dict[str, Any]] = [
    entry.to_canonical_spec()
    for entry in registry.list_entries(scope="all", include_unavailable=True, source="voice")
]

__all__ = ["VOICE_TOOL_DEFINITIONS"]
