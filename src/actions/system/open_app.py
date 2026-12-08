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

import asyncio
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

from core.config import APP_MAP_EVOLUTION_LOG, APP_MAP_FILE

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

    # 2. Word-boundary variation match (prevents 'edge' matching 'zedge')
    for alias_key, os_map in aliases.items():
        if alias_key == key or (len(alias_key) > 3 and re.search(rf"\b{re.escape(alias_key)}\b", key)):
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


def _find_windows_program_exe(app_name: str) -> Path | None:
    """Shallow-scan standard Windows program directories for an installed executable."""
    clean_low = re.sub(r"\s+", " ", (app_name or "").lower().removesuffix(".exe").strip())
    if not clean_low:
        return None
    # Strip trailing version digits (e.g. 'Arduino IDE 2' -> 'arduino ide') as a secondary needle
    base_low = re.sub(r"\s+\d+(?:\.\d+)*$", "", clean_low).strip()
    needles = [clean_low] if base_low == clean_low else [clean_low, base_low]

    roots = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")),
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")),
    ]
    for root in roots:
        if not root.is_dir():
            continue
        try:
            for folder in root.iterdir():
                if not folder.is_dir():
                    continue
                fname = folder.name.lower()
                if any(n in fname or n.replace(" ", "-") in fname or n.replace(" ", "") in fname.replace(" ", "") for n in needles):
                    for exe in folder.glob("*.exe"):
                        stem = exe.stem.lower()
                        if stem.startswith(("unins", "uninstall", "update", "crash")):
                            continue
                        if any(n in stem or stem in n for n in needles):
                            return exe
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

    # 5. Shallow scan of LocalAppData\Programs and Program Files
    prog_exe = _find_windows_program_exe(clean)
    if prog_exe is not None:
        return ("exe", str(prog_exe))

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
# 4. Android ADB Discovery & app.map Evolution
# ---------------------------------------------------------------------------


def _has_android_alias(app_name: str) -> bool:
    """Return True if `app_name` has an Android package entry in `app.map`."""
    resolved = normalize_app_name(app_name, "Android")
    return "." in resolved and resolved.lower() != (app_name or "").strip().lower()


def _is_phone_adb_online(context: dict[str, Any] | None = None) -> bool:
    """Return True if a personal Android device is online via local ADB."""
    try:
        from connections.phone.daemon import AdbPhoneDaemon

        daemon = AdbPhoneDaemon.get_active_instance()
        if daemon is not None and daemon.active_serial:
            return True
    except Exception:
        pass
    try:
        from tools.registry.toolroute import _has_online_local_adb

        online, _ = _has_online_local_adb(context)
        return bool(online)
    except Exception:
        return False


