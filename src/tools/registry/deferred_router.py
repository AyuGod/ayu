"""
Deferred Tool Disclosure & Hybrid Tier Routing Policy (deferred_router.py).

Keeps all 17 daily Gemini Live voice tools, shared daily dev/file/execution tools,
ambient ``clarify``, ``manage_process``, private ``dronzer_*`` (configurable), and
dev coding tools always visible according to scope, while replacing cached external MCP
declarations (windows_mcp, whatsapp, nasa, rea) with a 3-tool discovery bridge:
``tool_search``, ``tool_describe``, and ``tool_call``.
"""

from __future__ import annotations

import copy
import json
import logging
import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tools.registry.arg_validator import parse_bridge_calls, validate_bridge_call_args
from tools.registry.catalog_index import (
    BRIDGE_TOOL_NAMES,
    CHARS_PER_TOKEN,
    TOOL_CALL_NAME,
    TOOL_DESCRIBE_NAME,
    TOOL_SEARCH_NAME,
    RegistryCatalogEntry,
    build_tool_catalog,
    classify_tool_source,
    render_deferred_manifest,
    search_tool_catalog,
)

logger = logging.getLogger("AYU.Tools.DeferredRouter")

_MAX_QUERIES_PER_CALL = 7
_MAX_DESCRIBE_NAMES_PER_CALL = 10

# Built-in tools pinned directly visible across scopes where their scope applies.
NEVER_DEFER_SHARED: frozenset[str] = frozenset({
    "clarify",
    "locate_file",
    "read_file",
    "search_files",
    "search_web",
    "bash__run_script",
    "python__run_script",
    "manage_process",
})

# Coding harness tools kept directly visible when requesting dev / all scope.
DEV_HARNESS_TOOLS: frozenset[str] = frozenset({
    "write_file",
    "edit_file",
    "patch_files",
    "ayu_exec_code",
    "workspace_checkpoint",
})

_MCP_PREFIXES: tuple[str, ...] = ("windows_mcp__", "windows_", "whatsapp__", "nasa__", "rea__")
_TRI_STATE_ALIASES = {"true": "on", "1": "on", "yes": "on", "false": "off", "0": "off", "no": "off"}


def _tri_state(val: Any, default: str = "auto") -> str:
    if isinstance(val, bool):
        return "on" if val else "off"
    raw = str(val or default).strip().lower()
    if raw in _TRI_STATE_ALIASES:
        return _TRI_STATE_ALIASES[raw]
    return raw if raw in ("auto", "on", "off") else default


def _clamped_int(val: Any, fallback: int, lo: int, hi: int) -> int:
    try:
        num = int(val)
    except (TypeError, ValueError):
        num = fallback
    return max(lo, min(hi, num))


def _safe_float(val: Any, fallback: float) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return fallback


@dataclass(frozen=True)
class ToolDeferralConfig:
    """Validated configuration for A.Y.U. deferred tool disclosure."""

    enabled: str = "auto"            # "auto" | "on" | "off"
    listing: str = "auto"            # "auto" | "on" | "off"
    listing_max_tokens: int = 4000
    threshold_pct: float = 5.0
    search_default_limit: int = 5
    max_search_limit: int = 25
    keep_all_voice_tools: bool = True
    # All private tools auto loader
    defer_private: bool = True
    never_defer: frozenset[str] = field(default_factory=frozenset)
    defer: frozenset[str] | None = None

    @classmethod
    def from_raw(cls, raw: Any) -> ToolDeferralConfig:
        if not isinstance(raw, dict):
            return cls(enabled="off" if raw is False else "auto")
        max_lim = _clamped_int(raw.get("max_search_limit"), 25, 1, 50)
        never_raw = raw.get("never_defer")
        defer_raw = raw.get("defer")
        return cls(
            enabled=_tri_state(raw.get("enabled", "auto")),
            listing=_tri_state(raw.get("listing", "auto")),
            listing_max_tokens=_clamped_int(raw.get("listing_max_tokens"), 4000, 200, 60000),
            threshold_pct=max(0.0, min(100.0, _safe_float(raw.get("threshold_pct"), 5.0))),
            search_default_limit=_clamped_int(raw.get("search_default_limit"), 5, 1, max_lim),
            max_search_limit=max_lim,
            keep_all_voice_tools=bool(raw.get("keep_all_voice_tools", True)),
            # All private tools auto loader
            defer_private=bool(raw.get("defer_private", True)),
            never_defer=(
                frozenset(str(x).strip() for x in never_raw if str(x).strip())
                if isinstance(never_raw, (list, tuple, set))
                else frozenset()
            ),
            defer=(
                frozenset(str(x).strip() for x in defer_raw if str(x).strip())
                if isinstance(defer_raw, (list, tuple, set))
                else None
            ),
        )


