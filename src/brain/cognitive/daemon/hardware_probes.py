"""
A.Y.U. Cognitive Engine — Hardware & OS Telemetry Probes
═══════════════════════════════════════════════════════
Authoritative, zero-guessing hardware sensor probes:
  1. Windows Hardware Capability ConsentStore:
     Directly queries Windows 10/11 real-time capability registers
     (HKCU\\...\\CapabilityAccessManager\\ConsentStore\\microphone and webcam)
     to detect active physical microphone and camera streaming without inspecting titles.
  2. CoreAudio Session Inspector:
     Queries Windows Audio Session API (WASAPI / pycaw) to detect active playback
     and communications audio streams.
  3. UI & Control Style Password Probe:
     Inspects Win32 control styles (ES_PASSWORD = 0x0020), EM_GETPASSWORDCHAR,
     and OS Credential UI classes for definitive password field identification.
  4. True Window & Monitor Geometry Probe:
     Compares window rectangle to monitor display dimensions to detect borderless
     fullscreen, games, and presentation displays.
"""

from __future__ import annotations

import ctypes
import logging
import os
import sys
import winreg
from ctypes import wintypes
from typing import Any

from .app_profiler import AppProfile

logger = logging.getLogger("AYU.Cognitive.HardwareProbes")

try:
    user32 = ctypes.windll.user32
    shell32 = ctypes.windll.shell32
except Exception:
    user32 = None
    shell32 = None


# ─────────────────────────────────────────────────────────────────────────────
# 1. WIN32 STRUCTURES FOR GEOMETRY & GUI THREAD
# ─────────────────────────────────────────────────────────────────────────────

class RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", RECT),
        ("rcWork", RECT),
        ("dwFlags", wintypes.DWORD),
    ]


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hwndActive", wintypes.HWND),
        ("hwndFocus", wintypes.HWND),
        ("hwndCapture", wintypes.HWND),
        ("hwndMenuOwner", wintypes.HWND),
        ("hwndMoveSize", wintypes.HWND),
        ("hwndCaret", wintypes.HWND),
        ("rcCaret", wintypes.RECT),
    ]


# ─────────────────────────────────────────────────────────────────────────────
# 2. CAPABILITY ACCESS MANAGER (MICROPHONE & WEBCAM PROBES)
# ─────────────────────────────────────────────────────────────────────────────

def query_active_device_sessions(capability: str = "microphone") -> list[dict[str, Any]]:
    """
    Queries the Windows 10/11 CapabilityAccessManager ConsentStore registry
    for applications that are actively streaming from the physical device.
    Zero title guessing — this is maintained directly by the Windows OS kernel.
    """
    base_keys = [
        rf"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\{capability}",
        rf"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\{capability}\NonPackaged",
    ]
    active_sessions: list[dict[str, Any]] = []

    for b_path in base_keys:
        is_non_packaged = "NonPackaged" in b_path
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, b_path)
        except OSError:
            continue

        idx = 0
        while True:
            try:
                sub = winreg.EnumKey(key, idx)
                idx += 1
                sk = winreg.OpenKey(key, sub)
                try:
                    start, _ = winreg.QueryValueEx(sk, "LastUsedTimeStart")
                    stop, _ = winreg.QueryValueEx(sk, "LastUsedTimeStop")

                    # In Windows OS: stop == 0 with start > 0 means the session is actively streaming right now
                    # Also, start > stop indicates active acquisition before stop is written.
                    is_streaming = (stop == 0 and start > 0) or (start > stop)
                    if is_streaming:
                        app_name = sub.replace("#", "\\") if is_non_packaged else sub
                        short_name = os.path.basename(app_name) if is_non_packaged else sub
                        active_sessions.append({
                            "capability": capability,
                            "app": short_name,
                            "full_path": app_name,
                            "is_packaged": not is_non_packaged,
                            "start_time": start,
                        })
                except OSError:
                    pass
                finally:
                    winreg.CloseKey(sk)
            except OSError:
                break

        winreg.CloseKey(key)

    return active_sessions


# ─────────────────────────────────────────────────────────────────────────────
# 3. COREAUDIO / WASAPI AUDIO SESSIONS (PLAYBACK & RECORDING)
# ─────────────────────────────────────────────────────────────────────────────

