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

import asyncio
import logging
import re
import subprocess
from pathlib import Path
from typing import Any

from connections.phone.daemon import (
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
    "media_status",
})

_TIER2_ACTIONS: frozenset[str] = frozenset({
    "open_app",
    "media_play_pause",
    "media_next",
    "media_previous",
    "volume_up",
    "volume_down",
    "ring_phone",
    "tap",
    "input_text",
    "toggle_dnd",
})

_MEDIA_ACTION_SKIP_PREVIOUS = 16
_MEDIA_ACTION_SKIP_NEXT = 32
_MEDIA_STATE_NAMES = {
    "0": "NONE",
    "1": "STOPPED",
    "2": "PAUSED",
    "3": "PLAYING",
    "4": "FAST_FORWARDING",
    "5": "REWINDING",
    "6": "BUFFERING",
    "7": "ERROR",
    "8": "CONNECTING",
    "9": "SKIPPING_TO_PREVIOUS",
    "10": "SKIPPING_TO_NEXT",
}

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


def _parse_media_session_dump(dump_text: str) -> dict[str, Any] | None:
    """Parse active media button session from `dumpsys media_session` output."""
    if not dump_text:
        return None
    m_btn = re.search(r"Media button session is\s+([^\s(]+)", dump_text)
    target_session = m_btn.group(1).strip() if m_btn else ""
    if not target_session or target_session == "null":
        m_stack = re.search(r"Sessions Stack - have \d+ sessions:\s*\n\s*\S+\s+([^\s(]+)", dump_text)
        target_session = m_stack.group(1).strip() if m_stack else ""
    if not target_session or target_session == "null":
        return None

    idx = dump_text.find(target_session)
    # Use the occurrence inside Sessions Stack if available
    stack_idx = dump_text.find("Sessions Stack")
    if stack_idx != -1:
        sub_idx = dump_text.find(target_session, stack_idx)
        if sub_idx != -1:
            idx = sub_idx
    block = dump_text[idx:idx + 1800] if idx != -1 else dump_text

    pkg_m = re.search(r"\bpackage=([^\s]+)", block)
    state_m = re.search(r"PlaybackState\s*\{[^}]*\bstate=([A-Z_]+)\((\d+)\)", block)
    actions_m = re.search(r"PlaybackState\s*\{[^}]*\bactions=(\d+)", block)
    meta_m = re.search(r"\bmetadata:\s*size=\d+,\s*description=([^\r\n]+)", block)

    actions_mask = int(actions_m.group(1)) if actions_m else 0
    state_name = state_m.group(1) if state_m else "UNKNOWN"
    if state_m and state_m.group(2) in _MEDIA_STATE_NAMES:
        state_name = _MEDIA_STATE_NAMES[state_m.group(2)]

    return {
        "session": target_session,
        "package": pkg_m.group(1).strip() if pkg_m else target_session.split("/")[0],
        "state": state_name,
        "actions_mask": actions_mask,
        "supports_next": bool(actions_mask & _MEDIA_ACTION_SKIP_NEXT),
        "supports_previous": bool(actions_mask & _MEDIA_ACTION_SKIP_PREVIOUS),
        "metadata": meta_m.group(1).strip() if meta_m else None,
    }


