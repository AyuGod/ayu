"""
Central MCP Manager for AYU (AI Companion).
100% dynamic, configuration-driven coordinator between AYU and Model Context Protocol (MCP) servers:
- Spawns and manages any MCP server specified in mcp_config.json via official MCP Python SDK.
- Merges all MCP server capabilities and the Custom Code Sandbox into a unified schema.
- Provides synchronous and asynchronous tool dispatching with error feedback for LLM self-correction.
- Dynamic tool registration into AYU's central registry (tools.registry.tooldef).
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

# Ensure project root and src are in sys.path when executed directly
_SRC_BOOTSTRAP = Path(__file__).resolve().parents[2]
if str(_SRC_BOOTSTRAP) not in sys.path:
    sys.path.insert(0, str(_SRC_BOOTSTRAP))

from core.config import (
    PROJECT_ROOT as _PROJECT_ROOT,
    SRC_DIR as _SRC,
    TOOLS_DIR as _TOOLS_DIR,
    TOOLS_MCP_DIR as _CURRENT_DIR,
)

from tools.mcp.code_sandbox import CodeSandboxTool
from tools.mcp.bridge import (
    GenericMCPBridge,
    MCPBridgeManager,
    MCPConfigRegistry,
)

logger = logging.getLogger("AYU.MCPManager")


class MCPManager:
    """Primary facade for all MCP communications and Code Sandbox within AYU."""

    _instance: Optional[MCPManager] = None
    _lock = threading.Lock()

    def __init__(self, registry_path: Optional[Path] = None):
        self._config_registry = MCPConfigRegistry(registry_path)
        self.sandbox = CodeSandboxTool()
        self.bridge_manager = MCPBridgeManager(self._config_registry, self.sandbox)
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._registered_with_ayu = False

    @classmethod
    def get_instance(cls, registry_path: Optional[Path] = None) -> MCPManager:
        """Thread-safe singleton accessor."""
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls(registry_path)
            return cls._instance

    @classmethod
    def reset_instance(cls) -> None:
        """Resets the singleton instance (used during testing or reconfiguration)."""
        with cls._lock:
            cls._instance = None

    def get_bridge(self, name: str) -> Optional[GenericMCPBridge]:
        """Access any bridge by server name or prefix (e.g. 'github', 'windows_mcp', 'whatsapp', 'filesystem')."""
        return self.bridge_manager.get_bridge(name)

    def __getattr__(self, name: str) -> Any:
        """
        100% dynamic attribute access to any configured server bridge:
        e.g. manager.github, manager.windows_mcp, manager.whatsapp, manager.filesystem.
        """
        bridge = self.get_bridge(name)
        if bridge is not None:
            return bridge
        raise AttributeError(f"'{self.__class__.__name__}' has no attribute or bridge '{name}'.")

    @property
    def is_initialized(self) -> bool:
        return self.bridge_manager.is_initialized

    async def initialize(self) -> Dict[str, bool]:
        """Asynchronously initializes and establishes connections to all enabled MCP servers."""
        logger.info("[MCPManager] Initializing all configured MCP server bridges...")
        res = await self.bridge_manager.initialize()
        logger.info("[MCPManager] Initialization status: %s", res)
        return res

    async def warm_up_servers_async(self, server_names: Optional[List[str]] = None) -> Dict[str, bool]:
        """Asynchronously pre-warms critical MCP servers in the background without blocking."""
        return await self.bridge_manager.warm_up_servers(server_names)

    def warm_up_in_background(self, server_names: Optional[List[str]] = None) -> None:
        """Fires an unawaited non-blocking background task to warm up critical servers."""
        try:
            loop = asyncio.get_running_loop()
            if loop and loop.is_running():
                loop.create_task(self.warm_up_servers_async(server_names))
            else:
                logger.debug("[MCPManager] No active event loop for warm-up; servers will connect on first tool call.")
        except RuntimeError:
            logger.debug("[MCPManager] No running event loop for warm-up; servers will connect on first tool call.")

    async def shutdown(self) -> None:
        """Shuts down all MCP connections and background processes cleanly."""
        logger.info("[MCPManager] Shutting down MCP bridges...")
        await self.bridge_manager.shutdown()

    # ── Tool Aggregation ─────────────────────────────────────────────────────

    async def get_aggregated_tools(
        self,
        format_type: str = "gemini",
        include_sandbox: bool = True,
        force_refresh: bool = False,
    ) -> List[Dict[str, Any]]:
        """
        Returns all aggregated tools across all connected MCP servers and the Code Sandbox
        formatted for the requested model ('gemini', 'openai', 'anthropic', 'raw').
        """
        return await self.bridge_manager.get_aggregated_tools(
            format_type=format_type,
            include_sandbox=include_sandbox,
            force_refresh=force_refresh,
        )

    async def get_tool_declarations(self, force_refresh: bool = False) -> List[Dict[str, Any]]:
        """Compatibility accessor returning Gemini Live function declarations."""
        return await self.bridge_manager.get_gemini_tool_declarations(force_refresh=force_refresh)

    # ── Tool Execution & Feedback ────────────────────────────────────────────

    async def execute_tool(self, tool_name: str, arguments: Optional[Dict[str, Any]] = None) -> Any:
        """
        Dispatches a tool call from Gemini Live or an autonomous agent loop to either
        the appropriate MCP bridge or the Code Sandbox.
        Returns execution output and error logs formatted for self-correction.
        """
        logger.info("[MCPManager] Dispatching '%s' with args: %s", tool_name, arguments)
        try:
            return await self.bridge_manager.dispatch_tool(tool_name, arguments or {})
        except Exception as exc:
            logger.error("[MCPManager] Error executing tool '%s': %s", tool_name, exc, exc_info=True)
            return {
                "success": False,
                "is_error": True,
                "tool": tool_name,
                "error": str(exc),
                "output": f"[Dispatch Error in '{tool_name}'] {exc}. Please verify tool name and arguments.",
            }

    def execute_tool_sync(self, tool_name: str, arguments: Optional[Dict[str, Any]] = None) -> Any:
        """Synchronous wrapper for tool dispatching (safe to call from sync workers or UI threads)."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        if loop and loop.is_running():
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                return pool.submit(asyncio.run, self.execute_tool(tool_name, arguments)).result()
        else:
            return asyncio.run(self.execute_tool(tool_name, arguments))

    # ── AYU Registry Injection ───────────────────────────────────────────────

    async def register_tools_into_registry_async(self, force_refresh: bool = False) -> int:
        """Asynchronously registers all aggregated MCP and Sandbox tools into tools.registry.tooldef."""
        try:
            from tools.registry.tool import register_tool_specification
        except ImportError:
            logger.warning("[MCPManager] tools.registry.tool not found; skipping registry injection.")
            return 0

        cache_file = _CURRENT_DIR / "cached_declarations.json"
        config_file = self._config_registry.config_file
        decls: List[Dict[str, Any]] = []

        # Attempt to load declarations from cache first for instantaneous startup
        if not force_refresh and cache_file.is_file():
            try:
                with open(cache_file, "r", encoding="utf-8") as f:
                    decls = json.load(f)
                logger.info("[MCPManager] Loaded %d declarations from cache.", len(decls))
            except Exception as err:
                logger.warning("[MCPManager] Could not read cached declarations: %s", err)

        if not decls:
            try:
                decls = await self.get_tool_declarations(force_refresh=True)
                try:
                    with open(cache_file, "w", encoding="utf-8") as f:
                        json.dump(decls, f, indent=2)
                except Exception:
                    pass
            except Exception as err:
                logger.error("[MCPManager] Failed to fetch declarations for registry: %s", err)
                return 0

        count = 0
        for d in decls:
            t_name = d.get("name", "")
            matched_server = None
            for s_name, cfg in self.bridge_manager.registry.servers.items():
                if cfg.prefix and t_name.startswith(cfg.prefix):
                    matched_server = cfg
                    break
            server_scope = getattr(matched_server, "scope", "all") if matched_server else "all"
            if t_name.startswith("rea__"):
                server_scope = "dev"
            spec_copy = dict(d)
            spec_copy["source"] = "mcp"
            if matched_server is not None:
                spec_copy["server_name"] = matched_server.name
            if "scope" not in spec_copy or server_scope == "dev":
                spec_copy["scope"] = server_scope
            if register_tool_specification(spec_copy):
                count += 1

        self._registered_with_ayu = True
        try:
            import tools.registry.tool as _tool_mod
            _tool_mod._MCP_LOADED = True
        except Exception:
            pass
        logger.info("[MCPManager] Registered %d aggregated tools into AYU tool registry.", count)
        return count

    def register_tools_into_registry(self) -> int:
        """
        Synchronously registers all available MCP & Sandbox tools into tools.registry.tooldef.
        Safe to call whether an event loop is running or not.
        Uses an isolated manager to avoid polluting persistent session loop bindings,
        and guarantees graceful shutdown of any spawned MCP client bridges.
        """
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        async def _run_isolated() -> int:
            isolated_mgr = MCPManager(self._config_registry.config_file)
            try:
                return await isolated_mgr.register_tools_into_registry_async()
            finally:
                try:
                    await isolated_mgr.bridge_manager.shutdown()
                except Exception:
                    pass

        if loop and loop.is_running():
            import concurrent.futures
            executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
            try:
                fut = executor.submit(lambda: asyncio.run(_run_isolated()))
                return fut.result(timeout=10.0)
            except concurrent.futures.TimeoutError:
                logger.error("[MCPManager] Timed out waiting for isolated tool registration.")
                return 0
            except Exception as exc:
                logger.error("[MCPManager] Error during isolated tool registration: %s", exc)
                return 0
            finally:
                executor.shutdown(wait=False, cancel_futures=True)
        else:
            return asyncio.run(_run_isolated())

    async def health_check(self) -> Dict[str, Any]:
        """Returns health and tool counts for all servers and the sandbox."""
        status = await self.bridge_manager.health_check()
        status["code_sandbox"] = {
            "status": "active",
            "tools": [t["name"] for t in self.sandbox.tools],
        }
        return status


