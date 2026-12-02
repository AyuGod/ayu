"""
A.Y.U. Dynamic Section Mapping Loader for memory.map.
═════════════════════════════════════════════════════
Loads, caches, and hot-reloads section routing configuration
from the JSON memory.map file with automatic mtime detection.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any, Dict, Optional, Tuple, Union

from core.config import MEMORY_MAP_PATH as _DEFAULT_MAP_PATH
from brain.memory.manager.structured_logger import get_logger

logger = get_logger("MemoryMap")


def get_default_map_path() -> Path:
    """Returns the default memory.map path inside the vault directory."""
    return _DEFAULT_MAP_PATH


# ── Cached Map State ─────────────────────────────────────────────────────────

_CACHED_MAP_DATA: Optional[Dict[str, Any]] = None
_CACHED_MAP_MTIME: float = 0.0
_MAP_LOCK = threading.Lock()


def load_memory_map(
    map_path: Optional[Union[str, Path]] = None,
    reload: bool = False,
) -> Dict[str, Any]:
    """Loads and caches routing section mappings from memory.map.

    Automatically re-reads the file if it has been modified on disk.
    Supports comments (// or #) and provides robust fallback defaults.
    """
    global _CACHED_MAP_DATA, _CACHED_MAP_MTIME
    target_path = Path(map_path) if map_path else get_default_map_path()

    with _MAP_LOCK:
        try:
            if target_path.exists():
                mtime = target_path.stat().st_mtime
                if (
                    not reload
                    and _CACHED_MAP_DATA is not None
                    and mtime == _CACHED_MAP_MTIME
                ):
                    return _CACHED_MAP_DATA

                raw_text = target_path.read_text(encoding="utf-8").strip()
                if raw_text:
                    clean_lines = [
                        line
                        for line in raw_text.splitlines()
                        if not line.strip().startswith(("//", "#"))
                    ]
                    data = json.loads("\n".join(clean_lines))

                    # Normalize system_section_map entries to tuples
                    if "system_section_map" in data:
                        data["system_section_map"] = {
                            k: tuple(v) if isinstance(v, list) else v
                            for k, v in data["system_section_map"].items()
                        }
                    if "default_system_section" in data and isinstance(
                        data["default_system_section"], list
                    ):
                        data["default_system_section"] = tuple(
                            data["default_system_section"]
                        )

                    _CACHED_MAP_DATA = data
                    _CACHED_MAP_MTIME = mtime
                    return data
        except Exception as err:
            logger.warning(
                "Error reading %s (%s), using defaults", target_path.name, err
            )

        if _CACHED_MAP_DATA is None:
            _CACHED_MAP_DATA = {
                "user_section_map": {
                    "identity": "## 1. Identity & Overview",
                    "preferences": "## 1. Identity & Overview",
                    "environment": "## 2. Technical Environment",
                    "communication": "## 3. Communication & Style Preferences",
                    "habits": "## 4. Coding & Engineering Habits",
                    "projects": "## 5. Active Projects & Context",
                    "constraints": "## 6. Constraints & Anti-Patterns",
                },
                "default_user_section": "## 1. Identity & Overview",
                "system_section_map": {
                    "architecture": (
                        "## 1. Architectural Decisions & Conventions",
                        "ARCHITECTURE",
                    ),
                    "bugfix": (
                        "## 2. Solutions, Fixes & Troubleshooting History",
                        "BUGFIX",
                    ),
                    "system": ("## 3. System & Runtime Insights", "SYSTEM"),
                    "facts": (
                        "## 4. User-Directed Persistent Facts",
                        "FACT",
                    ),
                    "roadmap": (
                        "## 5. Active Objectives & Roadmap",
                        "ROADMAP",
                    ),
                },
                "default_system_section": (
                    "## 4. User-Directed Persistent Facts",
                    "FACT",
                ),
            }
        return _CACHED_MAP_DATA


def get_user_section_map(
    map_path: Optional[Union[str, Path]] = None,
) -> Tuple[Dict[str, str], str]:
    """Returns (user_section_map, default_user_section) loaded from memory.map."""
    data = load_memory_map(map_path)
    return (
        data.get("user_section_map", {}),
        data.get("default_user_section", "## 1. Identity & Overview"),
    )


def get_system_section_map(
    map_path: Optional[Union[str, Path]] = None,
) -> Tuple[Dict[str, Tuple[str, str]], Tuple[str, str]]:
    """Returns (system_section_map, default_system_section) loaded from memory.map."""
    data = load_memory_map(map_path)
    return (
        data.get("system_section_map", {}),
        data.get(
            "default_system_section",
            ("## 4. User-Directed Persistent Facts", "FACT"),
        ),
    )