def _get_active_media_session(adb_bin: str, serial: str) -> dict[str, Any] | None:
    res = _run_adb_safe(adb_bin, serial, "shell", "dumpsys", "media_session")
    if res.returncode != 0:
        return None
    return _parse_media_session_dump(res.stdout or "")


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
        pm_args = ("shell", "pm", "list", "packages") if raw_arg.lower() == "all" else ("shell", "pm", "list", "packages", "-3")
        res = _run_adb_safe(adb_bin, serial, *pm_args)
        pkgs = [ln.replace("package:", "").strip() for ln in (res.stdout or "").splitlines() if ln.strip()]
        return {"success": res.returncode == 0, "count": len(pkgs), "packages": pkgs[:200]}

    if action == "screenshot":
        out_dir = Path(".logs/tmp")
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = (out_dir / "phone_screen.png").resolve()
        res = subprocess.run([adb_bin, "-s", serial, "exec-out", "screencap", "-p"], capture_output=True, timeout=10.0, shell=False)
        if res.returncode != 0 or not res.stdout:
            return {"success": False, "error": "Failed capturing phone screenshot."}
        out_path.write_bytes(res.stdout)
        return {
            "success": True,
            "path": str(out_path),
            "bytes": len(res.stdout),
            "_live_image_bytes": res.stdout,
            "_live_image_mime": "image/png",
            "output": f"Captured phone screenshot ({len(res.stdout)} bytes) and sent image to live vision.",
        }

    if action == "media_status":
        sess = _get_active_media_session(adb_bin, serial)
        if not sess:
            return {"success": True, "active": False, "output": "No active media session on phone."}
        return {
            "success": True,
            "active": True,
            **sess,
            "output": (
                f"Active media: {sess.get('metadata') or 'Unknown'} "
                f"({sess['package']}, state={sess['state']}, "
                f"supports_next={sess['supports_next']}, supports_previous={sess['supports_previous']})."
            ),
        }

    # Tier 2 mutating actions
    if action == "open_app":
        if not _SAFE_PKG_RE.match(raw_arg):
            return {"success": False, "error": "Provide a valid Android package name (e.g. 'com.whatsapp')."}
        res = _run_adb_safe(adb_bin, serial, "shell", "monkey", "-p", raw_arg, "-c", "android.intent.category.LAUNCHER", "1")
        return {"success": res.returncode == 0, "output": f"Launched {raw_arg}." if res.returncode == 0 else res.stderr.strip()}

    if action in ("media_play_pause", "media_next", "media_previous"):
        before = _get_active_media_session(adb_bin, serial)
        if before is None:
            return {"success": False, "error": "No active media session found on phone."}

        if action == "media_next" and not before.get("supports_next"):
            return {
                "success": False,
                "supported": False,
                "package": before.get("package"),
                "state": before.get("state"),
                "actions_mask": before.get("actions_mask"),
                "error": (
                    f"Active media session ({before.get('package')}) does not support skipping to next track "
                    f"(actions={before.get('actions_mask')})."
                ),
            }
        if action == "media_previous" and not before.get("supports_previous"):
            return {
                "success": False,
                "supported": False,
                "package": before.get("package"),
                "state": before.get("state"),
                "actions_mask": before.get("actions_mask"),
                "error": (
                    f"Active media session ({before.get('package')}) does not support skipping to previous track "
                    f"(actions={before.get('actions_mask')})."
                ),
            }

        dispatch_cmd, fallback_keycode = {
            "media_play_pause": ("play-pause", "85"),
            "media_next": ("next", "87"),
            "media_previous": ("previous", "88"),
        }[action]
        res = _run_adb_safe(adb_bin, serial, "shell", "cmd", "media_session", "dispatch", dispatch_cmd)
        if res.returncode != 0:
            res = _run_adb_safe(adb_bin, serial, "shell", "input", "keyevent", fallback_keycode)
        if res.returncode != 0:
            return {"success": False, "error": res.stderr.strip() or f"Failed dispatching {action}."}

        await asyncio.sleep(0.25)
        after = _get_active_media_session(adb_bin, serial)
        state_before = before.get("state")
        state_after = after.get("state") if after else None
        meta = (after or before).get("metadata")
        return {
            "success": True,
            "package": before.get("package"),
            "state_before": state_before,
            "state_after": state_after,
            "metadata": meta,
            "output": (
                f"Dispatched '{dispatch_cmd}' to {before.get('package')} "
                f"({state_before} -> {state_after}; track: {meta or 'unknown'})."
            ),
        }

    if action == "volume_up":
        res = _run_adb_safe(adb_bin, serial, "shell", "input", "keyevent", "24")
        return {"success": res.returncode == 0, "output": "Increased phone volume."}

    if action == "volume_down":
        res = _run_adb_safe(adb_bin, serial, "shell", "input", "keyevent", "25")
        return {"success": res.returncode == 0, "output": "Decreased phone volume."}

    if action == "ring_phone":
        _run_adb_safe(adb_bin, serial, "shell", "input", "keyevent", "224")
        res_ring = _run_adb_safe(adb_bin, serial, "shell", "cmd", "media_session", "volume", "--stream", "2", "--set", "15")
        _run_adb_safe(adb_bin, serial, "shell", "cmd", "media_session", "volume", "--stream", "5", "--set", "15")
        _run_adb_safe(
            adb_bin,
            serial,
            "shell",
            "cmd",
            "vibrator_manager",
            "synced",
            "-f",
            "-B",
            "waveform",
            "400",
            "200",
            "400",
            "200",
            "400",
        )
        res_notif1 = _run_adb_safe(
            adb_bin,
            serial,
            "shell",
            "cmd",
            "notification",
            "post",
            "-t",
            "AYU Find My Phone",
            "ayu_ring_1",
            "Ringing your phone now",
        )
        await asyncio.sleep(1.2)
        res_notif2 = _run_adb_safe(
            adb_bin,
            serial,
            "shell",
            "cmd",
            "notification",
            "post",
            "-t",
            "AYU Find My Phone",
            "ayu_ring_2",
            "Ringing your phone now",
        )
        ok = (res_notif1.returncode == 0) or (res_notif2.returncode == 0) or (res_ring.returncode == 0)
        return {
            "success": ok,
            "output": "Triggered audible ring/notification alert and vibration on phone (ring & notification volume set to max).",
        }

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
        "PRIMARY tool for inspecting or safely controlling the user's personal Android phone "
        "over local USB or Wi-Fi ADB (prefer this over remote fleet tools like dronzer_* for the "
        "user's own phone). "
        "Use action='ring_phone' when the user asks to ring, buzz, or locate their phone "
        "(e.g., 'ring my phone', 'ring on my phone', 'find my phone'). "
        "Tier-1 read-only actions ('status', 'battery', 'notifications', 'foreground_app', "
        "'screen_state', 'list_packages', 'screenshot', 'media_status') run immediately. "
        "Tier-2 mutating actions ('open_app', 'media_play_pause', 'media_next', 'media_previous', 'volume_up', "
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

