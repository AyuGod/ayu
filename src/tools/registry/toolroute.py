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
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

logger = logging.getLogger("AYU.Tools.ToolRoute")


# ── Route Data Model ──────────────────────────────────────────────────────────

@dataclass
class ToolMirrorRoute:
    """Defines a bidirectional bridge between a Native Primary tool and its MCP Mirror."""
    native_tool: str
    mcp_mirror: str
    to_native_adapter: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None
    to_mcp_adapter: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None
    condition: Optional[Callable[[Dict[str, Any], Dict[str, Any]], bool]] = None
    aliases: List[str] = field(default_factory=list)
    primary_for_mcp: bool = True

    def adapt_to_native(self, mcp_args: Dict[str, Any]) -> Dict[str, Any]:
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

    def adapt_to_mcp(self, native_args: Dict[str, Any]) -> Dict[str, Any]:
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

    def should_fallback(self, native_result: Dict[str, Any], native_args: Dict[str, Any]) -> bool:
        """Determines if the failed native result qualifies for MCP mirror fallback."""
        if self.condition:
            try:
                return self.condition(native_result, native_args)
            except Exception as exc:
                logger.warning("[ToolRoute] Fallback condition check error: %s", exc)
                return False
        return not bool(native_result.get("success", False))


# ── In-Memory Route Registry ──────────────────────────────────────────────────

_ROUTES_BY_NATIVE: Dict[str, ToolMirrorRoute] = {}
_ROUTES_BY_MCP: Dict[str, ToolMirrorRoute] = {}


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

def _adapt_mcp_app_to_native_open_app(args: Dict[str, Any]) -> Dict[str, Any]:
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


def _adapt_native_open_app_to_mcp_app(args: Dict[str, Any]) -> Dict[str, Any]:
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


def _condition_open_app_fallback(res: Dict[str, Any], args: Dict[str, Any]) -> bool:
    """Only fallback to Windows MCP if PC target and native launch failed."""
    if args.get("target") == "phone":
        return False
    return not res.get("success", False)


def _adapt_mcp_powershell_to_native_bash(args: Dict[str, Any]) -> Dict[str, Any]:
    """Maps windows_mcp__PowerShell arguments to native bash__run_script parameters."""
    return {
        "command": args.get("command") or args.get("script") or "",
        "cwd": args.get("cwd") or "",
    }


def _adapt_native_bash_to_mcp_powershell(args: Dict[str, Any]) -> Dict[str, Any]:
    """Maps native bash__run_script parameters to windows_mcp__PowerShell arguments."""
    return {
        "command": args.get("command") or args.get("script") or "",
    }


def _adapt_native_python_to_mcp_powershell(args: Dict[str, Any]) -> Dict[str, Any]:
    """Wraps Python code for execution via windows_mcp__PowerShell."""
    code = args.get("code") or args.get("script") or ""
    return {
        "command": f"python -c {json.dumps(code)}",
    }


def _adapt_mcp_fs_to_native(args: Dict[str, Any]) -> Dict[str, Any]:
    """Maps windows_mcp__FileSystem arguments to native file tools."""
    return {
        "path": args.get("path") or args.get("file_path") or "",
        "content": args.get("content") or "",
    }


def _adapt_native_file_to_mcp_fs(args: Dict[str, Any]) -> Dict[str, Any]:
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
            condition=lambda r, a: (not r.get("success", False)) and (not bool(a.get("background"))),
            aliases=["powershell", "windows_powershell", "windows_mcp__powershell", "windows-mcp__powershell"],
        )
    )

    register_mirror_route(
        ToolMirrorRoute(
            native_tool="python__run_script",
            mcp_mirror="windows_mcp__PowerShell",
            to_native_adapter=_adapt_mcp_powershell_to_native_bash,
            to_mcp_adapter=_adapt_native_python_to_mcp_powershell,
            condition=lambda r, a: not r.get("success", False),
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
    Dynamically inspects VOICE_TOOL_DEFINITIONS and DEV_TOOL_DEFINITIONS.
    Any tool declaring 'tier': 'primary_native' and 'mcp_mirror' is auto-registered.
    """
    discovered = 0

    # 1. Check voice tools
    try:
        from tools.registry.voice_tools import VOICE_TOOL_DEFINITIONS
        for t in VOICE_TOOL_DEFINITIONS:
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
        logger.debug("[ToolRoute] Auto-discovery voice scan notice: %s", exc)

    # 2. Check dev tools
    try:
        from tools.registry.dev_tools import DEV_TOOL_DEFINITIONS
        for t in DEV_TOOL_DEFINITIONS:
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
        logger.debug("[ToolRoute] Auto-discovery dev scan notice: %s", exc)

    return discovered


# ── Public API for Interceptor, ToolRegistry, and Dispatcher ──────────────────

def resolve_incoming_call(
    tool_name: str,
    args: Dict[str, Any],
) -> Tuple[str, Dict[str, Any], bool]:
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


def get_primary_native_for_mcp(mcp_tool_name: str) -> Optional[str]:
    """Return the primary native tool name for an MCP mirror, if one is registered."""
    clean = (mcp_tool_name or "").strip().lower()
    route = _ROUTES_BY_MCP.get(clean)
    return route.native_tool if route else None


def get_mcp_mirror_annotation(mcp_tool_name: str) -> Optional[str]:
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


def get_fallback_route(native_tool_name: str) -> Optional[ToolMirrorRoute]:
    """
    In-Flight Fallback Resolution:
    Returns the ToolMirrorRoute for a failing native tool, if registered.
    """
    clean = (native_tool_name or "").strip()
    return _ROUTES_BY_NATIVE.get(clean)


def list_registered_mirror_pairs() -> List[Dict[str, str]]:
    """Returns a list of all currently registered native <-> mcp mirror pairs."""
    return [
        {"native": r.native_tool, "mcp_mirror": r.mcp_mirror}
        for r in _ROUTES_BY_NATIVE.values()
    ]


def handle_no_tool_available(
    tool_name: str,
    error_detail: Optional[str] = None,
) -> Dict[str, Any]:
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


__all__ = [
    "ToolMirrorRoute",
    "register_mirror_route",
    "auto_discover_mirror_routes",
    "resolve_incoming_call",
    "get_primary_native_for_mcp",
    "get_mcp_mirror_annotation",
    "get_fallback_route",
    "list_registered_mirror_pairs",
    "handle_no_tool_available",
]
