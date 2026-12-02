"""
MGC Plug-and-Use Universal Gateway Adapter
══════════════════════════════════════════
Zero-config, zero-hardcoding entry point allowing ANY codebase to mount MGC
for automatic message discovery, chain processing, outbound replies, and hooks.

Usage:
    from mgc.adapter import MgcAdapter
    mgc = MgcAdapter.auto(project_root=".")
    mgc.mount(app)                   # optional FastAPI/Starlette/ASGI app
    mgc.on_message(my_handler)       # clean Envelope callback (direction + provenance)
    mgc.reply("whatsapp", "Alice", "Hello")
"""

from __future__ import annotations

import logging
import os
import pathlib
import threading
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional

from . import mgcfile
from .core import Gateway, Registry
from .scan.detectors import (
    DiscoveryItem,
    discover_routes_and_outbound,
    discover_sqlite_chat_stores,
    load_detector_rules,
)
from .sinks import register_on_message_hook, unregister_on_message_hook
from .sources import SqliteBridgeSource, get_source_manager

logger = logging.getLogger("mgc.adapter")


@dataclass
class DiscoverySummary:
    root: pathlib.Path
    mgc_dir: pathlib.Path
    sqlite_bridges: List[DiscoveryItem] = field(default_factory=list)
    mcp_servers: List[Dict[str, Any]] = field(default_factory=list)
    routes: List[DiscoveryItem] = field(default_factory=list)
    outbound_callables: List[DiscoveryItem] = field(default_factory=list)


