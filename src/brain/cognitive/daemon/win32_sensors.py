"""
A.Y.U. Cognitive Engine — Low-Level Win32 PC Telemetry Sensors
═══════════════════════════════════════════════════════════════
Ultra-lightweight, zero-GIL Win32 hardware sensor primitives:
  1. Win32 User Activity & Idle Timer (GetLastInputInfo).
  2. Foreground Window & Dynamic Application Profiler (app_profiler.py).
  3. Presentation & Fullscreen Display State (SHQueryUserNotificationState + Monitor Geometry).
  4. Active Meeting / Audio Call Detection (Windows Capability Registry & CoreAudio sessions).
  5. Password / Sensitive Input Detection (Win32 control styles ES_PASSWORD, EM_GETPASSWORDCHAR).

Completely dynamic — zero hardcoded process sets or keyword guessing.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import logging
from typing import Any, Dict, Optional

from .app_profiler import AppProfile, get_app_profiler
from .hardware_probes import (
    detect_hardware_call_state,
    get_fullscreen_and_presentation_state,
    is_password_field_focused,
)

logger = logging.getLogger("AYU.Cognitive.Win32Sensors")

# ─────────────────────────────────────────────────────────────────────────────
# 1. WIN32 STRUCTURES & DLL BINDINGS
# ─────────────────────────────────────────────────────────────────────────────

try:
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    shell32 = ctypes.windll.shell32
except Exception:
    user32 = None
    kernel32 = None
    shell32 = None


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("dwTime", wintypes.DWORD),
    ]


# ─────────────────────────────────────────────────────────────────────────────
# 2. WIN32 SENSOR FUNCTIONS
# ─────────────────────────────────────────────────────────────────────────────

def ensure_default_desktop() -> bool:
    """
    Ensures the calling thread is attached to the interactive user 'default' desktop.
    Critical when running as a background service or under subshell sandboxes where
    threads can default to isolated non-interactive desktops.
    """
    if not user32:
        return False
    try:
        if kernel32:
            hdesk = user32.GetThreadDesktop(kernel32.GetCurrentThreadId())
            if hdesk:
                buf = ctypes.create_unicode_buffer(256)
                if user32.GetUserObjectInformationW(hdesk, 2, buf, 256, None):
                    if buf.value.lower() == "default":
                        return True

        DESKTOP_ALL_ACCESS = 0x01FF
        target_desk = user32.OpenDesktopW("default", 0, False, DESKTOP_ALL_ACCESS)
        if target_desk:
            return bool(user32.SetThreadDesktop(target_desk))
    except Exception as e:
        logger.debug("[Win32Sensors] ensure_default_desktop exception: %s", e)
    return False


def get_idle_seconds() -> float:
    """
    Returns time in seconds since the user's last keyboard stroke or mouse action.
    Uses unsigned 32-bit wrap-safe GetTickCount difference.
    """
    if not user32 or not kernel32:
        return 0.0

    ensure_default_desktop()

    try:
        kernel32.GetTickCount.restype = wintypes.DWORD
        lii = LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
        if user32.GetLastInputInfo(ctypes.byref(lii)):
            curr_ticks = int(kernel32.GetTickCount()) & 0xFFFFFFFF
            last_ticks = int(lii.dwTime) & 0xFFFFFFFF
            diff_ms = (curr_ticks - last_ticks) & 0xFFFFFFFF
            return float(diff_ms) / 1000.0
    except Exception as e:
        logger.debug("[Win32Sensors] GetLastInputInfo error: %s", e)
    return 0.0


def get_foreground_window_info() -> Dict[str, Any]:
    """
    Inspects the currently active foreground window and process.
    Uses DynamicAppProfiler to autodetect application category, vendor metadata,
    and behavior without hardcoded lists.
    """
    if not user32:
        return {
            "hwnd": 0,
            "title": "",
            "process_name": "Desktop",
            "pid": 0,
            "category": "DESKTOP",
            "confidence": 1.0,
            "tags": [],
            "description": "",
            "company": "",
            "is_dev": False,
            "is_browser": False,
            "is_comm": False,
            "is_sensitive": False,
            "active_document": "",
        }

    ensure_default_desktop()

    try:
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return {
                "hwnd": 0,
                "title": "",
                "process_name": "Desktop",
                "pid": 0,
                "category": "DESKTOP",
                "confidence": 1.0,
                "tags": [],
                "description": "",
                "company": "",
                "is_dev": False,
                "is_browser": False,
                "is_comm": False,
                "is_sensitive": False,
            }

        # Window Title
        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        raw_title = buf.value.strip()

        # Window Process & PID
        pid_val = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_val))
        pid = pid_val.value

        process_name = "unknown"
        exe_path = ""
        if pid > 0:
            try:
                import psutil
                proc = psutil.Process(pid)
                process_name = proc.name().lower()
                exe_path = proc.exe()
            except Exception:
                pass

        # Dynamic AI profiling
        profiler = get_app_profiler()
        profile: AppProfile = profiler.profile_window(
            hwnd=int(hwnd),
            pid=pid,
            title=raw_title,
            process_name=process_name,
            exe_path=exe_path,
        )

        res = profile.to_dict()
        res["hwnd"] = int(hwnd)
        res["pid"] = pid
        return res

    except Exception as e:
        logger.debug("[Win32Sensors] Error inspecting foreground window: %s", e)
        return {
            "hwnd": 0,
            "title": "",
            "process_name": "unknown",
            "pid": 0,
            "category": "UNKNOWN",
            "confidence": 0.0,
            "tags": [],
            "description": "",
            "company": "",
            "is_dev": False,
            "is_browser": False,
            "is_comm": False,
            "is_sensitive": False,
        }


def get_user_notification_state(hwnd: int = 0) -> Dict[str, Any]:
    """
    Queries Windows shell state and true monitor geometry for
    Fullscreen / Presentation Mode / Focus Assist.
    """
    if not hwnd and user32:
        try:
            hwnd = user32.GetForegroundWindow()
        except Exception:
            hwnd = 0

    return get_fullscreen_and_presentation_state(hwnd=int(hwnd))


def detect_active_calls(fg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    Autodetects whether an active VoIP, video conference, or voice call is in progress.
    Directly queries Windows CapabilityAccessManager (microphone & webcam)
    and audio streaming sessions. Zero keyword guessing.
    """
    try:
        if fg is None:
            fg = get_foreground_window_info()

        profiler = get_app_profiler()
        profile = profiler.profile_window(
            hwnd=fg.get("hwnd", 0),
            pid=fg.get("pid", 0),
            title=fg.get("title", ""),
            process_name=fg.get("process_name", ""),
            exe_path=fg.get("exe_path", ""),
        )

        return detect_hardware_call_state(fg_profile=profile)
    except Exception as e:
        logger.debug("[Win32Sensors] Call detection error: %s", e)
        return {
            "active_call": False,
            "app": "",
            "reason": "ERROR",
            "device": "",
            "sessions": [],
        }


def detect_password_focus(hwnd: int = 0) -> bool:
    """
    Detects if the user currently has focus in a password or credential entry field.
    Authoritatively checks Win32 control style ES_PASSWORD (0x0020), EM_GETPASSWORDCHAR,
    and OS Credential UI classes.
    """
    try:
        if not hwnd and user32:
            hwnd = user32.GetForegroundWindow()

        fg = get_foreground_window_info()
        profiler = get_app_profiler()
        profile = profiler.profile_window(
            hwnd=int(hwnd),
            pid=fg.get("pid", 0),
            title=fg.get("title", ""),
            process_name=fg.get("process_name", ""),
            exe_path=fg.get("exe_path", ""),
        )

        return is_password_field_focused(hwnd=int(hwnd), fg_profile=profile)
    except Exception as e:
        logger.debug("[Win32Sensors] Password focus error: %s", e)
        return False
