"""
Danger-Restricted Android ADB Voice/Agent Tool (`phone_adb`).
═════════════════════════════════════════════════════════════
Provides 3-tier gated ADB access for AYU:
  - Tier 1 (Read-Only): status, battery, notifications, foreground_app,
    screen_state, list_packages, screenshot.
  - Tier 2 (Mutating — Requires Confirmation): open_app, media_play_pause,
    media_next, volume_up, volume_down, ring_phone, tap, input_text, toggle_dnd.
  - Tier 3 (Hard-Blocked): Any destructive, root, wipe, uninstall, settings
    tampering, `/data/data` pull, or shell-injection attempt is rejected
    before ADB is ever invoked.
"""

from __future__ import annotations

import logging
import re
import subprocess
from pathlib import Path
from typing import Any

from brain.cognitive.sensory.adb_phone_daemon import (
    parse_dumpsys_notifications,
    resolve_adb_binary,
)
from tools.registry import registry

logger = logging.getLogger("AYU.Tools.PhoneADB")

_TIER1_ACTIONS: frozenset[str] = frozenset({
    "status",
    "battery",
    "notifications",
    "foreground_app",
    "screen_state",
    "list_packages",
    "screenshot",
})

_TIER2_ACTIONS: frozenset[str] = frozenset({
    "open_app",
    "media_play_pause",
    "media_next",
    "volume_up",
    "volume_down",
    "ring_phone",
    "tap",
    "input_text",
    "toggle_dnd",
})

_SHELL_META_RE = re.compile(r"[;&|`$<>]|(?:\$\()")
_DANGEROUS_TOKENS_RE = re.compile(
    r"(?i)(?:\b(?:rm|mkfs|dd|fastboot|reboot|wipe|uninstall|su|magisk|resetprop|recovery|bootloader)\b"
    r"|pm\s+(?:clear|disable|uninstall)"
    r"|settings\s+put\s+(?:global|secure)"
    r"|/data/data)"
)
_SAFE_PKG_RE = re.compile(r"^[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+$")


def _validate_safe_arg(val: str) -> str | None:
    """Return error string if argument contains shell metacharacters or dangerous tokens."""
    if not val:
        return None
    if _SHELL_META_RE.search(val):
        return "Blocked: shell metacharacters are forbidden in phone_adb arguments."
    if _DANGEROUS_TOKENS_RE.search(val):
        return "Blocked: destructive or privileged Android command is strictly forbidden."
    return None


def _get_first_online_serial(adb_bin: str) -> str | None:
    try:
        res = subprocess.run([adb_bin, "devices", "-l"], capture_output=True, text=True, timeout=4.0, shell=False)
        if res.returncode != 0:
            return None
        for line in res.stdout.splitlines()[1:]:
            parts = line.strip().split()
            if len(parts) >= 2 and parts[1] == "device":
                return parts[0]
    except Exception:
        return None
    return None


