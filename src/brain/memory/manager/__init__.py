"""
A.Y.U. Memory Manager Package.
═══════════════════════════════
Re-exports all public APIs from the split memory subsystem modules:
  - DatabaseManager (database_manager.py)
  - VaultManager (vault_manager.py)
  - MemoryManager (memory_manager.py) — unified facade
  - Section mappings (memory_map.py)
  - Migrations (migrations.py)
  - Vault validation (vault_schema.py)
  - Structured logging (structured_logger.py)
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from brain.memory.manager.database_manager import DatabaseManager
from brain.memory.manager.memory_map import (
    get_default_map_path,
    get_system_section_map,
    get_user_section_map,
    load_memory_map,
)
from brain.memory.manager.memory_manager import (
    MEMORY_TOOL_SPECS,
    MemoryManager,
    get_memory_manager,
    handle_memory_tool,
    recall_memory,
    save_memory,
)
from brain.memory.manager.migrations import (
    MIGRATIONS,
    get_current_version,
    run_migrations,
)
from brain.memory.manager.structured_logger import (
    StructuredFormatter,
    get_logger,
    setup_memory_logging,
)
from brain.memory.manager.vault_manager import VaultManager, get_default_vault_dir
from brain.memory.manager.vault_schema import (
    VAULT_SCHEMAS,
    ValidationResult,
    VaultFileSchema,
    validate_vault,
    validate_vault_file,
)


from core.config import MEMORY_DB_PATH, MEMORY_DIR


# ── Path Helpers ─────────────────────────────────────────────────────────────

def get_memory_base_dir() -> Path:
    """Returns the base directory of the memory subsystem (src/brain/memory/)."""
    return MEMORY_DIR


def get_default_db_path() -> Path:
    """Returns the default SQLite memory database path (vault/memory.db)."""
    return MEMORY_DB_PATH


# ── Backward-Compatible Module-Level Properties ──────────────────────────────

def __getattr__(name: str) -> Any:
    if name == "USER_SECTION_MAP":
        return load_memory_map().get("user_section_map", {})
    elif name == "SYSTEM_SECTION_MAP":
        return load_memory_map().get("system_section_map", {})
    elif name == "DEFAULT_USER_SECTION":
        return load_memory_map().get(
            "default_user_section", "## 1. Identity & Overview"
        )
    elif name == "DEFAULT_SYSTEM_SECTION":
        return load_memory_map().get(
            "default_system_section",
            ("## 4. User-Directed Persistent Facts", "FACT"),
        )
    raise AttributeError(f"module '{__name__}' has no attribute '{name}'")


__all__ = [
    # Database
    "DatabaseManager",
    # Vault
    "VaultManager",
    "get_default_vault_dir",
    # Memory Manager (Facade)
    "MemoryManager",
    "get_memory_manager",
    "save_memory",
    "recall_memory",
    "handle_memory_tool",
    "MEMORY_TOOL_SPECS",
    # Memory Map
    "load_memory_map",
    "get_user_section_map",
    "get_system_section_map",
    "get_default_map_path",
    # Migrations
    "MIGRATIONS",
    "run_migrations",
    "get_current_version",
    # Vault Schema
    "VAULT_SCHEMAS",
    "VaultFileSchema",
    "ValidationResult",
    "validate_vault",
    "validate_vault_file",
    # Structured Logging
    "StructuredFormatter",
    "setup_memory_logging",
    "get_logger",
    # Path Helpers
    "get_memory_base_dir",
    "get_default_db_path",
]

