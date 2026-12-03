"""
Central Multi-Server MCP Orchestrator and Agent Loop Router for AYU.
Coordinates lifecycle management, tool aggregation, dynamic routing,
autonomous agent loop interception, and error self-correction feedback
across all active Generic MCP Bridges and the Code Sandbox.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Set

from core.config import (
    MCP_CACHED_DECLARATIONS_FILE as _CACHED_DECLS_FILE,
    PROJECT_ROOT as _PROJECT_ROOT,
    SRC_DIR as _SRC,
)

from tools.mcp.code_sandbox import CodeSandboxTool
from .config import MCPConfigRegistry, MCPServerConfig
from .process_reaper import get_process_reaper
from .gemini_converter import (
    build_tool_manifest_line,
    mcp_tool_to_anthropic_declaration,
    mcp_tool_to_gemini_declaration,
    mcp_tool_to_openai_declaration,
)
from .universal_bridge import GenericMCPBridge

logger = logging.getLogger("AYU.MCPBridge.Manager")


class MCPBridgeManager:
    """Master controller managing all connected Generic MCP bridges and custom code execution."""

    def __init__(
        self,
        registry: Optional[MCPConfigRegistry] = None,
        sandbox: Optional[CodeSandboxTool] = None,
    ):
        self.registry = registry or MCPConfigRegistry()
        self.sandbox = sandbox or CodeSandboxTool()
        self.bridges: Dict[str, GenericMCPBridge] = {}
        self._init_bridges()
        self._initialized = False
        self._cached_aggregated_tools: Dict[str, List[Dict[str, Any]]] = {}

    def _init_bridges(self) -> None:
        """Instantiates generic bridges for all configured and auto-discovered servers."""
        for s_name, cfg in self.registry.servers.items():
            self.bridges[s_name] = GenericMCPBridge(cfg)

    def get_bridge(self, name: str) -> Optional[GenericMCPBridge]:
        """Looks up a bridge by server name, prefix, or normalized alias."""
        if name in self.bridges:
            return self.bridges[name]

        norm = name.lower().replace("_", "-").rstrip("-")
        for s_name, b in self.bridges.items():
            if s_name.lower().replace("_", "-") == norm:
                return b
            clean_prefix = b.prefix.strip("_").lower()
            if clean_prefix == norm or clean_prefix == name.lower().strip("_"):
                return b
        return None

    def __getattr__(self, name: str) -> GenericMCPBridge:
        """
        Enables 100% dynamic access to any server bridge as an attribute.
        Examples: `manager.github`, `manager.windows_mcp`, `manager.whatsapp`, `manager.filesystem`
        """
        if name.startswith("_"):
            raise AttributeError(f"'{self.__class__.__name__}' object has no attribute '{name}'")

        bridge = self.get_bridge(name)
        if bridge is not None:
            return bridge

        registered = list(self.bridges.keys())
        raise AttributeError(
            f"No MCP bridge registered under '{name}'. Active configured servers: {registered}"
        )

    @property
    def is_initialized(self) -> bool:
        return self._initialized

    # ── Server Lifecycle ─────────────────────────────────────────────────────

    async def initialize(self) -> Dict[str, bool]:
        """Launches and establishes connections to all enabled MCP servers concurrently."""
        results = {}
        tasks = []

        for name, bridge in list(self.bridges.items()):
            if getattr(bridge.config, "enabled", True):
                tasks.append((name, bridge.connect()))

        gathered = await asyncio.gather(*[t[1] for t in tasks], return_exceptions=True)

        for (name, _), res in zip(tasks, gathered):
            if isinstance(res, Exception):
                logger.error("Failed to connect to %s: %s", name, res)
                results[name] = False
            else:
                results[name] = bool(res)

        self._initialized = True
        self._cached_aggregated_tools.clear()
        return results

    async def shutdown(self) -> None:
        """Gracefully disconnects all running bridges and terminates all background processes."""
        tasks = [b.disconnect() for b in self.bridges.values() if b.is_connected]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._initialized = False
        self._cached_aggregated_tools.clear()
        
        # Comprehensive sweep across all tracked PIDs to guarantee zero zombie processes
        get_process_reaper().reap_all()
        logger.info("All MCP bridges shut down cleanly with all processes reaped.")

    async def warm_up_servers(self, server_names: Optional[List[str]] = None) -> Dict[str, bool]:
        """
        Non-blocking background warm-up: silently connects to core or pre_warm-configured
        MCP servers in parallel so the first user voice tool call executes instantly.
        """
        targets = []
        for name, bridge in self.bridges.items():
            if not getattr(bridge.config, "enabled", True):
                continue
            if server_names is not None:
                if name in server_names:
                    targets.append(bridge)
            else:
                if getattr(bridge.config, "pre_warm", False):
                    targets.append(bridge)

        if not targets:
            return {}

        logger.info("[BridgeManager] Pre-warming %d critical MCP server(s)...", len(targets))
        tasks = [b.connect() for b in targets if not b.is_connected]
        if not tasks:
            return {b.server_name: True for b in targets}

        results = await asyncio.gather(*tasks, return_exceptions=True)
        outcome = {}
        for b, res in zip(targets, results):
            outcome[b.server_name] = bool(res) if not isinstance(res, Exception) else False
        logger.info("[BridgeManager] Pre-warm outcome: %s", outcome)
        return outcome

    async def health_check(self) -> Dict[str, Any]:
        """Returns connection and tool count metrics for all servers."""
        status = {}
        for name, bridge in self.bridges.items():
            status[name] = {
                "connected": bridge.is_connected,
                "command": bridge.config.command,
                "tools_count": len(bridge.cached_tools),
                "prefix": bridge.prefix,
            }
        return status

    # ── Tool Aggregation into a Single Schema ────────────────────────────────

    async def get_aggregated_tools(
        self,
        format_type: str = "gemini",
        include_sandbox: bool = True,
        force_refresh: bool = False,
    ) -> List[Dict[str, Any]]:
        """
        Dynamically inspects every connected MCP server and the custom code sandbox,
        merging them into a single, unified list of capabilities.

        Supported formats:
        - 'gemini': Google GenAI Live function declarations
        - 'openai': OpenAI tool calling format ({"type": "function", "function": {...}})
        - 'anthropic': Anthropic tool definitions ({"name": ..., "input_schema": ...})
        - 'raw': Raw MCP tool schemas
        """
        cache_key = f"{format_type}_{include_sandbox}"
        if not force_refresh and cache_key in self._cached_aggregated_tools:
            return list(self._cached_aggregated_tools[cache_key])

        aggregated: List[Dict[str, Any]] = []

        # 1. Collect all MCP client tools with namespace prefixes
        for name, bridge in self.bridges.items():
            if not getattr(bridge.config, "enabled", True):
                continue
            try:
                b_decls = await bridge.get_tool_declarations(format_type=format_type, use_prefix=True)
                aggregated.extend(b_decls)
            except Exception as err:
                logger.warning("Could not fetch tools from server '%s': %s", name, err)

        # 2. Merge custom code execution tool (CodeSandboxTool)
        if include_sandbox:
            sandbox_tools = self.sandbox.tools
            for st in sandbox_tools:
                if format_type == "openai":
                    decl = mcp_tool_to_openai_declaration(st, prefix="", use_prefixed_name=False)
                elif format_type == "anthropic":
                    decl = mcp_tool_to_anthropic_declaration(st, prefix="", use_prefixed_name=False)
                elif format_type == "raw":
                    decl = dict(st)
                else:
                    decl = mcp_tool_to_gemini_declaration(st, prefix="", use_prefixed_name=False)
                aggregated.append(decl)

        self._cached_aggregated_tools[cache_key] = aggregated
        return list(aggregated)

    async def get_gemini_tool_declarations(self, force_refresh: bool = False) -> List[Dict[str, Any]]:
        """Compatibility accessor returning Gemini Live function declarations."""
        return await self.get_aggregated_tools(format_type="gemini", include_sandbox=True, force_refresh=force_refresh)

    def get_registered_declarations(
        self,
        format_type: str = "gemini",
        scope: str = "voice",
    ) -> List[Dict[str, Any]]:
        """
        Synchronously retrieves all registered tool declarations across active MCP servers
        and the Code Sandbox, respecting configured scopes ('voice', 'dev', 'all').
        Uses cached tools or cached_declarations.json for zero-latency startup.
        """
        clean_scope = scope.lower().strip()
        cache_key = f"{format_type}_True"
        decls: List[Dict[str, Any]] = []

        # 1. Use memory cache if available
        if cache_key in self._cached_aggregated_tools:
            decls = list(self._cached_aggregated_tools[cache_key])

        # 2. Fall back to cached_declarations.json
        if not decls:
            cache_file = _CACHED_DECLS_FILE
            if cache_file.is_file():
                try:
                    with open(cache_file, "r", encoding="utf-8") as f:
                        decls = json.load(f)
                except Exception as err:
                    logger.warning("[BridgeManager] Could not read cached declarations: %s", err)

        # 3. Apply scope and server-level scope filtering
        filtered: List[Dict[str, Any]] = []
        for d in decls:
            t_name = d.get("name", "")
            matched_server: Optional[MCPServerConfig] = None
            for s_name, cfg in self.registry.servers.items():
                if cfg.prefix and t_name.startswith(cfg.prefix):
                    matched_server = cfg
                    break

            server_scope = getattr(matched_server, "scope", "all") if matched_server else "all"
            tool_scope = d.get("scope", server_scope)
            if server_scope == "dev" or t_name.startswith("rea__"):
                tool_scope = "dev"

            # Check if this tool is allowed under the requested scope
            is_allowed = (
                clean_scope == "all"
                or (clean_scope == "voice" and tool_scope in ("all", "voice") and server_scope != "dev" and not t_name.startswith("rea__"))
                or (clean_scope == "dev" and tool_scope in ("all", "dev"))
                or (clean_scope not in ("voice", "dev") and (tool_scope == "all" or tool_scope == clean_scope))
            )

            # Check voice_tools whitelist override on server if present
            if matched_server and getattr(matched_server, "voice_tools", None):
                canon_name = t_name[len(matched_server.prefix):] if matched_server.prefix and t_name.startswith(matched_server.prefix) else t_name
                if canon_name in matched_server.voice_tools:
                    is_allowed = True

            if is_allowed:
                item = dict(d)
                item["scope"] = tool_scope
                item.setdefault("source", "mcp")
                if matched_server is not None:
                    item.setdefault("server_name", matched_server.name)
                filtered.append(item)

        return filtered

    # ── Autonomous Agent Routing & Execution Feedback ────────────────────────

    def route_tool_destination(self, tool_name: str) -> Tuple[str, str]:
        """
        Determines the target execution destination and canonical tool name.
        Returns: ('sandbox' | server_name, canonical_name)
        """
        clean = tool_name.strip()

        # 1. Check sandbox tools
        if clean.startswith("sandbox__") or clean.startswith("bash__") or clean.startswith("python__"):
            return ("sandbox", clean)
        if clean in ("run_script", "run_command", "execute_python", "execute_bash"):
            return ("sandbox", clean)

        # 2. Check namespace prefixes (e.g. windows_mcp__Click, windows_Click)
        for s_name, bridge in self.bridges.items():
            prefix = bridge.prefix
            s_clean = s_name.replace("-mcp", "").replace("_mcp", "")
            s_full = s_name.replace("-", "_")

            candidate_prefixes: set[str] = set()
            if prefix:
                candidate_prefixes.add(prefix)
                candidate_prefixes.add(prefix.rstrip("_") + "_")
                candidate_prefixes.add(prefix.rstrip("_") + "__")
            candidate_prefixes.add(f"{s_clean}_")
            candidate_prefixes.add(f"{s_clean}__")
            candidate_prefixes.add(f"{s_full}_")
            candidate_prefixes.add(f"{s_full}__")

            # Check from longest candidate prefix to shortest
            for p in sorted(candidate_prefixes, key=len, reverse=True):
                if clean.startswith(p):
                    canon = clean[len(p):]
                    return (s_name, canon)

        # 3. Check canonical / alias name resolution across all bridges
        for s_name, bridge in self.bridges.items():
            resolved = bridge.resolve_canonical_name(clean)
            if resolved:
                return (s_name, resolved)

        # Default fallback: return as bare tool on first available or raise
        return ("unknown", clean)

    async def dispatch_tool(
        self,
        tool_name: str,
        arguments: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Intercepts tool calls from the LLM agent loop, routes to either the appropriate
        MCP server or the Code Sandbox, and returns formatted logs for LLM self-correction.
        """
        target, canon_name = self.route_tool_destination(tool_name)
        args = arguments or {}

        # ── Route to Code Sandbox ──
        if target == "sandbox":
            logger.info("[BridgeManager] Routing '%s' to Code Sandbox", tool_name)
            result = await self.sandbox.execute_tool(canon_name, args)
            # Add metadata for agent loop
            result["routed_to"] = "sandbox"
            result["tool"] = canon_name
            return result

        # ── Unknown Destination ──
        if target == "unknown":
            err_msg = (
                f"Tool '{tool_name}' not found on any active MCP server or code sandbox. "
                f"Available servers: {list(self.bridges.keys())}. "
                "Inspect aggregated tools schema to self-correct."
            )
            logger.warning("[BridgeManager] %s", err_msg)
            return {
                "success": False,
                "is_error": True,
                "tool": tool_name,
                "error": err_msg,
                "output": f"[Tool Resolution Error] {err_msg}",
            }

        # ── Route to MCP Server Bridge ──
        bridge = self.bridges.get(target) or self.get_bridge(target)
        if not bridge:
            return {
                "success": False,
                "is_error": True,
                "tool": tool_name,
                "error": f"MCP Server '{target}' is not registered.",
                "output": f"[Server Error] Target server '{target}' is not active.",
            }

        if not bridge.is_connected:
            ok = await bridge.connect()
            if not ok:
                return {
                    "success": False,
                    "is_error": True,
                    "tool": tool_name,
                    "error": f"Failed to connect to MCP server '{target}'.",
                    "output": f"[Server Connection Failure] '{target}' could not be spawned.",
                }

        logger.info("[BridgeManager] Routing '%s' -> [%s].%s", tool_name, target, canon_name)
        result = await bridge.call_tool(canon_name, args)
        result["routed_to"] = target
        return result


__all__ = [
    "MCPBridgeManager",
]
