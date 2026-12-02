"""
A.Y.U Brain Memory Package.

Provides persistent SQLite conversation storage (memory.db) and long-term
Markdown knowledge vaults (USER.md, SOUL.md, MEMORIES.md).

Implementation lives in the `brain.memory.manager` sub-package.
"""

from __future__ import annotations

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