def _is_ayu_self_process(pid: int, name: str = "") -> bool:
    """Return True if `pid` belongs to the current A.Y.U. voice/cognitive host runtime."""
    if not pid:
        return False
    if pid == os.getpid() or pid == os.getppid():
        return True
    try:
        import psutil
        low_name = (name or "").lower()
        if "python" in low_name:
            cmd = " ".join(psutil.Process(pid).cmdline() or []).lower()
            if any(k in cmd for k in ("run_dts.py", "speech_worker.py", "live_mic_tester.py", "brain.cognitive", "run_mgc.py")):
                return True
    except Exception:
        pass
    return False


def query_active_mic_recording_sessions(*, exclude_self: bool = True) -> list[dict[str, Any]]:
    """
    Directly queries Windows CoreAudio (WASAPI) audio recording sessions on the
    physical microphone device. Detects third-party processes actively streaming
    audio input while optionally excluding A.Y.U.'s own voice listener PID.
    """
    active_sessions: list[dict[str, Any]] = []
    try:
        import comtypes
        import psutil
        from pycaw.pycaw import AudioUtilities, IAudioSessionControl2, IAudioSessionManager2

        mic = AudioUtilities.GetMicrophone()
        if not mic:
            return active_sessions

        mgr = mic.Activate(IAudioSessionManager2._iid_, comtypes.CLSCTX_ALL, None)
        session_mgr = mgr.QueryInterface(IAudioSessionManager2)
        enumerator = session_mgr.GetSessionEnumerator()
        count = enumerator.GetCount()

        for i in range(count):
            ctl = enumerator.GetSession(i)
            ctl2 = ctl.QueryInterface(IAudioSessionControl2)
            # State 1 = AudioSessionStateActive
            if ctl2.GetState() == 1:
                pid = int(ctl2.GetProcessId())
                pname = "system"
                if pid > 0:
                    try:
                        pname = psutil.Process(pid).name().lower()
                    except Exception:
                        pname = f"pid_{pid}"
                if exclude_self and _is_ayu_self_process(pid, pname):
                    continue
                active_sessions.append({
                    "name": pname,
                    "pid": pid,
                    "state": 1,
                    "type": "microphone_capture",
                })
    except Exception as e:
        logger.debug("[HardwareProbes] CoreAudio mic recording session query skipped: %s", e)

    return active_sessions


def query_active_audio_sessions() -> list[dict[str, Any]]:
    """
    Queries Windows Core Audio Sessions (WASAPI) via pycaw to identify
    applications currently outputting audio.
    """
    active_sessions: list[dict[str, Any]] = []
    try:
        from pycaw.pycaw import AudioUtilities
        sessions = AudioUtilities.GetAllSessions()
        for s in sessions:
            # State 1 = AudioSessionStateActive
            if s.State == 1 and s.Process:
                proc = s.Process
                active_sessions.append({
                    "name": proc.name().lower(),
                    "pid": proc.pid,
                    "state": s.State,
                })
    except Exception as e:
        logger.debug("[HardwareProbes] pycaw session query skipped: %s", e)

    return active_sessions


# ─────────────────────────────────────────────────────────────────────────────
# 4. ACTIVE CALL & MEETING DETECTION (HARDWARE & INTROSPECTION)
# ─────────────────────────────────────────────────────────────────────────────

WEB_MEETING_PATTERNS = (
    "meet - ",
    "meet: ",
    "google meet",
    "meet.google.com",
    "zoom meeting",
    "zoom workplace",
    "teams meeting",
    "microsoft teams",
    "webex",
    "huddle in ",
    "discord voice",
)