def _run_adb_safe(adb_bin: str, serial: str, *args: str, timeout: float = 8.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [adb_bin, "-s", serial, *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        shell=False,
    )


async def execute_phone_adb(
    args: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute a 3-tier gated Android ADB command."""
    action = str(args.get("action") or "status").strip().lower()
    raw_arg = str(args.get("arg") or "").strip()

    # Check Tier 3 hard blocks across both action and arg before anything else
    for field_val in (action, raw_arg):
        err = _validate_safe_arg(field_val)
        if err:
            logger.warning("[PhoneADB] %s (action=%r, arg=%r)", err, action, raw_arg[:60])
            return {"success": False, "blocked": True, "error": err}

    if action not in _TIER1_ACTIONS and action not in _TIER2_ACTIONS:
        return {
            "success": False,
            "blocked": True,
            "error": (
                f"Blocked unknown/disallowed action '{action}'. "
                f"Allowed Tier-1: {sorted(_TIER1_ACTIONS)}; Tier-2: {sorted(_TIER2_ACTIONS)}."
            ),
        }

    # Tier 2 requires explicit confirmation (either args.confirmed=True or UI/context confirm_fn)
    if action in _TIER2_ACTIONS:
        confirmed = bool(args.get("confirmed", False))
        if not confirmed and isinstance(context, dict):
            confirm_fn = context.get("confirm_fn")
            if callable(confirm_fn):
                try:
                    confirmed = bool(confirm_fn("phone_adb", {"action": action, "arg": raw_arg}, f"Run phone action '{action}'"))
                except Exception:
                    confirmed = False
        if not confirmed:
            return {
                "success": False,
                "needs_confirmation": True,
                "action": action,
                "arg": raw_arg,
                "error": f"Action '{action}' mutates phone state and requires explicit user confirmation (confirmed=true).",
            }

    adb_bin = resolve_adb_binary()
    if not adb_bin:
        return {"success": False, "error": "adb binary not found on system."}

    serial = str(args.get("serial") or "").strip() or _get_first_online_serial(adb_bin)
    if not serial:
        return {"success": False, "connected": False, "error": "No Android phone currently connected via ADB."}

    if action == "status":
        return {"success": True, "connected": True, "serial": serial, "output": f"Phone connected via ADB ({serial})."}

    if action == "battery":
        res = _run_adb_safe(adb_bin, serial, "shell", "dumpsys", "battery")
        return {"success": res.returncode == 0, "serial": serial, "output": res.stdout.strip()[:1200]}

    if action == "notifications":
        res = _run_adb_safe(adb_bin, serial, "shell", "dumpsys", "notification", "--noredact")
        if res.returncode != 0:
            return {"success": False, "error": res.stderr.strip() or "Failed reading notifications."}
        parsed = parse_dumpsys_notifications(res.stdout)
        items = [{"pkg": pkg, "title": title, "text": body} for pkg, title, body in parsed.values()]
        return {"success": True, "count": len(items), "notifications": items[:20]}

    if action == "foreground_app":
        res = _run_adb_safe(adb_bin, serial, "shell", "dumpsys", "window", "displays")
        m = re.search(r"mCurrentFocus=Window\{[^\}]+\s+([^\s/]+)", res.stdout or "")
        return {"success": res.returncode == 0, "foreground_pkg": m.group(1) if m else "unknown"}

    if action == "screen_state":
        res = _run_adb_safe(adb_bin, serial, "shell", "dumpsys", "power")
        awake = "mWakefulness=Awake" in (res.stdout or "")
        return {"success": res.returncode == 0, "awake": awake}

    if action == "list_packages":
        res = _run_adb_safe(adb_bin, serial, "shell", "pm", "list", "packages", "-3")
        pkgs = [ln.replace("package:", "").strip() for ln in (res.stdout or "").splitlines() if ln.strip()]
        return {"success": res.returncode == 0, "count": len(pkgs), "packages": pkgs[:100]}

    if action == "screenshot":
        out_dir = Path(".logs/tmp")
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = (out_dir / "phone_screen.png").resolve()
        res = subprocess.run([adb_bin, "-s", serial, "exec-out", "screencap", "-p"], capture_output=True, timeout=10.0, shell=False)
        if res.returncode != 0 or not res.stdout:
            return {"success": False, "error": "Failed capturing phone screenshot."}
        out_path.write_bytes(res.stdout)
        return {"success": True, "path": str(out_path), "bytes": len(res.stdout)}

    # Tier 2 mutating actions
    if action == "open_app":
        if not _SAFE_PKG_RE.match(raw_arg):
            return {"success": False, "error": "Provide a valid Android package name (e.g. 'com.whatsapp')."}
        res = _run_adb_safe(adb_bin, serial, "shell", "monkey", "-p", raw_arg, "-c", "android.intent.category.LAUNCHER", "1")
        return {"success": res.returncode == 0, "output": f"Launched {raw_arg}." if res.returncode == 0 else res.stderr.strip()}

    if action == "media_play_pause":
        res = _run_adb_safe(adb_bin, serial, "shell", "input", "keyevent", "85")
        return {"success": res.returncode == 0, "output": "Toggled media play/pause."}

    if action == "media_next":
        res = _run_adb_safe(adb_bin, serial, "shell", "input", "keyevent", "87")
        return {"success": res.returncode == 0, "output": "Skipped to next track."}

    if action == "volume_up":
        res = _run_adb_safe(adb_bin, serial, "shell", "input", "keyevent", "24")
        return {"success": res.returncode == 0, "output": "Increased phone volume."}

    if action == "volume_down":
        res = _run_adb_safe(adb_bin, serial, "shell", "input", "keyevent", "25")
        return {"success": res.returncode == 0, "output": "Decreased phone volume."}

    if action == "ring_phone":
        res = _run_adb_safe(adb_bin, serial, "shell", "cmd", "media_session", "volume", "--stream", "2", "--set", "15")
        _run_adb_safe(adb_bin, serial, "shell", "input", "keyevent", "24")
        return {"success": res.returncode == 0, "output": "Triggered ring/volume alert on phone."}

    if action == "tap":
        coords = raw_arg.replace(",", " ").split()
        if len(coords) != 2 or not all(c.isdigit() for c in coords):
            return {"success": False, "error": "Provide 'x,y' integer coordinates for tap."}
        res = _run_adb_safe(adb_bin, serial, "shell", "input", "tap", coords[0], coords[1])
        return {"success": res.returncode == 0, "output": f"Tapped ({coords[0]}, {coords[1]})."}

    if action == "input_text":
        if not raw_arg or len(raw_arg) > 300:
            return {"success": False, "error": "Provide text (1-300 chars) for input_text."}
        safe_txt = raw_arg.replace(" ", "%s")
        res = _run_adb_safe(adb_bin, serial, "shell", "input", "text", safe_txt)
        return {"success": res.returncode == 0, "output": "Entered text on phone."}

    if action == "toggle_dnd":
        mode = "priority" if raw_arg.lower() in ("on", "1", "true", "priority") else "off"
        res = _run_adb_safe(adb_bin, serial, "shell", "cmd", "notification", "set_dnd", mode)
        return {"success": res.returncode == 0, "output": f"Set phone DND to '{mode}'."}

    return {"success": False, "error": f"Unhandled action '{action}'."}


_PHONE_ADB_SCHEMA: dict[str, Any] = {
    "name": "phone_adb",
    "description": (
        "Inspect or safely control the user's connected Android phone over ADB. "
        "Tier-1 read-only actions ('status', 'battery', 'notifications', 'foreground_app', "
        "'screen_state', 'list_packages', 'screenshot') run immediately. "
        "Tier-2 mutating actions ('open_app', 'media_play_pause', 'media_next', 'volume_up', "
        "'volume_down', 'ring_phone', 'tap', 'input_text', 'toggle_dnd') require confirmed=true "
        "after user confirmation. Destructive/root/wipe commands are strictly blocked."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": sorted(_TIER1_ACTIONS | _TIER2_ACTIONS),
                "description": "Allowlisted phone ADB action to perform.",
            },
            "arg": {
                "type": "string",
                "description": "Optional parameter (e.g. package name for open_app, 'x,y' for tap, text for input_text, 'on'/'off' for toggle_dnd).",
            },
            "confirmed": {
                "type": "boolean",
                "description": "Must be true for Tier-2 mutating actions after user confirms.",
            },
            "serial": {
                "type": "string",
                "description": "Optional ADB device serial.",
            },
        },
        "required": ["action"],
    },
    "behavior": "NON_BLOCKING",
    "scope": "voice",
    "tier": "primary_native",
    "mcp_mirror": None,
}

registry.register(
    "phone_adb",
    schema=_PHONE_ADB_SCHEMA,
    handler=execute_phone_adb,
    scope="voice",
    toolset="phone",
    source="voice",
)

__all__ = ["execute_phone_adb"]

