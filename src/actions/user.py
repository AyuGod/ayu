"""
src/actions/user.py
═══════════════════════════════════════════════════════════════════════════════
AYU Operator & User Environment Action Engine.

Provides unified, real-time action capabilities to inspect and manage:
  1. System & OS User Identity (Windows username, hostname, admin privileges, locale).
  2. User Settings (.config/config/user/app_settings.json).
  3. Semantic Profile & Identity grounding (delegates to brain.memory VaultManager).
  4. Unified AI Grounding Context (combines user profile, OS, settings, and location).
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import ctypes
import locale
import os
import platform
import re
import time
from pathlib import Path
from typing import Any

from core.config import (
    AYU_DIR,
    CONFIG_DIR,
    LOGS_DIR,
    PROJECT_ROOT,
    ROOT_SETTINGS_FILE,
    SETTINGS_FILE,
    USER_CONFIG_DIR,
    USER_VAULT_FILE,
    get_bot_callsign,
    get_user_callsign,
    load_json_config,
    save_json_config,
)

# Canonical VaultManager from brain.memory (Single Source of Truth for Markdown Vaults)
try:
    from brain.memory.manager.vault_manager import VaultManager
except ImportError:
    VaultManager = None  # type: ignore[assignment,misc]


def _get_vault_manager() -> Any | None:
    """Retrieve or instantiate the canonical brain.memory VaultManager."""
    if VaultManager is not None:
        try:
            return VaultManager()
        except Exception:
            pass
    return None


# ---------------------------------------------------------------------------
# 1. System & OS User Detection
# ---------------------------------------------------------------------------

def get_os_username() -> str:
    """Return the active operating system login username."""
    try:
        return os.getlogin()
    except Exception:
        return os.environ.get("USERNAME") or os.environ.get("USER") or "Unknown"


def get_hostname() -> str:
    """Return the host computer machine name."""
    return platform.node() or "localhost"


def is_admin() -> bool:
    """Check if the current process is running with elevated / administrator privileges."""
    try:
        if platform.system() == "Windows":
            return bool(ctypes.windll.shell32.IsUserAnAdmin() != 0)
        else:
            return os.geteuid() == 0  # type: ignore[attr-defined]
    except Exception:
        return False


def get_user_locale() -> dict[str, Any]:
    """Return local system language, encoding, and timezone information."""
    loc = locale.getlocale()
    tz_name = time.tzname[time.daylight] if time.daylight else time.tzname[0]
    utc_offset_hours = -time.timezone / 3600 if not time.daylight else -time.altzone / 3600

    return {
        "language": loc[0] or "en_US",
        "encoding": loc[1] or "utf-8",
        "timezone": tz_name,
        "utc_offset_hours": round(utc_offset_hours, 2),
    }


def get_os_user_info() -> dict[str, Any]:
    """Return a comprehensive snapshot of the local host and OS user environment."""
    return {
        "os_username": get_os_username(),
        "hostname": get_hostname(),
        "platform": platform.system(),
        "platform_release": platform.release(),
        "is_admin": is_admin(),
        "locale": get_user_locale(),
    }


# ---------------------------------------------------------------------------
# 2. User Settings Management (.config/config/user/app_settings.json)
# ---------------------------------------------------------------------------

def get_user_settings() -> dict[str, Any]:
    """
    Retrieve user application settings from .config/config/user/app_settings.json.
    Falls back to root settings file if user-level settings do not exist.
    """
    for f in (SETTINGS_FILE, ROOT_SETTINGS_FILE):
        if f.is_file():
            data = load_json_config(f)
            if isinstance(data, dict):
                return data
    return {}


def get_user_setting(key: str, default: Any = None) -> Any:
    """Retrieve a single value from app_settings.json."""
    settings = get_user_settings()
    return settings.get(key, default)


def update_user_setting(key: str, value: Any) -> bool:
    """
    Update or insert a key-value pair in .config/config/user/app_settings.json.
    Creates parent directories and the settings file if missing.
    """
    settings = get_user_settings()
    settings[key] = value
    return save_json_config(SETTINGS_FILE, settings)


def update_user_settings(updates: dict[str, Any]) -> bool:
    """Batch update key-value pairs in .config/config/user/app_settings.json."""
    settings = get_user_settings()
    settings.update(updates)
    return save_json_config(SETTINGS_FILE, settings)


# ---------------------------------------------------------------------------
# 3. Semantic Profile & Identity (Integrated with brain.memory VaultManager)
# ---------------------------------------------------------------------------

def get_user_vault_path() -> Path:
    """Return the canonical path to USER.md in the brain memory vault."""
    vm = _get_vault_manager()
    if vm and hasattr(vm, "user_file"):
        return Path(vm.user_file)
    return USER_VAULT_FILE


def get_user_vault_raw() -> str:
    """Read raw USER.md Markdown content via VaultManager."""
    vm = _get_vault_manager()
    if vm and hasattr(vm, "read_user"):
        return vm.read_user()
    p = get_user_vault_path()
    return p.read_text(encoding="utf-8") if p.is_file() else ""


def update_user_preference(key: str, value: str, section: str | None = None) -> bool:
    """
    Delegate preference updates directly to brain.memory VaultManager.
    Updates or adds an entry to USER.md and maintains the audit changelog table.
    """
    vm = _get_vault_manager()
    if vm and hasattr(vm, "update_user_preference"):
        return bool(vm.update_user_preference(key=key, value=value, section=section))
    return False


def get_user_profile() -> dict[str, Any]:
    """
    Parse structured key-value attributes from USER.md via VaultManager.
    Extracts identity, preferences, technical environment, and habits.
    """
    vault_path = get_user_vault_path()
    if not vault_path.is_file():
        return {}

    profile: dict[str, Any] = {"raw_file": str(vault_path)}
    current_section = "general"

    try:
        content = get_user_vault_raw()
        for line in content.splitlines():
            line_str = line.strip()

            # Detect Markdown section headers (## Section Name)
            if line_str.startswith("## "):
                raw_sec = line_str.lstrip("#").strip()
                sec_match = re.search(r"[0-9]+\.\s*(.*)", raw_sec)
                sec_name = sec_match.group(1).strip() if sec_match else raw_sec
                current_section = sec_name.lower().replace(" & ", "_").replace(" ", "_")
                if current_section not in profile:
                    profile[current_section] = {}
                continue

            # Detect bullet list key-value items (- **Key**: Value)
            kv_match = re.match(r"^-\s*\*\*(.*?)\*\*:\s*(.*)$", line_str)
            if kv_match:
                k = kv_match.group(1).strip()
                v = kv_match.group(2).strip()
                if current_section not in profile:
                    profile[current_section] = {}
                profile[current_section][k] = v

    except Exception:
        pass

    return profile


def get_user_name() -> str:
    """
    Return the primary human operator's preferred name or callsign.
    Resolution order:
      1. AYU_USER_CALLSIGN env / app_settings.json ('user_callsign', 'name', 'user_name', 'operator')
      2. USER.md ('Name / Alias' under Identity) via VaultManager
      3. Global callsign / OS login username fallback
    """
    env_override = os.environ.get("AYU_USER_CALLSIGN", "").strip()
    if env_override:
        return env_override

    # 1. Check settings file override
    settings = get_user_settings()
    override = (
        settings.get("user_callsign")
        or settings.get("name")
        or settings.get("user_name")
        or settings.get("operator")
    )
    if override and isinstance(override, str) and override.strip():
        return override.strip()

    # 2. Check brain memory vault USER.md
    profile = get_user_profile()
    for sec_key in profile:
        if isinstance(profile[sec_key], dict):
            name_val = profile[sec_key].get("Name / Alias") or profile[sec_key].get("Name")
            if name_val and isinstance(name_val, str) and name_val.strip():
                return name_val.strip()

    # 3. Fallback to global callsign / OS username
    return get_user_callsign() or get_os_username()


def get_bot_name() -> str:
    """Return the configured AI/bot callsign."""
    return get_bot_callsign()


# ---------------------------------------------------------------------------
# 4. Unified AI Grounding Context
# ---------------------------------------------------------------------------

def get_user_context(include_location: bool = True) -> dict[str, Any]:
    """
    Assemble a unified grounding context dictionary combining:
      • Operator identity and preferred name (from VaultManager USER.md)
      • Operating system username, hostname, and admin status
      • System locale and timezone
      • Configured user settings (from .config/config/user/app_settings.json)
      • Real-time device location (from actions.device_location)
    
    This provides AI agents with instant spatial and operator awareness in one call.
    """
    name = get_user_name()
    os_info = get_os_user_info()
    settings = get_user_settings()

    context: dict[str, Any] = {
        "operator_name": name,
        "os_username": os_info["os_username"],
        "hostname": os_info["hostname"],
        "is_admin": os_info["is_admin"],
        "locale": os_info["locale"],
        "settings": settings,
    }

    if include_location:
        try:
            from actions.system.device_location import get_device_location
            context["location"] = get_device_location()
        except Exception:
            context["location"] = {"city": "Unknown", "status": "unavailable"}

    return context


# ---------------------------------------------------------------------------
# 5. Directory Resolution Helpers
# ---------------------------------------------------------------------------

def get_user_data_dir() -> Path:
    """
    Return AYU's external user data directory (e.g. %LOCALAPPDATA%/AYU).
    Used for machine-local, non-repo caches (browser profiles, auth cookies, temp audio).
    Respects AYU_USER_DATA_DIR environment variable if specified.
    """
    custom = os.environ.get("AYU_USER_DATA_DIR")
    if custom:
        d = Path(custom).resolve()
    else:
        app_data = os.getenv("LOCALAPPDATA", os.path.expanduser("~"))
        d = Path(app_data) / "AYU"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_ayu_root_dir() -> Path:
    """Return the AYU workspace / repository root directory."""
    return PROJECT_ROOT


get_luna_root_dir = get_ayu_root_dir


def get_history_dir() -> Path:
    """Return external chat history cache directory within user data."""
    d = get_user_data_dir() / "history"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_cache_dir() -> Path:
    """Return AYU's local user cache directory (e.g. %LOCALAPPDATA%/AYU/cache)."""
    d = get_user_data_dir() / "cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_memory_dir() -> Path:
    """Return the memory storage directory within user data."""
    d = get_user_data_dir() / "memory"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_project_ayu_dir() -> Path:
    """Return the workspace .ayu directory for runtime state, pids, and daemon logs."""
    AYU_DIR.mkdir(parents=True, exist_ok=True)
    return AYU_DIR


def get_logs_dir() -> Path:
    """Return the AYU daemon and runtime logs directory (.ayu/logs)."""
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    return LOGS_DIR


def get_config_dir() -> Path:
    """Return the central actions config directory (.config/config)."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    return CONFIG_DIR


def get_user_config_dir() -> Path:
    """Return the action user configuration directory (.config/config/user)."""
    USER_CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    return USER_CONFIG_DIR
