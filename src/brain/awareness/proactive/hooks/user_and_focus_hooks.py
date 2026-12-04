"""
src/brain/awareness/proactive/hooks/user_and_focus_hooks.py
═══════════════════════════════════════════════════════════════════════════════
Dynamic hooks into operator identity (`actions.user`), device geolocation
(`actions.system.device_location`), and active focus/study telemetry (`actions.study_guard`).
Never initializes webcam/CV pipelines unless a StudyGuard session is already active.
"""

from __future__ import annotations

import logging
from typing import Any

from actions.study_guard import get_study_history, get_study_status
from actions.system.device_location import get_device_location
from actions.user import (
    get_os_user_info,
    get_user_context,
    get_user_locale,
    get_user_name,
    get_user_settings,
)

from core.config import get_user_callsign

logger = logging.getLogger("AYU.Proactive.Hooks.UserFocus")


def safe_get_user_name() -> str:
    try:
        return str(get_user_name() or get_user_callsign())
    except Exception:
        return get_user_callsign()


def safe_get_user_location() -> dict[str, Any]:
    """Read cached/hardware device location without blocking on slow network probes."""
    try:
        loc = get_device_location()
        return dict(loc or {})
    except Exception as exc:
        logger.debug("[UserFocusHooks] Device location unavailable: %s", exc)
        return {"status": "unavailable"}


def safe_get_study_status() -> dict[str, Any]:
    """Inspect StudyGuard status passively (read-only; never activates camera)."""
    try:
        st = get_study_status()
        return dict(st or {"active": False})
    except Exception as exc:
        logger.debug("[UserFocusHooks] StudyGuard status notice: %s", exc)
        return {"active": False}


def safe_get_study_history(limit: int = 10) -> list[dict[str, Any]]:
    try:
        items = list(get_study_history() or [])
        return items[-max(1, limit):]
    except Exception:
        return []


def probe_user_focus_hooks_health() -> dict[str, Any]:
    return {
        "user_identity": callable(get_user_name) and callable(get_user_context),
        "user_locale": callable(get_user_locale) and callable(get_user_settings),
        "device_location": callable(get_device_location),
        "study_guard": callable(get_study_status) and callable(get_study_history),
    }


__all__ = [
    "get_device_location",
    "get_os_user_info",
    "get_study_history",
    "get_study_status",
    "get_user_context",
    "get_user_locale",
    "get_user_name",
    "get_user_settings",
    "safe_get_study_history",
    "safe_get_study_status",
    "safe_get_user_location",
    "safe_get_user_name",
    "probe_user_focus_hooks_health",
]
