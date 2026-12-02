"""
connections/instagram/config.py
═══════════════════════════════════════════════════════════════════════════════
Paths, unified configuration management (insta.json), aliases, logging,
and seen-stories cache for the Instagram MCP subsystem.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

try:
    from core.user_paths import get_user_data_dir  # type: ignore[import-not-found,import-untyped]
except ImportError:
    def get_user_data_dir() -> Path:
        app_data = os.getenv("LOCALAPPDATA", os.path.expanduser("~"))
        data_dir = Path(app_data) / "AYU"
        data_dir.mkdir(parents=True, exist_ok=True)
        return data_dir

logger = logging.getLogger("Luna.InstagramMCP")


from core.config import (
    INSTA_BROWSER_PROFILE_DIR as BROWSER_PROFILE_DIR,
    INSTA_CACHE_DIR,
    INSTA_CONFIG_DIR,
    INSTA_DB_PATH,
    INSTA_LOG_PATH as LOG_PATH,
    INSTA_SESSION_PATH as SESSION_PATH,
    INSTA_STORY_CACHE_PATH as STORY_CACHE_PATH,
    PROJECT_ROOT as BASE_DIR,
    ROOT_INSTA_DB_PATH,
)

INSTA_CACHE_DIR.mkdir(parents=True, exist_ok=True)
CACHE_INS_DIR: Path = INSTA_CACHE_DIR

UNIFIED_CONFIG_CANDIDATES: List[Path] = [
    INSTA_CONFIG_DIR / "insta.json",
    INSTA_CACHE_DIR / "insta.json",
    BASE_DIR / ".config" / "config" / "insta.json",
    BASE_DIR / "config" / "insta.json",
    get_user_data_dir() / "config" / "insta.json",
    BASE_DIR / "insta.json",
    Path.home() / ".config" / "AYU" / "insta.json",
    Path(os.getenv("LOCALAPPDATA", "")) / "AYU" / "config" / "insta.json",
]

DEFAULT_UNIFIED_CONFIG: Dict[str, Any] = {
    "instagram_username": "",
    "instagram_phone_number": "",
    "instagram_email": "",
    "instagram_account_password": "",
    "instagram_password": "",
    "instagram_totp_secret": "",
    "instagram_sessionid": "",
    "instagram_user_id": "",
    "instagram_browser_authenticated": False,
    "allowed_users": [
        "_.unkwn_desire._",
        "_abhishek1610_",
        "aps_aman0001",
        "invisibleinreallife",
    ],
    "poll_interval_seconds": 60,
    "notify_overlay": True,
    "speak_alert": True,
    "manual_check_pending": False,
    "browser_ig": "camoufox",
    "aliases": {
        "sister": "invisibleinreallife",
        "my sister": "invisibleinreallife",
        "abhishek": "_abhishek1610_",
        "aman": "aps_aman0001",
        "girlfriend": "_.unkwn_desire._",
    },
}

_config_lock = threading.RLock()


def _find_config_path() -> Path:
    """Locates the active unified `insta.json` configuration file."""
    for candidate in UNIFIED_CONFIG_CANDIDATES:
        if candidate.exists():
            return candidate
    return UNIFIED_CONFIG_CANDIDATES[0]


CONFIG_PATH: Path = _find_config_path()


def ig_log(msg: str) -> None:
    """Thread-safe timestamped logger writing to stdout/stderr and ig_debug.log."""
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    entry = f"[{ts}] {msg}"
    is_mcp = any(arg in sys.argv for arg in ("--mcp", "--stdio"))
    target_stream = sys.stderr if is_mcp else sys.stdout
    try:
        target_stream.write(entry + "\n")
        target_stream.flush()
    except Exception:
        try:
            target_stream.write(entry.encode("ascii", "replace").decode("ascii") + "\n")
            target_stream.flush()
        except Exception:
            pass
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(entry + "\n")
    except Exception:
        pass


def load_unified_config() -> Dict[str, Any]:
    """
    Loads the unified configuration from `insta.json`.
    Merges across candidate paths if needed and guarantees default keys exist.
    """
    with _config_lock:
        merged: Dict[str, Any] = json.loads(json.dumps(DEFAULT_UNIFIED_CONFIG))
        active_path = _find_config_path()
        if active_path.exists():
            try:
                with open(active_path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, dict):
                    merged.update(raw)
                elif isinstance(raw, list):
                    merged["allowed_users"] = raw
            except Exception as exc:
                ig_log(f"Notice reading config {active_path.name}: {exc}")

        # Normalize watched/allowed users from any legacy key in the same JSON
        raw_users = (
            merged.get("allowed_users")
            or merged.get("instagram_watched_stories")
            or merged.get("watched_stories")
            or merged.get("users")
            or merged.get("handles")
            or []
        )
        normalized_users: List[str] = []
        if isinstance(raw_users, list):
            for u in raw_users:
                clean = str(u).lstrip("@").strip().lower()
                if clean and clean not in normalized_users:
                    normalized_users.append(clean)
        merged["allowed_users"] = normalized_users

        if not isinstance(merged.get("aliases"), dict):
            merged["aliases"] = dict(DEFAULT_UNIFIED_CONFIG["aliases"])

        return merged


def save_unified_config(updates: Dict[str, Any]) -> Path:
    """
    Atomically updates and persists keys into the canonical `insta.json` file.
    """
    with _config_lock:
        target_path = _find_config_path()
        target_path.parent.mkdir(parents=True, exist_ok=True)

        current = load_unified_config()
        current.update(updates)

        # Keep allowed_users clean and deduplicated
        if "allowed_users" in current and isinstance(current["allowed_users"], list):
            clean_users = sorted(
                list(
                    {
                        str(u).lstrip("@").strip().lower()
                        for u in current["allowed_users"]
                        if str(u).strip()
                    }
                )
            )
            current["allowed_users"] = clean_users

        # Remove deprecated duplicate key if present
        current.pop("instagram_watched_stories", None)

        try:
            with open(target_path, "w", encoding="utf-8") as f:
                json.dump(current, f, indent=4, ensure_ascii=False)
        except Exception as exc:
            ig_log(f"Error saving unified config to {target_path}: {exc}")

        return target_path


def _load_watched_story_users() -> List[str]:
    cfg = load_unified_config()
    return list(cfg.get("allowed_users", []))


def _save_watched_story_users(users: List[str]) -> None:
    clean = sorted(
        list({str(u).lstrip("@").strip().lower() for u in users if str(u).strip()})
    )
    save_unified_config({"allowed_users": clean})


def _resolve_instagram_alias(receiver: str) -> str:
    """
    Resolves natural language aliases (e.g. 'sister', 'my sister') to Instagram usernames/handles
    from the unified `insta.json` configuration.
    Guarantees:
      - Valid usernames (e.g. 'invisibleinreallife') are NEVER reversed to aliases.
      - Matches exact aliases and conversational phrases (e.g. 'my sister', "sister's").
    """
    if not receiver:
        return ""

    clean = str(receiver).lstrip("@").strip().lower()
    if clean.isdigit() and len(clean) > 8:
        return clean

    cfg = load_unified_config()
    allowed_users: List[str] = [
        str(u).lstrip("@").strip().lower()
        for u in cfg.get("allowed_users", [])
        if str(u).strip()
    ]
    aliases: Dict[str, str] = {}
    raw_aliases = cfg.get("aliases", {})
    if isinstance(raw_aliases, dict):
        for k, v in raw_aliases.items():
            k_clean = str(k).strip().lower()
            v_clean = str(v).lstrip("@").strip()
            if k_clean and v_clean:
                aliases[k_clean] = v_clean

    # 1. Protection: If clean is already a recognized Instagram handle, return it directly
    known_handles = set(allowed_users) | {v.lower() for v in aliases.values()}
    if clean in known_handles:
        for v in aliases.values():
            if v.lower() == clean:
                return v
        return clean

    # 2. Direct exact alias match
    for a, h in aliases.items():
        if clean == a.lower():
            return h

    # 3. Conversational normalization (strip 'my', 'the', possessives, and platform keywords)
    simplified = re.sub(r"^(my|the|to|for)\s+", "", clean)
    simplified = re.sub(
        r"('s|s'|\binstagram\b|\big\b|\bdm\b|\baccount\b)", "", simplified
    ).strip()
    for a, h in aliases.items():
        if simplified == a.lower():
            return h

    # 4. Token boundary match (e.g. "send dm to sister" -> matches "sister")
    tokens = set(re.findall(r"\w+", clean))
    for a, h in aliases.items():
        if a.lower() in tokens:
            return h

    return str(receiver).lstrip("@").strip()


def _load_seen_stories() -> Dict[str, List[str]]:
    try:
        if STORY_CACHE_PATH.exists():
            with open(STORY_CACHE_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _save_seen_stories(cache: Dict[str, List[str]]) -> None:
    try:
        STORY_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(STORY_CACHE_PATH, "w", encoding="utf-8") as f:
            json.dump(cache, f, indent=2)
    except Exception:
        pass
