"""
src/actions/system/open_app.py
═══════════════════════════════════════════════════════════════════════════════
AYU Application Launcher & Process Dispatcher.

Opens applications locally across Windows, macOS, and Linux, with smart mobile
fallback. Driven entirely by the dynamic cognitive taxonomy in:
  src/brain/cognitive/daemon/app.map (app_launch_aliases)
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import json
import logging
import os
import platform
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from core.config import APP_MAP_FILE

logger = logging.getLogger("AYU.Actions.System.OpenApp")

_SYSTEM = platform.system()

_CACHED_ALIASES: dict[str, dict[str, str]] | None = None
_CACHED_MTIME: float = 0.0
_ALIAS_LOCK = threading.Lock()

# Idempotency / Debounce cache to prevent duplicate multi-trigger process spawning
_DEBOUNCE_WINDOW_SECONDS: float = 4.0
_RECENT_LAUNCHES: dict[str, float] = {}
_DEBOUNCE_LOCK = threading.Lock()

# Fallback minimal dictionary in case app.map is inaccessible
_DEFAULT_FALLBACK_ALIASES: dict[str, dict[str, str]] = {
    "chrome": {"Windows": "chrome", "Darwin": "Google Chrome", "Linux": "google-chrome"},
    "vscode": {"Windows": "code", "Darwin": "Visual Studio Code", "Linux": "code"},
    "code": {"Windows": "code", "Darwin": "Visual Studio Code", "Linux": "code"},
    "terminal": {"Windows": "wt", "Darwin": "Terminal", "Linux": "x-terminal-emulator"},
    "notepad": {"Windows": "notepad.exe", "Darwin": "TextEdit", "Linux": "gedit"},
    "explorer": {"Windows": "explorer.exe", "Darwin": "Finder", "Linux": "nautilus"},
    "settings": {"Windows": "ms-settings:", "Darwin": "System Preferences", "Linux": "gnome-control-center"},
    "whatsapp": {"Windows": "WhatsApp", "Darwin": "WhatsApp", "Linux": "whatsapp"},
}


# ---------------------------------------------------------------------------
# 1. Dynamic app.map Alias Loader
# ---------------------------------------------------------------------------

def get_app_map_path() -> Path:
    """Return the canonical path to app.map."""
    return APP_MAP_FILE


def load_launch_aliases(reload: bool = False) -> dict[str, dict[str, str]]:
    """
    Load and hot-reload application launch aliases from app.map.
    Auto-detects disk modifications via mtime.
    """
    global _CACHED_ALIASES, _CACHED_MTIME

    with _ALIAS_LOCK:
        try:
            if APP_MAP_FILE.is_file():
                mtime = APP_MAP_FILE.stat().st_mtime
                if not reload and _CACHED_ALIASES is not None and mtime == _CACHED_MTIME:
                    return _CACHED_ALIASES

                raw_text = APP_MAP_FILE.read_text(encoding="utf-8").strip()
                if raw_text:
                    clean_lines = [
                        line for line in raw_text.splitlines()
                        if not line.strip().startswith(("//", "#"))
                    ]
                    data = json.loads("\n".join(clean_lines))
                    aliases = data.get("app_launch_aliases", {})
                    if isinstance(aliases, dict) and aliases:
                        _CACHED_ALIASES = aliases
                        _CACHED_MTIME = mtime
                        return aliases
        except Exception as err:
            logger.warning("[OpenApp] Failed loading aliases from %s: %s", APP_MAP_FILE, err)

        if _CACHED_ALIASES is None:
            _CACHED_ALIASES = _DEFAULT_FALLBACK_ALIASES
        return _CACHED_ALIASES


def normalize_app_name(raw: str, system: str | None = None) -> str:
    """
    Normalize human or conversational app names (e.g. 'google chrome', 'terminal')
    to the target OS executable/command using app.map.
    """
    sys_name = system or _SYSTEM
    aliases = load_launch_aliases()
    key = raw.lower().strip()

    # 1. Exact match
    if key in aliases:
        return aliases[key].get(sys_name, raw)

    # 2. Key variation match
    for alias_key, os_map in aliases.items():
        if alias_key == key or (len(alias_key) > 3 and alias_key in key):
            return os_map.get(sys_name, raw)

    # 3. Partial fallback
    for alias_key, os_map in aliases.items():
        if key in alias_key:
            return os_map.get(sys_name, raw)

    return raw


# ---------------------------------------------------------------------------
# 2. OS-Specific Native Launchers
# ---------------------------------------------------------------------------

_START_APPS_CACHE: tuple[float, list[tuple[str, str]]] | None = None
_START_APPS_LOCK = threading.Lock()


def _get_windows_start_apps() -> list[tuple[str, str]]:
    """Return cached `(Name, AppID)` pairs from `Get-StartApps` (Win32 + UWP Store apps)."""
    import json

    global _START_APPS_CACHE
    now = time.monotonic()
    with _START_APPS_LOCK:
        if _START_APPS_CACHE is not None and (now - _START_APPS_CACHE[0]) < 120.0:
            return _START_APPS_CACHE[1]
    apps: list[tuple[str, str]] = []
    try:
        res = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", "Get-StartApps | ConvertTo-Json -Compress"],
            capture_output=True,
            text=True,
            timeout=5.0,
            shell=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            data = json.loads(res.stdout)
            if isinstance(data, dict):
                data = [data]
            if isinstance(data, list):
                for item in data:
                    if isinstance(item, dict):
                        n = str(item.get("Name") or "").strip()
                        aid = str(item.get("AppID") or "").strip()
                        if n and aid:
                            apps.append((n, aid))
    except Exception as exc:
        logger.debug("[OpenApp] Get-StartApps query failed: %s", exc)
    with _START_APPS_LOCK:
        _START_APPS_CACHE = (now, apps)
    return apps


def _find_start_menu_shortcut(app_name: str) -> Path | None:
    target_low = app_name.lower().removesuffix(".exe").strip()
    roots = [
        Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
        Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
    ]
    for root in roots:
        if not root.is_dir():
            continue
        try:
            for lnk in root.rglob("*.lnk"):
                if lnk.stem.lower() == target_low:
                    return lnk
            for lnk in root.rglob("*.lnk"):
                if target_low and target_low in lnk.stem.lower():
                    return lnk
        except Exception:
            continue
    return None


def _resolve_windows_launch_target(app_name: str) -> tuple[str, str] | None:
    """Resolve a Windows app name to a verified launch target `(kind, value)` or `None`."""
    clean = (app_name or "").strip()
    if not clean:
        return None

    # 1. Explicit existing path or Windows URI scheme (e.g. ms-settings:)
    is_uri = ":" in clean and clean[1:2] != ":" and " " not in clean.split(":", 1)[0]
    if is_uri or Path(clean).exists():
        return ("startfile", clean)

    # 2. Verified PATH executable
    exe = shutil.which(clean) or shutil.which(clean.removesuffix(".exe"))
    if exe:
        return ("exe", exe)

    # 3. Start Menu `.lnk` shortcut
    lnk = _find_start_menu_shortcut(clean)
    if lnk is not None:
        return ("startfile", str(lnk))

    # 4. Microsoft Store / UWP & StartApps (`shell:AppsFolder\<AppID>`)
    clean_low = clean.lower().removesuffix(".exe").strip()
    start_apps = _get_windows_start_apps()
    for name, aid in start_apps:
        if name.lower() == clean_low:
            return ("uwp", aid)
    for name, aid in start_apps:
        if clean_low and clean_low in name.lower():
            return ("uwp", aid)

    return None


def is_app_installed_windows(app_name: str) -> bool:
    """Return True if `app_name` resolves to an installed Windows app/executable/shortcut."""
    if _SYSTEM != "Windows":
        return True
    return _resolve_windows_launch_target(app_name) is not None


def _launch_windows(app_name: str) -> bool:
    """
    Launch verified Windows applications (PATH executable, explicit file/URI,
    Start Menu `.lnk`, or Store/UWP `shell:AppsFolder\\<AppID>`) without
    spawning blind `cmd /c start` error dialogs.
    """
    resolved = _resolve_windows_launch_target(app_name)
    if resolved is None:
        return False

    kind, target = resolved
    if kind == "startfile":
        try:
            os.startfile(target)
            return True
        except Exception as e:
            logger.debug("[OpenApp] startfile launch failed: %s", e)
            return False

    if kind == "exe":
        try:
            creationflags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
            subprocess.Popen([target], creationflags=creationflags)
            return True
        except Exception as e:
            logger.debug("[OpenApp] Direct executable launch failed: %s", e)
            return False

    if kind == "uwp":
        try:
            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{target}"])
            return True
        except Exception as e:
            logger.debug("[OpenApp] AppsFolder launch failed: %s", e)
            return False

    return False


def _launch_macos(app_name: str) -> bool:
    """Launch application on macOS via 'open' or Spotlight."""
    try:
        res = subprocess.run(["open", "-a", app_name], capture_output=True, timeout=8)
        if res.returncode == 0:
            return True
    except Exception:
        pass

    try:
        res = subprocess.run(["open", "-a", f"{app_name}.app"], capture_output=True, timeout=8)
        if res.returncode == 0:
            return True
    except Exception:
        pass

    binary = shutil.which(app_name) or shutil.which(app_name.lower())
    if binary:
        try:
            subprocess.Popen([binary], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        except Exception:
            pass

    return False


_LINUX_TERMINAL_FALLBACKS = [
    "x-terminal-emulator", "gnome-terminal", "konsole", "xfce4-terminal",
    "xterm", "lxterminal", "mate-terminal", "tilix", "alacritty", "kitty",
]


def _launch_linux(app_name: str) -> bool:
    """Launch application on Linux via terminal emulators, xdg-open, or gtk-launch."""
    if app_name in ("x-terminal-emulator", "gnome-terminal", "terminal"):
        for term in _LINUX_TERMINAL_FALLBACKS:
            if shutil.which(term):
                try:
                    subprocess.Popen([term], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    return True
                except Exception:
                    continue

    binary = (
        shutil.which(app_name)
        or shutil.which(app_name.lower())
        or shutil.which(app_name.lower().replace(" ", "-"))
        or shutil.which(app_name.lower().replace(" ", "_"))
    )
    if binary:
        try:
            subprocess.Popen([binary], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        except Exception:
            pass

    try:
        subprocess.run(["xdg-open", app_name], capture_output=True, timeout=5)
        return True
    except Exception:
        pass

    return False


_OS_LAUNCHERS: dict[str, Callable[[str], bool]] = {
    "Windows": _launch_windows,
    "Darwin": _launch_macos,
    "Linux": _launch_linux,
}


# ---------------------------------------------------------------------------
# 3. Process Verification
# ---------------------------------------------------------------------------

def verify_app_running(app_name: str) -> tuple[bool, str]:
    """
    Verify if the requested application is running in the OS process table.
    """
    clean_name = app_name.lower().removesuffix(".exe")
    try:
        import psutil
        for proc in psutil.process_iter(["name", "exe"]):
            try:
                pname = (proc.info.get("name") or "").lower()
                if clean_name in pname:
                    return True, f"Process '{pname}' is active."
            except Exception:
                continue
    except Exception:
        # Fallback to Windows tasklist command
        if _SYSTEM == "Windows":
            try:
                out = subprocess.check_output("tasklist /NH", shell=True, text=True)
                if clean_name in out.lower():
                    return True, f"Process containing '{clean_name}' found in tasklist."
            except Exception:
                pass

    return False, f"Process for '{app_name}' not detected."


# ---------------------------------------------------------------------------
# 4. Main Action & Tool Entrypoint
# ---------------------------------------------------------------------------

def open_app(
    parameters: dict[str, Any] | str | None = None,
    app_name: str | None = None,
    target: str = "auto",
    **kwargs: Any,
) -> str:
    """
    Open any application on the local computer or connected Android mobile device.
    
    Supports both direct call:
        open_app("chrome")
        open_app(app_name="vscode")
    and AI tool dictionary call:
        open_app({"app_name": "notepad", "target": "pc"})
    """
    # Parse parameters
    if isinstance(parameters, str):
        target_app = parameters.strip()
        target_device = target
    elif isinstance(parameters, dict):
        target_app = str(parameters.get("app_name") or app_name or "").strip()
        target_device = str(parameters.get("target") or target).strip().lower()
    else:
        target_app = str(app_name or "").strip()
        target_device = str(target or "auto").strip().lower()

    if not target_app:
        return "No application name provided."

    # Resolve Target (PC vs Phone cues)
    is_phone_target = target_device in ("phone", "mobile", "android", "smartphone", "device")
    phone_cues = [
        "on my phone", "on the phone", "on phone", "in phone",
        "on android", "in android", "on mobile", "in mobile",
        "on my mobile", "on smartphone",
    ]
    for cue in phone_cues:
        if cue in target_app.lower():
            is_phone_target = True
            target_app = re.sub(re.escape(cue), "", target_app, flags=re.IGNORECASE).strip()

    pc_cues = ["on my pc", "on the pc", "on pc", "on computer", "on windows", "on desktop"]
    for cue in pc_cues:
        if cue in target_app.lower():
            if target_device == "auto":
                is_phone_target = False
            target_app = re.sub(re.escape(cue), "", target_app, flags=re.IGNORECASE).strip()

    # Strip conversational verbs (e.g. 'open chrome' -> 'chrome')
    target_app = re.sub(r"^(open|launch|start|run)\s+", "", target_app, flags=re.IGNORECASE).strip()

    # Debounce / Idempotency Guard: prevent duplicate multi-trigger process spawning within 4 seconds
    debounce_key = f"{'phone' if is_phone_target else 'pc'}:{target_app.lower()}"
    now = time.monotonic()
    with _DEBOUNCE_LOCK:
        last_launch = _RECENT_LAUNCHES.get(debounce_key, 0.0)
        if now - last_launch < _DEBOUNCE_WINDOW_SECONDS:
            logger.info(
                "[OpenApp] Debouncing duplicate launch for '%s' (%.2fs since last call). Returning immediate confirmation.",
                target_app,
                now - last_launch,
            )
            return f"Opened {target_app}."

    # Handle Phone Launch
    if is_phone_target:
        try:
            from actions import mobile_controller  # type: ignore[import-not-found]
            res = mobile_controller.launch_app_on_phone(target_app)
            with _DEBOUNCE_LOCK:
                _RECENT_LAUNCHES[debounce_key] = time.monotonic()
            return res
        except Exception:
            try:
                from tools.actions import mobile_controller  # type: ignore[import-not-found]
                res = mobile_controller.launch_app_on_phone(target_app)
                with _DEBOUNCE_LOCK:
                    _RECENT_LAUNCHES[debounce_key] = time.monotonic()
                return res
            except Exception as e:
                return f"Phone launch requested for '{target_app}', but mobile controller is not configured: {e}"

    launcher = _OS_LAUNCHERS.get(_SYSTEM)
    if launcher is None:
        return f"Unsupported operating system: {_SYSTEM}"

    # Normalize via app.map
    normalized = normalize_app_name(target_app, _SYSTEM)
    logger.info("[OpenApp] Launching: '%s' -> '%s' (%s)", target_app, normalized, _SYSTEM)

    # 1. Primary: Fast Native OS Launcher
    try:
        if launcher(normalized):
            with _DEBOUNCE_LOCK:
                _RECENT_LAUNCHES[debounce_key] = time.monotonic()
            return f"Opened {target_app}."
        if normalized.lower() != target_app.lower():
            if launcher(target_app):
                with _DEBOUNCE_LOCK:
                    _RECENT_LAUNCHES[debounce_key] = time.monotonic()
                return f"Opened {target_app}."
    except Exception as e:
        logger.debug("[OpenApp] Launcher note: %s", e)

    # 2. Fallback: Windows-MCP App Tool (on Windows)
    if _SYSTEM == "Windows":
        try:
            from tools.mcp.mcp_manager import get_mcp_manager
            mgr = get_mcp_manager()
            res = mgr.execute_tool_sync("windows_mcp__App", {"mode": "launch", "name": target_app})
            if isinstance(res, dict) and res.get("success"):
                with _DEBOUNCE_LOCK:
                    _RECENT_LAUNCHES[debounce_key] = time.monotonic()
                return f"Opened {target_app} via Windows-MCP."
        except Exception as fb_err:
            logger.debug("[OpenApp] MCP fallback note: %s", fb_err)

    return f"Could not confirm that {target_app} launched. It may still be loading, or it might not be installed."


# ── AI Tool Declaration Schema ──────────────────────────────────────────────
TOOL = {
    "name": "open_app",
    "description": (
        "Opens, launches, or switches to any desktop application on the computer or mobile app on connected Android phone "
        "(e.g. 'Brave', 'Chrome', 'Spotify', 'Settings', 'VS Code'). "
        "Call once per user launch request."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "app_name": {
                "type": "STRING",
                "description": "Exact name of the application (e.g. 'WhatsApp', 'Chrome', 'Spotify', 'Settings', 'VS Code')",
            },
            "target": {
                "type": "STRING",
                "enum": ["pc", "phone", "auto"],
                "description": "Target device environment: 'pc' (desktop computer) or 'phone' (connected smartphone). Defaults to 'auto'.",
            },
        },
        "required": ["app_name"],
    },
    "handler": open_app,
}