class MgcAdapter:
    """
    Universal plug-and-use facade over MGC Gateway, Bandit taps, Discovery, and Bridges.
    Works across arbitrary Python, JS/TS, Go, MCP, and SQLite-backed codebases with no hardcoding.
    """

    def __init__(
        self,
        gateway: Gateway,
        *,
        project_root: Optional[pathlib.Path | str] = None,
        owner_aliases: Optional[Iterable[str]] = None,
        auto_patch: bool = False,
    ):
        self.gateway = gateway
        self.project_root = mgcfile.find_project_root(project_root) if project_root else mgcfile.find_project_root()
        self.auto_patch = bool(auto_patch)
        self._user_hooks: List[Callable[[Dict[str, Any]], Any]] = []
        self._discovery: Optional[DiscoverySummary] = None
        self._started = False
        self._lock = threading.RLock()

        if owner_aliases:
            aliases = ", ".join(a.strip() for a in owner_aliases if a and a.strip())
            if aliases:
                if not self.gateway.cp.has_section("identity"):
                    self.gateway.cp.add_section("identity")
                self.gateway.cp.set("identity", "owner_aliases", aliases)

        self._load_entrypoints()

    def _load_entrypoints(self) -> None:
        """Load optional third-party plugins via standard `mgc.plugins` entry points."""
        try:
            from importlib import metadata
            eps = metadata.entry_points(group="mgc.plugins")
            for ep in eps:
                try:
                    plugin = ep.load()
                    if hasattr(plugin, "register") and callable(plugin.register):
                        plugin.register(self)
                    elif callable(plugin):
                        plugin(self)
                except Exception as exc:
                    logger.debug("[MgcAdapter] Plugin '%s' skipped: %s", ep.name, exc)
        except Exception:
            pass

    @classmethod
    def auto(
        cls,
        project_root: str | pathlib.Path = ".",
        *,
        mgc_dir: Optional[str | pathlib.Path] = None,
        owner_aliases: Optional[Iterable[str]] = None,
        start_sources: bool = False,
        offline: bool = True,
        auto_patch: bool = False,
        write_stubs: bool = True,
        quiet_alerts: bool = False,
    ) -> "MgcAdapter":
        """
        One-line portable setup for any codebase:
          1. Resolves single deterministic MGC config dir (`.config/mgc` or `.mgc`).
          2. Runs non-invasive discovery (MCP servers, SQLite chat DBs, routes, outbound fns).
          3. Auto-registers discovered SQLite bridge pollers & outbound callables.
        """
        if mgc_dir is not None:
            os.environ["MGC_HOME"] = str(pathlib.Path(mgc_dir).expanduser().resolve())
        root = pathlib.Path(project_root).expanduser().resolve()
        mgcfile.set_workspace(root, ensure=write_stubs)

        Gateway._instance = None
        reg = Registry()
        gw = Gateway(reg)
        adapter = cls(gw, project_root=root, owner_aliases=owner_aliases, auto_patch=auto_patch)
        adapter.discover(write_stubs=write_stubs, offline=offline, quiet_alerts=quiet_alerts)
        if start_sources:
            adapter.start()
        return adapter

    def discover(
        self,
        *,
        write_stubs: bool = True,
        offline: bool = True,
        quiet_alerts: bool = False,
    ) -> DiscoverySummary:
        """Runs modular zero-hardcoding discovery over `self.project_root`."""
        with self._lock:
            rules = load_detector_rules(mgcfile.MGC_DIR)
            bridges = discover_sqlite_chat_stores(self.project_root, rules=rules)
            routes, outbounds = discover_routes_and_outbound(self.project_root, rules=rules)
            mcp_srvs: List[Dict[str, Any]] = []

            if write_stubs:
                try:
                    from .scan.mgc_scanner import run_full_scan
                    rep = run_full_scan(
                        self.gateway,
                        root_path=self.project_root,
                        offline=offline,
                        annotate=self.auto_patch,
                        quiet_alerts=quiet_alerts,
                    )
                    mcp_srvs = rep.get("config_scan", {}).get("mcp_servers_detected", [])
                except Exception as exc:
                    logger.debug("[MgcAdapter] Scanner note: %s", exc)

            # Register discovered SQLite chat bridge stores dynamically in SourceManager
            src_mgr = get_source_manager()
            for br in bridges:
                h = br.hints
                db_abs = self.project_root / h["db_path"]
                source = SqliteBridgeSource(
                    platform=br.platform,
                    db_path=db_abs,
                    table=h["table"],
                    id_col=h["id_col"],
                    chat_col=h["chat_col"],
                    sender_col=h["sender_col"],
                    text_col=h["text_col"],
                    ts_col=h["ts_col"],
                    from_me_col=h.get("from_me_col", ""),
                    direction_col=h.get("direction_col", ""),
                    chats_table=h.get("chats_table", ""),
                    owner_aliases=self.gateway.owner_aliases(),
                )
                src_mgr.register_source(br.name, source)

            # Register discovered in-process Python outbound callables safely (when single clear handler per platform)
            by_plat: Dict[str, List[DiscoveryItem]] = {}
            for ob in outbounds:
                by_plat.setdefault(ob.platform, []).append(ob)
            for plat, items in by_plat.items():
                if plat != "generic" and len(items) == 1:
                    item = items[0]
                    self.gateway.register_outbound(plat, self._lazy_import_callable(item.symbol, item.file_path))

            self._discovery = DiscoverySummary(
                root=self.project_root,
                mgc_dir=mgcfile.MGC_DIR,
                sqlite_bridges=bridges,
                mcp_servers=mcp_srvs,
                routes=routes,
                outbound_callables=outbounds,
            )
            return self._discovery

    @staticmethod
    def _lazy_import_callable(spec: str, file_path: Optional[pathlib.Path] = None) -> Callable[..., Any]:
        mod_name, _, fn_name = spec.partition(":")

        def _invoke(
            target: str = "",
            text: str = "",
            thread_id: str = "",
            metadata: Optional[Dict[str, Any]] = None,
            **kwargs: Any,
        ) -> Any:
            import importlib
            import importlib.util
            from .core import invoke_outbound_callable

            try:
                mod = importlib.import_module(mod_name)
            except ImportError:
                if file_path is None or not file_path.is_file():
                    raise
                mod_key = f"_mgc_dyn_{abs(hash(str(file_path)))}"
                mspec = importlib.util.spec_from_file_location(mod_key, file_path)
                if mspec is None or mspec.loader is None:
                    raise
                mod = importlib.util.module_from_spec(mspec)
                mspec.loader.exec_module(mod)
            fn = getattr(mod, fn_name)
            eff_target = target or str(kwargs.get("recipient") or kwargs.get("to") or "")
            eff_text = text or str(kwargs.get("message") or kwargs.get("body") or "")
            return invoke_outbound_callable(
                fn,
                target=eff_target,
                text=eff_text,
                thread_id=thread_id,
                metadata=metadata or kwargs,
            )

        return _invoke

    def on_message(self, callback: Callable[[Dict[str, Any]], Any]) -> Callable[[Dict[str, Any]], Any]:
        """Subscribe a callback receiving normalized MGC envelopes (including direction & provenance)."""
        register_on_message_hook(callback)
        if callback not in self._user_hooks:
            self._user_hooks.append(callback)
        return callback

    def register_outbound(self, platform_or_source: str, handler: Callable[..., Any]) -> None:
        self.gateway.register_outbound(platform_or_source, handler)

    def ingest(self, envelope: Dict[str, Any]) -> Dict[str, Any]:
        return self.gateway.ingest_envelope(envelope)

    def reply(
        self,
        platform_or_source: str,
        target: str,
        text: str,
        *,
        thread_id: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        attachments: Optional[List[Any]] = None,
    ) -> Dict[str, Any]:
        return self.gateway.reply(
            platform_or_source,
            target,
            text,
            thread_id=thread_id,
            metadata=metadata,
            attachments=attachments,
        )

    def mount(self, app: Any) -> Any:
        """
        Mounts MGC FastAPI routers (`/api/ingress/chat`, `/ingest/{source_id}`) and
        non-invasive ASGI middleware onto any FastAPI/Starlette application.
        """
        try:
            from .chat import router as chat_router
            if chat_router is not None and hasattr(app, "include_router"):
                app.include_router(chat_router)
        except Exception:
            pass
        try:
            from .server import app as mgc_app
            for route in getattr(mgc_app, "routes", ()):
                path = getattr(route, "path", "")
                if path.startswith(("/ingest/", "/send/", "/reply/", "/status", "/health", "/metrics")):
                    if hasattr(app, "router") and hasattr(app.router, "routes"):
                        if not any(getattr(r, "path", None) == path for r in app.router.routes):
                            app.router.routes.append(route)
        except Exception:
            pass
        try:
            from .hooks.asgi_tap import BanditAsgiTap
            if hasattr(app, "add_middleware"):
                app.add_middleware(BanditAsgiTap)
        except Exception:
            pass
        return app

    def start(self) -> None:
        if not self._started:
            get_source_manager().start_all()
            self._started = True

    def stop(self) -> None:
        if self._started:
            get_source_manager().stop_all()
            self._started = False
        for h in list(self._user_hooks):
            unregister_on_message_hook(h)
        self._user_hooks.clear()
        try:
            from .core import Gateway
            if Gateway._instance is self.gateway:
                Gateway._instance = None
        except Exception:
            pass
        try:
            from .messages_db import MessagesDBManager
            MessagesDBManager.reset_instance()
        except Exception:
            pass
        try:
            from . import mgcfile
            if mgcfile.MGC_DIR != mgcfile.get_mgc_dir(None):
                mgcfile.set_workspace(None, ensure=False)
        except Exception:
            pass
