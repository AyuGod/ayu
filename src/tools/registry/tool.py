"""
Central Tool Registry and Multi-Model Dispatcher (tool.py).

Unifies:
1. voice_tools.py — Fast, low-latency tools for AYU (Gemini Live speech session)
2. dev_tools.py   — Deep coding, file inspection, web search, and terminal tools for ReAct / Swarms
3. mcp_manager    — External MCP server capabilities (Windows-MCP, WhatsApp-MCP)

Provides:
- Schema conversion to both OpenAI/OpenRouter ('openai') and Google GenAI ('gemini') formats
- Unified async dispatching with structured error feedback and self-correction logs
"""

from __future__ import annotations

import copy
import logging
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Union

from tools.registry.arg_validator import normalize_json_schema
from tools.registry.catalog_index import BRIDGE_TOOL_NAMES
from tools.registry.deferred_router import (
    assemble_scoped_tools,
    load_deferral_config,
)
from tools.registry.dev_tools import DEV_TOOL_DEFINITIONS
from tools.registry.dispatcher import dispatch_tool
from tools.registry.private import get_private_tool_definitions
from tools.registry.voice_tools import VOICE_TOOL_DEFINITIONS

logger = logging.getLogger("AYU.Tools.Registry")

_ALL_CANONICAL_TOOLS: List[Dict[str, Any]] = []
_NATIVE_TOOL_NAMES: set[str] = set()


def _refresh_canonical_registry() -> None:
    """Aggregates all built-in voice, dev, and private tools cleanly."""
    global _ALL_CANONICAL_TOOLS, _NATIVE_TOOL_NAMES
    merged = []
    seen = set()
    native_names = set()

    for t in VOICE_TOOL_DEFINITIONS:
        name = t.get("name")
        if name and name not in seen:
            seen.add(name)
            native_names.add(name)
            entry = copy.deepcopy(t)
            entry.setdefault("source", "voice")
            merged.append(entry)

    for t in DEV_TOOL_DEFINITIONS:
        name = t.get("name")
        if name and name not in seen:
            seen.add(name)
            native_names.add(name)
            entry = copy.deepcopy(t)
            entry.setdefault("source", "native")
            merged.append(entry)

    for t in get_private_tool_definitions():
        name = t.get("name")
        if name and name not in seen:
            seen.add(name)
            native_names.add(name)
            entry = copy.deepcopy(t)
            entry.setdefault("source", "private")
            merged.append(entry)

    _ALL_CANONICAL_TOOLS = merged
    _NATIVE_TOOL_NAMES = native_names


_refresh_canonical_registry()


def _convert_schema_to_gemini(schema: Dict[str, Any]) -> Dict[str, Any]:
    """Recursively converts lowercase json schema types to uppercase Gemini types."""
    res = {}
    for k, v in schema.items():
        if k == "type" and isinstance(v, str):
            res[k] = v.upper()
        elif isinstance(v, dict):
            res[k] = _convert_schema_to_gemini(v)
        elif isinstance(v, list):
            res[k] = [_convert_schema_to_gemini(i) if isinstance(i, dict) else i for i in v]
        else:
            res[k] = v
    return res


def _infer_mcp_scope(tool_name: str, decl: Dict[str, Any]) -> str:
    if tool_name.startswith("rea__"):
        return "dev"
    raw_scope = str(decl.get("scope") or "all").lower().strip()
    return raw_scope or "all"


def _collect_canonical_tools(scope: str, *, include_mcp: bool) -> List[Dict[str, Any]]:
    """Collect normalized canonical specs filtered by scope and optional MCP declarations."""
    clean_scope = (scope or "all").lower().strip()
    selected: List[Dict[str, Any]] = []
    seen_names: set[str] = set()

    for t in _ALL_CANONICAL_TOOLS:
        name = t.get("name")
        if not name or name in seen_names:
            continue
        if not include_mcp and t.get("source") == "mcp":
            continue
        tool_scope = _infer_mcp_scope(name, t) if t.get("source") == "mcp" else str(t.get("scope", "all")).lower().strip()
        if clean_scope == "all" or tool_scope == "all" or tool_scope == clean_scope:
            if clean_scope == "voice" and name.startswith("rea__"):
                continue
            item = copy.deepcopy(t)
            item["scope"] = tool_scope
            if "parameters" in item and isinstance(item["parameters"], dict):
                item["parameters"] = normalize_json_schema(item["parameters"])
            selected.append(item)
            seen_names.add(name)

    if include_mcp:
        try:
            from tools.mcp.mcp_manager import get_mcp_manager
            mgr = get_mcp_manager()
            mcp_decls = mgr.bridge_manager.get_registered_declarations(
                format_type="canonical",
                scope=clean_scope,
            )
            from tools.registry.toolroute import auto_discover_mirror_routes, get_mcp_mirror_annotation
            auto_discover_mirror_routes()

            for m in mcp_decls:
                m_name = m.get("name")
                if not m_name or m_name in seen_names or m_name in _NATIVE_TOOL_NAMES or m_name in BRIDGE_TOOL_NAMES:
                    continue
                m_scope = _infer_mcp_scope(m_name, m)
                if clean_scope == "voice" and (m_scope == "dev" or m_name.startswith("rea__")):
                    continue
                if clean_scope == "dev" and m_scope == "voice":
                    continue
                seen_names.add(m_name)
                raw_desc = m.get("description", "")
                annotation = get_mcp_mirror_annotation(m_name)
                desc = f"{annotation} {raw_desc}" if annotation else raw_desc
                params = normalize_json_schema(m.get("parameters") or {"type": "object", "properties": {}})
                entry: Dict[str, Any] = {
                    "name": m_name,
                    "description": desc,
                    "parameters": params,
                    "behavior": m.get("behavior", "NON_BLOCKING"),
                    "scope": m_scope,
                    "source": m.get("source") or "mcp",
                }
                if m.get("server_name"):
                    entry["server_name"] = m["server_name"]
                selected.append(entry)
        except Exception as exc:
            logger.warning("[ToolRegistry] Notice: Could not inject MCP tools: %s", exc)

    return selected


