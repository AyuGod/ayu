"""
Core Memory Interface Bridge.

Exposes the unified brain memory subsystem (DatabaseManager, VaultManager,
and MemoryManager) through the core namespace.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Ensure workspace root and src are in sys.path
from core.config import (
    CORE_DIR as _CORE_DIR,
    PROJECT_ROOT as _ROOT,
    SRC_DIR as _SRC,
)

from brain.memory.manager import (
    DatabaseManager,
    MemoryManager,
    VaultManager,
    get_default_db_path,
    get_default_vault_dir,
    get_default_map_path,
    get_memory_base_dir,
    get_memory_manager,
    handle_memory_tool,
    load_memory_map,
    recall_memory,
    save_memory,
    MEMORY_TOOL_SPECS,
)

__all__ = [
    "DatabaseManager",
    "VaultManager",
    "MemoryManager",
    "get_memory_manager",
    "save_memory",
    "recall_memory",
    "handle_memory_tool",
    "load_memory_map",
    "MEMORY_TOOL_SPECS",
    "get_default_db_path",
    "get_default_vault_dir",
    "get_default_map_path",
    "get_memory_base_dir",
]