def _filter_non_self_registry_sessions(sessions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Filter out A.Y.U.'s own Python host runtime from ConsentStore hardware sessions."""
    self_names = {os.path.basename(sys.executable).lower()}
    out: list[dict[str, Any]] = []
    for s in sessions:
        app_low = str(s.get("app") or "").lower()
        full_low = str(s.get("full_path") or "").lower()
        if app_low in self_names and not any(c in full_low for c in ("zoom", "teams", "discord", "chrome", "msedge", "whatsapp", "skype", "meet")):
            continue
        out.append(s)
    return out


def detect_hardware_call_state(fg_profile: AppProfile | None = None) -> dict[str, Any]:
    """
    Autodetects active third-party calls and meetings across all environments:
      1. CoreAudio third-party microphone capture stream (excludes A.Y.U.'s own mic listener)
      2. Windows ConsentStore device sessions (UWP / Packaged apps, excluding A.Y.U. host)
      3. Browser conference sessions (Google Meet, Zoom Web, Teams Web, Webex)
      4. Communication app active audio output stream
    """
    # 1. Check third-party microphone recording sessions in CoreAudio (WASAPI)
    core_mic_sessions = query_active_mic_recording_sessions(exclude_self=True)
    if core_mic_sessions:
        first = core_mic_sessions[0]
        return {
            "active_call": True,
            "app": first["name"],
            "reason": f"Active CoreAudio microphone capture stream ({first['name']}, PID: {first['pid']})",
            "device": "microphone_wasapi",
            "sessions": core_mic_sessions,
        }

    # 2. Check third-party microphone streaming in Windows Capability Registry
    reg_mic_sessions = _filter_non_self_registry_sessions(query_active_device_sessions("microphone"))
    if reg_mic_sessions:
        first_reg = reg_mic_sessions[0]
        return {
            "active_call": True,
            "app": first_reg["app"],
            "reason": f"Hardware microphone active streaming ({first_reg['app']})",
            "device": "microphone_registry",
            "sessions": reg_mic_sessions,
        }

    # 3. Check third-party webcam streaming in Windows Capability Registry
    cam_sessions = _filter_non_self_registry_sessions(query_active_device_sessions("webcam"))
    if cam_sessions:
        first_cam = cam_sessions[0]
        return {
            "active_call": True,
            "app": first_cam["app"],
            "reason": f"Hardware webcam active video streaming ({first_cam['app']})",
            "device": "webcam",
            "sessions": cam_sessions,
        }

    # 4. Check Browser / Web Conference Meeting (e.g. Google Meet, Zoom Web, Teams Web)
    if fg_profile:
        title_lower = (fg_profile.title or "").lower()
        is_web_meet = any(p in title_lower for p in WEB_MEETING_PATTERNS)
        if is_web_meet:
            return {
                "active_call": True,
                "app": fg_profile.process_name,
                "reason": f"Active web meeting conference ({fg_profile.title[:45]})",
                "device": "web_conference",
                "sessions": [{"app": fg_profile.process_name, "title": fg_profile.title}],
            }

        # 5. Check if foreground app is a communication app with active audio output
        if fg_profile.is_comm:
            audio_sessions = query_active_audio_sessions()
            fg_p_name = fg_profile.process_name.lower()
            for a in audio_sessions:
                if a["name"] == fg_p_name:
                    return {
                        "active_call": True,
                        "app": fg_profile.process_name,
                        "reason": f"Communication app actively receiving audio stream ({fg_profile.process_name})",
                        "device": "audio_output",
                        "sessions": audio_sessions,
                    }

    return {
        "active_call": False,
        "app": "",
        "reason": "CLEAR",
        "device": "",
        "sessions": [],
    }


# ─────────────────────────────────────────────────────────────────────────────
# 5. PASSWORD & SENSITIVE FIELD OS PROBE
# ─────────────────────────────────────────────────────────────────────────────

def is_password_field_focused(hwnd: int, fg_profile: AppProfile | None = None) -> bool:
    """
    Authoritatively checks if the user has focus on a password field using Win32
    control styles, EM_GETPASSWORDCHAR, and OS Credential UI window classes.
    """
    if not user32 or not hwnd:
        return False

    # 1. Check if application was dynamically classified as sensitive (e.g. password manager)
    if fg_profile and fg_profile.is_sensitive:
        return True

    # 2. Inspect focused control styles via GetGUIThreadInfo
    try:
        pid_val = wintypes.DWORD()
        tid = user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_val))

        gui = GUITHREADINFO()
        gui.cbSize = ctypes.sizeof(GUITHREADINFO)
        if user32.GetGUIThreadInfo(tid, ctypes.byref(gui)) and gui.hwndFocus:
            # Check Win32 control style ES_PASSWORD (0x0020)
            GWL_STYLE = -16
            ES_PASSWORD = 0x0020
            style = user32.GetWindowLongW(gui.hwndFocus, GWL_STYLE)
            if style & ES_PASSWORD:
                return True

            # Send EM_GETPASSWORDCHAR (0x00D2) with timeout
            EM_GETPASSWORDCHAR = 0x00D2
            SMTO_ABORTIFHUNG = 0x0002
            res = wintypes.DWORD()
            if user32.SendMessageTimeoutW(
                gui.hwndFocus, EM_GETPASSWORDCHAR, 0, 0, SMTO_ABORTIFHUNG, 20, ctypes.byref(res)
            ):
                if res.value != 0:
                    return True
    except Exception as e:
        logger.debug("[HardwareProbes] GUIThreadInfo error: %s", e)

    # 3. Check OS Credential Window Class
    try:
        buf = ctypes.create_unicode_buffer(256)
        if user32.GetClassNameW(hwnd, buf, 256):
            cls = buf.value.strip()
            if cls in ("Credential Dialog Xaml Host", "CredentialUIBroker"):
                return True
    except Exception:
        pass

    return False


