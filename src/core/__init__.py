"""
A.Y.U Core Subsystem Package.

Exports the primary system coordinator, memory interfaces, and diagnostic utilities.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from core.memory import (
        DatabaseManager,
        MemoryManager,
        VaultManager,
        get_memory_manager,
    )
    from core.system import (
        CoreSystem,
        get_core_system,
    )

__all__ = [
    "CoreSystem",
    "get_core_system",
    "MemoryManager",
    "DatabaseManager",
    "VaultManager",
    "get_memory_manager",
]


def __getattr__(name: str) -> Any:
    if name in ("DatabaseManager", "MemoryManager", "VaultManager", "get_memory_manager"):
        from core import memory
        return getattr(memory, name)
    if name in ("CoreSystem", "get_core_system"):
        from core import system
        return getattr(system, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