def load_deferral_config(config_path: Path | None = None) -> ToolDeferralConfig:
    """Load ``tools.tool_search`` settings from ``config.yaml`` (fails safe to defaults)."""
    from tools.registry.runtime_utils import load_tools_config_section

    raw = load_tools_config_section("tool_search", config_path=config_path)
    return ToolDeferralConfig.from_raw(raw) if raw is not None else ToolDeferralConfig()


def _fn_block(td: dict[str, Any]) -> dict[str, Any]:
    if td.get("type") == "function" and isinstance(td.get("function"), dict):
        return td["function"]
    return td


def _tool_matches_scope(td: dict[str, Any], clean_scope: str) -> bool:
    """Scope semantics: ``all`` gets everything; ``voice`` gets ``voice``+``all`` (never ``dev``/``rea__``);
    ``dev`` gets ``dev``+``all`` (never ``voice``)."""
    name = str(_fn_block(td).get("name") or "").strip()
    tool_scope = str(td.get("scope") or "all").lower().strip() or "all"
    if name.startswith("rea__"):
        tool_scope = "dev"
    if clean_scope == "all":
        return True
    if clean_scope == "voice":
        return tool_scope in ("all", "voice") and not name.startswith("rea__")
    if clean_scope == "dev":
        return tool_scope in ("all", "dev")
    return tool_scope == clean_scope


def is_deferrable_spec(td: dict[str, Any], config: ToolDeferralConfig) -> bool:
    """Determine whether canonical spec *td* should sit behind ``tool_search``."""
    fn = _fn_block(td)
    name = str(fn.get("name") or "").strip()
    if not name or name in BRIDGE_TOOL_NAMES:
        return False

    if name in NEVER_DEFER_SHARED or name in config.never_defer:
        return False

    if config.defer is not None:
        return name in config.defer

    source_kind, _ = classify_tool_source(td)
    if name in DEV_HARNESS_TOOLS:
        return False
    if source_kind == "voice":
        return not config.keep_all_voice_tools
    if source_kind == "private":
        return config.defer_private
    if source_kind == "mcp" or name.startswith(_MCP_PREFIXES):
        return True
    return False


