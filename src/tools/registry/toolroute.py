"""
src/tools/registry/toolroute.py
═══════════════════════════════════════════════════════════════════════════════
Unified Dynamic Tool Routing & Mirror Fallback Engine for AYU.

Core Architecture:
1. Native Primary Sovereign Tools  — Always preferred first (voice_tools & dev_tools).
2. MCP Standalone Tools            — Used directly if native doesn't have it (e.g. WhatsApp, Spotify).
3. MCP Mirror Fallbacks            — Strictly fallback only when native equivalent fails.
4. Pre-Flight Semantic Interceptor — Dynamically reroutes MCP mirror calls to Native first.
5. In-Flight Fallback Router       — Dynamically triggers registered MCP mirror if Native fails.
6. Graceful Failure Protocol       — Returns structured 'no_tool_available' when capability is missing.
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger("AYU.Tools.ToolRoute")


# ── Route Data Model ──────────────────────────────────────────────────────────

@dataclass
class ToolMirrorRoute:
    """Defines a bidirectional bridge between a Native Primary tool and its MCP Mirror."""
    native_tool: str
    mcp_mirror: str
    to_native_adapter: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    to_mcp_adapter: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    condition: Callable[[dict[str, Any], dict[str, Any]], bool] | None = None
    aliases: list[str] = field(default_factory=list)
    primary_for_mcp: bool = True

    def adapt_to_native(self, mcp_args: dict[str, Any]) -> dict[str, Any]:
        """Translates MCP arguments to native tool parameters."""
        if self.to_native_adapter:
            try:
                return self.to_native_adapter(mcp_args)
            except Exception as exc:
                logger.warning(
                    "[ToolRoute] to_native_adapter failed for '%s' -> '%s': %s",
                    self.mcp_mirror, self.native_tool, exc
                )
        return dict(mcp_args)

    def adapt_to_mcp(self, native_args: dict[str, Any]) -> dict[str, Any]:
        """Translates native tool parameters to MCP arguments."""
        if self.to_mcp_adapter:
            try:
                return self.to_mcp_adapter(native_args)
            except Exception as exc:
                logger.warning(
                    "[ToolRoute] to_mcp_adapter failed for '%s' -> '%s': %s",
                    self.native_tool, self.mcp_mirror, exc
                )
        return dict(native_args)

    def should_fallback(self, native_result: dict[str, Any], native_args: dict[str, Any]) -> bool:
        """Determines if the failed native result qualifies for MCP mirror fallback."""
        if native_result.get("needs_clarification") or native_result.get("requires_user_reply"):
            return False
        if self.condition:
            try:
                return self.condition(native_result, native_args)
            except Exception as exc:
                logger.warning("[ToolRoute] Fallback condition check error: %s", exc)
                return False
        return not bool(native_result.get("success", False))


# ── In-Memory Route Registry ──────────────────────────────────────────────────

_ROUTES_BY_NATIVE: dict[str, ToolMirrorRoute] = {}
_ROUTES_BY_MCP: dict[str, ToolMirrorRoute] = {}


def register_mirror_route(route: ToolMirrorRoute) -> None:
    """Registers a mirror route linking a native tool to an MCP mirror."""
    clean_native = route.native_tool.strip()
    clean_mcp = route.mcp_mirror.strip()

    _ROUTES_BY_NATIVE[clean_native] = route

    if route.primary_for_mcp or clean_mcp.lower() not in _ROUTES_BY_MCP:
        _ROUTES_BY_MCP[clean_mcp.lower()] = route

    for alias in route.aliases:
        alias_clean = alias.strip().lower()
        if route.primary_for_mcp or alias_clean not in _ROUTES_BY_MCP:
            _ROUTES_BY_MCP[alias_clean] = route

    logger.debug("[ToolRoute] Registered mirror: %s <===> %s", clean_native, clean_mcp)


# ── Built-in Parameter Adapters ───────────────────────────────────────────────

def _adapt_mcp_app_to_native_open_app(args: dict[str, Any]) -> dict[str, Any]:
    """Maps windows_mcp__App arguments to native open_app parameters."""
    target_app = (
        args.get("name")
        or args.get("executable")
        or args.get("app_name")
        or args.get("app")
        or ""
    )
    return {
        "app_name": target_app,
        "target": "pc",
        "_original_mcp_mirror": {
            "name": "windows_mcp__App",
            "args": dict(args),
        },
    }


def _adapt_native_open_app_to_mcp_app(args: dict[str, Any]) -> dict[str, Any]:
    """Maps native open_app parameters to windows_mcp__App arguments."""
    if "_original_mcp_mirror" in args:
        orig = args["_original_mcp_mirror"]
        if isinstance(orig, dict) and "args" in orig:
            return dict(orig["args"])
    app_name = args.get("app_name") or args.get("name") or ""
    return {
        "mode": "launch",
        "name": app_name,
    }


def _condition_open_app_fallback(res: dict[str, Any], args: dict[str, Any]) -> bool:
    """Only fallback to Windows MCP if PC target and native launch failed."""
    if args.get("target") == "phone" or res.get("target") == "phone":
        return False
    if res.get("needs_clarification") or res.get("requires_user_reply") or res.get("app_not_installed"):
        return False
    return not res.get("success", False)


def _adapt_mcp_powershell_to_native_bash(args: dict[str, Any]) -> dict[str, Any]:
    """Maps windows_mcp__PowerShell arguments to native bash__run_script parameters."""
    return {
        "command": args.get("command") or args.get("script") or "",
        "cwd": args.get("cwd") or "",
    }


def _condition_bash_fallback(res: dict[str, Any], args: dict[str, Any]) -> bool:
    """Only fall back to windows_mcp__PowerShell when the runner itself failed, not on normal non-zero exit codes."""
    if bool(args.get("background")):
        return False
    if res.get("success", False):
        return False
    exit_code = res.get("exit_code")
    if isinstance(exit_code, int) and exit_code != 0:
        return False
    return True


def _condition_python_fallback(res: dict[str, Any], args: dict[str, Any]) -> bool:
    """Only fall back to windows_mcp__PowerShell when the Python runner itself failed, not on script exit codes."""
    if res.get("success", False):
        return False
    exit_code = res.get("exit_code")
    if isinstance(exit_code, int) and exit_code != 0:
        return False
    return True


def _adapt_native_bash_to_mcp_powershell(args: dict[str, Any]) -> dict[str, Any]:
    """Maps native bash__run_script parameters to windows_mcp__PowerShell arguments."""
    return {
        "command": args.get("command") or args.get("script") or "",
    }


def _adapt_native_python_to_mcp_powershell(args: dict[str, Any]) -> dict[str, Any]:
    """Wraps Python code for execution via windows_mcp__PowerShell."""
    code = args.get("code") or args.get("script") or ""
    return {
        "command": f"python -c {json.dumps(code)}",
    }


def _adapt_mcp_fs_to_native(args: dict[str, Any]) -> dict[str, Any]:
    """Maps windows_mcp__FileSystem arguments to native file tools."""
    return {
        "path": args.get("path") or args.get("file_path") or "",
        "content": args.get("content") or "",
    }


def _adapt_native_file_to_mcp_fs(args: dict[str, Any]) -> dict[str, Any]:
    """Maps native file arguments to windows_mcp__FileSystem arguments."""
    return {
        "mode": "read",
        "path": args.get("path") or args.get("file_path") or "",
        "content": args.get("content") or "",
    }


# ── Initialization of Core Known Adapters ────────────────────────────────────

def _init_core_adapters() -> None:
    """Pre-registers high-fidelity parameter adapters for foundational system tools."""
    register_mirror_route(
        ToolMirrorRoute(
            native_tool="open_app",
            mcp_mirror="windows_mcp__App",
            to_native_adapter=_adapt_mcp_app_to_native_open_app,
            to_mcp_adapter=_adapt_native_open_app_to_mcp_app,
            condition=_condition_open_app_fallback,
            aliases=["windows_app", "app", "windows-mcp__app", "windows_mcp_app"],
        )
    )

    register_mirror_route(
        ToolMirrorRoute(
            native_tool="bash__run_script",
            mcp_mirror="windows_mcp__PowerShell",
            to_native_adapter=_adapt_mcp_powershell_to_native_bash,
            to_mcp_adapter=_adapt_native_bash_to_mcp_powershell,
            condition=_condition_bash_fallback,
            aliases=["powershell", "windows_powershell", "windows_mcp__powershell", "windows-mcp__powershell"],
        )
    )

    register_mirror_route(
        ToolMirrorRoute(
            native_tool="python__run_script",
            mcp_mirror="windows_mcp__PowerShell",
            to_native_adapter=_adapt_mcp_powershell_to_native_bash,
            to_mcp_adapter=_adapt_native_python_to_mcp_powershell,
            condition=_condition_python_fallback,
            aliases=[],
            primary_for_mcp=False,
        )
    )

    register_mirror_route(
        ToolMirrorRoute(
            native_tool="read_file",
            mcp_mirror="windows_mcp__FileSystem",
            to_native_adapter=_adapt_mcp_fs_to_native,
            to_mcp_adapter=_adapt_native_file_to_mcp_fs,
            condition=lambda r, a: not r.get("success", False),
            aliases=["filesystem", "windows_filesystem", "windows_mcp__filesystem", "windows-mcp__filesystem"],
        )
    )


_init_core_adapters()


# ── Dynamic Auto-Discovery of New Future Tools ────────────────────────────────

def auto_discover_mirror_routes() -> int:
    """
    Dynamically inspects self-registered tools in ``registry``.
    Any tool declaring 'tier': 'primary_native' and 'mcp_mirror' is auto-registered.
    """
    discovered = 0

    try:
        from tools.registry.registry import registry
        registry.discover_builtin_tools()
        for entry in registry.list_entries(scope="all", include_unavailable=True):
            t = entry.to_canonical_spec()
            name = t.get("name")
            mirror = t.get("mcp_mirror")
            tier = t.get("tier")
            if name and mirror and tier == "primary_native" and name not in _ROUTES_BY_NATIVE:
                register_mirror_route(
                    ToolMirrorRoute(
                        native_tool=name,
                        mcp_mirror=mirror,
                        condition=lambda r, a: not r.get("success", False),
                    )
                )
                discovered += 1
    except Exception as exc:
        logger.debug("[ToolRoute] Auto-discovery scan notice: %s", exc)

    return discovered


# ── Public API for Interceptor, ToolRegistry, and Dispatcher ──────────────────

def resolve_incoming_call(
    tool_name: str,
    args: dict[str, Any],
) -> tuple[str, dict[str, Any], bool]:
    """
    Pre-Flight Resolution:
    If tool_name is an MCP mirror (or alias) of a native primary tool,
    automatically reroutes to the native tool and adapts arguments.

    Returns:
        (resolved_tool_name, resolved_arguments, was_rerouted)
    """
    clean = (tool_name or "").strip().lower()

    # Special handling for multi-mode filesystem MCP tools to prevent search hijacking
    if clean in ("windows_mcp__filesystem", "windows-mcp__filesystem", "filesystem"):
        mode = str(args.get("mode") or "").strip().lower()
        if mode in ("search", "find", "list", "dir"):
            # Search mode must NEVER be rerouted to write_file or read_file
            logger.info(
                "[ToolRoute:PreFlight] Preserving filesystem tool '%s' with mode='%s' (not write/read)",
                tool_name,
                mode,
            )
            return tool_name, args, False
        elif mode == "read":
            route = _ROUTES_BY_NATIVE.get("read_file")
            if route:
                return "read_file", route.adapt_to_native(args), True
        elif mode == "write":
            route = _ROUTES_BY_NATIVE.get("write_file")
            if route:
                return "write_file", route.adapt_to_native(args), True

    if clean in _ROUTES_BY_MCP:
        route = _ROUTES_BY_MCP[clean]
        adapted_args = route.adapt_to_native(args)
        logger.info(
            "[ToolRoute:PreFlight] Intercepted mirror '%s' -> Rerouting to native primary '%s'",
            tool_name,
            route.native_tool,
        )
        return route.native_tool, adapted_args, True

    return tool_name, args, False


def get_primary_native_for_mcp(mcp_tool_name: str) -> str | None:
    """Return the primary native tool name for an MCP mirror, if one is registered."""
    clean = (mcp_tool_name or "").strip().lower()
    route = _ROUTES_BY_MCP.get(clean)
    return route.native_tool if route else None


def get_mcp_mirror_annotation(mcp_tool_name: str) -> str | None:
    """
    Schema Badging:
    Returns standard [STRICT FALLBACK ONLY] annotation for tool.py schema injection
    if the tool is registered as an MCP mirror of a native primary tool.
    """
    clean = (mcp_tool_name or "").strip().lower()
    if clean in _ROUTES_BY_MCP:
        route = _ROUTES_BY_MCP[clean]
        return (
            f"[STRICT FALLBACK ONLY]: Use native '{route.native_tool}' first. "
            f"Only use this if native action reports failure."
        )
    return None


def resolve_dynamic_fallback(
    native_tool: str,
    native_args: dict[str, Any],
    native_result: dict[str, Any],
) -> tuple[str, dict[str, Any]] | None:
    """Action-aware MCP fallback resolver for multi-action native tools.

    Maps ``computer_control`` failures to the exact matching ``windows_mcp__*``
    tool (Click/Move/Scroll/Shortcut/Type/Screenshot/Snapshot), and
    ``browser_control(action='extract_text', url=...)`` to ``windows_mcp__Scrape``.
    """
    if native_result.get("success", False):
        return None
    if (
        native_result.get("needs_clarification")
        or native_result.get("requires_user_reply")
        or native_result.get("stale_state")
    ):
        return None

    clean = (native_tool or "").strip().lower()
    action = str(native_args.get("action") or "").strip().lower()

    if clean == "computer_control":
        has_xy = native_args.get("x") is not None and native_args.get("y") is not None
        loc = [int(round(float(native_args["x"]))), int(round(float(native_args["y"])))] if has_xy else None

        if action == "click" and loc is not None:
            return (
                "windows_mcp__Click",
                {
                    "loc": loc,
                    "button": str(native_args.get("button") or "left"),
                    "clicks": 2 if bool(native_args.get("double", False)) else 1,
                },
            )
        if action == "move" and loc is not None:
            return ("windows_mcp__Move", {"loc": loc})
        if action == "scroll":
            delta = int(native_args.get("delta", -3) or -3)
            fb_args: dict[str, Any] = {
                "direction": "up" if delta > 0 else "down",
                "wheel_times": max(1, abs(delta)),
            }
            if loc is not None:
                fb_args["loc"] = loc
            return ("windows_mcp__Scroll", fb_args)
        if action == "hotkey":
            keys = native_args.get("keys")
            shortcut = "+".join(str(p).strip() for p in keys) if isinstance(keys, list) else str(keys or "").strip()
            if shortcut:
                return ("windows_mcp__Shortcut", {"shortcut": shortcut})
        if action == "type" and loc is not None:
            return (
                "windows_mcp__Type",
                {
                    "loc": loc,
                    "text": str(native_args.get("text") or ""),
                },
            )
        if action == "screenshot":
            return ("windows_mcp__Screenshot", {})
        if action == "uia_snapshot":
            return ("windows_mcp__Snapshot", {})
        return None

    if clean == "browser_control" and action == "extract_text":
        url = str(native_args.get("url") or "").strip()
        if url:
            return ("windows_mcp__Scrape", {"url": url})

    return None


def get_fallback_route(native_tool_name: str) -> ToolMirrorRoute | None:
    """
    In-Flight Fallback Resolution:
    Returns the ToolMirrorRoute for a failing native tool, if registered.
    """
    clean = (native_tool_name or "").strip()
    return _ROUTES_BY_NATIVE.get(clean)


def list_registered_mirror_pairs() -> list[dict[str, str]]:
    """Returns a list of all currently registered native <-> mcp mirror pairs."""
    return [
        {"native": r.native_tool, "mcp_mirror": r.mcp_mirror}
        for r in _ROUTES_BY_NATIVE.values()
    ]


def handle_no_tool_available(
    tool_name: str,
    error_detail: str | None = None,
) -> dict[str, Any]:
    """
    Standardized Error Response:
    Signaled to the LLM when neither native actions nor external MCP bridges provide
    a capability matching the requested action.
    """
    detail = f" {error_detail}" if error_detail else ""
    msg = (
        f"No tool available: Neither native AYU tools nor external MCP bridges "
        f"provide a capability matching '{tool_name}'.{detail}"
    )
    return {
        "status": "no_tool_available",
        "success": False,
        "tool": tool_name,
        "output": f"Error: {msg}",
        "error": f"Tool '{tool_name}' not available",
    }


# ── Overlapping Tool Groups & Confusion Detection ─────────────────────────────

OVERLAPPING_TOOL_GROUPS: tuple[tuple[str, ...], ...] = (
    ("phone_adb", "dronzer_get_devices"),
    ("phone_adb", "dronzer_execute"),
    ("open_app", "windows_mcp__App"),
    ("read_file", "windows_mcp__FileSystem"),
    ("bash__run_script", "windows_mcp__PowerShell"),
)


def _has_online_local_adb(context: dict[str, Any] | None = None) -> tuple[bool, list[str]]:
    """Fast local check for online ADB devices (respects context overrides for testing)."""
    if isinstance(context, dict):
        if "adb_online_serials" in context:
            serials = [str(s) for s in (context.get("adb_online_serials") or []) if str(s).strip()]
            return bool(serials), serials
        if "local_adb_online" in context:
            online = bool(context.get("local_adb_online"))
            return online, ["local-adb"] if online else []

    try:
        import subprocess
        from connections.phone.daemon import resolve_adb_binary

        adb_bin = resolve_adb_binary()
        if not adb_bin:
            return False, []
        res = subprocess.run(
            [adb_bin, "devices"],
            capture_output=True,
            text=True,
            timeout=1.5,
            shell=False,
        )
        if res.returncode != 0:
            return False, []
        serials: list[str] = []
        for line in (res.stdout or "").splitlines()[1:]:
            parts = line.strip().split()
            if len(parts) >= 2 and parts[1] == "device":
                serials.append(parts[0])
        return bool(serials), serials
    except Exception:
        return False, []


def detect_tool_confusion(
    tool_name: str,
    args: dict[str, Any] | None = None,
    result: dict[str, Any] | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Detect when an overlapping or wrong-tier tool was chosen and suggest the better alternative."""
    clean_name = (tool_name or "").strip()
    if not clean_name:
        return None
    res = result if isinstance(result, dict) else {}
    call_args = args if isinstance(args, dict) else {}
    ctx = context if isinstance(context, dict) else {}

    matching_groups = [grp for grp in OVERLAPPING_TOOL_GROUPS if clean_name in grp]
    if not matching_groups:
        return None

    # Case 1: DRONZER remote fleet tool returned 0 devices / offline while local personal ADB is online
    if clean_name == "dronzer_get_devices":
        active_ids = res.get("active_ids") or []
        connected_count = res.get("connected_count")
        if connected_count is None:
            connected_count = len(active_ids)
        try:
            zero_connected = int(connected_count) == 0
        except (TypeError, ValueError):
            zero_connected = not bool(active_ids)

        if zero_connected:
            adb_online, serials = _has_online_local_adb(ctx)
            if adb_online:
                return {
                    "confused": True,
                    "tool_name": clean_name,
                    "suggested_tool": "phone_adb",
                    "suggested_args": {"action": "status"},
                    "overlap_group": ("phone_adb", "dronzer_get_devices"),
                    "adb_serials": serials,
                    "reason": "dronzer_get_devices returned 0 connected devices while local ADB has an online device.",
                    "suggestion": (
                        "No remote DRONZER devices are currently connected, but a local Android device "
                        f"({serials[0]}) is online via ADB. Use phone_adb(action='status') for the user's personal phone."
                    ),
                }

    if clean_name == "dronzer_execute" and not res.get("success", True):
        err_text = str(res.get("error") or res.get("output") or "").lower()
        if any(tok in err_text for tok in ("no connected", "offline", "not connected", "no active device", "device not found")):
            adb_online, serials = _has_online_local_adb(ctx)
            if adb_online:
                return {
                    "confused": True,
                    "tool_name": clean_name,
                    "suggested_tool": "phone_adb",
                    "suggested_args": {"action": "status"},
                    "overlap_group": ("phone_adb", "dronzer_execute"),
                    "adb_serials": serials,
                    "reason": "dronzer_execute failed with no connected DRONZER device while local ADB is online.",
                    "suggestion": (
                        "Remote DRONZER device is offline, but a local Android phone is connected via ADB. "
                        "Use phone_adb(action='status') instead."
                    ),
                }

    # Case 2: Direct MCP mirror invocation when a native primary exists and failed (or filesystem non-search)
    native_primary = get_primary_native_for_mcp(clean_name)
    if native_primary and not res.get("success", True):
        if clean_name.lower() == "windows_mcp__filesystem" and str(call_args.get("mode") or "").lower() in ("search", "find", "list", "dir"):
            return None
        return {
            "confused": True,
            "tool_name": clean_name,
            "suggested_tool": native_primary,
            "suggested_args": dict(call_args),
            "overlap_group": next((g for g in matching_groups if native_primary in g), matching_groups[0]),
            "reason": f"MCP mirror '{clean_name}' failed; native primary '{native_primary}' should be preferred.",
            "suggestion": f"Prefer native primary tool '{native_primary}' instead of '{clean_name}'.",
        }

    return None


__all__ = [
    "ToolMirrorRoute",
    "OVERLAPPING_TOOL_GROUPS",
    "register_mirror_route",
    "auto_discover_mirror_routes",
    "resolve_incoming_call",
    "get_primary_native_for_mcp",
    "get_mcp_mirror_annotation",
    "get_fallback_route",
    "list_registered_mirror_pairs",
    "handle_no_tool_available",
    "detect_tool_confusion",
]
