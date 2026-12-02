"""
A.Y.U. Host Bridge — Wiring Standalone CognitiveAdapter & MgcAdapter into A.Y.U.
════════════════════════════════════════════════════════════════════════════════
All A.Y.U.-specific filesystem layout, UI callbacks, voice-session hooks,
tool dispatcher confirmation/provenance policies, and messaging transports live HERE.
Neither `src/brain/cognitive` nor `src/mgc` imports anything from `src/core` or `actions`.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import weakref
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Union

from brain.cognitive.adapter import CognitiveAdapter, ToolAuthorization
from brain.cognitive.core.config import CognitiveConfig, EmbedderSpec, set_cognitive_config
from brain.cognitive.ports import (
    CallWatcherPort,
    DefaultLocalSensorPort,
)
from brain.cognitive.security.provenance import Prov
from core.config import (
    AYU_DIR,
    COGNITIVE_DB_PATH,
    DOT_CONFIG_DIR,
    LOGS_DIR,
    MODELS_DIR,
    PROJECT_ROOT,
    SETTINGS_FILE,
)
from core.situation import (
    get_proactive_adapter,
    get_situation_engine,
    reset_situation_runtime,
)
from mgc.adapter import MgcAdapter
from mgc.scan.detectors import load_detector_rules

logger = logging.getLogger("AYU.CognitiveBridge")


class _AyuDeliveryPort:
    """Routes CognitiveAdapter deliveries to live speech engine and/or dashboard UI."""

    def __init__(self, bridge: "AyuCognitiveBridge") -> None:
        self._bridge = bridge

    def deliver(self, payload: Dict[str, Any]) -> None:
        self._bridge._handle_delivery(payload)


class _AyuConfirmationPort:
    """Bridges L2 confirmation prompts through an active UI (if mounted), failing closed otherwise."""

    def __init__(self, bridge: "AyuCognitiveBridge") -> None:
        self._bridge = bridge

    def request_confirmation(
        self,
        action_type: str,
        args: Dict[str, Any],
        reason: str,
        why_card: Optional[Dict[str, Any]] = None,
        token: Optional[str] = None,
    ) -> bool:
        return self._bridge._request_ui_confirmation(action_type, args, reason, why_card, token)


class AyuCallWatcherAdapter:
    """Host-side CallWatcherPort backed by OS Win32/ConsentStore hardware probes."""

    def __init__(self) -> None:
        self._active = False

    def start(self) -> None:
        self._active = True

    def stop(self) -> None:
        self._active = False

    def is_in_call(self) -> bool:
        try:
            from brain.awareness.proactive.hooks.hardware_hooks import read_hardware_call_state
            return bool(read_hardware_call_state().get("active_call", False))
        except Exception:
            return False


def build_ayu_cognitive_config(workspace_root: Optional[Union[str, Path]] = None) -> CognitiveConfig:
    """Builds dynamic CognitiveConfig from A.Y.U. workspace layout & app_settings.json."""
    root = Path(workspace_root).resolve() if workspace_root else PROJECT_ROOT
    ayu_dir = root / ".logs" / ".ayu" if workspace_root else AYU_DIR
    logs_dir = ayu_dir / "logs" if workspace_root else LOGS_DIR
    cfg_dir = root / ".config" / "cognitive" if workspace_root else (DOT_CONFIG_DIR / "cognitive")
    models_dir = root / ".config" / "models" if workspace_root else MODELS_DIR

    # Auto-pick semantic ONNX embedder model (prefers multilingual-e5-small when present)
    embed_dir = models_dir / "multilingual-e5-small"
    if embed_dir.is_dir():
        embed_spec = EmbedderSpec.from_dir(embed_dir)
    else:
        embed_spec = EmbedderSpec(provider="auto")

    settings: Dict[str, Any] = {}
    settings_path = (root / ".config" / "config" / "user" / "app_settings.json") if workspace_root else SETTINGS_FILE
    if settings_path.is_file():
        try:
            loaded = json.loads(settings_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                settings = loaded
        except Exception:
            pass

    cog_sec = settings.get("cognitive", {}) if isinstance(settings.get("cognitive"), dict) else {}
    owner_aliases = tuple(
        cog_sec.get("owner_aliases")
        or [settings.get("user_name") or "Boss", "owner", "me", "AYU"]
    )
    db_path = (
        (root / "src" / "brain" / "cognitive" / "cognitive.db")
        if workspace_root
        else COGNITIVE_DB_PATH
    )
    db_path.parent.mkdir(parents=True, exist_ok=True)
    return CognitiveConfig(
        data_dir=ayu_dir,
        db_path=db_path,
        journal_path=ayu_dir / "cognitive_journal.jsonl",
        log_path=logs_dir / "cognitive.jsonl",
        config_file=cfg_dir / "knobs.json",
        timezone=str(cog_sec.get("timezone", "Asia/Kolkata")),
        focus_strictness=float(cog_sec.get("focus_strictness", 0.60)),
        hourly_budget_max=int(cog_sec.get("hourly_budget_max", 3)),
        privacy_mode=str(cog_sec.get("privacy_mode", "HYBRID")),
        owner_aliases=owner_aliases,
        embedder=embed_spec,
    )


class AyuCognitiveBridge:
    """
    Single A.Y.U. orchestration bridge owning CognitiveAdapter + MgcAdapter lifecycle,
    proactive voice/UI routing, tool confirmation, hybrid recall, and MGC unified messaging.
    """

    def __init__(
        self,
        workspace_root: Optional[Union[str, Path]] = None,
        *,
        in_memory: bool = False,
        offline_scan: bool = True,
        start_mgc_sources: bool = False,
    ) -> None:
        self._lock = threading.RLock()
        self.workspace_root = Path(workspace_root).resolve() if workspace_root else PROJECT_ROOT

        cfg = build_ayu_cognitive_config(self.workspace_root if workspace_root else None)
        if in_memory:
            cfg.db_path = ":memory:"  # type: ignore[assignment]
        set_cognitive_config(cfg)
        self.config = cfg

        self.sensor = DefaultLocalSensorPort()
        self._speech_engines: "weakref.WeakSet[Any]" = weakref.WeakSet()
        self._ui_ref: Any = None
        self._recent_deliveries: List[Dict[str, Any]] = []
        self._delivery_listeners: List[Callable[[Dict[str, Any]], Any]] = []

        self.cognitive = CognitiveAdapter(
            config=cfg,
            sensor=self.sensor,
            delivery=_AyuDeliveryPort(self),
            confirmation=_AyuConfirmationPort(self),
        )

        mgc_dir = (self.workspace_root / ".config" / "mgc") if workspace_root else (DOT_CONFIG_DIR / "mgc")
        self.mgc = MgcAdapter.auto(
            project_root=self.workspace_root,
            mgc_dir=mgc_dir,
            owner_aliases=cfg.owner_aliases,
            start_sources=start_mgc_sources,
            offline=offline_scan,
            auto_patch=False,
            write_stubs=not in_memory,
            quiet_alerts=True,
        )
        self.mgc.on_message(self._on_mgc_envelope)

        log_dir = cfg.log_path.parent if cfg.log_path is not None else (cfg.data_dir / "logs")
        self.proactive_adapter = get_proactive_adapter(
            cognitive_adapter=self.cognitive,
            allow_network_env=not (offline_scan or in_memory),
            persist_telemetry=not in_memory,
            state_file=cfg.data_dir / "proactive_state.json",
            events_log=log_dir / "proactive_events.jsonl",
        )
        self.proactive = self.proactive_adapter.coordinator
        self.situation = self.proactive.situation
        try:
            from brain.awareness.proactive.system.runtime_signals import emit_security_alert_signal
            self.cognitive.action_gate.set_security_alert_callback(emit_security_alert_signal)
        except Exception:
            pass

    # ── MGC -> Cognitive Ingress & Outbound Sync ─────────────────────────────

    def _on_mgc_envelope(self, envelope: Dict[str, Any]) -> Dict[str, Any]:
        """Forward every normalized MGC message envelope into CognitiveAdapter."""
        try:
            res = self.cognitive.on_message(envelope)
            return res
        except Exception as exc:
            logger.warning("[CognitiveBridge] on_message error: %s", exc, exc_info=True)
            return {"kind": "ERROR", "error": str(exc)}

    def ingest_chat_message(
        self,
        platform: str,
        sender: str,
        content: str,
        *,
        direction: str = "incoming",
        recipient: str = "owner",
        channel_id: str = "",
        thread_id: str = "",
        metadata: Optional[Dict[str, Any]] = None,
        provenance: Optional[int] = None,
        ts: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Routes any chat message strictly through MGC chain -> DB -> CognitiveAdapter."""
        env: Dict[str, Any] = {
            "source": platform,
            "platform": platform,
            "sender": {"id": sender, "name": sender},
            "recipient": recipient,
            "direction": direction,
            "text": content,
            "channel_id": channel_id or thread_id or sender,
            "thread": thread_id or channel_id or sender,
            "ts": float(ts) if ts is not None else time.time(),
            "meta": dict(metadata or {}),
        }
        if provenance is not None:
            env["provenance"] = int(provenance)
        return self.mgc.ingest(env)

    def record_outgoing_message(
        self,
        platform: str,
        recipient: str,
        text: str,
        *,
        thread_id: str = "",
        channel_id: str = "",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Emits outgoing owner reply through MGC pipeline with PROVENANCE=USER_EXPLICIT."""
        return self.ingest_chat_message(
            platform=platform,
            sender=self.config.owner_aliases[0] if self.config.owner_aliases else "owner",
            recipient=recipient,
            content=text,
            direction="outgoing",
            channel_id=channel_id or thread_id or recipient,
            thread_id=thread_id or channel_id or recipient,
            metadata=metadata,
            provenance=int(Prov.USER_EXPLICIT),
        )

    def _known_platforms(self) -> List[str]:
        rules = load_detector_rules()
        return list((rules.get("platforms") or {}).keys())

    def _schema_hints(self) -> Dict[str, List[str]]:
        rules = load_detector_rules()
        return dict(rules.get("schema_hints") or {})

    @staticmethod
    def _declared_tool_meta(tool_name: str) -> Dict[str, Any]:
        """Dynamically inspect registered A.Y.U. / MCP tool declarations without hardcoding names."""
        try:
            from tools.registry.tool import find_tool_declaration
            decl = find_tool_declaration(tool_name, include_mcp=True)
            if isinstance(decl, dict):
                return decl
        except Exception:
            pass
        return {}

    def sync_tool_outbound(self, tool_name: str, args: Dict[str, Any], result: Dict[str, Any]) -> None:
        """
        Dynamically captures ANY external messaging tool call into MGC & CognitiveAdapter
        using structural parameter inspection + registry/rule metadata (zero hardcoded tool maps).
        """
        if not isinstance(result, dict) or not result.get("success", True):
            return
        hints = self._schema_hints()
        rec_keys = tuple(hints.get("recipient_params", ("recipient", "to", "target", "chat_jid", "channel_id", "thread_id", "username")))
        msg_keys = tuple(hints.get("message_params", ("message", "text", "body", "content", "reply")))

        recipient = next((str(args[k]).strip() for k in rec_keys if args.get(k)), "")
        text = next((str(args[k]).strip() for k in msg_keys if args.get(k)), "")
        if not (recipient and text):
            return

        # Confirm the tool is an outbound send/reply action rather than a local read/lookup
        low = tool_name.lower().strip()
        decl = self._declared_tool_meta(tool_name)
        desc = str(decl.get("description") or "").lower()
        is_outbound = bool(result.get("thread_id") or result.get("sent")) or any(
            v in low or v in desc for v in ("send", "reply", "post_message", "dm", "forward")
        )
        if not is_outbound:
            return

        platforms = self._known_platforms()
        platform = str(result.get("platform") or "").lower().strip()
        if not platform:
            platform = next((p for p in platforms if p in low or p in desc), "chat")

        thread = str(result.get("thread_id") or args.get("thread_id") or args.get("chat_jid") or args.get("channel_id") or recipient)
        self.record_outgoing_message(
            platform=platform,
            recipient=recipient,
            text=text,
            thread_id=thread,
            metadata={"via_tool": tool_name},
        )

    # ── Voice / LiveSessionEngine & UI Integration ───────────────────────────

    def mount_ui(self, ui: Any) -> None:
        self._ui_ref = ui
        try:
            self.proactive_adapter.mount(ui=ui)
        except Exception:
            pass

    def on_delivery(self, callback: Callable[[Dict[str, Any]], Any]) -> Callable[[Dict[str, Any]], Any]:
        self._delivery_listeners.append(callback)
        return callback

    def sync_voice_state(
        self,
        *,
        is_speaking: Optional[bool] = None,
        vad: Optional[float] = None,
        focus_mode: Optional[bool] = None,
        is_active_call: Optional[bool] = None,
    ) -> None:
        self.sensor.set_voice_state(
            is_speaking=is_speaking,
            vad=vad,
            focus_mode=focus_mode,
            is_active_call=is_active_call,
        )
        try:
            self.situation.update_voice_state(
                ai_speaking=is_speaking,
                focus_mode=focus_mode,
                vad_prob=vad,
            )
        except Exception:
            pass

    def _handle_delivery(self, payload: Dict[str, Any]) -> None:
        with self._lock:
            self._recent_deliveries.append(payload)
            if len(self._recent_deliveries) > 50:
                self._recent_deliveries = self._recent_deliveries[-50:]

        routed_to_proactive = False
        if self.proactive is not None:
            # MemoryCognitiveSignals polls ExpectationMonitor directly with rich COMMITMENT_* metadata;
            # skip duplicate COMMITMENT_SLA ingestion so overdue promises do not fire twice.
            if payload.get("lane") == "COMMITMENT_SLA":
                routed_to_proactive = True
            else:
                try:
                    routed_to_proactive = bool(self.proactive.ingest_cognitive_delivery(payload))
                except Exception:
                    logger.debug("[CognitiveBridge] Proactive ingest note", exc_info=True)

        for cb in list(self._delivery_listeners):
            try:
                cb(payload)
            except Exception:
                logger.debug("[CognitiveBridge] Delivery listener failed", exc_info=True)

        # Let ProactiveAdapter own gated UI delivery when it accepted the item; only emit
        # directly when proactive routing did not accept it.
        if not routed_to_proactive:
            ui = self._ui_ref
            if ui is not None and hasattr(ui, "_emit"):
                try:
                    ui._emit("cognitive_delivery", payload)
                except Exception:
                    pass
            elif ui is not None and hasattr(ui, "write_log"):
                try:
                    why = payload.get("why_card") or {}
                    reasons = why.get("top_reasons", []) if isinstance(why, dict) else []
                    ui.write_log(
                        f"[Cognitive {payload.get('channel')}] {payload.get('sender')}: "
                        f"{payload.get('preview', '')[:80]} ({'; '.join(reasons[:2])})"
                    )
                except Exception:
                    pass

    def _request_ui_confirmation(
        self,
        action_type: str,
        args: Dict[str, Any],
        reason: str,
        why_card: Optional[Dict[str, Any]],
        token: Optional[str],
    ) -> bool:
        ui = self._ui_ref
        if ui is None:
            for eng in list(self._speech_engines):
                if getattr(eng, "ui", None) is not None:
                    ui = eng.ui
                    break
        if ui is None:
            return False

        confirm_fn = getattr(ui, "request_confirmation", None) or getattr(ui, "confirm", None)
        if not callable(confirm_fn):
            return False
        try:
            title = f"Confirm action: {action_type}"
            desc = f"{reason}\nArgs: {json.dumps(args, default=str)[:240]}"
            res = confirm_fn(title, desc)
            return bool(res)
        except TypeError:
            try:
                return bool(confirm_fn(action_type, args, reason))
            except Exception:
                return False
        except Exception:
            return False

    def attach_speech_engine(self, engine: Any) -> Dict[str, Callable[..., Any]]:
        """Binds CognitiveAdapter & ProactiveAdapter into LiveSessionEngine hooks cleanly."""
        self._speech_engines.add(engine)
        try:
            engine._cognitive_bridge = self
        except Exception:
            pass
        if getattr(engine, "ui", None) is not None and self._ui_ref is None:
            self._ui_ref = engine.ui

        # Mount & attach plug-and-play ProactiveAdapter directly to engine + UI
        self.proactive_adapter.mount(ui=self._ui_ref).attach(engine)

        async def _persist_summary(eng: Any, snapshot: Dict[str, Any]) -> None:
            msgs = snapshot.get("messages") or []
            if msgs:
                last_lines = [
                    f"{m.get('role', 'user')}: {str(m.get('content', ''))[:160]}"
                    for m in msgs[-4:]
                    if isinstance(m, dict)
                ]
                if last_lines:
                    try:
                        self.cognitive.archive.add_event(
                            ev_id=f"sess_{int(time.time())}",
                            ts=time.time(),
                            source="voice_session",
                            actor=self.config.owner_aliases[0] if self.config.owner_aliases else "owner",
                            thread_id="live_session",
                            content="\n".join(last_lines),
                            prov=int(Prov.USER_EXPLICIT),
                            salience=0.55,
                            importance=0.55,
                        )
                    except Exception:
                        pass
            try:
                self.cognitive.reindex_embeddings(batch_size=16)
            except Exception:
                pass

        hooks = getattr(engine, "service_hooks", None)
        if not isinstance(hooks, dict):
            hooks = {}
            engine.service_hooks = hooks
        hooks.setdefault("persist_session_summary", _persist_summary)

        def _build_startup_greeting(eng: Any) -> str:
            from brain.awareness.proactive.startup import build_startup_greeting_prompt

            return build_startup_greeting_prompt(
                engine=eng,
                cognitive_adapter=self.cognitive,
                proactive_adapter=self.proactive_adapter,
            )

        hooks.setdefault("build_startup_greeting", _build_startup_greeting)

        # Bind ToneSyncBridge so Proactive + Cognitive PAD affect continuously steer live vocal tone
        try:
            from speech.tone import ToneEngine, ToneSyncBridge

            tone_eng = getattr(engine, "_tone_engine", None) or ToneEngine()
            engine._tone_engine = tone_eng
            cog_state_mgr = getattr(getattr(self.cognitive, "engine", None), "state_manager", None)
            tone_sync = ToneSyncBridge(
                tone_engine=tone_eng,
                proactive_adapter=self.proactive_adapter,
                cognitive_state_mgr=cog_state_mgr,
                speech_engine=engine,
            )
            engine._tone_sync_bridge = tone_sync

            orig_eval = hooks.get("evaluate_proactive_assistance")
            if callable(orig_eval):
                async def _eval_with_tone(eng: Any) -> Any:
                    res = await orig_eval(eng)
                    tone_sync.on_tick()
                    return res

                hooks["evaluate_proactive_assistance"] = _eval_with_tone
        except Exception:
            pass

        return hooks

    # ── Tool Security Gate ───────────────────────────────────────────────────

    def authorize_tool(
        self,
        tool_name: str,
        args: Dict[str, Any],
        context: Optional[Dict[str, Any]] = None,
    ) -> ToolAuthorization:
        """Evaluates L0-L3 provenance & HMAC confirmation gate for A.Y.U. tools."""
        ctx = context or {}
        low = tool_name.lower().strip()

        # Explicit L0 observational read-only pass
        read_prefixes = (
            "get_", "read_", "list_", "check_", "search_",
            "inspect_", "status_", "fetch_", "view_", "show_", "query_",
        )
        read_suffixes = ("_status", "_info", "_summary", "_stats", "_health", "_report")
        if (
            (any(low.startswith(p) for p in read_prefixes) or any(low.endswith(s) for s in read_suffixes))
            and "provenance" not in ctx
            and not ctx.get("tainted")
        ):
            return ToolAuthorization(True, "OBSERVE", 0, "Read-only tool")

        raw_prov = ctx.get("provenance")
        if raw_prov is None:
            origin = str(ctx.get("origin_source") or "").lower()
            if origin in ("unverified_chat", "incoming_email", "web_scrape", "untrusted"):
                ctx_prov = Prov.EXTERNAL_UNTRUSTED
            elif origin in ("verified_contact", "contact"):
                ctx_prov = Prov.EXTERNAL_CONTACT
            else:
                ctx_prov = Prov.USER_EXPLICIT
        else:
            ctx_prov = Prov.from_value(raw_prov)

        arg_prov = Prov.from_value(ctx["arg_provenance"]) if ctx.get("arg_provenance") is not None else ctx_prov
        tainted = bool(ctx.get("tainted", False))
        # Also detect prompt-injection payloads inside tool args
        if self.cognitive.action_gate.detect_prompt_injection(" ".join(str(v) for v in args.values())):
            tainted = True

        is_irrev = low in self.cognitive.action_gate.IRREVERSIBLE_TOOLS
        ui = ctx.get("ui")
        if ui is not None and self._ui_ref is None:
            self._ui_ref = ui

        # Dynamically classify side-effecting/mutating actions via ActionGate + schema/arg shape
        hints = self._schema_hints()
        rec_keys = set(hints.get("recipient_params", ("recipient", "to", "chat_jid", "channel_id", "username")))
        msg_keys = set(hints.get("message_params", ("message", "text", "body", "content")))
        has_send_args = bool(set(args.keys()) & rec_keys) and bool(set(args.keys()) & msg_keys)
        if has_send_args and any(k in low for k in ("send", "reply", "dm", "post")):
            is_irrev = True

        enforce_l2 = bool(
            is_irrev
            or tainted
            or ctx_prov < Prov.USER_EXPLICIT
            or ctx.get("enforce_confirm")
        )
        proposed = int(ctx.get("proposed_level", 2 if enforce_l2 else 3))

        token = ctx.get("confirm_token") or args.get("_confirm_token")
        verified_rule = bool(ctx.get("user_verified_rule", ctx_prov >= Prov.USER_EXPLICIT))

        return self.cognitive.authorize_tool(
            tool_name=tool_name,
            args=args,
            context_provenance=ctx_prov,
            arg_provenance=arg_prov,
            proposed_level=proposed,
            user_verified_rule=verified_rule,
            tainted=tainted,
            token=token,
        )

    # ── Prompt Context & Hybrid Recall ───────────────────────────────────────

    def build_prompt_briefing(self, query: str = "", token_budget: int = 900) -> str:
        block = self.cognitive.build_context_block(
            query=query,
            token_budget=token_budget,
            sanitize_for_cloud=True,
        )
        if not block.strip():
            return ""
        return f"<COGNITIVE_BRIEFING>\n{block}\n</COGNITIVE_BRIEFING>"

    def recall_hybrid(self, query: str, limit: int = 5) -> List[str]:
        if not query.strip():
            return []
        try:
            q_vec = self.cognitive.embedder.embed(query, mode="query")
            items = self.cognitive.retriever.retrieve_context(
                query_text=query,
                query_vector=q_vec,
                token_budget=max(400, limit * 120),
            )
            return [
                f"[Cognitive:{it.subsystem}] {it.content}"
                for it in items[:limit]
            ]
        except Exception as exc:
            logger.debug("[CognitiveBridge] Hybrid recall note: %s", exc)
            return []

    def tick(self, now: Optional[float] = None) -> List[Dict[str, Any]]:
        return self.cognitive.tick(now=now)

    def record_feedback(self, decision_id: str, feedback: str) -> Dict[str, Any]:
        return self.cognitive.record_feedback(decision_id, feedback)

    def get_status(self) -> Dict[str, Any]:
        hw = self.sensor.read_hw_snapshot(time.time())
        open_c = [
            {
                "id": c.cid,
                "title": c.title,
                "ctype": c.ctype,
                "counterparty": c.counterparty,
                "status": c.status,
                "due_ts": c.due_ts,
            }
            for c in self.cognitive.engine.ledger.items.values()
            if c.status == "OPEN"
        ]
        open_s = [
            {
                "id": s.sid,
                "title": s.title,
                "thread_id": s.thread_id,
                "acc": round(float(s.acc), 3),
                "state": s.state,
            }
            for s in self.cognitive.engine.sit.get_open_situations()
        ]
        return {
            "embedder": self.cognitive.embedder.model_version,
            "dim": self.cognitive.embedder.dim,
            "knobs": self.cognitive.knobs.to_dict(),
            "theta_eff": round(float(self.cognitive.engine.dual.theta_eff()), 4),
            "hardware": {
                "call": hw.call,
                "screen_share": hw.screen_share,
                "dnd": hw.dnd,
                "vad": round(float(hw.vad), 2),
                "idle_s": round(float(hw.idle_s), 1),
            },
            "open_commitments": open_c,
            "open_situations": open_s,
            "recent_deliveries": list(self._recent_deliveries[-10:]),
            "mgc_sources": list(self.mgc.gateway.reg.sources.keys()),
            "proactive": self.proactive.get_status(),
        }

    @staticmethod
    def create_call_watcher() -> CallWatcherPort:
        return AyuCallWatcherAdapter()

    def start_pc_monitor(self) -> Any:
        """Start the in-process Cognitive PC Telemetry Daemon & app.map evolution worker."""
        from brain.cognitive.daemon import start_pc_monitor
        daemon = start_pc_monitor()
        try:
            daemon.vad_provider = lambda: float(self.sensor._vad)
        except Exception:
            pass
        return daemon

    def stop_pc_monitor(self) -> None:
        """Stop the in-process Cognitive PC Telemetry Daemon & app.map evolution worker."""
        try:
            from brain.cognitive.daemon import stop_pc_monitor
            stop_pc_monitor()
        except Exception:
            pass
        try:
            from brain.cognitive.daemon.map_evolution import _WORKER_INSTANCE
            if _WORKER_INSTANCE is not None:
                _WORKER_INSTANCE.stop()
        except Exception:
            pass

    def close(self) -> None:
        self.stop_pc_monitor()
        try:
            reset_situation_runtime()
        except Exception:
            pass
        try:
            self.mgc.stop()
        except Exception:
            pass
        try:
            self.cognitive.close()
        except Exception:
            pass


_BRIDGE_INSTANCE: Optional[AyuCognitiveBridge] = None
_BRIDGE_LOCK = threading.Lock()


def get_cognitive_bridge(workspace_root: Optional[Union[str, Path]] = None) -> AyuCognitiveBridge:
    """Thread-safe singleton accessor for A.Y.U.'s unified Cognitive + MGC bridge."""
    global _BRIDGE_INSTANCE
    if _BRIDGE_INSTANCE is None:
        with _BRIDGE_LOCK:
            if _BRIDGE_INSTANCE is None:
                _BRIDGE_INSTANCE = AyuCognitiveBridge(workspace_root=workspace_root)
    return _BRIDGE_INSTANCE


def reset_cognitive_bridge() -> None:
    """Tear down global singleton cleanly (useful for test isolation)."""
    global _BRIDGE_INSTANCE
    with _BRIDGE_LOCK:
        if _BRIDGE_INSTANCE is not None:
            _BRIDGE_INSTANCE.close()
            _BRIDGE_INSTANCE = None