def partition_tool_specs(
    tool_defs: Iterable[dict[str, Any]],
    *,
    scope: str = "all",
    config: ToolDeferralConfig | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Filter by scope and split into ``(visible, deferrable)`` (bridge tools stripped)."""
    cfg = config or load_deferral_config()
    clean_scope = (scope or "all").lower().strip()
    visible: list[dict[str, Any]] = []
    deferrable: list[dict[str, Any]] = []
    seen: set[str] = set()

    for td in tool_defs:
        if not isinstance(td, dict):
            continue
        name = str(_fn_block(td).get("name") or "").strip()
        if not name or name in BRIDGE_TOOL_NAMES or name in seen:
            continue
        if not _tool_matches_scope(td, clean_scope):
            continue
        seen.add(name)
        item = copy.deepcopy(td)
        if is_deferrable_spec(item, cfg):
            deferrable.append(item)
        else:
            visible.append(item)

    return visible, deferrable


def _canonical_bridge_spec(
    name: str,
    description: str,
    properties: dict[str, Any],
    required: list[str],
) -> dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "parameters": {
            "type": "object",
            "properties": properties,
            "required": required,
        },
        "behavior": "NON_BLOCKING",
        "scope": "all",
        "source": "bridge",
    }


def _build_search_description(deferred_count: int, listing: str | None, listing_form: str) -> str:
    desc = (
        f"Search {deferred_count} on-demand tools (external MCP integrations, private DRONZER remote mobile fleet tools, "
        "and specialized extensions). Whenever the user asks about DRONZER, remote/online Android devices, fleet telemetry, "
        "or any capability not in your direct tools, ALWAYS search here first instead of assuming you lack integration. "
        "Pass one query per distinct capability in `queries`. Returns matching tool names plus "
        f"short descriptions. Always call `{TOOL_DESCRIBE_NAME}` before `{TOOL_CALL_NAME}` if parameter "
        "shapes are unknown. Tools already listed in your direct tool definitions do not need searching."
    )
    if not listing:
        return desc
    if listing_form == "groups":
        return (
            desc
            + "\n\nConnected capability groups below are available via this bridge — search here first "
            "instead of assuming a capability is missing:\n\n"
            + listing
        )
    extra = (
        f"\n\nDeferred capabilities ({listing_form}): call `{TOOL_DESCRIBE_NAME}` directly when the "
        "exact tool name appears below"
        + (f", or `{TOOL_SEARCH_NAME}` for servers showing counts only" if listing_form == "mixed" else "")
        + ".\n\n"
        + listing
    )
    return desc + extra


def bridge_tool_declarations(
    deferred_count: int,
    listing: str | None = None,
    listing_form: str = "none",
) -> list[dict[str, Any]]:
    """Return the 3 compact canonical bridge declarations in A.Y.U. format."""
    return [
        _canonical_bridge_spec(
            TOOL_SEARCH_NAME,
            _build_search_description(deferred_count, listing, listing_form),
            {
                "queries": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Search queries describing needed capabilities (e.g. ['send whatsapp message', 'take screenshot']).",
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximum matches returned per query (default 5).",
                },
            },
            ["queries"],
        ),
        _canonical_bridge_spec(
            TOOL_DESCRIBE_NAME,
            (
                f"Load full parameter schemas for deferred tools discovered via `{TOOL_SEARCH_NAME}` "
                f"before invoking them with `{TOOL_CALL_NAME}`. Batch all needed tool names together."
            ),
            {
                "names": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Exact deferred tool names to inspect.",
                },
            },
            ["names"],
        ),
        _canonical_bridge_spec(
            TOOL_CALL_NAME,
            (
                "Execute one or more deferred tools by exact name. Pass `calls` as an array of "
                "{name, arguments} objects matching each tool's schema. All A.Y.U. routing, grounding, "
                "security gates, and MCP fallbacks apply automatically."
            ),
            {
                "calls": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string", "description": "Exact deferred tool name."},
                            "arguments": {"type": "object", "description": "Tool arguments matching the schema."},
                        },
                        "required": ["name", "arguments"],
                    },
                    "description": "List of {name, arguments} tool invocations.",
                },
            },
            ["calls"],
        ),
    ]


@dataclass
class ScopedAssemblyResult:
    """Outcome of assembling visible + bridge tools for a requested scope."""

    tool_defs: list[dict[str, Any]]
    visible_defs: list[dict[str, Any]]
    deferrable_defs: list[dict[str, Any]]
    activated: bool
    deferred_count: int = 0
    deferred_tokens: int = 0
    listing_budget: int = 0
    listing_form: str = "none"


def estimate_schema_tokens(tool_defs: Iterable[dict[str, Any]]) -> int:
    total_chars = 0
    for td in tool_defs:
        try:
            total_chars += len(json.dumps(td, ensure_ascii=False, separators=(",", ":")))
        except (TypeError, ValueError):
            total_chars += len(str(td))
    return math.ceil(total_chars / CHARS_PER_TOKEN)


def listing_token_budget(config: ToolDeferralConfig, context_length: int | None = None) -> int:
    pct_leg = (
        int(context_length * (config.threshold_pct / 100.0))
        if context_length and context_length > 0
        else 10_000
    )
    return max(0, min(config.listing_max_tokens, pct_leg))


def assemble_scoped_tools(
    canonical_defs: Iterable[dict[str, Any]],
    *,
    scope: str = "all",
    context_length: int | None = None,
    config: ToolDeferralConfig | None = None,
    force_defer: bool | None = None,
) -> ScopedAssemblyResult:
    """Build final canonical tool declarations for *scope*, activating bridge when enabled & deferrable."""
    cfg = config or load_deferral_config()
    visible, deferrable = partition_tool_specs(canonical_defs, scope=scope, config=cfg)

    should_defer = (
        force_defer
        if force_defer is not None
        else (cfg.enabled != "off")
    )
    if not should_defer or not deferrable:
        return ScopedAssemblyResult(
            tool_defs=visible + (deferrable if not should_defer else []),
            visible_defs=visible,
            deferrable_defs=deferrable,
            activated=False,
            deferred_count=0 if not should_defer else len(deferrable),
        )

    budget = listing_token_budget(cfg, context_length)
    listing: str | None = None
    listing_form = "none"
    if cfg.listing != "off":
        listing, listing_form = render_deferred_manifest(deferrable, max_tokens=budget)

    bridges = bridge_tool_declarations(len(deferrable), listing=listing, listing_form=listing_form)
    deferred_toks = estimate_schema_tokens(deferrable)
    logger.debug(
        "[DeferredRouter] scope=%s visible=%d deferred=%d (~%d tokens) listing=%s",
        scope, len(visible), len(deferrable), deferred_toks, listing_form,
    )
    return ScopedAssemblyResult(
        tool_defs=visible + bridges,
        visible_defs=visible,
        deferrable_defs=deferrable,
        activated=True,
        deferred_count=len(deferrable),
        deferred_tokens=deferred_toks,
        listing_budget=budget,
        listing_form=listing_form,
    )


def _string_list_arg(
    args: dict[str, Any],
    key: str,
    *,
    dedupe: bool,
    max_items: int,
) -> tuple[list[str] | None, str | None]:
    raw = args.get(key)
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return None, f"'{key}' is required and must be an array of strings."
    out: list[str] = []
    for item in raw:
        s = str(item or "").strip()
        if s and (not dedupe or s not in out):
            out.append(s)
    if not out:
        return None, f"'{key}' must contain at least one non-empty string."
    if len(out) > max_items:
        return None, f"Too many items in '{key}': {len(out)} > max {max_items}."
    return out, None


def _clip_description(text: str, cap: int = 500) -> str:
    return text if len(text) <= cap else text[:cap] + "…"


def _catalog_record(entry: RegistryCatalogEntry) -> dict[str, Any]:
    fn = _fn_block(entry.schema)
    params = fn.get("parameters") or {}
    req = params.get("required") if isinstance(params, dict) else []
    record: dict[str, Any] = {
        "source": entry.source,
        "group": entry.source_name,
        "description": _clip_description(entry.description),
        "required": [r[:64] for r in (req if isinstance(req, list) else []) if isinstance(r, str)][:32],
    }
    try:
        from tools.registry.toolroute import get_primary_native_for_mcp

        primary = get_primary_native_for_mcp(entry.name)
        if primary:
            record["preferred_native"] = primary
    except Exception:
        pass
    return record


def handle_tool_search(
    args: dict[str, Any],
    *,
    deferrable_defs: list[dict[str, Any]],
    scope: str = "all",
    config: ToolDeferralConfig | None = None,
) -> dict[str, Any]:
    """Execute ``tool_search`` against scoped deferrable definitions."""
    cfg = config or load_deferral_config()
    queries, err = _string_list_arg(args, "queries", dedupe=False, max_items=_MAX_QUERIES_PER_CALL)
    if err or queries is None:
        return {"success": False, "error": err, "output": json.dumps({"success": False, "error": err})}

    raw_limit = args.get("limit")
    limit = (
        cfg.search_default_limit
        if raw_limit is None
        else _clamped_int(raw_limit, cfg.search_default_limit, 1, cfg.max_search_limit)
    )

    catalog = build_tool_catalog(deferrable_defs)
    groups_summary: dict[str, int] = {}
    for entry in catalog:
        groups_summary[entry.source_name] = groups_summary.get(entry.source_name, 0) + 1
    available_sources = [{"name": k, "tool_count": groups_summary[k]} for k in sorted(groups_summary)]

    results: list[dict[str, Any]] = []
    tools_map: dict[str, dict[str, Any]] = {}
    for q in queries:
        hits = search_tool_catalog(catalog, q, limit=limit)
        matches = [h.name for h in hits]
        for h in hits:
            tools_map.setdefault(h.name, _catalog_record(h))
        group: dict[str, Any] = {"query": q, "matches": matches}
        if not matches and catalog:
            group["available_sources"] = available_sources
            group["hint"] = (
                "No lexical match found, but connected groups above remain searchable. "
                "Retry with service name + concrete action (e.g. 'whatsapp send', 'windows click')."
            )
        results.append(group)

    payload = {
        "queries": queries,
        "scope": scope,
        "total_available": len(catalog),
        "results": results,
        "tools": tools_map,
    }
    return {
        "success": True,
        "output": json.dumps(payload, ensure_ascii=False),
        **payload,
    }


def handle_tool_describe(
    args: dict[str, Any],
    *,
    deferrable_defs: list[dict[str, Any]],
    visible_defs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Execute ``tool_describe`` returning normalized schemas for exact deferred tool names."""
    names, err = _string_list_arg(args, "names", dedupe=True, max_items=_MAX_DESCRIBE_NAMES_PER_CALL)
    if err or names is None:
        return {"success": False, "error": err, "output": json.dumps({"success": False, "error": err})}

    from tools.registry.arg_validator import normalize_json_schema

    defer_map = {str(_fn_block(td).get("name") or ""): _fn_block(td) for td in deferrable_defs}
    visible_names = {str(_fn_block(td).get("name") or "") for td in (visible_defs or [])}

    tools_out: dict[str, dict[str, Any]] = {}
    not_found: list[str] = []
    errors: dict[str, str] = {}

    for name in names:
        fn = defer_map.get(name)
        if fn is not None:
            tools_out[name] = {
                "description": str(fn.get("description") or ""),
                "parameters": normalize_json_schema(fn.get("parameters") or {"type": "object", "properties": {}}),
            }
        elif name in visible_names:
            errors[name] = (
                f"'{name}' is already directly visible in your tool list; call it directly instead of via tool_call."
            )
        else:
            not_found.append(name)

    payload: dict[str, Any] = {"tools": tools_out}
    if not_found:
        payload["not_found"] = not_found
        payload["hint"] = "Unknown or out-of-scope tool name. Re-run tool_search to inspect available tools."
    if errors:
        payload["errors"] = errors

    return {
        "success": True,
        "output": json.dumps(payload, ensure_ascii=False),
        **payload,
    }


def resolve_bridge_calls(
    args: dict[str, Any],
    *,
    allowed_deferrable_names: set[str],
    schema_lookup: Callable[[str], dict[str, Any] | None],
    visible_names: set[str] | None = None,
) -> tuple[list[dict[str, Any]], str | None]:
    """Parse and validate all ``tool_call`` entries against scope and JSON Schema."""
    entries, parse_err = parse_bridge_calls(args)
    if parse_err:
        return [], parse_err

    vis = visible_names or set()
    for entry in entries:
        t_name = entry["name"]
        if t_name in vis and t_name not in allowed_deferrable_names:
            return [], (
                f"'{t_name}' is already a direct non-deferred tool; invoke '{t_name}' directly instead of via tool_call."
            )
        if t_name not in allowed_deferrable_names:
            return [], (
                f"Tool '{t_name}' is not available in the active scope or deferred catalog. "
                f"Run `{TOOL_SEARCH_NAME}` first."
            )
        val_err = validate_bridge_call_args(t_name, entry["arguments"], schema_lookup)
        if val_err:
            return [], val_err

    return entries, None


__all__ = [
    "NEVER_DEFER_SHARED",
    "DEV_HARNESS_TOOLS",
    "ToolDeferralConfig",
    "ScopedAssemblyResult",
    "load_deferral_config",
    "partition_tool_specs",
    "is_deferrable_spec",
    "bridge_tool_declarations",
    "assemble_scoped_tools",
    "handle_tool_search",
    "handle_tool_describe",
    "resolve_bridge_calls",
]