def get_mcp_manager(registry_path: Optional[Path] = None) -> MCPManager:
    """Convenience getter for the global MCPManager singleton."""
    return MCPManager.get_instance(registry_path)


async def execute_tool(tool_name: str, arguments: Optional[Dict[str, Any]] = None) -> Any:
    """Module-level asynchronous dispatcher."""
    return await get_mcp_manager().execute_tool(tool_name, arguments)


def execute_tool_sync(tool_name: str, arguments: Optional[Dict[str, Any]] = None) -> Any:
    """Module-level synchronous dispatcher."""
    return get_mcp_manager().execute_tool_sync(tool_name, arguments)


# ── Interactive CLI ──────────────────────────────────────────────────────────

async def _cli_main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="AYU Universal MCP Bridge & Manager CLI")
    parser.add_argument("command", choices=["list", "tools", "call", "status", "sandbox"], help="Action to execute")
    parser.add_argument("--tool", "-t", type=str, help="Tool name to call (e.g. windows_mcp__Click, bash__run_script)")
    parser.add_argument("--args", "-a", type=str, default="{}", help="JSON arguments string for the tool")
    parser.add_argument("--format", "-f", choices=["gemini", "openai", "anthropic", "raw"], default="gemini", help="Tool schema format")
    args = parser.parse_args()

    manager = get_mcp_manager()

    if args.command == "list":
        servers = manager._config_registry.list_servers()
        print(f"\n[MCP Registered Servers] ({len(servers)} total):")
        for s in servers:
            status_str = "ENABLED" if s.enabled else "DISABLED"
            print(f"  • {s.name:<18} [{status_str}] prefix: '{s.prefix}' command: {s.command}")
        print()

    elif args.command == "status":
        print("\nChecking server status...")
        await manager.initialize()
        health = await manager.health_check()
        print("\n[MCP & Sandbox Health Report]")
        print(json.dumps(health, indent=2))
        await manager.shutdown()

    elif args.command == "tools":
        print(f"\nFetching aggregated tools in '{args.format}' format...")
        await manager.initialize()
        tools = await manager.get_aggregated_tools(format_type=args.format)
        print(f"\n[Aggregated Tools: {len(tools)} total]")
        for t in tools:
            name = t.get("name") or t.get("function", {}).get("name")
            desc = (t.get("description") or t.get("function", {}).get("description") or "").split("\n")[0]
            print(f"  • {name:<35} : {desc[:70]}")
        await manager.shutdown()

    elif args.command == "call":
        if not args.tool:
            print("Error: --tool is required for call command.")
            sys.exit(1)
        try:
            parsed_args = json.loads(args.args)
        except json.JSONDecodeError as err:
            print(f"Error parsing --args JSON: {err}")
            sys.exit(1)

        print(f"\nExecuting tool '{args.tool}' with args {parsed_args}...")
        res = await manager.execute_tool(args.tool, parsed_args)
        print("\n[Execution Response]")
        print(json.dumps(res, indent=2, default=str))
        await manager.shutdown()

    elif args.command == "sandbox":
        print("\nTesting Code Sandbox...")
        py_res = await manager.sandbox.execute_python("print('Sandbox Python is active!')\nimport math\nprint(f'pi={math.pi}')")
        print("\n[Python Test Result]:")
        print(json.dumps(py_res, indent=2))

        cmd_res = await manager.sandbox.execute_bash("echo 'Sandbox Shell is active!'")
        print("\n[Shell Test Result]:")
        print(json.dumps(cmd_res, indent=2))


if __name__ == "__main__":
    asyncio.run(_cli_main())