def _format_declarations(selected: List[Dict[str, Any]], clean_format: str) -> List[Dict[str, Any]]:
    if clean_format == "openai":
        openai_tools = []
        for t in selected:
            params = normalize_json_schema(t.get("parameters", {}))
            if not isinstance(params, dict):
                params = {"type": "object", "properties": {}}
            if "type" not in params:
                params["type"] = "object"
            openai_tools.append({
                "type": "function",
                "function": {
                    "name": t.get("name"),
                    "description": t.get("description", ""),
                    "parameters": params,
                },
            })
        return openai_tools

    if clean_format == "gemini":
        gemini_tools = []
        for t in selected:
            params = normalize_json_schema(t.get("parameters", {}))
            uppercased_params = _convert_schema_to_gemini(params if isinstance(params, dict) else {"type": "object", "properties": {}})
            gemini_tools.append({
                "name": t.get("name"),
                "description": t.get("description", ""),
                "parameters": uppercased_params,
                "behavior": t.get("behavior", "NON_BLOCKING"),
            })
        return gemini_tools

    return selected


def get_tools(
    scope: str = "all",
    format_type: str = "canonical",
    include_mcp: bool = False,
    deferred: Optional[bool] = None,
    context_length: Optional[int] = None,
) -> Any:
    """
    Returns tool specifications filtered by scope ('voice', 'dev', 'all')
    and formatted for the target model ('canonical', 'openai', 'gemini').

    When ``include_mcp=True`` and ``deferred`` is not explicitly ``False`` (unless disabled
    in ``config.yaml``), external MCP tools are placed on demand behind ``tool_search``,
    ``tool_describe``, and ``tool_call`` while keeping daily voice and core dev tools direct.
    """
    clean_scope = (scope or "all").lower().strip()
    clean_format = (format_type or "canonical").lower().strip()

    if include_mcp and not _MCP_LOADED:
        ensure_mcp_tools_loaded()

    selected = _collect_canonical_tools(clean_scope, include_mcp=include_mcp)

    cfg = load_deferral_config()
    if deferred is None:
        use_deferred = bool(include_mcp) and cfg.enabled != "off"
    else:
        use_deferred = bool(deferred)

    if use_deferred:
        assembled = assemble_scoped_tools(
            selected,
            scope=clean_scope,
            context_length=context_length,
            config=cfg,
            force_defer=True,
        )
        selected = assembled.tool_defs

    return _format_declarations(selected, clean_format)


def find_tool(name: str) -> Optional[Dict[str, Any]]:
    """Finds a tool specification by its unique identifier."""
    clean = name.strip()
    for t in _ALL_CANONICAL_TOOLS:
        if t.get("name") == clean:
            return t
    return None


def find_tool_declaration(tool_name: str, include_mcp: bool = True) -> Optional[Dict[str, Any]]:
    """Resolve full canonical declaration for any native or deferred MCP tool."""
    clean = (tool_name or "").strip()
    if not clean:
        return None
    direct = find_tool(clean)
    if direct is not None:
        out = copy.deepcopy(direct)
        if isinstance(out.get("parameters"), dict):
            out["parameters"] = normalize_json_schema(out["parameters"])
        return out
    if include_mcp:
        for item in _collect_canonical_tools("all", include_mcp=True):
            if item.get("name") == clean:
                return item
    return None


