"""
Generic Model Context Protocol (MCP) Bridge.
A 100% configuration-driven, universal bridge compatible with ANY MCP server on GitHub or locally.

Built using the official MCP Python SDK:
- Spawns and manages server subprocesses asynchronously via StdioServerParameters and stdio_client.
- Manages persistent ClientSession instances with automatic handshake and protocol negotiation.
- Dynamically discovers all tools, schemas, and descriptions via list_tools().
- Namespaces tool definitions to prevent collisions across multiple servers.
- Provides dynamic pythonic method calling via __getattr__ (e.g. `await bridge.create_issue(...)`).
- Formats execution feedback and errors for LLM context self-correction.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from contextlib import AsyncExitStack
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.exceptions import MCPError

from .config import MCPServerConfig
from .gemini_converter import (
    mcp_tool_to_anthropic_declaration,
    mcp_tool_to_gemini_declaration,
    mcp_tool_to_openai_declaration,
)
from .process_reaper import get_process_reaper

logger = logging.getLogger("AYU.MCPBridge.Generic")


class GenericMCPBridge:
    """Universal, configuration-driven MCP Bridge capable of connecting to ANY MCP-compliant server."""

    def __init__(self, config: MCPServerConfig):
        self.config = config
        self._stack: Optional[AsyncExitStack] = None
        self._session: Optional[ClientSession] = None
        self._session_loop: Optional[asyncio.AbstractEventLoop] = None
        self._cached_tools: List[Dict[str, Any]] = []
        self._name_map: Dict[str, str] = {}  # alias/namespaced -> canonical server tool name
        self._lock: Optional[asyncio.Lock] = None
        self._lock_loop: Optional[asyncio.AbstractEventLoop] = None
        self._pid: Optional[int] = None

    def _get_lock(self) -> asyncio.Lock:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if self._lock is None or self._lock_loop != loop:
            self._lock = asyncio.Lock()
            self._lock_loop = loop
        return self._lock

    @property
    def server_name(self) -> str:
        return self.config.name

    @property
    def prefix(self) -> str:
        return self.config.prefix or f"{self.config.name.replace('-', '_')}__"

    @property
    def is_connected(self) -> bool:
        """
        True only if an active ClientSession exists AND is bound to the currently
        running, open asyncio event loop, and the server process is alive.
        """
        if self._session is None or self._session_loop is None:
            return False
        if self._session_loop.is_closed():
            return False
        try:
            current_loop = asyncio.get_running_loop()
            if current_loop is not self._session_loop or current_loop.is_closed():
                return False
        except RuntimeError:
            return False

        # Verify underlying subprocess is still alive if PID is tracked
        if self._pid is not None:
            try:
                import psutil
                if not psutil.pid_exists(self._pid):
                    return False
            except Exception:
                pass

        return True

    @property
    def cached_tools(self) -> List[Dict[str, Any]]:
        return list(self._cached_tools)

    # ── Connection Lifecycle ─────────────────────────────────────────────────

    async def connect(self) -> bool:
        """
        Spawns the MCP server subprocess asynchronously using official MCP SDK stdio transport,
        establishes a persistent ClientSession, and fetches available tools.
        Automatically invalidates and replaces any stale session bound to a closed or foreign loop.
        """
        async with self._get_lock():
            if self.is_connected:
                return True

            current_loop = asyncio.get_running_loop()

            # Clean up any stale or orphaned session bound to a previous/closed loop
            if self._session is not None or self._stack is not None:
                logger.info(
                    "[%s] Stale MCP session detected. Cleaning up before reconnect...",
                    self.server_name,
                )
                pid = self._pid
                self._pid = None
                old_stack = self._stack
                old_loop = self._session_loop
                self._stack = None
                self._session = None
                self._session_loop = None
                self._name_map.clear()

                if old_stack is not None and old_loop is current_loop and not current_loop.is_closed():
                    try:
                        await asyncio.wait_for(old_stack.aclose(), timeout=3.0)
                    except Exception as err:
                        logger.debug("[%s] Stale stack cleanup notice: %s", self.server_name, err)

                if pid:
                    try:
                        get_process_reaper().terminate_tree(pid)
                    except Exception:
                        pass

            logger.info("[%s] Spawning MCP server: %s %s", self.server_name, self.config.command, " ".join(self.config.args[:4]))

            spawn_env = dict(os.environ)
            if self.config.env:
                spawn_env.update(self.config.env)

            params = StdioServerParameters(
                command=self.config.command,
                args=self.config.args,
                cwd=str(self.config.cwd) if self.config.cwd else None,
                env=spawn_env,
            )

            stack = AsyncExitStack()
            try:
                # Enter stdio transport and ClientSession
                stdio_cm = stdio_client(params)
                read_stream, write_stream = await stack.enter_async_context(stdio_cm)

                # Track subprocess PID for robust process reaping and cleanup
                try:
                    frame = getattr(getattr(stdio_cm, "gen", None), "ag_frame", None)
                    if frame:
                        proc = frame.f_locals.get("process")
                        if proc and hasattr(proc, "pid") and proc.pid:
                            self._pid = proc.pid
                            get_process_reaper().register(proc.pid, f"mcp_{self.server_name}")
                except Exception:
                    pass

                session = await stack.enter_async_context(
                    ClientSession(read_stream, write_stream)
                )

                # MCP protocol initialization handshake
                init_res = await asyncio.wait_for(
                    session.initialize(),
                    timeout=self.config.timeout_seconds,
                )
                logger.info("[%s] Handshake complete: %s", self.server_name, getattr(init_res, "serverInfo", "MCP Server"))

                self._stack = stack
                self._session = session
                self._session_loop = current_loop

                # Discover and cache all tools if not already present
                if not self._cached_tools:
                    await self._refresh_tools()
                return True

            except Exception as exc:
                logger.error("[%s] Failed to connect: %s", self.server_name, exc, exc_info=True)
                pid = self._pid
                self._pid = None
                try:
                    await stack.aclose()
                except Exception:
                    pass
                if pid:
                    get_process_reaper().terminate_tree(pid)
                self._session = None
                self._stack = None
                self._session_loop = None
                return False

    async def disconnect(self) -> None:
        """Gracefully disconnects the session and aggressively terminates subprocesses."""
        async with self._get_lock():
            pid = self._pid
            self._pid = None
            stack = self._stack
            session_loop = self._session_loop
            self._stack = None
            self._session = None
            self._session_loop = None
            self._name_map.clear()

            if stack is not None:
                try:
                    current_loop = asyncio.get_running_loop()
                except RuntimeError:
                    current_loop = None

                # Only attempt graceful stack closure if running on the same active loop
                if (
                    current_loop is not None
                    and current_loop is session_loop
                    and not current_loop.is_closed()
                ):
                    try:
                        await asyncio.wait_for(stack.aclose(), timeout=3.0)
                    except (Exception, asyncio.CancelledError, BaseException) as exc:
                        logger.debug("[%s] Cleanup notice during disconnect: %s", self.server_name, exc)
                logger.info("[%s] Disconnected session.", self.server_name)

            # Aggressively terminate process tree to eradicate any zombie child processes
            if pid:
                try:
                    get_process_reaper().terminate_tree(pid)
                except Exception as exc:
                    logger.debug("[%s] Notice during process tree termination: %s", self.server_name, exc)

    # ── Tool Discovery & Resolution ──────────────────────────────────────────

    async def _refresh_tools(self) -> List[Dict[str, Any]]:
        """Queries the server for its tool definitions and rebuilds resolution maps."""
        if not self._session:
            return []

        try:
            tools_response = await self._session.list_tools()
            raw_tools = []
            for t in getattr(tools_response, "tools", []):
                # Convert Pydantic Tool model to standard dictionary
                if hasattr(t, "model_dump"):
                    tool_dict = t.model_dump(by_alias=True)
                else:
                    tool_dict = dict(t)
                raw_tools.append(tool_dict)

            self._cached_tools = raw_tools
            self._build_name_map()
            logger.info("[%s] Discovered %d tools.", self.server_name, len(raw_tools))
            return self._cached_tools
        except Exception as exc:
            logger.error("[%s] Error listing tools: %s", self.server_name, exc)
            return []

    def _build_name_map(self) -> None:
        """
        Builds lookup table mapping canonical, lowercase, snake_cased, double-underscored,
        and single-underscored tool names to the server's canonical identifier.
        """
        self._name_map.clear()
        prefix = self.prefix

        for tool in self._cached_tools:
            canon = tool.get("name", "")
            if not canon:
                continue

            snake = re.sub(r"(?<!^)(?=[A-Z])", "_", canon).lower()
            snake = re.sub(r"_+", "_", snake)
            canon_lower = canon.lower()
            stripped = canon.replace("_", "").lower()

            variants = {canon, canon_lower, snake, stripped}

            for v in variants:
                self._name_map[v] = canon
                # Double underscore: windows_mcp__Click
                self._name_map[f"{prefix}{v}"] = canon
                # Single underscore: windows_mcp_Click
                single_p = prefix.rstrip("_") + "_"
                self._name_map[f"{single_p}{v}"] = canon
                # Short server name without -mcp: windows__Click
                short_srv = self.server_name.replace("-mcp", "").replace("_mcp", "")
                self._name_map[f"{short_srv}__{v}"] = canon
                self._name_map[f"{short_srv}_{v}"] = canon

    def resolve_canonical_name(self, name: str) -> Optional[str]:
        """Resolves an incoming tool name (namespaced or bare) to the server's canonical tool name."""
        if not self._name_map and self._cached_tools:
            self._build_name_map()

        res = self._name_map.get(name) or self._name_map.get(name.lower())
        if res:
            return res

        # Fuzzy strip matching
        clean = name.replace("_", "").lower()
        prefixes_to_try = {self.prefix.replace("_", "").lower(), self.server_name.replace("_", "").replace("-", "").lower()}
        s_base = self.server_name.replace("-mcp", "").replace("_mcp", "").replace("_", "").lower()
        prefixes_to_try.add(s_base)

        for p in sorted(prefixes_to_try, key=len, reverse=True):
            if p and clean.startswith(p):
                clean = clean[len(p):]
                break

        for tool in self._cached_tools:
            c = tool.get("name", "")
            if c.replace("_", "").lower() == clean:
                return c
        return None

    async def get_tool_declarations(
        self,
        format_type: str = "gemini",
        use_prefix: bool = True,
    ) -> List[Dict[str, Any]]:
        """
        Generates schema declarations formatted for the target agent/LLM loop.
        Supported formats: 'gemini' (Google GenAI Live), 'openai' (function calling), 'anthropic', 'raw'.
        """
        if not self.is_connected:
            ok = await self.connect()
            if not ok:
                return []

        declarations = []
        for tool in self._cached_tools:
            if format_type == "openai":
                decl = mcp_tool_to_openai_declaration(tool, prefix=self.prefix, use_prefixed_name=use_prefix)
            elif format_type == "anthropic":
                decl = mcp_tool_to_anthropic_declaration(tool, prefix=self.prefix, use_prefixed_name=use_prefix)
            elif format_type == "raw":
                decl = dict(tool)
                if use_prefix:
                    decl["name"] = f"{self.prefix}{tool.get('name')}"
            else:
                decl = mcp_tool_to_gemini_declaration(tool, prefix=self.prefix, use_prefixed_name=use_prefix)

            declarations.append(decl)
            fn_name = decl["name"] if "name" in decl else decl.get("function", {}).get("name", "")
            if fn_name:
                self._name_map[fn_name] = tool.get("name", "")
                self._name_map[fn_name.lower()] = tool.get("name", "")

        return declarations

    # ── Tool Execution & Self-Correction Feedback ─────────────────────────────

    async def call_tool(
        self,
        tool_name: str,
        arguments: Optional[Dict[str, Any]] = None,
        timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Executes a tool on this MCP server and returns structured feedback.
        Feeds back stdout/stderr/error logs to allow LLM self-correction.
        Automatically reconnects if the session was created on a previous or closed event loop.
        """
        canonical = self.resolve_canonical_name(tool_name) or tool_name
        args = arguments or {}
        call_timeout = timeout or self.config.timeout_seconds

        # Allow at most 2 attempts (first attempt + 1 auto-recovery on transport/loop drop)
        for attempt in range(2):
            if not self.is_connected:
                ok = await self.connect()
                if not ok or not self._session:
                    return {
                        "success": False,
                        "is_error": True,
                        "error": f"Failed to connect to MCP server '{self.server_name}'.",
                        "output": f"[Server Offline] MCP server '{self.server_name}' could not be reached.",
                    }

            session = self._session
            if session is None:
                return {
                    "success": False,
                    "is_error": True,
                    "error": f"Session for MCP server '{self.server_name}' is not initialized.",
                    "output": f"[Server Offline] MCP server '{self.server_name}' session unavailable.",
                }

            t_start = time.perf_counter()
            try:
                res = await asyncio.wait_for(
                    session.call_tool(canonical, args),
                    timeout=call_timeout,
                )

                is_err = getattr(res, "is_error", False) or getattr(res, "isError", False)
                content_items = getattr(res, "content", []) or []

                output_texts = []
                structured_data = None

                for item in content_items:
                    if hasattr(item, "text") and item.text:
                        output_texts.append(item.text)
                        # Attempt JSON parse for rich structured responses
                        if structured_data is None and item.text.strip().startswith(("{", "[")):
                            try:
                                structured_data = json.loads(item.text)
                            except Exception:
                                pass
                    elif hasattr(item, "data"):
                        item_type = getattr(item, "type", "") or ""
                        mime = getattr(item, "mimeType", "") or getattr(item, "mime_type", "") or ""
                        if "image" in str(item_type).lower() or "image" in str(mime).lower():
                            data_len = len(item.data) if hasattr(item.data, "__len__") else 0
                            output_texts.append(f"[Image captured: mime={mime or 'image/png'}, size={data_len} bytes]")
                        else:
                            raw_s = str(item.data)
                            if len(raw_s) > 2048:
                                raw_s = raw_s[:2048] + "... [truncated binary payload]"
                            output_texts.append(raw_s)

                if not output_texts or (len(output_texts) == 1 and output_texts[0].strip() in ("[]", "{}", "None")):
                    output_str = f"Tool '{canonical}' executed successfully with zero results."
                else:
                    output_str = "\n".join(output_texts)

                duration_ms = (time.perf_counter() - t_start) * 1000.0

                # Persist tool execution logs and media assets to .config/.mcp
                saved_images = []
                try:
                    from tools.mcp.bridge.storage import MCPStorage
                    storage = MCPStorage.get_instance()
                    saved_images = await storage.record_tool_call(
                        server=self.server_name,
                        tool=canonical,
                        arguments=args,
                        content_items=content_items,
                        output_texts=output_texts,
                        structured_data=structured_data,
                        is_error=is_err,
                        duration_ms=duration_ms,
                    )
                    if saved_images:
                        paths_str = "\n".join(f"[Local Image Asset: {m['file_path']}]" for m in saved_images)
                        output_str = f"{output_str}\n\n{paths_str}"
                except Exception as storage_err:
                    logger.debug("[%s] Notice recording tool storage: %s", self.server_name, storage_err)

                # Return envelope designed for autonomous agent loops and LLM self-correction
                return {
                    "success": not is_err,
                    "is_error": is_err,
                    "tool": canonical,
                    "server": self.server_name,
                    "output": output_str,
                    "data": structured_data,
                    "error": output_str if is_err else None,
                    "saved_images": [m["file_path"] for m in saved_images],
                }

            except asyncio.TimeoutError:
                duration_ms = (time.perf_counter() - t_start) * 1000.0
                err_msg = f"Tool '{canonical}' timed out after {call_timeout}s."
                logger.warning("[%s] %s", self.server_name, err_msg)
                try:
                    from tools.mcp.bridge.storage import MCPStorage
                    await MCPStorage.get_instance().record_tool_call(
                        server=self.server_name,
                        tool=canonical,
                        arguments=args,
                        content_items=[],
                        output_texts=[err_msg],
                        structured_data=None,
                        is_error=True,
                        duration_ms=duration_ms,
                    )
                except Exception:
                    pass
                # If timeout occurred when the session loop closed, clean up state
                if not self.is_connected:
                    self._session = None
                    self._stack = None
                    self._session_loop = None
                return {
                    "success": False,
                    "is_error": True,
                    "tool": canonical,
                    "server": self.server_name,
                    "error": err_msg,
                    "output": f"[Timeout] {err_msg} Consider reducing parameters or increasing timeout.",
                }
            except MCPError as mcp_err:
                mcp_str = f"{type(mcp_err).__name__}: {mcp_err}".lower()
                is_closed_err = "connection closed" in mcp_str or "closed" in mcp_str
                if is_closed_err:
                    self._session = None
                    self._stack = None
                    self._session_loop = None
                    if attempt == 0:
                        logger.warning(
                            "[%s] MCP connection closed calling '%s'. Auto-reconnecting on active loop (attempt 2/2)...",
                            self.server_name,
                            canonical,
                        )
                        continue

                logger.error("[%s] MCP Error calling '%s': %s", self.server_name, canonical, mcp_err)
                return {
                    "success": False,
                    "is_error": True,
                    "tool": canonical,
                    "server": self.server_name,
                    "error": str(mcp_err),
                    "output": f"[MCP Protocol Error in {canonical}] {mcp_err}. Review arguments to self-correct.",
                }
            except Exception as exc:
                err_str = f"{type(exc).__name__}: {exc}".lower()
                is_loop_or_transport_err = (
                    "event loop is closed" in err_str
                    or "closedresource" in err_str
                    or "brokenresource" in err_str
                    or "endofstream" in err_str
                    or "connection" in err_str
                    or "broken pipe" in err_str
                    or "cannot call write() on a closed" in err_str
                    or "channel is closed" in err_str
                    or "closed" in err_str
                )

                if is_loop_or_transport_err and attempt == 0:
                    logger.warning(
                        "[%s] Transport/loop failure calling '%s' (%s). Auto-reconnecting on active loop (attempt 2/2)...",
                        self.server_name,
                        canonical,
                        exc,
                    )
                    self._session = None
                    self._stack = None
                    self._session_loop = None
                    continue

                logger.error("[%s] Unexpected error calling '%s': %s", self.server_name, canonical, exc, exc_info=True)
                if is_loop_or_transport_err:
                    self._session = None
                    self._stack = None
                    self._session_loop = None

                return {
                    "success": False,
                    "is_error": True,
                    "tool": canonical,
                    "server": self.server_name,
                    "error": str(exc),
                    "output": f"[Execution Error in {canonical}] {exc}. Please verify tool input arguments.",
                }

        return {
            "success": False,
            "is_error": True,
            "tool": canonical,
            "server": self.server_name,
            "error": f"Failed to execute tool '{canonical}' after retry attempts.",
            "output": f"[Execution Failure] Tool '{canonical}' on '{self.server_name}' failed to complete.",
        }

    async def dispatch_tool(self, name: str, arguments: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Alias for call_tool for dispatcher consistency."""
        return await self.call_tool(name, arguments)

    # ── Dynamic Pythonic Attribute Proxy (__getattr__) ────────────────────────

    def __getattr__(self, name: str) -> Callable[..., Any]:
        """
        Enables calling ANY tool directly as a Python method dynamically!
        Example:
            `await bridge.Click(loc=[100, 200])`
            `await bridge.create_issue(title="Bug", body="...")`
            `await bridge.search_contacts(query="Alex")`
        """
        if name.startswith("_"):
            raise AttributeError(f"'{self.__class__.__name__}' object has no attribute '{name}'")

        async def _dynamic_tool_caller(*args, **kwargs) -> Dict[str, Any]:
            tool_args = dict(kwargs)
            if args:
                if len(args) == 1 and isinstance(args[0], dict):
                    tool_args.update(args[0])
                elif len(args) == 1:
                    canon = self.resolve_canonical_name(name) or name
                    tool_info = next((t for t in self._cached_tools if t.get("name") == canon), None)
                    if tool_info:
                        props = (tool_info.get("inputSchema") or tool_info.get("input_schema") or {}).get("properties", {})
                        if props:
                            first_prop = list(props.keys())[0]
                            tool_args[first_prop] = args[0]
                        else:
                            tool_args["value"] = args[0]
                    else:
                        tool_args["query"] = args[0]

            return await self.call_tool(name, tool_args)

        return _dynamic_tool_caller


__all__ = [
    "GenericMCPBridge",
]
