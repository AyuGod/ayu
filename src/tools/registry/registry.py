"""
Cycle-Safe Central Tool Registry (registry.py).

Each built-in tool module under ``tools.builtins`` (and ``tools.registry.private``)
imports ``registry`` from this module and calls ``registry.register(...)`` at import
time to declare its canonical schema, execution handler, scope, toolset, and
optional availability check.

Import cycle rule:
    ``registry.py`` MUST NOT import ``tool.py``, ``dispatcher.py``, or any
    tool implementation module at top level.
"""

from __future__ import annotations

import copy
import importlib
import logging
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger("AYU.Tools.RegistryCore")

_BUILTIN_TOOL_MODULES: tuple[str, ...] = (
    "tools.builtins.file_tools",
    "tools.builtins.skill_creation_tool",
    "tools.builtins.exec_tools",
    "tools.builtins.web_tools",
    "tools.builtins.clarify_tool",
    "tools.builtins.memory_tools",
    "tools.builtins.system_tools",
    "tools.builtins.globe_tools",
    "tools.builtins.orbital_tools",
    "tools.builtins.hud_tools",
    "tools.builtins.social_tools",
    "tools.builtins.env_config_tool",
    "tools.builtins.phone_adb_tool",
    "tools.builtins.whatsapp_allowlist_tool",
)


@dataclass
class ToolEntry:
    """Single registered tool entry uniting schema metadata and execution handler."""

    name: str
    schema: dict[str, Any]
    handler: Callable[..., Any] | None = None
    scope: str = "all"
    toolset: str = "core"
    source: str = "native"
    behavior: str = "NON_BLOCKING"
    check_fn: Callable[[], bool] | None = None
    requires_env: tuple[str, ...] = ()
    extra: dict[str, Any] = field(default_factory=dict)

    def to_canonical_spec(self) -> dict[str, Any]:
        """Return a fresh canonical tool declaration dict compatible with ``tool.py``."""
        spec = copy.deepcopy(self.schema)
        spec["name"] = self.name
        spec.setdefault("description", "")
        spec.setdefault("parameters", {"type": "object", "properties": {}})
        spec["behavior"] = self.behavior or spec.get("behavior", "NON_BLOCKING")
        spec["scope"] = self.scope
        spec["source"] = self.source
        if self.toolset:
            spec.setdefault("toolset", self.toolset)
        for k, v in self.extra.items():
            if k not in spec:
                spec[k] = copy.deepcopy(v)
        return spec


class ToolRegistry:
    """Thread-safe central registry for AYU built-in, private, and dynamic tools."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._entries: dict[str, ToolEntry] = {}
        self._discovered: bool = False

    def register(
        self,
        name: str,
        *,
        schema: dict[str, Any],
        handler: Callable[..., Any] | None = None,
        scope: str | None = None,
        toolset: str = "core",
        source: str | None = None,
        behavior: str | None = None,
        check_fn: Callable[[], bool] | None = None,
        requires_env: Iterable[str] = (),
        allow_override: bool = True,
        **extra: Any,
    ) -> ToolEntry:
        """Register or update a tool's schema and handler."""
        clean_name = (name or "").strip()
        if not clean_name:
            raise ValueError("Tool name must be non-empty.")

        clean_schema = copy.deepcopy(schema)
        clean_schema["name"] = clean_name
        resolved_scope = str(scope or clean_schema.get("scope") or "all").lower().strip() or "all"
        resolved_source = str(source or clean_schema.get("source") or "native").lower().strip() or "native"
        resolved_behavior = str(behavior or clean_schema.get("behavior") or "NON_BLOCKING").strip() or "NON_BLOCKING"

        merged_extra: dict[str, Any] = dict(extra)
        for passthrough_key in ("tier", "mcp_mirror", "server_name"):
            if passthrough_key in clean_schema and passthrough_key not in merged_extra:
                merged_extra[passthrough_key] = clean_schema[passthrough_key]

        entry = ToolEntry(
            name=clean_name,
            schema=clean_schema,
            handler=handler,
            scope=resolved_scope,
            toolset=toolset,
            source=resolved_source,
            behavior=resolved_behavior,
            check_fn=check_fn,
            requires_env=tuple(requires_env),
            extra=merged_extra,
        )

        with self._lock:
            existing = self._entries.get(clean_name)
            if existing is not None and not allow_override:
                return existing
            self._entries[clean_name] = entry
        return entry

    def unregister(self, name: str) -> bool:
        """Remove a registered tool by name."""
        clean_name = (name or "").strip()
        with self._lock:
            return self._entries.pop(clean_name, None) is not None

    def get(self, name: str) -> ToolEntry | None:
        """Return the ``ToolEntry`` for ``name`` if registered."""
        clean_name = (name or "").strip()
        with self._lock:
            return self._entries.get(clean_name)

    def get_handler(self, name: str) -> Callable[..., Any] | None:
        """Return the registered execution handler for ``name`` if any."""
        entry = self.get(name)
        return entry.handler if entry is not None else None

    def is_available(self, name: str) -> bool:
        """Evaluate optional ``check_fn`` for ``name``; returns True when no check_fn is set."""
        entry = self.get(name)
        if entry is None:
            return False
        if entry.check_fn is None:
            return True
        try:
            return entry.check_fn()
        except Exception as exc:
            logger.debug("[ToolRegistry] Availability check failed for '%s': %s", name, exc)
            return False

    def list_entries(
        self,
        scope: str = "all",
        *,
        include_unavailable: bool = False,
        source: str | None = None,
    ) -> list[ToolEntry]:
        """Return registered entries matching ``scope`` (and optional ``source``)."""
        clean_scope = (scope or "all").lower().strip()
        with self._lock:
            entries = list(self._entries.values())

        out: list[ToolEntry] = []
        for entry in entries:
            if source is not None and entry.source != source:
                continue
            if clean_scope != "all" and entry.scope != "all" and entry.scope != clean_scope:
                continue
            if not include_unavailable and not self.is_available(entry.name):
                continue
            out.append(entry)
        return out

    def list_names(self, scope: str = "all", *, source: str | None = None) -> list[str]:
        """Return names of registered entries matching ``scope``."""
        return [e.name for e in self.list_entries(scope=scope, source=source)]

    def discover_builtin_tools(self, *, force_reload: bool = False) -> int:
        """Import all built-in and private tool modules so they self-register."""
        with self._lock:
            if self._discovered and not force_reload:
                return len(self._entries)

            for mod_name in _BUILTIN_TOOL_MODULES:
                try:
                    mod = importlib.import_module(mod_name)
                    if force_reload:
                        importlib.reload(mod)
                except Exception as exc:
                    logger.warning("[ToolRegistry] Failed to load builtin module '%s': %s", mod_name, exc)

            try:
                from tools.registry.private import get_private_tool_definitions
                get_private_tool_definitions()
            except Exception as exc:
                logger.debug("[ToolRegistry] Private tool discovery note: %s", exc)

            self._discovered = True
            return len(self._entries)


registry = ToolRegistry()

__all__ = [
    "ToolEntry",
    "ToolRegistry",
    "_BUILTIN_TOOL_MODULES",
    "registry",
]