def register_tool_specification(spec: Dict[str, Any], *, allow_override: bool = False) -> bool:
    """Registers or updates a tool specification dynamically while protecting native/bridge tools."""
    global _ALL_CANONICAL_TOOLS
    name = str(spec.get("name") or "").strip()
    if not name or name in BRIDGE_TOOL_NAMES:
        return False

    item = copy.deepcopy(spec)
    if item.get("source") is None:
        item["source"] = "mcp" if name.startswith(("windows_mcp__", "windows_", "whatsapp__", "nasa__", "rea__")) else "custom"

    if name in _NATIVE_TOOL_NAMES and not allow_override and item.get("source") == "mcp":
        # Cached MCP sandbox entries (bash__run_script / python__run_script) must not clobber native defs.
        return False

    item["scope"] = _infer_mcp_scope(name, item) if item.get("source") == "mcp" else str(item.get("scope") or "all").lower().strip()
    if isinstance(item.get("parameters"), dict):
        item["parameters"] = normalize_json_schema(item["parameters"])

    _ALL_CANONICAL_TOOLS = [t for t in _ALL_CANONICAL_TOOLS if t.get("name") != name]
    _ALL_CANONICAL_TOOLS.append(item)
    return True


def unregister_tool_by_name(name: str) -> bool:
    """Removes a registered tool specification by name."""
    global _ALL_CANONICAL_TOOLS
    orig_len = len(_ALL_CANONICAL_TOOLS)
    _ALL_CANONICAL_TOOLS = [t for t in _ALL_CANONICAL_TOOLS if t.get("name") != name]
    return len(_ALL_CANONICAL_TOOLS) < orig_len


def render_tool_system_prompt_manifest(scope: Any = "all") -> str:
    """Renders a concise text manifest of active tools suitable for system instructions."""
    if isinstance(scope, list):
        tools = scope
    else:
        tools = get_tools(scope=str(scope or "all"), format_type="canonical")
    lines = []
    for t in tools:
        if isinstance(t, dict):
            name = t.get("name", "")
            desc = str(t.get("description") or "").strip()
            if name == "tool_search" and "\n" in desc:
                desc = desc.split("\n", 1)[0].strip()
            lines.append(f"- `{name}`: {desc}")
    return "\n".join(lines)


# ── Gemini Live Voice Declarations & Compatibility Accessors ──────────────────

_MCP_LOADED: bool = False

BUILTIN_TOOL_SPECS: List[Dict[str, Any]] = get_tools(scope="voice", format_type="gemini")


def ensure_mcp_tools_loaded() -> int:
    """Ensures tools from MCP servers are registered into the active specification."""
    global _MCP_LOADED
    if _MCP_LOADED:
        return 0
    try:
        from tools.mcp.mcp_manager import get_mcp_manager
        mgr = get_mcp_manager()
        count = mgr.register_tools_into_registry()
        _MCP_LOADED = True
        return count
    except Exception as exc:
        logger.warning("[ToolRegistry] Notice: Could not auto-load MCP tools: %s", exc)
        return 0


def fetch_raw_tool_declarations(
    scope: str = "voice",
    format_type: str = "gemini",
    include_mcp: bool = True,
) -> List[Dict[str, Any]]:
    """Returns un-deferred active tool declarations (preserving full MCP listing when needed)."""
    if include_mcp and not _MCP_LOADED:
        ensure_mcp_tools_loaded()
    return get_tools(scope=scope, format_type=format_type, include_mcp=include_mcp, deferred=False)


def fetch_active_tool_declarations(
    include_mcp: bool = True,
    deferred: Optional[bool] = None,
) -> List[Dict[str, Any]]:
    """Returns active Gemini-formatted tool declarations for Gemini Live session."""
    if include_mcp and not _MCP_LOADED:
        ensure_mcp_tools_loaded()
    return get_tools(scope="voice", format_type="gemini", include_mcp=include_mcp, deferred=deferred)


def find_tool_by_name(tool_name: str) -> Optional[Dict[str, Any]]:
    """Finds a tool specification by its unique identifier."""
    return find_tool(tool_name)


def list_all_tool_names() -> List[str]:
    """Returns the names of all registered tools."""
    tools = get_tools(scope="all", format_type="canonical", deferred=False)
    return [t.get("name", "") for t in tools if t.get("name")]


__all__ = [
    "get_tools",
    "find_tool",
    "find_tool_by_name",
    "find_tool_declaration",
    "list_all_tool_names",
    "dispatch_tool",
    "register_tool_specification",
    "unregister_tool_by_name",
    "render_tool_system_prompt_manifest",
    "ensure_mcp_tools_loaded",
    "fetch_active_tool_declarations",
    "fetch_raw_tool_declarations",
    "BUILTIN_TOOL_SPECS",
    "VOICE_TOOL_DEFINITIONS",
    "DEV_TOOL_DEFINITIONS",
]
