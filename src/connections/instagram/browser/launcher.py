"""
connections/instagram/browser/launcher.py
═══════════════════════════════════════════════════════════════════════════════
Browser context launcher supporting user-switchable engines via BROWSER_IG:
- camoufox  : Anti-detect Firefox (Camoufox) with C++-level fingerprint spoofing (Default)
- chrome    : Google Chrome (channel='chrome' with fallback to Chromium)
- chromium  : Bundled Playwright Chromium
- brave     : Brave Browser (detected via PATH or standard Windows paths)
- firefox   : Mozilla Firefox / Playwright Firefox
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

from playwright.sync_api import BrowserContext, Playwright, ViewportSize

from ..config import ig_log, load_unified_config
from ..utils import clear_browser_profile_cache, kill_browser_processes, speak_native


def find_browser_executable(browser_name: str) -> Path | None:
    """Locates the binary executable for a given browser on the host system."""
    b_name = (browser_name or "").strip().lower()

    if b_name == "brave":
        candidates = [
            shutil.which("brave"),
            r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
            r"C:\Program Files (x86)\BraveSoftware\Brave-Browser\Application\brave.exe",
            os.path.expandvars(
                r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe"
            ),
        ]
        for c in candidates:
            if c and os.path.exists(c):
                return Path(c)

    elif b_name == "firefox":
        candidates = [
            shutil.which("firefox"),
            r"C:\Program Files\Mozilla Firefox\firefox.exe",
            r"C:\Program Files (x86)\Mozilla Firefox\firefox.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Mozilla Firefox\firefox.exe"),
        ]
        for c in candidates:
            if c and os.path.exists(c):
                return Path(c)

    elif b_name == "chrome":
        candidates = [
            shutil.which("chrome"),
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            os.path.expandvars(
                r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"
            ),
        ]
        for c in candidates:
            if c and os.path.exists(c):
                return Path(c)

    elif b_name == "edge":
        candidates = [
            shutil.which("msedge"),
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            os.path.expandvars(
                r"%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe"
            ),
        ]
        for c in candidates:
            if c and os.path.exists(c):
                return Path(c)

    return None


def find_any_host_chromium() -> tuple[str, Path] | None:
    """Return `(name, path)` for the first installed Chromium-based browser on the PC."""
    for name in ("chrome", "brave", "edge"):
        exe = find_browser_executable(name)
        if exe is not None:
            return (name, exe)
    return None


def _read_env_file_variable(var_name: str) -> str | None:
    """Reads a variable from the project's .env file first (so live edits take effect), then os.environ."""
    from core.config import ENV_FILE
    from core.config import PROJECT_ROOT as BASE_DIR

    env_candidates = [
        ENV_FILE,
        BASE_DIR / ".env",
        Path.cwd() / ".env",
    ]
    for p in env_candidates:
        if p.exists() and p.is_file():
            try:
                for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    if k.strip() == var_name:
                        cleaned = v.strip().strip("'\"")
                        if cleaned:
                            return cleaned
            except Exception:
                pass

    val = os.environ.get(var_name, "").strip()
    if val:
        return val
    return None


def get_configured_browser_name() -> str:
    """
    Retrieves the user's selected browser from:
    1. BROWSER_IG in os.environ or .env file
    2. 'browser_ig' in insta.json
    3. Default: 'chromium'
    Returns normalized string: 'chromium', 'camoufox', 'chrome', 'brave', or 'firefox'.
    """
    env_choice = (_read_env_file_variable("BROWSER_IG") or "").strip().lower()
    if env_choice:
        return env_choice

    cfg = load_unified_config()
    cfg_choice = str(cfg.get("browser_ig", "")).strip().lower()
    if cfg_choice:
        return cfg_choice

    return "chromium"


