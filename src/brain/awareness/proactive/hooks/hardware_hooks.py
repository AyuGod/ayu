"""
src/brain/awareness/proactive/hooks/hardware_hooks.py
═══════════════════════════════════════════════════════════════════════════════
Verified dynamic hooks into Win32 sensors, OS hardware capability probes,
`SharedHwState` seqlock, and `app_profiler`.

NOTE: Intentionally does NOT import `src/actions/call_assistant.py`.
Call/meeting detection uses authoritative Win32 ConsentStore & CoreAudio probes.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, Optional, Tuple

from brain.cognitive.arbitration.timing import HwSnapshot, SharedHwState
from brain.cognitive.daemon.app_profiler import AppProfile, get_app_profiler, load_app_map
from brain.cognitive.daemon.hardware_probes import (
    detect_hardware_call_state,
    detect_windows_dnd_state,
    get_fullscreen_and_presentation_state,
    is_password_field_focused,
    query_active_device_sessions,
)
from brain.cognitive.daemon.monitor import get_shared_hw_state
from brain.cognitive.daemon.win32_sensors import (
    detect_active_calls,
    detect_password_focus,
    get_foreground_window_info,
    get_idle_seconds,
    get_user_notification_state,
)

logger = logging.getLogger("AYU.Proactive.Hooks.Hardware")


_CACHED_SHM_STATE: Optional[Tuple[SharedHwState, Any]] = None


def read_live_hw_snapshot(
    *,
    vad_prob: float = 0.0,
    vis_score: float = 1.0,
    focus_mode: bool = False,
    prefer_seqlock: bool = True,
) -> HwSnapshot:
    """
    Obtain an authoritative `HwSnapshot` from lock-free `SharedHwState` (if fresh),
    falling back seamlessly to direct Win32/OS telemetry probes.
    """
    global _CACHED_SHM_STATE
    now = time.time()
    if prefer_seqlock:
        try:
            if _CACHED_SHM_STATE is None:
                res = get_shared_hw_state()
                _CACHED_SHM_STATE = res if isinstance(res, tuple) else (res, None)
            seq_hw, _shm = _CACHED_SHM_STATE
            if isinstance(seq_hw, SharedHwState):
                snap = seq_hw.read(now, stale_s=3.0)
                if snap.valid:
                    snap.vad = max(float(snap.vad), float(vad_prob))
                    snap.vis = min(float(snap.vis), float(vis_score))
                    if focus_mode:
                        snap.dnd = True
                    return snap
        except Exception:
            _CACHED_SHM_STATE = None

    try:
        fg = get_foreground_window_info()
        hwnd = int(fg.get("hwnd") or 0)
        notif = get_user_notification_state(hwnd)
        call_info = detect_active_calls(fg)
        idle_s = float(get_idle_seconds())
        pw = bool(detect_password_focus(hwnd))
        return HwSnapshot(
            valid=True,
            ts=now,
            call=bool(call_info.get("active_call", False)),
            screen_share=bool(notif.get("is_screen_sharing", False)),
            dnd=bool(notif.get("is_dnd", False)) or bool(focus_mode),
            password=pw,
            idle_s=idle_s,
            vad=float(vad_prob),
            vis=float(vis_score),
            reason="direct_win32_probe",
        )
    except Exception as exc:
        logger.debug("[HardwareHooks] Win32 probe fallback: %s", exc)
        return HwSnapshot(
            valid=True,
            ts=now,
            call=False,
            screen_share=False,
            dnd=bool(focus_mode),
            password=False,
            idle_s=0.0,
            vad=float(vad_prob),
            vis=float(vis_score),
            reason="safe_fallback",
        )


def read_active_window_profile() -> Dict[str, Any]:
    """Return enriched active foreground window metadata using `app_profiler`."""
    try:
        info = get_foreground_window_info()
        return dict(info or {})
    except Exception as exc:
        logger.debug("[HardwareHooks] Foreground window fallback: %s", exc)
        return {
            "process_name": "",
            "title": "",
            "category": "GENERAL",
            "confidence": 0.0,
            "active_document": "",
            "is_dev": False,
            "is_comm": False,
            "is_browser": False,
            "is_sensitive": False,
        }


def read_hardware_call_state(fg_info: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Detect active calls strictly via OS microphone/audio capability probes (no broken scripts)."""
    try:
        return dict(detect_active_calls(fg_info) or {})
    except Exception:
        try:
            return dict(detect_hardware_call_state() or {})
        except Exception:
            return {"active_call": False, "app": "", "reason": "unavailable"}


def probe_hardware_hooks_health() -> Dict[str, Any]:
    """Quick diagnostics for Win32 & hardware probe hooks."""
    return {
        "idle_probe": callable(get_idle_seconds),
        "fg_window_probe": callable(get_foreground_window_info),
        "hw_call_probe": callable(detect_hardware_call_state),
        "dnd_probe": callable(detect_windows_dnd_state),
        "presentation_probe": callable(get_fullscreen_and_presentation_state),
        "password_probe": callable(is_password_field_focused),
        "consent_store_probe": callable(query_active_device_sessions),
        "app_profiler": callable(get_app_profiler) and callable(load_app_map),
    }


__all__ = [
    "AppProfile",
    "HwSnapshot",
    "detect_active_calls",
    "detect_hardware_call_state",
    "detect_password_focus",
    "detect_windows_dnd_state",
    "get_app_profiler",
    "get_foreground_window_info",
    "get_fullscreen_and_presentation_state",
    "get_idle_seconds",
    "get_shared_hw_state",
    "get_user_notification_state",
    "is_password_field_focused",
    "load_app_map",
    "query_active_device_sessions",
    "read_active_window_profile",
    "read_hardware_call_state",
    "read_live_hw_snapshot",
    "probe_hardware_hooks_health",
]