# ─────────────────────────────────────────────────────────────────────────────
# 6. FULLSCREEN, WINDOWS 11 DND (WNF + CLOUDSTORE) & PRESENTATION GEOMETRY PROBE
# ─────────────────────────────────────────────────────────────────────────────

_WNF_QUIETHOURS_PROFILE_ID = 0x0D83063EA3BF1C75


def detect_windows_dnd_state() -> dict[str, Any]:
    """
    Authoritatively detects Windows 10/11 Do Not Disturb / Focus Assist via:
      1. WNF kernel state `WNF_SHEL_QUIETHOURS_ACTIVE_PROFILE_CHANGED`
         (0 = Off/Unrestricted, 1 = Priority Only, 2 = Alarms Only).
      2. Windows 11 CloudStore `windows.data.donotdisturb.quiethourssettings`.
      3. Global notifications suppression flag `NOC_GLOBAL_SETTING_TOASTS_ENABLED == 0`.
      4. Legacy Shell `SHQueryUserNotificationState == 6` (QUNS_QUIET_TIME).
    """
    # 1. Windows Notification Facility (WNF_SHEL_QUIETHOURS_ACTIVE_PROFILE_CHANGED)
    try:
        ntdll = ctypes.WinDLL("ntdll")
        fn = ntdll.NtQueryWnfStateData
        fn.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.POINTER(wintypes.ULONG),
            ctypes.c_void_p,
            ctypes.POINTER(wintypes.ULONG),
        ]
        fn.restype = ctypes.c_long

        state_name = ctypes.c_uint64(_WNF_QUIETHOURS_PROFILE_ID)
        buf = (ctypes.c_ubyte * 16)()
        sz = wintypes.ULONG(16)
        stamp = wintypes.ULONG(0)
        rc = fn(ctypes.byref(state_name), None, None, ctypes.byref(stamp), buf, ctypes.byref(sz))
        if rc == 0 and sz.value >= 4:
            profile_val = int.from_bytes(bytes(buf[:4]), byteorder="little")
            if profile_val == 1:
                return {"is_dnd": True, "profile": "PRIORITY_ONLY", "source": "wnf_quiethours"}
            if profile_val >= 2:
                return {"is_dnd": True, "profile": "ALARMS_ONLY", "source": "wnf_quiethours"}
            return {"is_dnd": False, "profile": "UNRESTRICTED", "source": "wnf_quiethours"}
    except Exception:
        pass

    # 2. Windows 11 CloudStore DND Registry Fallback
    try:
        cs_root = r"Software\Microsoft\Windows\CurrentVersion\CloudStore\Store\DefaultAccount\Current"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, cs_root) as root_k:
            idx = 0
            while True:
                try:
                    sub = winreg.EnumKey(root_k, idx)
                    idx += 1
                except OSError:
                    break
                if "windows.data.donotdisturb.quiethourssettings" in sub.lower():
                    with winreg.OpenKey(root_k, f"{sub}\\windows.data.donotdisturb.quiethourssettings") as sk:
                        raw, _ = winreg.QueryValueEx(sk, "Data")
                        ascii_view = raw.replace(b"\x00", b"").decode("ascii", errors="ignore").lower()
                        if "priorityonly" in ascii_view:
                            return {"is_dnd": True, "profile": "PRIORITY_ONLY", "source": "cloudstore"}
                        if "alarmsonly" in ascii_view:
                            return {"is_dnd": True, "profile": "ALARMS_ONLY", "source": "cloudstore"}
    except Exception:
        pass

    # 3. Global Toasts Disabled Setting
    try:
        notif_path = r"Software\Microsoft\Windows\CurrentVersion\Notifications\Settings"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, notif_path) as nk:
            val, _ = winreg.QueryValueEx(nk, "NOC_GLOBAL_SETTING_TOASTS_ENABLED")
            if int(val) == 0:
                return {"is_dnd": True, "profile": "TOASTS_DISABLED", "source": "notifications_settings"}
    except OSError:
        pass

    return {"is_dnd": False, "profile": "UNRESTRICTED", "source": "none"}


