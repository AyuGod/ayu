"""
src/actions/config.py
═══════════════════════════════════════════════════════════════════════════════
AYU Actions Configuration Bridge.
Re-exports canonical configuration paths, directories, and JSON I/O helpers
from core.config so any action file can import directly from either:
  • from core.config import ...
  • from actions.config import ...
  • from .config import ...
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

from core.config import (
    ACTIONS_CONFIG_DIR,
    AYU_DIR,
    CONFIG_DIR,
    DOT_CONFIG_DIR,
    INSTA_CONFIG_DIR,
    LOCATION_CACHE_FILE,
    LOGS_DIR,
    PLUGINS_DIR,
    PROJECT_ROOT,
    ROOT_SETTINGS_FILE,
    SDK_DIR,
    SETTINGS_FILE,
    SKILLS_DIR,
    USER_CONFIG_DIR,
    ensure_config_dirs,
    get_config_dir,
    get_config_path,
    get_project_root,
    get_user_config_dir,
    load_json_config,
    save_json_config,
)

__all__ = [
    "PROJECT_ROOT",
    "DOT_CONFIG_DIR",
    "CONFIG_DIR",
    "ACTIONS_CONFIG_DIR",
    "USER_CONFIG_DIR",
    "INSTA_CONFIG_DIR",
    "SETTINGS_FILE",
    "ROOT_SETTINGS_FILE",
    "LOCATION_CACHE_FILE",
    "PLUGINS_DIR",
    "SDK_DIR",
    "SKILLS_DIR",
    "AYU_DIR",
    "LOGS_DIR",
    "get_project_root",
    "get_config_dir",
    "get_user_config_dir",
    "get_config_path",
    "ensure_config_dirs",
    "load_json_config",
    "save_json_config",
]