def _evolve_app_map(app_name: str, os_name: str, target_value: str) -> bool:
    """Persist a newly discovered PC or Android app mapping into `app.map` atomically."""
    global _CACHED_ALIASES, _CACHED_MTIME
    key = re.sub(r"\s+", " ", (app_name or "").strip().lower())
    val = (target_value or "").strip()
    if not key or not val or not os_name or not APP_MAP_FILE.is_file():
        return False

    with _ALIAS_LOCK:
        try:
            raw_text = APP_MAP_FILE.read_text(encoding="utf-8")
            data = json.loads(raw_text)
            aliases = data.setdefault("app_launch_aliases", {})
            entry = aliases.get(key)
            if isinstance(entry, dict) and entry.get(os_name) == val:
                return True
            if not isinstance(entry, dict):
                entry = {}
            entry[os_name] = val
            aliases[key] = entry

            tmp_path = APP_MAP_FILE.with_suffix(".map.tmp")
            tmp_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            os.replace(tmp_path, APP_MAP_FILE)

            _CACHED_ALIASES = aliases
            _CACHED_MTIME = APP_MAP_FILE.stat().st_mtime

            try:
                from datetime import datetime, timezone
                from brain.cognitive.daemon.map_evolution import (
                    _default_evolution_jsonl,
                    _default_evolution_log,
                )

                ts = datetime.now(timezone.utc).isoformat()
                evo_log = _default_evolution_log()
                evo_log.parent.mkdir(parents=True, exist_ok=True)
                with evo_log.open("a", encoding="utf-8") as log_f:
                    log_f.write(
                        f"[{ts}] [OpenApp:{os_name}] Evolved app_launch_aliases['{key}']['{os_name}'] = '{val}'\n"
                    )
                evo_jsonl = _default_evolution_jsonl()
                evo_jsonl.parent.mkdir(parents=True, exist_ok=True)
                with evo_jsonl.open("a", encoding="utf-8") as jf:
                    jf.write(
                        json.dumps(
                            {
                                "timestamp": ts,
                                "source": "open_app",
                                "os": os_name,
                                "alias": key,
                                "target": val,
                                "changes": [f"app_launch_aliases['{key}']['{os_name}'] = '{val}'"],
                            },
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
            except Exception:
                try:
                    APP_MAP_EVOLUTION_LOG.parent.mkdir(parents=True, exist_ok=True)
                    with APP_MAP_EVOLUTION_LOG.open("a", encoding="utf-8") as log_f:
                        log_f.write(f"[{os_name}] Evolved app_launch_aliases['{key}']['{os_name}'] = '{val}'\n")
                except Exception:
                    pass
            logger.info("[OpenApp] Evolved app.map: '%s' -> %s '%s'", key, os_name, val)
            return True
        except Exception as err:
            logger.warning("[OpenApp] Failed evolving app.map for '%s': %s", key, err)
            return False


def _evolve_android_app_map(app_name: str, package_name: str) -> bool:
    """Persist a newly discovered Android package mapping into `app.map` atomically."""
    if "." not in (package_name or ""):
        return False
    return _evolve_app_map(app_name, "Android", package_name)


_ANDROID_MISS_CACHE: dict[str, float] = {}
_ANDROID_MISS_TTL_S = 600.0


def _list_android_packages(*, third_party_only: bool = False) -> list[str]:
    """Return installed Android package IDs via ADB (`pm list packages`)."""
    try:
        from connections.phone.daemon import resolve_adb_binary
        from tools.builtins.phone_adb_tool import _get_first_online_serial, _run_adb_safe

        adb_bin = resolve_adb_binary()
        if not adb_bin:
            return []
        serial = _get_first_online_serial(adb_bin)
        if not serial:
            return []
        pm_args = ("shell", "pm", "list", "packages", "-3") if third_party_only else ("shell", "pm", "list", "packages")
        res = _run_adb_safe(adb_bin, serial, *pm_args)
        if res.returncode != 0:
            return []
        return [
            ln.replace("package:", "").strip()
            for ln in (res.stdout or "").splitlines()
            if ln.strip().startswith("package:")
        ]
    except Exception as err:
        logger.debug("[OpenApp] ADB package listing failed: %s", err)
        return []


def _discover_android_package(app_name: str, pkgs: list[str] | None = None) -> str | None:
    """Stage 1: Fast local string match across installed Android packages (0 API calls)."""
    pkg_list = pkgs if pkgs is not None else _list_android_packages(third_party_only=False)
    if not pkg_list:
        return None

    needle = re.sub(r"[^a-z0-9]", "", (app_name or "").lower())
    if not needle:
        return None

    best_pkg: str | None = None
    best_score = 0
    for pkg in pkg_list:
        low_pkg = pkg.lower()
        tail = re.sub(r"[^a-z0-9]", "", low_pkg.split(".")[-1])
        flat = re.sub(r"[^a-z0-9]", "", low_pkg)
        if tail == needle:
            return pkg
        if needle in tail and best_score < 3:
            best_pkg, best_score = pkg, 3
        elif f".{needle}." in low_pkg and best_score < 2:
            best_pkg, best_score = pkg, 2
        elif needle in flat and best_score < 1:
            best_pkg, best_score = pkg, 1
    return best_pkg


async def _semantic_match_android_package(app_name: str, pkgs: list[str]) -> str | None:
    """Stage 2: One-time LLM semantic match when Stage 1 substring match finds nothing."""
    if not pkgs:
        return None
    try:
        from routers.llm_router import dispatch_llm_completion

        pkg_block = "\n".join(pkgs[:120])
        prompt = (
            f"User wants to open the Android app named: '{app_name}'.\n"
            "Pick the exact matching Android package ID from the installed list below "
            "(for example, 'BookMyShow' -> 'com.bt.bms', 'Threads' -> 'com.instagram.barcelona', "
            "'GPay' -> 'com.google.android.apps.nbu.paisa.user').\n"
            "Reply with ONLY the exact package ID from the list, or NONE if no app in the list matches.\n\n"
            f"Installed packages:\n{pkg_block}"
        )
        resp = await dispatch_llm_completion(
            messages=[{"role": "user", "content": prompt}],
            max_tokens=64,
            temperature=0.0,
        )
        raw = str(getattr(resp, "content", "") or "").strip().splitlines()[0].strip().strip("`'\"")
        if raw in pkgs:
            return raw
    except Exception as err:
        logger.debug("[OpenApp] Stage 2 semantic package match failed: %s", err)
    return None


async def _launch_android(
    app_name: str,
    *,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve and launch an Android app via `app.map` fast-path, Stage 1 ADB match, or Stage 2 AI match + evolution."""
    from tools.builtins.phone_adb_tool import execute_phone_adb

    mapped = normalize_app_name(app_name, "Android")
    evolved = False
    pkg = mapped if "." in mapped else ""

    if not pkg:
        # Stage 1: Fast local ADB string match (0 API calls)
        discovered = await asyncio.to_thread(_discover_android_package, app_name)

        # Stage 2: One-time AI semantic match ONLY if Stage 1 found nothing and not negative-cached
        if not discovered:
            miss_key = (app_name or "").strip().lower()
            now = time.monotonic()
            last_miss = _ANDROID_MISS_CACHE.get(miss_key, 0.0)
            if now - last_miss >= _ANDROID_MISS_TTL_S:
                third_party_pkgs = await asyncio.to_thread(_list_android_packages, third_party_only=True)
                discovered = await _semantic_match_android_package(app_name, third_party_pkgs)
                if not discovered and miss_key:
                    _ANDROID_MISS_CACHE[miss_key] = now

        if not discovered:
            return {
                "status": "error",
                "success": False,
                "target": "phone",
                "app_not_installed": True,
                "error": f"Could not find Android app '{app_name}' on connected phone.",
                "output": f"Could not find '{app_name}' installed on your phone.",
            }
        pkg = discovered
        evolved = True

    res = await execute_phone_adb(
        {"action": "open_app", "arg": pkg, "confirmed": True},
        context=context,
    )
    if res.get("success") and evolved:
        await asyncio.to_thread(_evolve_android_app_map, app_name, pkg)

    out: dict[str, Any] = {
        "status": "success" if res.get("success") else "error",
        "success": bool(res.get("success")),
        "target": "phone",
        "package": pkg,
        "evolved_app_map": bool(res.get("success") and evolved),
        "output": res.get("output") or res.get("error") or "",
    }
    if not out["success"]:
        out["error"] = res.get("error") or res.get("output") or "Phone ADB open_app failed."
    return out


# ---------------------------------------------------------------------------
# 5. Main Unified Action & Tool Entrypoint
# ---------------------------------------------------------------------------

def _parse_open_app_request(
    parameters: dict[str, Any] | str | None = None,
    app_name: str | None = None,
    target: str = "auto",
) -> tuple[str, str]:
    """Normalize app name, target device ('pc' | 'phone' | 'auto'), and conversational cues."""
    if isinstance(parameters, str):
        target_app = parameters.strip()
        target_device = (target or "auto").strip().lower()
    elif isinstance(parameters, dict):
        target_app = str(parameters.get("app_name") or parameters.get("app") or app_name or "").strip()
        target_device = str(parameters.get("target") or target or "auto").strip().lower()
    else:
        target_app = str(app_name or "").strip()
        target_device = str(target or "auto").strip().lower()

    phone_cues = (
        "on my phone", "on the phone", "on phone", "in phone",
        "on android", "in android", "on mobile", "in mobile",
        "on my mobile", "on smartphone",
    )
    for cue in phone_cues:
        if cue in target_app.lower():
            target_device = "phone"
            target_app = re.sub(re.escape(cue), "", target_app, flags=re.IGNORECASE).strip()

    pc_cues = ("on my pc", "on the pc", "on pc", "on computer", "on windows", "on desktop")
    for cue in pc_cues:
        if cue in target_app.lower():
            if target_device == "auto":
                target_device = "pc"
            target_app = re.sub(re.escape(cue), "", target_app, flags=re.IGNORECASE).strip()

    target_app = re.sub(r"^(open|launch|start|run)\s+", "", target_app, flags=re.IGNORECASE).strip()
    return target_app, target_device or "auto"


def _is_windows_app_running(app_name: str) -> bool:
    """Fast check if a Windows process matching `app_name` is currently running."""
    if _SYSTEM != "Windows":
        return False
    token = re.sub(r"[^A-Za-z0-9._-]", "", (app_name or "").replace(" ", ""))
    if not token:
        return False
    try:
        res = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", f"Get-Process | Where-Object {{ $_.ProcessName -like '*{token}*' -or $_.MainWindowTitle -like '*{token}*' }} | Select-Object -First 1 -ExpandProperty ProcessName"],
            capture_output=True,
            text=True,
            timeout=2.0,
            shell=False,
        )
        return bool(res.returncode == 0 and res.stdout.strip())
    except Exception:
        return False


def _launch_pc_sync(target_app: str) -> tuple[bool, str]:
    """Launch a desktop app via `app.map` + native OS discovery + `app.map` evolution."""
    launcher = _OS_LAUNCHERS.get(_SYSTEM)
    if launcher is None:
        return False, f"Unsupported operating system: {_SYSTEM}"

    normalized = normalize_app_name(target_app, _SYSTEM)
    was_mapped = normalized.lower() != target_app.lower()
    logger.info("[OpenApp] Launching PC: '%s' -> '%s' (%s)", target_app, normalized, _SYSTEM)

    try:
        if _SYSTEM == "Windows":
            resolved = _resolve_windows_launch_target(normalized)
            if resolved is None and was_mapped:
                resolved = _resolve_windows_launch_target(target_app)
            if resolved is not None and launcher(resolved[1]):
                if not was_mapped:
                    _evolve_app_map(target_app, _SYSTEM, resolved[1])
                return True, f"Opened {target_app}."
        else:
            if launcher(normalized):
                return True, f"Opened {target_app}."
            if was_mapped and launcher(target_app):
                return True, f"Opened {target_app}."
    except Exception as e:
        logger.debug("[OpenApp] Launcher note: %s", e)

    if _SYSTEM == "Windows":
        pool = None
        try:
            from concurrent.futures import ThreadPoolExecutor
            from tools.mcp.mcp_manager import get_mcp_manager

            mgr = get_mcp_manager()
            pool = ThreadPoolExecutor(max_workers=1)
            fut = pool.submit(mgr.execute_tool_sync, "windows_mcp__App", {"mode": "launch", "name": target_app})
            res = fut.result(timeout=8.0)
            if isinstance(res, dict) and res.get("success"):
                return True, f"Opened {target_app} via Windows-MCP."
        except Exception as fb_err:
            logger.debug("[OpenApp] MCP fallback note: %s", fb_err)
            if _is_windows_app_running(target_app):
                return True, f"Opened {target_app}."
        finally:
            if pool is not None:
                pool.shutdown(wait=False, cancel_futures=True)

    return False, f"Could not confirm that {target_app} launched. It may still be loading, or it might not be installed."


async def open_app_structured(
    args: dict[str, Any] | str | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Unified async entrypoint for launching PC or Android phone applications."""
    target_app, target_device = _parse_open_app_request(args)
    if not target_app:
        return {"status": "error", "success": False, "output": "No application name provided."}

    if target_device in ("", "auto"):
        on_pc = is_app_installed_windows(target_app) if _SYSTEM == "Windows" else True
        on_phone = _is_phone_adb_online(context)
        has_android = _has_android_alias(target_app)
        if on_pc and on_phone and has_android:
            question = f"Do you want me to open {target_app} on your PC or on your Phone?"
            try:
                from brain.cognitive.doubts import DoubtEngine, detect_locale  # pyrefly: ignore[missing-module-attribute]

                ctx = context if isinstance(context, dict) else {}
                utt = str(ctx.get("user_utterance") or "")
                lang = detect_locale(utt) if utt else "en"
                DoubtEngine.get_instance().clarify_any(
                    raw_target=target_app,
                    entity_type="DEVICE",
                    candidates=["PC", "Phone (ADB)"],
                    language=lang,
                )
            except Exception as doubt_exc:
                logger.debug("[OpenApp] DoubtEngine note: %s", doubt_exc)
            return {
                "success": False,
                "needs_clarification": True,
                "spoken_question": question,
                "candidates": ["PC", "Phone (ADB)"],
                "output": question,
            }
        if on_phone and not on_pc:
            target_device = "phone"
        elif not on_pc and not on_phone:
            return {
                "status": "error",
                "success": False,
                "app_not_installed": True,
                "output": f"'{target_app}' is not installed on this PC and no phone (ADB) is connected.",
            }

    is_phone_target = target_device in ("phone", "mobile", "android", "smartphone", "device")
    debounce_key = f"{'phone' if is_phone_target else 'pc'}:{target_app.lower()}"
    now = time.monotonic()
    with _DEBOUNCE_LOCK:
        last_launch = _RECENT_LAUNCHES.get(debounce_key, 0.0)
        if now - last_launch < _DEBOUNCE_WINDOW_SECONDS:
            return {"status": "success", "success": True, "output": f"Opened {target_app}."}

    if is_phone_target:
        res = await _launch_android(target_app, context=context)
        if res.get("success"):
            with _DEBOUNCE_LOCK:
                _RECENT_LAUNCHES[debounce_key] = time.monotonic()
        return res

    success, msg = await asyncio.to_thread(_launch_pc_sync, target_app)
    if success:
        with _DEBOUNCE_LOCK:
            _RECENT_LAUNCHES[debounce_key] = time.monotonic()
        return {"status": "success", "success": True, "output": msg}

    out: dict[str, Any] = {"status": "warning", "success": False, "output": msg}
    if _SYSTEM == "Windows" and not is_app_installed_windows(target_app):
        out["app_not_installed"] = True
    return out


def open_app(
    parameters: dict[str, Any] | str | None = None,
    app_name: str | None = None,
    target: str = "auto",
    **kwargs: Any,
) -> str:
    """Synchronous backwards-compatible wrapper for launching PC or Android phone apps."""
    target_app, target_device = _parse_open_app_request(parameters, app_name=app_name, target=target)
    if not target_app:
        return "No application name provided."

    is_phone_target = target_device in ("phone", "mobile", "android", "smartphone", "device")
    debounce_key = f"{'phone' if is_phone_target else 'pc'}:{target_app.lower()}"
    now = time.monotonic()
    with _DEBOUNCE_LOCK:
        last_launch = _RECENT_LAUNCHES.get(debounce_key, 0.0)
        if now - last_launch < _DEBOUNCE_WINDOW_SECONDS:
            return f"Opened {target_app}."

    if is_phone_target:
        try:
            res = asyncio.run(_launch_android(target_app))
            if res.get("success"):
                with _DEBOUNCE_LOCK:
                    _RECENT_LAUNCHES[debounce_key] = time.monotonic()
            return str(res.get("output") or res.get("error") or "")
        except Exception as exc:
            return f"Error opening phone app '{target_app}': {exc}"

    success, msg = _launch_pc_sync(target_app)
    if success:
        with _DEBOUNCE_LOCK:
            _RECENT_LAUNCHES[debounce_key] = time.monotonic()
    return msg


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