def launch_instagram_browser_context(
    playwright: Playwright,
    profile_dir: Path,
    headless: bool = False,
    viewport: ViewportSize | None = None,
    no_viewport: bool = False,
    extra_args: list[str] | None = None,
) -> BrowserContext:
    """
    Launches a persistent browser context honoring the user's BROWSER_IG preference:
    - 'camoufox' : Launches Camoufox anti-detect Firefox persistent context (Default).
    - 'chrome'   : Launches host Google Chrome via channel='chrome' (with Chromium fallback).
    - 'chromium' : Launches bundled Playwright Chromium.
    - 'brave'    : Launches Brave browser using detected executable path.
    - 'firefox'  : Launches Firefox persistent context.
    """
    browser_choice = get_configured_browser_name()
    profile_dir.mkdir(parents=True, exist_ok=True)
    clear_browser_profile_cache(profile_dir, include_http_cache=False)

    args = [
        "--disable-blink-features=AutomationControlled",
        "--start-maximized",
        "--new-window",
    ]
    if extra_args:
        args.extend(extra_args)

    chrome_ua = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
    firefox_ua = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:132.0) Gecko/20100101 Firefox/132.0"
    )

    ig_log(
        f"[Browser Launcher] Selected BROWSER_IG='{browser_choice}' (headless={headless})."
    )

    if browser_choice == "camoufox":
        try:
            from camoufox.sync_api import NewBrowser

            camoufox_kwargs: dict[str, Any] = {
                "headless": headless,
                "persistent_context": True,
                "user_data_dir": str(profile_dir),
                "humanize": True,
                "os": "windows",
            }
            if viewport and isinstance(viewport, dict) and "width" in viewport and "height" in viewport:
                camoufox_kwargs["window"] = (int(viewport["width"]), int(viewport["height"]))

            ig_log("Launching Camoufox anti-detect browser...")
            return NewBrowser(playwright, **camoufox_kwargs)  # type: ignore[return-value]
        except Exception as exc:
            ig_log(f"Camoufox launch failed ({exc}), falling back to Chrome...")

    if browser_choice == "brave":
        brave_exe = find_browser_executable("brave")
        if brave_exe:
            try:
                ig_log(f"Launching Brave browser from: {brave_exe}")
                return playwright.chromium.launch_persistent_context(
                    str(profile_dir),
                    executable_path=str(brave_exe),
                    headless=headless,
                    user_agent=chrome_ua,
                    args=args,
                    no_viewport=no_viewport,
                    viewport=viewport,
                )
            except Exception as exc:
                ig_log(f"Brave launch failed ({exc}), falling back to Chrome...")
        else:
            ig_log(
                "Brave executable not found in standard paths. Falling back to Chrome..."
            )

    elif browser_choice == "firefox":
        ff_exe = find_browser_executable("firefox")
        try:
            ig_log(
                f"Launching Firefox (executable={ff_exe or 'bundled Playwright'})..."
            )
            return playwright.firefox.launch_persistent_context(
                str(profile_dir),
                executable_path=str(ff_exe) if ff_exe else None,
                headless=headless,
                user_agent=firefox_ua,
                no_viewport=no_viewport,
                viewport=viewport,
            )
        except Exception as exc:
            ig_log(f"Firefox launch failed ({exc}), falling back to Chrome...")

    elif browser_choice == "chromium":
        for attempt in range(2):
            try:
                ig_log("Launching bundled Playwright Chromium...")
                return playwright.chromium.launch_persistent_context(
                    str(profile_dir),
                    headless=headless,
                    user_agent=chrome_ua,
                    args=args,
                    no_viewport=no_viewport,
                    viewport=viewport,
                )
            except Exception as exc:
                err_low = str(exc).lower()
                is_missing = (
                    "executable doesn't exist" in err_low
                    or "playwright install" in err_low
                    or "just installed or upgraded" in err_low
                )
                if attempt == 0 and is_missing:
                    import subprocess
                    import sys

                    ig_log("Bundled Playwright Chromium not found. Downloading via `python -m playwright install chromium`...")
                    speak_native("Playwright Chromium is not installed. Downloading it now before opening Instagram.")
                    try:
                        subprocess.run(
                            [sys.executable, "-m", "playwright", "install", "chromium"],
                            stdin=subprocess.DEVNULL,
                            check=True,
                            capture_output=True,
                            text=True,
                            timeout=300,
                        )
                        continue
                    except Exception as dl_exc:
                        host_hit = find_any_host_chromium()
                        if host_hit is not None:
                            host_name, host_exe = host_hit
                            ig_log(f"Playwright Chromium download failed ({dl_exc}); falling back to installed {host_name}: {host_exe}")
                            return playwright.chromium.launch_persistent_context(
                                str(profile_dir),
                                executable_path=str(host_exe),
                                headless=headless,
                                user_agent=chrome_ua,
                                args=args,
                                no_viewport=no_viewport,
                                viewport=viewport,
                            )
                        raise
                if attempt == 0:
                    ig_log(f"Chromium launch error ({exc}). Clearing browser cache and retrying...")
                    speak_native(
                        "Browser cache issue detected while opening Instagram. Clearing cache now and trying again."
                    )
                    kill_browser_processes()
                    clear_browser_profile_cache(profile_dir, include_http_cache=True)
                    continue
                ig_log(f"Chromium launch error: {exc}")
                raise

    # Default / Fallback: Google Chrome (channel='chrome')
    try:
        ig_log("Launching Google Chrome (channel='chrome')...")
        return playwright.chromium.launch_persistent_context(
            str(profile_dir),
            headless=headless,
            channel="chrome",
            user_agent=chrome_ua,
            args=args,
            no_viewport=no_viewport,
            viewport=viewport,
        )
    except Exception as exc:
        ig_log(
            f"Google Chrome channel='chrome' failed ({exc}), falling back to bundled Chromium..."
        )
        return playwright.chromium.launch_persistent_context(
            str(profile_dir),
            headless=headless,
            user_agent=chrome_ua,
            args=args,
            no_viewport=no_viewport,
            viewport=viewport,
        )
