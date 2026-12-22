"""
A.Y.U. Host Bridge — Wiring Standalone CognitiveAdapter & MgcAdapter into A.Y.U.
════════════════════════════════════════════════════════════════════════════════
All A.Y.U.-specific filesystem layout, UI callbacks, voice-session hooks,
tool dispatcher confirmation/provenance policies, and messaging transports live HERE.
Neither `src/brain/cognitive` nor `src/mgc` imports anything from `src/core` or `actions`.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
import time
import weakref
from collections.abc import Callable
from pathlib import Path
from typing import Any

from brain.cognitive.adapter import CognitiveAdapter, ToolAuthorization
from brain.cognitive.core.config import CognitiveConfig, EmbedderSpec, set_cognitive_config
from brain.cognitive.ports import (
    CallWatcherPort,
    DefaultLocalSensorPort,
)
from brain.cognitive.security.provenance import Prov
from brain.cognitive.security.pseudonymizer import Identity
from core.config import (
    AYU_DIR,
    COGNITIVE_DB_PATH,
    COGNITIVE_JOURNAL_FILE,
    COGNITIVE_KNOBS_FILE,
    COGNITIVE_LOG_FILE,
    COGNITIVE_RUNTIME_CONFIG_DIR,
    LOGS_DIR,
    MGC_DIR,
    MODELS_DIR,
    PHONE_NOTIF_SEEN_FILE,
    PROACTIVE_EVENTS_LOG,
    PROACTIVE_STATE_FILE,
    PROJECT_ROOT,
    SEMANTIC_EMBEDDER_DIR,
    SETTINGS_FILE,
    WHATSAPP_MESSAGES_DB,
)
from core.situation import (
    get_proactive_adapter,
    reset_situation_runtime,
)
from mgc.adapter import MgcAdapter
from mgc.scan.detectors import load_detector_rules

logger = logging.getLogger("AYU.CognitiveBridge")


class _AyuDeliveryPort:
    """Routes CognitiveAdapter deliveries to live speech engine and/or dashboard UI."""

    def __init__(self, bridge: AyuCognitiveBridge) -> None:
        self._bridge = bridge

    def deliver(self, payload: dict[str, Any]) -> None:
        self._bridge._handle_delivery(payload)


class _AyuConfirmationPort:
    """Bridges L2 confirmation prompts through an active UI (if mounted), failing closed otherwise."""

    def __init__(self, bridge: AyuCognitiveBridge) -> None:
        self._bridge = bridge

    def request_confirmation(
        self,
        action_type: str,
        args: dict[str, Any],
        reason: str,
        why_card: dict[str, Any] | None = None,
        token: str | None = None,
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


def build_ayu_cognitive_config(workspace_root: str | Path | None = None) -> CognitiveConfig:
    """Builds dynamic CognitiveConfig from A.Y.U. workspace layout & app_settings.json."""
    root = Path(workspace_root).resolve() if workspace_root else PROJECT_ROOT
    ayu_dir = root / ".logs" / ".ayu" if workspace_root else AYU_DIR
    logs_dir = ayu_dir / "logs" if workspace_root else LOGS_DIR
    cfg_dir = root / ".config" / "cognitive" if workspace_root else COGNITIVE_RUNTIME_CONFIG_DIR
    models_dir = root / ".config" / "models" if workspace_root else MODELS_DIR

    # Auto-pick semantic ONNX embedder model (prefers multilingual-e5-small when present)
    embed_dir = (models_dir / "multilingual-e5-small") if workspace_root else SEMANTIC_EMBEDDER_DIR
    if embed_dir.is_dir():
        embed_spec = EmbedderSpec.from_dir(embed_dir)
    else:
        embed_spec = EmbedderSpec(provider="auto")

    settings: dict[str, Any] = {}
    settings_path = (root / ".config" / "config" / "user" / "app_settings.json") if workspace_root else SETTINGS_FILE
    if settings_path.is_file():
        try:
            loaded = json.loads(settings_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                settings = loaded
        except Exception:
            pass

    cog_sec = settings.get("cognitive", {}) if isinstance(settings.get("cognitive"), dict) else {}
    from core.config import get_bot_callsign, get_user_callsign

    u_call = (
        str(settings.get("user_callsign") or settings.get("user_name") or "").strip()
        or get_user_callsign()
    )
    b_call = (
        str(settings.get("bot_callsign") or settings.get("assistant_name") or "").strip()
        or get_bot_callsign()
    )
    owner_aliases = tuple(
        cog_sec.get("owner_aliases")
        or [u_call, "owner", "me", b_call]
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
        journal_path=(ayu_dir / "cognitive_journal.jsonl") if workspace_root else COGNITIVE_JOURNAL_FILE,
        log_path=(logs_dir / "cognitive.jsonl") if workspace_root else COGNITIVE_LOG_FILE,
        config_file=(cfg_dir / "knobs.json") if workspace_root else COGNITIVE_KNOBS_FILE,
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
        workspace_root: str | Path | None = None,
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
        self._speech_engines: weakref.WeakSet[Any] = weakref.WeakSet()
        self._ui_ref: Any = None
        self._recent_deliveries: list[dict[str, Any]] = []
        self._delivery_listeners: list[Callable[[dict[str, Any]], Any]] = []

        self.cognitive = CognitiveAdapter(
            config=cfg,
            sensor=self.sensor,
            delivery=_AyuDeliveryPort(self),
            confirmation=_AyuConfirmationPort(self),
        )
        self.person_context: Any = None
        try:
            from brain.cognitive.memory.person_context import PersonContextTracker

            conn = getattr(self.cognitive, "conn", None)
            if conn is not None:
                self.person_context = PersonContextTracker(
                    conn,
                    embedder=getattr(self.cognitive, "embedder", None),
                )
        except Exception as exc:
            logger.debug("[CognitiveBridge] PersonContextTracker init skipped: %s", exc)

        mgc_dir = (self.workspace_root / ".config" / "mgc") if workspace_root else MGC_DIR
        self.mgc = MgcAdapter.auto(
            project_root=self.workspace_root,
            mgc_dir=mgc_dir,
            owner_aliases=cfg.owner_aliases,
            start_sources=start_mgc_sources,
            offline=offline_scan,
            auto_patch=False,
            write_stubs=not in_memory,
            quiet_alerts=True,
            use_cache=not in_memory,
            background_scan=not in_memory,
        )
        self.mgc.on_message(self._on_mgc_envelope)

        log_dir = cfg.log_path.parent if cfg.log_path is not None else (cfg.data_dir / "logs")
        self.proactive_adapter = get_proactive_adapter(
            cognitive_adapter=self.cognitive,
            allow_network_env=not (offline_scan or in_memory),
            persist_telemetry=not in_memory,
            state_file=(cfg.data_dir / "proactive_state.json") if workspace_root else PROACTIVE_STATE_FILE,
            events_log=(log_dir / "proactive_events.jsonl") if workspace_root else PROACTIVE_EVENTS_LOG,
        )
        self.proactive = self.proactive_adapter.coordinator
        self.situation = self.proactive.situation
        try:
            sb = getattr(getattr(self.cognitive, "engine", None), "session_baseline", None)
            if sb is not None and hasattr(self.situation, "bind_session_baseline"):
                self.situation.bind_session_baseline(sb)
        except Exception:
            pass
        self.doubt_clarifier: Any = None
        try:
            from brain.cognitive.doubts import DoubtClarifier
            self.doubt_clarifier = DoubtClarifier()
        except Exception:
            self.doubt_clarifier = None
        self.vad_analyzer: Any = None
        try:
            from brain.cognitive.sensory.vad_worker import AcousticCoherenceAnalyzer
            self.vad_analyzer = AcousticCoherenceAnalyzer()
        except Exception:
            self.vad_analyzer = None
        try:
            from brain.awareness.proactive.system.runtime_signals import emit_security_alert_signal
            self.cognitive.action_gate.set_security_alert_callback(emit_security_alert_signal)
        except Exception:
            pass

        self.phone_daemon: Any = None
        self._recent_call_alerts: dict[str, float] = {}
        self._lid_name_cache: dict[str, str] = {}
        self._recent_ingress_mirrors: dict[tuple[str, str], dict[str, Any]] = {}
        self._wire_phone_bridge(in_memory=in_memory)
        if not in_memory:
            self.restore_open_loops(limit=3)

    def restore_open_loops(self, *, limit: int = 3) -> int:
        """Load top unresolved ProspectiveMemory intentions into WorkingFocusManager for continuity."""
        eng = getattr(self.cognitive, "engine", None)
        prosp = getattr(self.cognitive, "prospective", None)
        focus = getattr(eng, "focus", None) or getattr(self.cognitive, "focus", None)
        if prosp is None or focus is None:
            return 0
        restored = 0
        try:
            items = prosp.get_pending(limit=limit) if hasattr(prosp, "get_pending") else []
            for it in items[:limit]:
                content = str(getattr(it, "content", "") or "").strip()
                if content and hasattr(focus, "push"):
                    focus.push(content, source="open_loop_restore", salience=0.65)
                    restored += 1
        except Exception:
            pass
        return restored

    def _wire_phone_bridge(self, *, in_memory: bool = False) -> None:
        """Route PhoneBridge notifications into Cognitive/MGC and start AdbPhoneDaemon if enabled."""
        eng = getattr(self.cognitive, "engine", None)
        pb = getattr(eng, "phone_bridge", None)
        if pb is None:
            from connections.phone.phone_bridge import PhoneBridge

            pb = PhoneBridge(coverage_monitor=getattr(eng, "coverage_monitor", None))
            if eng is not None:
                try:
                    eng.phone_bridge = pb
                except Exception:
                    pass
        self.phone_bridge = pb
        if getattr(self, "situation", None) is not None and hasattr(self.situation, "bind_phone_bridge"):
            try:
                self.situation.bind_phone_bridge(pb)
            except Exception:
                pass
        if getattr(self, "proactive", None) is not None and hasattr(self.proactive, "communication"):
            try:
                self.proactive.communication.bind_phone_bridge(pb)
            except Exception:
                pass

        def _on_phone_notif(env: Any) -> None:
            if not (env.text_body or env.sender_title):
                return
            plat = pb.resolve_channel_id(env.app_pkg)
            app_label = plat.replace("_mobile", "").replace("mobile_", "").replace("_", " ").title()
            raw_sender = str(getattr(env, "sender_title", "") or "").strip()
            sender_label = (
                f"{raw_sender} (phone {app_label} notification)"
                if raw_sender
                else f"Phone {app_label} notification"
            )
            if raw_sender and env.text_body and raw_sender != env.text_body:
                body_text = f"[Phone {app_label} notification] From '{raw_sender}': {env.text_body}"
            else:
                body_text = f"[Phone {app_label} notification] {env.text_body or raw_sender}"
            meta: dict[str, Any] = dict(getattr(env, "metadata", None) or {})
            is_call = bool(meta.get("is_incoming_call", False))
            if not is_call:
                from connections.phone.daemon import is_incoming_call_notification
                is_call = is_incoming_call_notification(env.app_pkg, raw_sender, env.text_body or "")

            if is_call:
                try:
                    from brain.awareness.proactive.contracts import ModalityTier, ProactiveEvent, ProactivePOV, resolve_max_tier
                    from connections.phone.call_policy import classify_call, record_last_caller

                    cls = classify_call(raw_sender, env.text_body or "")
                    if cls.is_spam:
                        logger.info(
                            "[PhoneCallPolicy] Ignored spam call from '%s' (%s)",
                            raw_sender or "unknown",
                            cls.reason,
                        )
                        return

                    call_age_s = float(meta.get("call_age_s") or 0.0)
                    is_stale_call = bool(meta.get("is_stale_call", False)) or (call_age_s >= 120.0)

                    if raw_sender and not is_stale_call:
                        record_last_caller(
                            sender_title=raw_sender,
                            text_body=env.text_body or "",
                            app_pkg=env.app_pkg,
                        )

                    caller = cls.display_name or raw_sender or "Someone"
                    call_dedup_key = f"phone:call:{app_label.lower()}:{caller.lower()}"
                    now_ts = time.time()
                    try:
                        from core.thresholds import get_threshold

                        call_cd = float(get_threshold("phone_and_ingress", "call_dedup_window_s", 60.0))
                    except Exception:
                        call_cd = 60.0
                    last_call_ts = self._recent_call_alerts.get(call_dedup_key, 0.0)
                    if (now_ts - last_call_ts) < call_cd:
                        return
                    self._recent_call_alerts[call_dedup_key] = now_ts
                    is_native_dialer = any(
                        tok in env.app_pkg.lower() for tok in ("dialer", "incallui", "telecom")
                    )
                    if is_stale_call:
                        mins = max(1, int(round(call_age_s / 60.0)))
                        unit = "minute" if mins == 1 else "minutes"
                        call_msg = (
                            f"{caller} was trying to reach you {mins} {unit} ago"
                            if is_native_dialer
                            else f"{caller} was trying to reach you on {app_label} {mins} {unit} ago"
                        )
                        ev = ProactiveEvent(
                            pov=ProactivePOV.SYSTEM,
                            event_type="MISSED_CALL",
                            title=f"Missed {app_label} call",
                            message=call_msg,
                            severity=0.60 if cls.is_priority else 0.45,
                            urgency=0.55 if cls.is_priority else 0.40,
                            confidence=0.90,
                            dedup_key=f"phone:missed_call:{app_label.lower()}:{caller.lower()}",
                            topic="phone_call",
                            ttl_s=300.0,
                            requires_breakpoint=True,
                            min_tier=ModalityTier.HUD_WHISPER,
                            max_tier=ModalityTier.SOFT_VOICE_NUDGE,
                            metadata={
                                "app_pkg": env.app_pkg,
                                "app_label": app_label,
                                "caller": caller,
                                "is_incoming_call": False,
                                "is_stale_call": True,
                                "call_age_s": round(call_age_s, 1),
                                "call_category": cls.category,
                                "is_priority_call": cls.is_priority,
                            },
                        )
                    else:
                        tier = (
                            ModalityTier.URGENT_VOICE_INTERRUPT
                            if cls.is_priority
                            else ModalityTier.SOFT_VOICE_NUDGE
                        )
                        call_msg = (
                            f"{caller} is calling"
                            if is_native_dialer
                            else f"{caller} is calling via {app_label}"
                        )
                        ev = ProactiveEvent(
                            pov=ProactivePOV.SYSTEM,
                            event_type="INCOMING_CALL",
                            title=f"Incoming {app_label} call",
                            message=call_msg,
                            severity=0.92 if cls.is_priority else 0.72,
                            urgency=0.95 if cls.is_priority else 0.70,
                            confidence=0.95,
                            dedup_key=call_dedup_key,
                            topic="phone_call",
                            ttl_s=45.0,
                            requires_breakpoint=False,
                            min_tier=tier,
                            max_tier=tier,
                            metadata={
                                "app_pkg": env.app_pkg,
                                "app_label": app_label,
                                "caller": caller,
                                "is_incoming_call": True,
                                "call_category": cls.category,
                                "is_priority_call": cls.is_priority,
                            },
                        )
                    self.proactive.emit_event(ev)
                except Exception as exc:
                    logger.debug("[CognitiveBridge] Incoming call proactive note: %s", exc)
                return

            meta.update({
                "app_pkg": env.app_pkg,
                "app_label": app_label,
                "is_group": env.is_group,
                "directed": not env.is_group,
                "is_phone_notification": True,
                "source": "phone_notification",
                "raw_sender_title": raw_sender,
            })
            hint = self._detect_ambiguous_sender(
                platform=plat,
                raw_sender=raw_sender,
                sender_id=str(getattr(env, "thread_key", "") or raw_sender),
            )
            if hint is not None:
                meta["clarification_hint"] = hint
            try:
                self.ingest_chat_message(
                    platform=plat,
                    sender=sender_label,
                    content=body_text,
                    direction="incoming",
                    channel_id=env.thread_key or plat,
                    thread_id=env.thread_key or plat,
                    metadata=meta,
                    ts=env.timestamp,
                )
            except Exception as exc:
                logger.debug("[CognitiveBridge] Phone ingress forward note: %s", exc)

        pb.register_ingress_callback(_on_phone_notif)

        def _on_phone_connected(serial: str, transport: str, model: str) -> None:
            try:
                from brain.awareness.proactive.contracts import ModalityTier, ProactiveEvent, ProactivePOV, resolve_max_tier

                label = model or serial
                ev = ProactiveEvent(
                    pov=ProactivePOV.SYSTEM,
                    event_type="PHONE_CONNECTED",
                    title="Phone bridge connected",
                    message=f"Phone ({label}) just connected over {transport}; notifications and phone tools are now active.",
                    severity=0.35,
                    urgency=0.30,
                    confidence=0.95,
                    dedup_key="sys:phone_connected",
                    topic="phone_bridge",
                    ttl_s=120.0,
                    requires_breakpoint=True,
                    min_tier=ModalityTier.ORB_AURA_PULSE,
                    max_tier=resolve_max_tier("speak_quiet_phone_status", ModalityTier.HUD_WHISPER),
                    metadata={"serial": serial, "transport": transport, "model": model},
                )
                self.proactive.emit_event(ev)
            except Exception as exc:
                logger.debug("[CognitiveBridge] Proactive phone connect note: %s", exc)

        if not in_memory and os.environ.get("AYU_ENABLE_PHONE_ADB", "").strip().lower() in ("1", "true", "yes", "on"):
            try:
                from connections.phone.daemon import AdbPhoneDaemon

                poll_s = float(os.environ.get("AYU_PHONE_POLL_SEC", "2.5") or 2.5)
                auto_tcpip = os.environ.get("AYU_PHONE_AUTO_TCPIP", "1").strip().lower() not in ("0", "false", "no")
                seen_file = (
                    ((self.config.log_path.parent if self.config.log_path is not None else (self.config.data_dir / "logs")) / "phone_notif_seen.json")
                    if self.workspace_root != PROJECT_ROOT
                    else PHONE_NOTIF_SEEN_FILE
                )
                self.phone_daemon = AdbPhoneDaemon(
                    pb,
                    poll_sec=poll_s,
                    auto_tcpip=auto_tcpip,
                    on_connect=_on_phone_connected,
                    seen_store_path=seen_file,
                ).start()
            except Exception as exc:
                logger.warning("[CognitiveBridge] AdbPhoneDaemon startup note: %s", exc)

    # ── MGC -> Cognitive Ingress & Outbound Sync ─────────────────────────────

    def _detect_ambiguous_sender(
        self,
        *,
        platform: str,
        raw_sender: str,
        sender_id: str = "",
    ) -> dict[str, Any] | None:
        """Detect ambiguous incoming senders (owner aliases, unknown, or multi-match contacts)."""
        plat = (platform or "chat").lower().strip()
        s_name = (raw_sender or "").strip()
        s_id = (sender_id or s_name).strip()
        s_low = s_name.lower()
        id_low = s_id.lower()

        if s_low in {"", "unknown", "anonymous", "someone", "none", "null", "n/a", "noreply", "no-reply"}:
            return {
                "needs_clarification": True,
                "entity_type": "CONTACT",
                "reason": "unknown_sender",
                "raw_sender": s_name,
                "platform": plat,
                "candidates": [],
                "hint": f"Incoming {plat} message has an unknown sender ('{s_name or 'empty'}'); clarify who sent it rather than guessing identity.",
            }

        owner_aliases: set[str] = {
            str(a).strip().lower()
            for a in (getattr(self.config, "owner_aliases", ()) or ())
            if a and str(a).strip()
        }
        try:
            owner_aliases.update(
                str(a).strip().lower()
                for a in self.mgc.gateway.owner_aliases()
                if a and str(a).strip()
            )
        except Exception:
            pass

        if s_low in owner_aliases or id_low in owner_aliases:
            return {
                "needs_clarification": True,
                "entity_type": "CONTACT",
                "reason": "owner_alias_match",
                "raw_sender": s_name,
                "platform": plat,
                "candidates": [],
                "hint": f"Incoming {plat} sender '{s_name}' matches an owner alias; confirm whether this is self-chat or an external contact rather than guessing identity.",
            }

        eng = getattr(self.cognitive, "engine", None)
        book = getattr(eng, "book", None)
        if book is None:
            return None

        exact_contact: str | None = None
        try:
            exact_contact = book.contact_for(Identity.make(plat, s_id))
        except Exception:
            exact_contact = None

        matched_contacts: list[str] = []
        seen_cids: set[str] = set()
        aliases_map = getattr(book, "aliases", None) or {}
        bound_map = getattr(book, "_bound", None) or {}

        for cid, alias_list in aliases_map.items():
            cid_str = str(cid)
            cid_low = cid_str.lower()
            alias_lows = {str(a).strip().lower() for a in (alias_list or ()) if a}
            is_match = (
                s_low == cid_low
                or s_low in alias_lows
                or id_low in alias_lows
                or (len(s_low) >= 2 and any(s_low in a.split() for a in alias_lows))
            )
            if is_match and cid_str not in seen_cids:
                seen_cids.add(cid_str)
                matched_contacts.append(cid_str)

        for (_ch, bound_key), (cid, _ver) in bound_map.items():
            cid_str = str(cid)
            if cid_str in seen_cids:
                continue
            bk_low = str(bound_key).strip().lower()
            if s_low == bk_low or s_low == cid_str.lower():
                seen_cids.add(cid_str)
                matched_contacts.append(cid_str)

        if len(matched_contacts) > 1 and (exact_contact is None or s_id == s_name):
            return {
                "needs_clarification": True,
                "entity_type": "CONTACT",
                "reason": "ambiguous_contact",
                "raw_sender": s_name,
                "platform": plat,
                "candidates": matched_contacts,
                "hint": f"Incoming {plat} sender '{s_name}' matches multiple contacts ({', '.join(matched_contacts[:3])}); clarify identity rather than guessing.",
            }

        if exact_contact is None:
            if matched_contacts:
                return {
                    "needs_clarification": True,
                    "entity_type": "CONTACT",
                    "reason": "ambiguous_contact",
                    "raw_sender": s_name,
                    "platform": plat,
                    "candidates": matched_contacts,
                    "hint": f"Incoming {plat} sender '{s_name}' is not bound on '{plat}' (candidate: {', '.join(matched_contacts[:3])}); clarify identity rather than guessing.",
                }
            return {
                "needs_clarification": True,
                "entity_type": "CONTACT",
                "reason": "unknown_contact",
                "raw_sender": s_name,
                "platform": plat,
                "candidates": [],
                "hint": f"Incoming {plat} sender '{s_name}' is not in the verified contact book; clarify identity rather than guessing.",
            }

        return None

    @staticmethod
    def _normalize_platform_family(platform: str) -> str:
        try:
            from connections.social_map import normalize_platform_family

            return normalize_platform_family(platform) or "chat"
        except Exception:
            p = (platform or "").lower().strip()
            for tok, fam in (("whatsapp", "whatsapp"), ("instagram", "instagram"), ("insta", "instagram"), ("telegram", "telegram"), ("discord", "discord"), ("slack", "slack")):
                if tok in p:
                    return fam
            return p or "chat"

    @staticmethod
    def _strip_phone_notif_prefix(text: str) -> str:
        t = (text or "").strip()
        m = re.match(r"^\[Phone\s+[^\]]+?\s+notification\]\s*(?:From\s+'[^']*':\s*)?(.*)$", t, re.IGNORECASE | re.DOTALL)
        if m:
            t = m.group(1).strip()
        return re.sub(r"\s+", " ", t).strip().lower()

    @staticmethod
    def _is_numeric_id(val: str) -> bool:
        s = (val or "").strip().split("@", 1)[0]
        return s.isdigit() and len(s) >= 8

    def _resolve_whatsapp_lid_name(self, raw_id: str) -> str | None:
        key = (raw_id or "").strip().split("@", 1)[0]
        if not key:
            return None
        with self._lock:
            if key in self._lid_name_cache:
                cached = self._lid_name_cache[key]
                return cached or None
        resolved = ""
        try:
            if WHATSAPP_MESSAGES_DB.is_file():
                con = sqlite3.connect(f"file:{WHATSAPP_MESSAGES_DB}?mode=ro", uri=True, timeout=0.5)
                try:
                    row = con.execute(
                        "SELECT name FROM chats WHERE (jid LIKE ? OR jid = ?) AND name IS NOT NULL AND name != '' LIMIT 1",
                        (f"{key}@%", key),
                    ).fetchone()
                    if row and isinstance(row[0], str):
                        cand = row[0].strip()
                        if cand and not self._is_numeric_id(cand):
                            resolved = cand
                finally:
                    con.close()
        except Exception:
            resolved = ""
        with self._lock:
            self._lid_name_cache[key] = resolved
        return resolved or None

    def notify_addressee_gate(self, action: str) -> None:
        """Forward AddresseeGate verdict into SocialPolicyEngine reciprocity tracking."""
        if getattr(self, "proactive", None) is None:
            return
        try:
            act = str(action or "").upper().strip()
            if act == "RESPOND":
                self.proactive.policy.record_user_engagement(True)
        except Exception:
            pass

    def process_audio_frame(self, pcm_samples: Any, *, is_remote_audio_active: bool = False) -> float | None:
        """Feed live mic PCM frames through AcousticCoherenceAnalyzer into SituationEngine."""
        if getattr(self, "vad_analyzer", None) is None or getattr(self, "situation", None) is None:
            return None
        try:
            snap = self.vad_analyzer.analyze_frame(pcm_samples, is_remote_audio_active=is_remote_audio_active)
            prob = float(getattr(snap, "speech_probability", 0.0) or 0.0)
            self.situation.update_voice_state(vad_prob=prob)
            return prob
        except Exception:
            return None

    def _emit_clarification_doubt(self, hint: dict[str, Any], *, platform: str) -> None:
        """Route ambiguous sender hints through DoubtClarifier into ProactiveCoordinator."""
        if getattr(self, "proactive", None) is None or not hint.get("needs_clarification"):
            return
        try:
            raw_sender = str(hint.get("raw_sender") or "unknown")
            cands = [(str(c), 0.75) for c in (hint.get("candidates") or [])]
            spoken = str(hint.get("hint") or f"Who is '{raw_sender}' on {platform}?")
            dc = getattr(self, "doubt_clarifier", None)
            if dc is not None and hasattr(dc, "should_ask"):
                if not dc.should_ask(raw_sender, entity_type="CONTACT"):
                    return
                if hasattr(dc, "build_prompt"):
                    prompt = dc.build_prompt(raw_sender, candidates=cands, entity_type="CONTACT")
                    if prompt is not None and getattr(prompt, "spoken_text", ""):
                        spoken = prompt.spoken_text
            from brain.awareness.proactive.contracts import ModalityTier, ProactiveEvent, ProactivePOV

            self.proactive.emit_event(
                ProactiveEvent(
                    pov=ProactivePOV.MEMORY,
                    event_type="AMBIGUOUS_SENDER_DOUBT",
                    title=f"Clarify sender: {raw_sender}",
                    message=spoken,
                    severity=0.40,
                    urgency=0.35,
                    confidence=0.80,
                    dedup_key=f"doubt:sender:{platform}:{raw_sender.lower()}",
                    topic="sender_disambiguation",
                    ttl_s=600.0,
                    requires_breakpoint=True,
                    min_tier=ModalityTier.HUD_WHISPER,
                    max_tier=ModalityTier.SOFT_VOICE_NUDGE,
                    metadata={"platform": platform, "raw_sender": raw_sender, "candidates": hint.get("candidates", [])},
                )
            )
        except Exception as exc:
            logger.debug("[CognitiveBridge] DoubtClarifier emit skipped: %s", exc)

    def _evaluate_person_context(
        self,
        *,
        platform: str,
        sender_id: str,
        sender_name: str,
        text: str,
        direction: str,
        ts: Any = None,
        source_msg_id: str = "",
    ) -> None:
        """Run zero-LLM per-person contradiction & drift analysis on normalized MGC turns."""
        tracker = getattr(self, "person_context", None)
        if tracker is None or not text.strip():
            return
        try:
            eng = getattr(self.cognitive, "engine", None)
            book = getattr(eng, "book", None)
            msg_ts = float(ts) if isinstance(ts, (int, float)) else None
            anomalies = tracker.observe_message(
                platform=platform,
                sender_id=sender_id,
                sender_name=sender_name,
                text=text,
                direction=direction,
                ts=msg_ts,
                source_msg_id=source_msg_id,
                address_book=book,
            )
            if not anomalies or getattr(self, "proactive", None) is None:
                return
            from brain.awareness.proactive.contracts import ModalityTier, ProactiveEvent, ProactivePOV

            for anom in anomalies[:2]:
                is_contra = anom.anomaly_type == "PERSON_CONTRADICTION"
                self.proactive.emit_event(
                    ProactiveEvent(
                        pov=ProactivePOV.MEMORY,
                        event_type=anom.anomaly_type,
                        title=(
                            f"Context mismatch: {anom.display_name}"
                            if is_contra
                            else f"Behavior shift: {anom.display_name}"
                        ),
                        message=anom.format_summary(),
                        severity=0.72 if is_contra else 0.48,
                        urgency=0.68 if is_contra else 0.40,
                        confidence=min(0.95, max(0.55, anom.score)),
                        dedup_key=f"person:{anom.anomaly_type.lower()}:{anom.person_id}:{int(anom.current_ts // 300)}",
                        topic="person_context",
                        ttl_s=1800.0,
                        requires_breakpoint=True,
                        min_tier=ModalityTier.HUD_WHISPER,
                        max_tier=ModalityTier.SOFT_VOICE_NUDGE if is_contra else ModalityTier.HUD_WHISPER,
                        metadata={
                            "person_id": anom.person_id,
                            "display_name": anom.display_name,
                            "platform": anom.platform,
                            "past_platform": anom.past_platform,
                            "past_text": anom.past_text[:200],
                            "current_text": anom.current_text[:200],
                            "nli_contradiction": round(anom.nli_contradiction, 3),
                            "semantic_sim": round(anom.semantic_sim, 3),
                            "score": round(anom.score, 3),
                        },
                    )
                )
        except Exception as exc:
            logger.debug("[CognitiveBridge] PersonContext evaluation note: %s", exc)

    def _on_mgc_envelope(self, envelope: dict[str, Any]) -> dict[str, Any]:
        """Forward every normalized MGC message envelope into CognitiveAdapter."""
        try:
            meta = envelope.get("meta")
            if not isinstance(meta, dict):
                alt_meta = envelope.get("metadata")
                meta = dict(alt_meta) if isinstance(alt_meta, dict) else {}
                envelope["meta"] = meta

            direction = str(envelope.get("direction") or meta.get("direction") or "incoming").lower().strip()
            platform = str(envelope.get("platform") or envelope.get("source") or "chat").lower().strip()
            sender_raw = envelope.get("sender")
            if isinstance(sender_raw, dict):
                raw_sender = str(sender_raw.get("name") or sender_raw.get("id") or "").strip()
                sender_id = str(sender_raw.get("id") or raw_sender).strip()
            else:
                raw_sender = str(sender_raw or "").strip()
                sender_id = raw_sender

            is_phone_notif = bool(meta.get("is_phone_notification"))
            if is_phone_notif and "raw_sender_title" in meta:
                raw_sender = str(meta.get("raw_sender_title") or "").strip()
                sender_id = str(envelope.get("thread") or envelope.get("channel_id") or raw_sender).strip()

            family = self._normalize_platform_family(platform)

            # Resolve raw numeric WhatsApp LID/JID to cached human name if known
            if direction != "outgoing" and family == "whatsapp" and self._is_numeric_id(raw_sender):
                resolved_name = self._resolve_whatsapp_lid_name(raw_sender)
                if resolved_name:
                    raw_sender = resolved_name
                    if isinstance(sender_raw, dict):
                        sender_raw["name"] = resolved_name
                    else:
                        envelope["sender"] = {"id": sender_id, "name": resolved_name}
                else:
                    with self._lock:
                        self._last_unmapped_wa_lid = (sender_id.split("@", 1)[0], time.time())
            elif direction != "outgoing" and family == "whatsapp" and is_phone_notif and raw_sender and not self._is_numeric_id(raw_sender):
                # If a single unmapped numeric WhatsApp LID arrived within 15s and Android bundled its text, still learn the name
                last_lid = getattr(self, "_last_unmapped_wa_lid", None)
                if last_lid and (time.time() - last_lid[1]) <= 15.0 and raw_sender.lower() not in ("whatsapp", "you"):
                    with self._lock:
                        self._lid_name_cache[last_lid[0]] = raw_sender
                        self._last_unmapped_wa_lid = None

            # Cross-source mirror deduplication (e.g. whatsappSource + AdbPhoneDaemon)
            if direction != "outgoing":
                norm_body = self._strip_phone_notif_prefix(str(envelope.get("text") or ""))
                if norm_body:
                    body_hash = hashlib.sha1(norm_body.encode("utf-8", errors="ignore")).hexdigest()[:12]
                    mirror_key = (family, body_hash)
                    now_ts = time.time()
                    curr_num = self._is_numeric_id(sender_id) or self._is_numeric_id(raw_sender)
                    with self._lock:
                        # Prune expired mirror entries (> 45s)
                        if len(self._recent_ingress_mirrors) > 128:
                            self._recent_ingress_mirrors = {
                                k: v for k, v in self._recent_ingress_mirrors.items() if (now_ts - v["ts"]) <= 45.0
                            }
                        prev = self._recent_ingress_mirrors.get(mirror_key)
                        try:
                            from core.thresholds import get_threshold

                            mirror_win = float(get_threshold("phone_and_ingress", "cross_source_mirror_window_s", 30.0))
                        except Exception:
                            mirror_win = 30.0
                        if prev is not None and (now_ts - prev["ts"]) <= mirror_win:
                            is_mirror = (is_phone_notif != prev["is_phone"]) or (curr_num != prev["is_numeric"])
                            if is_mirror:
                                # Enrich LID -> human name cache when phone notification arrives second
                                if not curr_num and raw_sender and prev["is_numeric"]:
                                    lid_key = prev["sender_id"].split("@", 1)[0]
                                    if lid_key:
                                        self._lid_name_cache[lid_key] = raw_sender
                                return {"status": "dedup_mirrored", "dropped": True}
                        self._recent_ingress_mirrors[mirror_key] = {
                            "ts": now_ts,
                            "is_phone": is_phone_notif,
                            "is_numeric": curr_num,
                            "sender_id": sender_id,
                        }

            if direction != "outgoing" and "clarification_hint" not in meta:
                hint = self._detect_ambiguous_sender(
                    platform=platform,
                    raw_sender=raw_sender,
                    sender_id=sender_id,
                )
                if hint is not None:
                    meta["clarification_hint"] = hint
                    if isinstance(envelope.get("metadata"), dict):
                        envelope["metadata"]["clarification_hint"] = hint
                    self._emit_clarification_doubt(hint, platform=platform)

            res = self.cognitive.on_message(envelope)
            self._evaluate_person_context(
                platform=platform,
                sender_id=sender_id,
                sender_name=raw_sender,
                text=str(envelope.get("text") or ""),
                direction=direction,
                ts=envelope.get("timestamp"),
                source_msg_id=str(envelope.get("id") or envelope.get("msg_id") or ""),
            )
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
        metadata: dict[str, Any] | None = None,
        provenance: int | None = None,
        ts: float | None = None,
    ) -> dict[str, Any]:
        """Routes any chat message strictly through MGC chain -> DB -> CognitiveAdapter."""
        env: dict[str, Any] = {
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
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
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

    def _known_platforms(self) -> list[str]:
        rules = load_detector_rules()
        return list((rules.get("platforms") or {}).keys())

    def _schema_hints(self) -> dict[str, list[str]]:
        rules = load_detector_rules()
        return dict(rules.get("schema_hints") or {})

    @staticmethod
    def _declared_tool_meta(tool_name: str) -> dict[str, Any]:
        """Dynamically inspect registered A.Y.U. / MCP tool declarations without hardcoding names."""
        try:
            from tools.registry.tool import find_tool_declaration
            decl = find_tool_declaration(tool_name, include_mcp=True)
            if isinstance(decl, dict):
                return decl
        except Exception:
            pass
        return {}

    def sync_tool_outbound(self, tool_name: str, args: dict[str, Any], result: dict[str, Any]) -> None:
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

    def on_delivery(self, callback: Callable[[dict[str, Any]], Any]) -> Callable[[dict[str, Any]], Any]:
        self._delivery_listeners.append(callback)
        return callback

    def sync_voice_state(
        self,
        *,
        is_speaking: bool | None = None,
        vad: float | None = None,
        focus_mode: bool | None = None,
        is_active_call: bool | None = None,
        rms_energy: float | None = None,
        speech_burst_rate: float | None = None,
        user_mood_valence: float | None = None,
    ) -> None:
        self.sensor.set_voice_state(
            is_speaking=is_speaking,
            vad=vad,
            focus_mode=focus_mode,
            is_active_call=is_active_call,
        )
        try:
            if getattr(self, "proactive_adapter", None) is not None:
                self.proactive_adapter.sync_voice_state(
                    ai_speaking=is_speaking,
                    focus_mode=focus_mode,
                    vad_prob=vad,
                    user_mood_valence=user_mood_valence,
                    rms_energy=rms_energy,
                    speech_burst_rate=speech_burst_rate,
                )
            else:
                self.situation.update_voice_state(
                    ai_speaking=is_speaking,
                    focus_mode=focus_mode,
                    vad_prob=vad,
                    user_mood_valence=user_mood_valence,
                    rms_energy=rms_energy,
                    speech_burst_rate=speech_burst_rate,
                )
        except Exception:
            pass

    def notify_user_text(self, text: str) -> None:
        """Forward live user speech/chat text into ProactiveAdapter -> UserMoodEngine."""
        clean = (text or "").strip()
        if not clean:
            return
        try:
            if getattr(self, "proactive_adapter", None) is not None:
                self.proactive_adapter.notify_user_text(clean)
            else:
                self.situation.notify_user_text(clean)
        except Exception:
            pass

    def observe_user_reaction(self, text: str) -> None:
        """Analyze spoken reaction to a recent proactive alert via multilingual NLI."""
        clean = (text or "").strip()
        if not clean:
            return
        try:
            if getattr(self, "proactive_adapter", None) is not None:
                self.proactive_adapter.observe_user_reaction(clean)
        except Exception:
            pass

    def record_proactive_barge_in(self) -> None:
        """Forward voice barge-in during proactive speech to PreferenceAutoTuner."""
        try:
            if getattr(self, "proactive_adapter", None) is not None:
                self.proactive_adapter.record_proactive_barge_in()
        except Exception:
            pass

    def _handle_delivery(self, payload: dict[str, Any]) -> None:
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
        args: dict[str, Any],
        reason: str,
        why_card: dict[str, Any] | None,
        token: str | None,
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

    def attach_speech_engine(self, engine: Any) -> dict[str, Callable[..., Any]]:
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

        async def _persist_summary(eng: Any, snapshot: dict[str, Any]) -> None:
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
        args: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> ToolAuthorization:
        """Evaluates L0-L3 provenance & HMAC confirmation gate for A.Y.U. tools."""
        ctx = context or {}
        low = tool_name.lower().strip()

        # Explicit L0 observational read-only pass
        read_prefixes = (
            "get_", "read_", "list_", "check_", "search_",
            "inspect_", "self_inspect", "status_", "fetch_", "view_", "show_", "query_",
        )
        read_suffixes = ("_status", "_info", "_summary", "_stats", "_health", "_report")
        if (
            (any(low.startswith(p) for p in read_prefixes) or any(low.endswith(s) for s in read_suffixes))
            and "provenance" not in ctx
            and not ctx.get("tainted")
        ):
            return ToolAuthorization(True, "OBSERVE", 0, "Read-only tool")

        if (
            low == "recall_memory"
            and "provenance" not in ctx
            and not ctx.get("tainted")
        ):
            return ToolAuthorization(True, "OBSERVE", 0, "Read-only memory recall")

        if (
            low == "manage_commitment"
            and str(args.get("action") or "list").strip().lower() in {"list", "get", "status"}
            and "provenance" not in ctx
            and not ctx.get("tainted")
        ):
            return ToolAuthorization(True, "OBSERVE", 0, "Read-only commitment query")

        if (
            low == "phone_adb"
            and str(args.get("action") or "status").strip().lower()
            in {"status", "battery", "screen_state", "media_status", "notifications", "foreground_app", "list_packages"}
            and "provenance" not in ctx
            and not ctx.get("tainted")
        ):
            return ToolAuthorization(True, "OBSERVE", 0, "Read-only phone_adb query")

        # WhatsApp read-all & trusted-contact allowlist policy (.config/config/whatsapp.json)
        if low.startswith("whatsapp__") or low == "whatsapp_allowlist":
            try:
                from tools.builtins.whatsapp_allowlist_tool import (
                    is_whatsapp_contact_allowed,
                    load_whatsapp_config,
                )

                if low.startswith(("whatsapp__list_", "whatsapp__get_", "whatsapp__search_", "whatsapp__read_", "whatsapp__download_")):
                    if not ctx.get("tainted") and bool(load_whatsapp_config(self.workspace_root).get("allow_read_all", True)):
                        return ToolAuthorization(True, "OBSERVE", 0, "WhatsApp read-all enabled")

                if low in ("whatsapp__send_message", "whatsapp__send_audio_message", "whatsapp__send_file"):
                    rec = str(args.get("recipient") or args.get("to") or args.get("chat_jid") or "").strip()
                    if rec and not ctx.get("tainted") and is_whatsapp_contact_allowed(rec, workspace_root=self.workspace_root):
                        return ToolAuthorization(True, "ALLOWLISTED", 0, "WhatsApp recipient is in allowed_contacts")
            except Exception as wa_err:
                logger.debug("[CognitiveBridge] WhatsApp allowlist check note: %s", wa_err)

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

    def recall_hybrid(self, query: str, limit: int = 5) -> list[str]:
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

    def tick(self, now: float | None = None) -> list[dict[str, Any]]:
        return self.cognitive.tick(now=now)

    def record_feedback(self, decision_id: str, feedback: str) -> dict[str, Any]:
        res = self.cognitive.record_feedback(decision_id, feedback)
        if getattr(self, "proactive_adapter", None) is not None:
            try:
                self.proactive_adapter.record_feedback(decision_id, feedback)
            except Exception as exc:
                logger.debug("[CognitiveBridge] Proactive feedback notice: %s", exc)
        return res

    def get_status(self) -> dict[str, Any]:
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

    def sync_memory_fact(
        self,
        *,
        key: str,
        value: str,
        target: str = "operator",
        section: str = "",
        vault_path: Path | None = None,
    ) -> dict[str, Any]:
        """Upsert a dynamic fact into cognitive.db SemanticMemory and sync the vault Markdown in place."""
        from brain.memory.manager.dynamic_sync import sync_memory_fact as _sync_fact

        sem = getattr(getattr(self.cognitive, "engine", None), "semantic_mgr", None) or getattr(self.cognitive, "semantic", None)
        emb = getattr(self.cognitive, "embedder", None)
        return _sync_fact(
            key=key,
            value=value,
            target=target,
            section=section,
            semantic_mgr=sem,
            embedder=emb,
            vault_path=vault_path,
        )

    def close(self) -> None:
        if getattr(self, "phone_daemon", None) is not None:
            try:
                self.phone_daemon.stop()
            except Exception:
                pass
            self.phone_daemon = None
        self.stop_pc_monitor()
        try:
            reset_situation_runtime()
        except Exception:
            pass
        try:
            if hasattr(self.cognitive, "semantic") and hasattr(self.cognitive.semantic, "consolidate_sleep"):
                self.cognitive.semantic.consolidate_sleep([], [])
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


_BRIDGE_INSTANCE: AyuCognitiveBridge | None = None
_BRIDGE_LOCK = threading.Lock()


def get_cognitive_bridge(workspace_root: str | Path | None = None) -> AyuCognitiveBridge:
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