_DESKTOP_SHELL_CLASSES = frozenset({
    "progman",
    "workerw",
    "shell_traywnd",
    "shell_secondarytraywnd",
})


def _is_desktop_shell_window(hwnd: int) -> bool:
    """Return True if *hwnd* belongs to the Windows Desktop or taskbar shell."""
    if not user32 or not hwnd:
        return False
    try:
        buf = ctypes.create_unicode_buffer(128)
        if user32.GetClassNameW(hwnd, buf, 128):
            return buf.value.strip().lower() in _DESKTOP_SHELL_CLASSES
    except Exception:
        pass
    return False


def get_fullscreen_and_presentation_state(hwnd: int) -> dict[str, Any]:
    """
    Combines Windows shell state (SHQueryUserNotificationState), native Windows 10/11
    Do Not Disturb (WNF + CloudStore), and true monitor geometry calculations.
    """
    raw_state = 5
    is_screen_sharing = False
    is_fullscreen = False
    dnd_info = detect_windows_dnd_state()
    is_dnd = bool(dnd_info["is_dnd"])
    dnd_profile = str(dnd_info["profile"])
    receptive = not is_dnd

    # 1. Official Shell State
    if shell32:
        try:
            state = ctypes.c_int()
            res = shell32.SHQueryUserNotificationState(ctypes.byref(state))
            if res == 0:
                raw_state = state.value
                # Only QUNS_PRESENTATION_MODE (4) signals active presentation/screen-share.
                # QUNS_BUSY (2) and QUNS_RUNNING_D3D_FULL_SCREEN (3) are fullscreen apps/videos, not calls/shares.
                is_screen_sharing = raw_state == 4
                is_fullscreen = raw_state in (2, 3)
                if raw_state == 6:  # QUNS_QUIET_TIME
                    is_dnd = True
                    dnd_profile = "QUIET_TIME"
                if raw_state == 4 or raw_state == 6:
                    receptive = False
        except Exception as e:
            logger.debug("[HardwareProbes] SHQueryUserNotificationState error: %s", e)

    # 2. True Monitor Geometry Check (skip Windows Desktop/taskbar shell classes)
    is_fullscreen_geometry = False
    if user32 and hwnd and not _is_desktop_shell_window(hwnd):
        try:
            rect = RECT()
            if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                # MONITOR_DEFAULTTONEAREST = 2
                hmon = user32.MonitorFromWindow(hwnd, 2)
                if hmon:
                    mi = MONITORINFO()
                    mi.cbSize = ctypes.sizeof(MONITORINFO)
                    if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                        # If window rect covers or exceeds the physical monitor rect
                        covers_x = (rect.left <= mi.rcMonitor.left) and (rect.right >= mi.rcMonitor.right)
                        covers_y = (rect.top <= mi.rcMonitor.top) and (rect.bottom >= mi.rcMonitor.bottom)
                        if covers_x and covers_y:
                            # Verify if title bar (WS_CAPTION) is stripped
                            GWL_STYLE = -16
                            WS_CAPTION = 0x00C00000
                            style = user32.GetWindowLongW(hwnd, GWL_STYLE)
                            if not (style & WS_CAPTION):
                                is_fullscreen_geometry = True
                                is_fullscreen = True
        except Exception as e:
            logger.debug("[HardwareProbes] Geometry check error: %s", e)

    return {
        "raw_state": raw_state,
        "is_screen_sharing": is_screen_sharing,
        "is_fullscreen": is_fullscreen,
        "is_dnd": is_dnd,
        "dnd_profile": dnd_profile,
        "receptive": receptive,
        "is_fullscreen_geometry": is_fullscreen_geometry,
    }

