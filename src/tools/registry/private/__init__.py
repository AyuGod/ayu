"""
Dynamic Private Tools Registry & Plugin Auto-Discovery (private/__init__.py).

Provides completely decoupled, dynamic loading of private and optional tools:
1. Auto-discovers all tool modules inside `src/tools/registry/private/`.
2. Gathers tool definitions without hardcoding module or tool names in core files.
3. Routes tool dispatching to the responsible private module dynamically.
4. Zero failure impact: If no private modules exist, core AYU functions 100% normally.
"""

from __future__ import annotations

import importlib
import inspect
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from core.config import TOOLS_REGISTRY_PRIVATE_DIR as _PRIVATE_DIR

logger = logging.getLogger("AYU.Tools.Registry.Private")

# Registry caches
_PRIVATE_TOOL_DEFINITIONS: list[dict[str, Any]] = []
_PRIVATE_TOOL_HANDLERS: dict[str, Callable[..., Any]] = {}
_INITIALIZED: bool = False


def _discover_private_tools(force_reload: bool = False) -> None:
    """Dynamically imports all modules in private/ and indexes their tools."""
    global _PRIVATE_TOOL_DEFINITIONS, _PRIVATE_TOOL_HANDLERS, _INITIALIZED

    if _INITIALIZED and not force_reload:
        return

    definitions: list[dict[str, Any]] = []
    handlers: dict[str, Callable[..., Any]] = {}

    for file_path in _PRIVATE_DIR.glob("*.py"):
        if file_path.name.startswith("__"):
            continue

        module_name = f"tools.registry.private.{file_path.stem}"
        try:
            mod = importlib.import_module(module_name)
            if force_reload:
                importlib.reload(mod)

            # Discover tool definitions
            defs: list[dict[str, Any]] = []
            if hasattr(mod, "TOOL_DEFINITIONS") and isinstance(mod.TOOL_DEFINITIONS, list):
                defs = mod.TOOL_DEFINITIONS
            else:
                for attr_name in dir(mod):
                    if attr_name.endswith("_TOOL_DEFINITIONS") and isinstance(getattr(mod, attr_name), list):
                        defs = getattr(mod, attr_name)
                        break

            # Discover executor callable
            handler: Callable[..., Any] | None = None
            if hasattr(mod, "execute_tool") and callable(mod.execute_tool):
                handler = mod.execute_tool
            else:
                for attr_name in dir(mod):
                    if (attr_name.startswith("execute_") or attr_name.startswith("dispatch_")) and callable(getattr(mod, attr_name)):
                        handler = getattr(mod, attr_name)
                        break

            if defs and handler:
                from tools.registry.registry import registry

                for t in defs:
                    t_name = t.get("name")
                    if t_name:
                        definitions.append(t)
                        handlers[t_name] = handler

                        def _make_wrapper(fn: Callable[..., Any], bound_name: str) -> Callable[..., Any]:
                            if inspect.iscoroutinefunction(fn):
                                async def _async_wrap(args: dict[str, Any], context: dict[str, Any] | None = None) -> Any:
                                    return await fn(bound_name, args, context=context)
                                return _async_wrap

                            def _sync_wrap(args: dict[str, Any], context: dict[str, Any] | None = None) -> Any:
                                return fn(bound_name, args, context=context)
                            return _sync_wrap

                        registry.register(
                            t_name,
                            schema=t,
                            handler=_make_wrapper(handler, t_name),
                            scope=str(t.get("scope") or "all").lower().strip(),
                            toolset="private",
                            source="private",
                        )
                logger.debug("[PrivateTools] Auto-discovered %d tools from '%s'", len(defs), file_path.name)

        except Exception as exc:
            logger.warning("[PrivateTools] Notice: Could not load private module '%s': %s", file_path.name, exc)

    _PRIVATE_TOOL_DEFINITIONS = definitions
    _PRIVATE_TOOL_HANDLERS = handlers
    _INITIALIZED = True


def get_private_tool_definitions() -> list[dict[str, Any]]:
    """Returns all dynamically discovered private tool definitions."""
    _discover_private_tools()
    return list(_PRIVATE_TOOL_DEFINITIONS)


def is_private_tool(tool_name: str) -> bool:
    """Checks whether a given tool name belongs to any registered private module."""
    _discover_private_tools()
    return tool_name in _PRIVATE_TOOL_HANDLERS


async def dispatch_private_tool(
    tool_name: str,
    args: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Dynamically dispatches execution to the corresponding private module handler."""
    _discover_private_tools()
    handler = _PRIVATE_TOOL_HANDLERS.get(tool_name)

    if not handler:
        return {
            "success": False,
            "error": f"Private tool '{tool_name}' handler not found.",
        }

    try:
        if inspect.iscoroutinefunction(handler):
            return await handler(tool_name, args, context=context)
        return handler(tool_name, args, context=context)
    except Exception as exc:
        logger.error("[PrivateTools] Execution error for '%s': %s", tool_name, exc, exc_info=True)
        return {
            "success": False,
            "tool": tool_name,
            "error": str(exc),
        }

