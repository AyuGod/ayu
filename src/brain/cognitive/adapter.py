"""
Plug-and-Use Cognitive Adapter (`AyuEngine` v4.1 Canonical Entrypoint)
═══════════════════════════════════════════════════════════════════════
Single clean, host-agnostic adapter wrapping the hardened v4.1 AyuEngine,
M1-M6 SQLite persistence, ONNX semantic embedder, Security gates, and Learning.

Usage in any codebase:
    from brain.cognitive.adapter import CognitiveAdapter
    cog = CognitiveAdapter.from_config(...)
    cog.mount(delivery=..., confirm=..., sensor=...)
    cog.on_message({"platform": "slack", "sender": "alice", "text": "Server down", "direction": "incoming"})
    deliveries = cog.tick()
    verdict = cog.authorize_tool("send_email", {"to": "alice"}, provenance=Prov.USER_EXPLICIT)
"""

from __future__ import annotations

import datetime
import logging
import re
import secrets
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np

from brain.cognitive.arbitration.escalation import EscalationManager, NotificationChannel
from brain.cognitive.arbitration.timing import receptivity, veto_class
from brain.cognitive.attention.expectation_monitor import ExpectationMonitor
from brain.cognitive.attention.salience import BoundedTrustSalienceEngine
from brain.cognitive.core.config import CognitiveConfig, get_cognitive_config
from brain.cognitive.core.engine import AyuEngine, Delivery, Incoming, Outcome
from brain.cognitive.core.knobs import CompiledParams, UserKnobs, compile_knobs
from brain.cognitive.core.rules import ExplicitUserRules
from brain.cognitive.execution.self_check import (
    DeliberationSelfCheck,
    InterventionStance,
    ReversibilityRisk,
    SelfCheckValidator,
)
from brain.cognitive.execution.why_reporter import WhyReporter
from brain.cognitive.memory.commitment_engine import DurableJournal
from brain.cognitive.memory.embedder import EmbedderProtocol, create_embedder
from brain.cognitive.memory.episodic import ColdArchive, EpisodicMemoryManager, quantize_int8
from brain.cognitive.memory.epistemic_graph import EpistemicKnowledgeGraph
from brain.cognitive.memory.focus import WorkingFocusManager
from brain.cognitive.memory.hybrid_retrieval import HybridAssociativeRetriever
from brain.cognitive.memory.prospective import ProspectiveMemoryManager
from brain.cognitive.memory.schema import init_database
from brain.cognitive.memory.semantic import SemanticMemoryManager
from brain.cognitive.memory.tom import TheoryOfMindModel
from brain.cognitive.ports import (
    CallbackConfirmationPort,
    CallbackDeliveryPort,
    ConfirmationPort,
    DefaultLocalSensorPort,
    DeliveryPort,
    SensorPort,
)
from brain.cognitive.security.action_gate import (
    ActionGate,
    ConfirmationAuthority,
    GateDecision,
    action_cap,
)
from brain.cognitive.security.egress_guard import EgressGuard
from brain.cognitive.security.provenance import Prov, Provenance
from brain.cognitive.security.pseudonymizer import (
    ContactGazetteer,
    Identity,
    Pseudonymizer,
    scrub_secrets,
)
from brain.cognitive.watcher import CognitiveWatcher, get_cognitive_watcher

logger = logging.getLogger("AYU.Cognitive.Adapter")

H = 3600.0


@dataclass
class ToolAuthorization:
    allowed: bool
    verdict: str
    effective_level: int
    reason: str = ""
    token: str | None = None
    requires_confirmation: bool = False
    why_card: dict[str, Any] | None = None


class CognitiveAdapter:
    """
    Zero-hardcoding plug-and-use Cognitive Core Adapter built directly on AyuEngine v4.1
    with full SQLite WAL persistence and ONNX semantic embeddings.
    """

    def __init__(
        self,
        config: CognitiveConfig | None = None,
        *,
        embedder: EmbedderProtocol | None = None,
        sensor: SensorPort | None = None,
        delivery: DeliveryPort | None = None,
        confirmation: ConfirmationPort | None = None,
    ):
        self.config = config or get_cognitive_config()
        if str(self.config.db_path) != ":memory:":
            self.config.ensure_dirs()

        self._lock = threading.RLock()

        try:
            tz = ZoneInfo(self.config.timezone)
        except Exception:
            tz = ZoneInfo("UTC")
        self.tz = tz

        # 1. Load knobs dynamically before compiling engine params
        self.knobs = UserKnobs.load_from_file(self.config.config_file)
        if not (self.config.config_file and self.config.config_file.is_file()):
            self.knobs = UserKnobs(
                focus_strictness=self.config.focus_strictness,
                hourly_budget_max=self.config.hourly_budget_max,
                privacy_mode=self.config.privacy_mode,
            )
        self.params: CompiledParams = compile_knobs(
            focus=self.knobs.focus_strictness,
            hourly_budget=self.knobs.hourly_budget_max,
            privacy_mode=self.knobs.privacy_mode,
        )

        # 2. SQLite + ONNX Embedder + Memory Subsystems (M1-M6)
        db_target = str(self.config.db_path) if self.config.db_path else ":memory:"
        self.db_conn: sqlite3.Connection = init_database(db_target)
        self.embedder: EmbedderProtocol = embedder or create_embedder(self.config.embedder)
        self.archive = ColdArchive(con=self.db_conn, embedder=self.embedder)
        self.episodic = EpisodicMemoryManager(conn=self.db_conn, embedder=self.embedder)
        self.focus = WorkingFocusManager(capacity=200, tau_focus_seconds=600.0)
        self.semantic = SemanticMemoryManager(conn=self.db_conn)
        self.graph = EpistemicKnowledgeGraph(conn=self.db_conn)
        self.prospective = ProspectiveMemoryManager(conn=self.db_conn)
        self.tom_model = TheoryOfMindModel(conn=self.db_conn)
        self.retriever = HybridAssociativeRetriever(
            episodic_mgr=self.episodic,
            semantic_mgr=self.semantic,
            graph_mgr=self.graph,
            lambda_mmr=0.70,
            default_token_budget=1500,
        )

        # 3. Durable Journal + Hardened AyuEngine (v4.1)
        journal = DurableJournal(str(self.config.journal_path)) if str(self.config.db_path) != ":memory:" else None
        self.watcher: CognitiveWatcher = get_cognitive_watcher(self.config.log_path)
        self.engine = AyuEngine(
            params=self.params,
            now=time.time(),
            archive=self.archive,
            tz=self.tz,
            journal=journal,
            conn=self.db_conn,
            watcher=self.watcher,
        )
        # Keep HotIndex unified between M2 EpisodicMemoryManager & AyuEngine
        self.conn = self.db_conn
        self.episodic.hot = self.engine.hot
        self.db_flusher: Any = None
        if db_target and db_target != ":memory:":
            try:
                from brain.cognitive.learning.db_flusher import AsyncBatchDatabaseFlusher

                self.db_flusher = AsyncBatchDatabaseFlusher(db_target)
                self.db_flusher.start()
            except Exception:
                self.db_flusher = None
        self.rules = ExplicitUserRules()
        self.expectation_monitor = ExpectationMonitor(
            conn=self.db_conn,
            commitment_engine=self.engine.ledger,
            coverage_monitor=self.engine.cov,
        )
        self.why_reporter = WhyReporter(history_capacity=200)
        self.escalation = EscalationManager(default_ack_timeout_sec=90.0)
        from brain.cognitive.attention.informative_detector import InformativeMessageDetector
        _inf_cache = (self.config.data_dir / "informative_cache.json") if self.config.data_dir else None
        self.informative_detector = InformativeMessageDetector(
            embedder=self.embedder,
            cache_path=_inf_cache,
            use_default_llm=bool(self.config.informative_llm_enabled),
            rpm_limit=float(self.config.informative_llm_rpm_limit),
            group_rpm_limit=float(self.config.informative_group_rpm_limit),
            report_language=str(self.config.informative_report_language),
        )

        # 4. Security & Privacy Stack
        self._authority = ConfirmationAuthority(secrets.token_bytes(32))
        self.action_gate = ActionGate(authority=self._authority)
        self.self_check = SelfCheckValidator()
        self.gazetteer = ContactGazetteer()
        self.pseudonymizer = Pseudonymizer(gazetteer=self.gazetteer)
        self.egress_guard = EgressGuard(pseudonymizer=self.pseudonymizer)

        # 5. Ports
        self.sensor: SensorPort = sensor or DefaultLocalSensorPort(self.engine.shared_hw_state)
        self.delivery: DeliveryPort | None = (
            delivery
            if (delivery is None or isinstance(delivery, DeliveryPort) or hasattr(delivery, "deliver"))
            else CallbackDeliveryPort(delivery)
        )
        if confirmation is None:
            self.confirmation: ConfirmationPort = CallbackConfirmationPort(default_allow=False)
        elif isinstance(confirmation, ConfirmationPort) or hasattr(confirmation, "request_confirmation"):
            self.confirmation = confirmation
        else:
            self.confirmation = CallbackConfirmationPort(confirmation)
        self._proposal_meta: dict[str, dict[str, Any]] = {}

    @classmethod
    def from_config(
        cls,
        config: CognitiveConfig | str | Path | None = None,
        **overrides: Any,
    ) -> CognitiveAdapter:
        if isinstance(config, (str, Path)):
            cfg = CognitiveConfig.from_file(config, **overrides)
        elif isinstance(config, CognitiveConfig):
            cfg = config
        else:
            cfg = CognitiveConfig.from_env(**overrides)
        return cls(config=cfg)

    def mount(
        self,
        *,
        sensor: SensorPort | None = None,
        delivery: DeliveryPort | Callable[[dict[str, Any]], Any] | None = None,
        confirmation: ConfirmationPort | Callable[..., bool] | None = None,
        trusted_contacts: dict[str, dict[str, Any]] | None = None,
    ) -> CognitiveAdapter:
        """Plug-and-use attachment of host capabilities & trusted contacts."""
        with self._lock:
            if sensor is not None:
                self.sensor = sensor
            if delivery is not None:
                self.delivery = delivery if isinstance(delivery, DeliveryPort) else CallbackDeliveryPort(delivery)
            if confirmation is not None:
                self.confirmation = (
                    confirmation
                    if isinstance(confirmation, ConfirmationPort)
                    else CallbackConfirmationPort(confirmation)
                )
            if trusted_contacts:
                for cid, info in trusted_contacts.items():
                    self.bind_contact(
                        contact_id=cid,
                        channel=str(info.get("channel", "chat")),
                        key=str(info.get("key", cid)),
                        aliases=list(info.get("aliases", ())),
                        verified=bool(info.get("verified", True)),
                    )
        return self

    def bind_contact(
        self,
        contact_id: str,
        channel: str,
        key: str,
        aliases: Iterable[str] = (),
        verified: bool = True,
    ) -> None:
        ident = Identity.make(channel, key)
        self.engine.book.bind(contact_id, ident, verified=verified, aliases=aliases)
        alias_list = list(aliases)
        primary = alias_list[0] if alias_list else contact_id
        self.gazetteer.register_contact(contact_id, primary, alias_list[1:] if len(alias_list) > 1 else [])

    def configure_knobs(self, knobs: UserKnobs, *, persist: bool = True) -> CompiledParams:
        """Applies user knobs genuinely to AyuEngine thresholds, budget, and dual ascent."""
        with self._lock:
            self.knobs = knobs
            self.params = knobs.compile_params()
            self.engine.apply_params(self.params)
            if persist and self.config.config_file:
                self.knobs.save_to_file(self.config.config_file)
            return self.params

    def _is_owner(self, sender: str, metadata: dict[str, Any]) -> bool:
        direction = str(metadata.get("direction") or "").lower().strip()
        if direction == "outgoing":
            return True
        low = sender.strip().lower()
        return low in {a.lower() for a in self.config.owner_aliases}

    def _extract_features(
        self,
        text: str,
        vec: np.ndarray,
        ts: float,
        trust: float,
        sender_key: str,
        novelty_override: float | None = None,
    ) -> dict[str, float]:
        low = (text or "").lower()
        lex = BoundedTrustSalienceEngine.extract_lexical_features(text)
        from brain.cognitive.memory.nli_classifier import classify_urgency_nli

        nli_urg = classify_urgency_nli(text or "")
        if nli_urg is not None:
            nli_crit, nli_u = nli_urg
        else:
            nli_crit = any(k in low for k in self.config.critical_keywords)
            nli_u = nli_crit or any(k in low for k in self.config.urgent_keywords)

        if nli_crit:
            lex["U"] = max(lex["U"], 0.92)
            lex["Stakes"] = max(lex["Stakes"], 0.95)
            lex["Sp"] = max(lex["Sp"], 0.85)
        elif nli_u:
            lex["U"] = max(lex["U"], 0.78)
            lex["Stakes"] = max(lex["Stakes"], 0.65)

        novelty = float(novelty_override) if novelty_override is not None else self.focus.compute_novelty(vec)
        dt = datetime.datetime.fromtimestamp(ts, tz=self.tz)
        # Mild circadian salience curve (work hours slightly higher responsiveness weight)
        d_circ = 0.75 if 8 <= dt.hour <= 22 else 0.45
        st = self.engine.stats.get(sender_key)
        e_resp = min(1.0, 0.4 + 0.1 * st.replies) if st else max(0.3, trust * 0.7)
        return {
            "N": float(novelty),
            "U_raw": float(lex["U"]),
            "U": float(lex["U"]),
            "D": float(d_circ),
            "E": float(max(e_resp, lex.get("E", 0.3))),
            "Sp": float(lex.get("Sp", 0.3)),
            "Stakes": float(lex.get("Stakes", 0.0)),
            "p_spam": float(lex.get("p_spam", 0.0)),
        }

    def on_message(self, envelope: dict[str, Any]) -> dict[str, Any]:
        """
        Ingests a normalized MGC/generic message envelope handling both incoming
        and outgoing directions dynamically without hardcoded channel logic.
        """
        with self._lock:
            curr_ts_raw = envelope.get("ts") or envelope.get("timestamp")
            try:
                now = float(curr_ts_raw) if curr_ts_raw is not None else time.time()
            except (TypeError, ValueError):
                now = time.time()

            platform = str(envelope.get("platform") or envelope.get("source") or "chat").lower().strip()
            sender_raw = envelope.get("sender") or "unknown"
            sender = (
                str(sender_raw.get("name") or sender_raw.get("id") or "unknown")
                if isinstance(sender_raw, dict)
                else str(sender_raw)
            )
            sender_id = (
                str(sender_raw.get("id") or sender)
                if isinstance(sender_raw, dict)
                else sender
            )
            recipient = str(envelope.get("recipient") or "owner")
            text = str(envelope.get("text") or envelope.get("content") or "").strip()
            thread_id = str(envelope.get("channel_id") or envelope.get("thread") or sender or "general")
            meta = dict(envelope.get("meta") or envelope.get("metadata") or {})
            direction = str(envelope.get("direction") or meta.get("direction") or "incoming").lower().strip()

            if not text:
                return {"kind": "IGNORED_EMPTY", "direction": direction}

            self.engine.cov.heartbeat(platform, now)

            # Outgoing branch -> resolves open situations & closes/spawns commitments
            if direction == "outgoing" or self._is_owner(sender, {"direction": direction}):
                ident = Identity.make(platform, recipient)
                attachments = envelope.get("attachments") or []
                has_att = bool(attachments) or bool(meta.get("has_attachment"))
                label, commitments = self.engine.handle_outgoing(
                    thread_id=thread_id,
                    text=text,
                    counterparty=recipient,
                    now=now,
                    has_attachment=has_att,
                    ident=ident,
                )
                self.expectation_monitor.record_message_arrival(recipient, timestamp=now, channel_id=platform)
                vec = self.embedder.embed(text, mode="passage")
                self.focus.ingest_event(
                    item_id=str(envelope.get("id") or f"out_{uuid.uuid4().hex[:8]}"),
                    source=platform,
                    actor=sender,
                    content=scrub_secrets(text)[0],
                    vector=vec,
                    is_user_authored=True,
                    now=now,
                )
                return {
                    "kind": "OUTGOING_RESOLVED",
                    "label": label,
                    "thread_id": thread_id,
                    "commitments_spawned": [c.cid for c in commitments],
                }

            # Incoming branch
            hw = self.sensor.read_hw_snapshot(now)
            rule_eval = self.rules.evaluate(
                sender=sender,
                text=text,
                is_screen_sharing=hw.screen_share,
                now=now,
            )
            clean_text, _ = scrub_secrets(text)
            vec = self.embedder.embed(clean_text, mode="passage")
            ev_id = str(envelope.get("id") or f"ev_{uuid.uuid4().hex[:10]}")
            # Compute novelty BEFORE inserting the current event into working focus,
            # otherwise cos(vec, vec) == 1.0 clamps novelty to 0.0 on every message.
            pre_novelty = self.focus.compute_novelty(vec)

            item, is_dup = self.focus.ingest_event(
                item_id=ev_id,
                source=platform,
                actor=sender,
                content=clean_text,
                vector=vec,
                is_user_authored=False,
                now=now,
            )
            if is_dup:
                return {"kind": "DUPLICATE", "ev_id": ev_id}

            self.expectation_monitor.record_message_arrival(sender, timestamp=now, channel_id=platform)

            trust = float(
                meta.get(
                    "trust",
                    self.config.platform_trust_defaults.get(platform, self.config.default_platform_trust),
                )
            )
            ident = Identity.make(platform, sender_id)
            if envelope.get("provenance", 0) >= 2 and self.engine.book.contact_for(ident) is None:
                self.engine.book.bind(sender, ident, verified=True)

            feats = self._extract_features(clean_text, vec, now, trust, ident.key, novelty_override=pre_novelty)
            from brain.cognitive.memory.nli_classifier import classify_urgency_nli

            nli_urg = classify_urgency_nli(clean_text)
            if nli_urg is not None:
                is_crit, is_urg = nli_urg
            else:
                low = clean_text.lower()
                is_crit = any(k in low for k in self.config.critical_keywords)
                is_urg = is_crit or any(k in low for k in self.config.urgent_keywords)
            stakes = max(feats["Stakes"], 0.95 if is_crit else (0.65 if is_urg else 0.15))
            req_flag = (
                bool(meta["is_new_request"])
                if "is_new_request" in meta
                else self.engine.ledger.is_incoming_request_candidate(clean_text, vec=vec)
            )

            inc = Incoming(
                ev_id=ev_id,
                ts=now,
                channel=platform,
                identity=ident,
                display_name=sender,
                thread_id=thread_id,
                text=clean_text,
                features=feats,
                vec=vec,
                directed=bool(meta.get("directed", True)),
                is_new_request=req_flag,
                has_attachment=bool(envelope.get("attachments")),
                informational=not (is_crit or is_urg),
                p_spam=feats["p_spam"],
                stakes=stakes,
                stakes_origin="CONTENT",
                goal_rel=float(meta.get("goal_rel", 0.3)),
                entities={sender.lower(), platform},
                bypass_accumulator=bool(rule_eval.bypass_accumulator and not rule_eval.is_blocked),
            )
            outcome: Outcome = self.engine.handle_incoming(inc, now)

            if outcome.kind == "ARCHIVED_ONLY" and not is_crit and clean_text:
                saved_contact = self.engine.book.contact_for(ident)
                resolved_sender = saved_contact or sender
                inf_verdict = self.informative_detector.evaluate(
                    clean_text,
                    vec=vec,
                    burst_count=max(1, int(meta.get("burst_count", 1))),
                    sender_trust=trust,
                    is_dm=bool(meta.get("directed", True)),
                    allow_llm=bool(self.config.informative_llm_enabled),
                    sender=resolved_sender,
                    platform=platform,
                    thread_id=thread_id,
                    has_attachment=bool(envelope.get("attachments")),
                )
                if inf_verdict.is_informative:
                    try:
                        self.watcher.log("INFORMATIVE_DETECTED", {
                            "thread_id": thread_id,
                            "sender": sender,
                            "category": inf_verdict.category,
                            "language": inf_verdict.language,
                            "stage": inf_verdict.stage_used,
                            "urgency": round(inf_verdict.urgency, 3),
                        })
                    except Exception:
                        pass

            if outcome.proposal is not None:
                why = self.why_reporter.build_why_card(
                    decision_id=ev_id,
                    proposal_id=outcome.proposal.pid,
                    title=f"{sender} ({platform})",
                    channel_selected="CRITICAL_ALERT" if is_crit else "HUD_NOTICE",
                    salience_factors={"salience": outcome.salience, "U": feats["U"], "Stakes": stakes},
                    receptivity_factors={"idle_s": hw.idle_s, "call": hw.call, "screen_share": hw.screen_share},
                    is_critical=is_crit,
                    now=now,
                )
                self._proposal_meta[outcome.proposal.pid] = {
                    "sender": sender,
                    "platform": platform,
                    "thread_id": thread_id,
                    "preview": clean_text[:240],
                    "why_card": why.__dict__ if hasattr(why, "__dict__") else str(why),
                    "is_blocked_by_rule": rule_eval.is_blocked,
                }

            return {
                "kind": outcome.kind,
                "reason": outcome.reason,
                "salience": outcome.salience,
                "provenance": int(outcome.prov),
                "sit_id": outcome.sit_id,
                "scam_warning": outcome.scam_warning,
            }

    def tick(self, now: float | None = None) -> list[dict[str, Any]]:
        """Runs timing arbitration over pending proposals & overdue expectations, emitting via DeliveryPort."""
        with self._lock:
            curr = now if now is not None else time.time()
            hw = self.sensor.read_hw_snapshot(curr)
            overdue = self.expectation_monitor.check_overdue_expectations(now=curr)
            deliveries: list[Delivery] = self.engine.tick(now=curr, hw=hw)
            emitted: list[dict[str, Any]] = []

            veto = veto_class(hw)
            r_soft, _ = receptivity(hw, 0.6)

            for d in deliveries:
                meta = self._proposal_meta.pop(d.pid, {})
                ch = self.escalation.register_dispatch(
                    proposal_id=d.pid,
                    priority=0.85 if d.lane in ("CRITICAL", "COMMITMENT") else 0.70,
                    stakes=0.90 if d.lane == "CRITICAL" else 0.35,
                    voice_permitted=(veto == "NONE" and hw.vad < 0.3),
                    receptivity=r_soft,
                    now=curr,
                )
                payload = {
                    "pid": d.pid,
                    "lane": d.lane,
                    "channel": ch.name if isinstance(ch, NotificationChannel) else d.channel,
                    "reason": d.reason,
                    "sender": meta.get("sender", ""),
                    "platform": meta.get("platform", ""),
                    "thread_id": meta.get("thread_id", ""),
                    "preview": meta.get("preview", ""),
                    "why_card": meta.get("why_card"),
                }
                emitted.append(payload)
                if self.delivery is not None:
                    try:
                        self.delivery.deliver(payload)
                    except Exception as exc:
                        logger.debug("[CognitiveAdapter] DeliveryPort failed: %s", exc)

            for alert in overdue:
                payload = {
                    "pid": alert.commitment_id,
                    "lane": "COMMITMENT_SLA",
                    "channel": "HUD_NOTICE" if veto != "ABSOLUTE" else "AURA_PULSE",
                    "reason": "OVERDUE_SLA" if alert.is_overdue else "IMMINENT_SLA",
                    "sender": alert.counterparty,
                    "platform": alert.channel_id or "commitment",
                    "preview": alert.title,
                    "slack_hours": alert.slack_hours,
                }
                emitted.append(payload)
                if self.delivery is not None:
                    try:
                        self.delivery.deliver(payload)
                    except Exception:
                        pass

            return emitted

    def authorize_tool(
        self,
        tool_name: str,
        args: dict[str, Any],
        *,
        context_provenance: int | Prov | Provenance = Prov.USER_EXPLICIT,
        arg_provenance: int | Prov | Provenance | None = None,
        proposed_level: int = 2,
        user_verified_rule: bool = False,
        tainted: bool = False,
        token: str | None = None,
        now: float | None = None,
    ) -> ToolAuthorization:
        """
        Enforces Provenance + HMAC ConfirmationAuthority + Layer-6 SelfCheckValidator
        before any mutating/external tool runs.
        """
        curr = now if now is not None else time.time()
        ctx_p = Prov.from_value(context_provenance)
        arg_p = Prov.from_value(arg_provenance) if arg_provenance is not None else ctx_p
        hw = self.sensor.read_hw_snapshot(curr)

        low_tool = tool_name.lower().strip()
        arg_blob = " ".join(str(v) for v in (args or {}).values())
        is_inj = self.action_gate.detect_prompt_injection(arg_blob)
        is_tainted_input = bool(tainted or is_inj or min(ctx_p, arg_p) < Prov.USER_EXPLICIT)

        # Layer-6 deterministic safety check
        if low_tool in self.action_gate.IRREVERSIBLE_TOOLS or re.search(
            r"(?:^|_)(?:delete|drop|kill|format|push_force|pay|send_message)(?:$|_)",
            low_tool,
        ):
            risk = ReversibilityRisk.IRREVERSIBLE
        elif proposed_level >= 2 or action_cap(ctx_p, arg_p, user_verified_rule, is_tainted_input, tool_name) <= 2:
            risk = ReversibilityRisk.MODERATE
        else:
            risk = ReversibilityRisk.TRIVIAL

        draft_stance = (
            InterventionStance.ACT_AUTONOMOUS
            if proposed_level >= 3
            else (
                InterventionStance.ASK_CONFIRMATION
                if proposed_level >= 2
                else InterventionStance.DEFER_TO_BREAKPOINT
            )
        )
        draft = DeliberationSelfCheck(
            reasonable_now=bool(
                ctx_p >= Prov.USER_EXPLICIT or veto_class(hw) != "ABSOLUTE"
            ),
            confidence=0.88 if not is_tainted_input else 0.40,
            reversibility=risk,
            risk_if_wrong=(
                "Permanent external side effect"
                if risk == ReversibilityRisk.IRREVERSIBLE
                else "Reversible local state change"
            ),
            cheapest_safe_alternative="Surface confirmation modal or action pill",
            decision=draft_stance,
            tool_name=tool_name,
            tool_arguments={k: v for k, v in (args or {}).items() if isinstance(k, str)},
            rationale=f"Tool '{tool_name}' safety check",
        )
        validated = self.self_check.validate_and_clamp(
            draft,
            hw_snapshot=hw,
            provenance=min(ctx_p, arg_p),
            is_tainted=is_tainted_input,
            irreversible_tools=self.action_gate.IRREVERSIBLE_TOOLS,
            conformal_pass=not is_tainted_input,
        )

        effective_proposed = min(int(proposed_level), int(validated.effective_autonomy))
        dec: GateDecision = self.action_gate.decide(
            action_type=tool_name,
            args=args,
            proposed_level=effective_proposed,
            ctx_prov=ctx_p,
            arg_prov=arg_p,
            verified_rule=user_verified_rule,
            tainted=bool(tainted or is_inj),
            now=curr,
            token=token,
            conformal_singleton=not is_tainted_input,
            rate_ok=True,
        )

        clamp_reason = "; ".join(validated.clamp_reasons)
        why = {
            "tool": tool_name,
            "verdict": dec.verdict,
            "effective_level": dec.level,
            "final_stance": validated.final_stance.value,
            "was_clamped": validated.was_clamped,
            "ctx_prov": int(ctx_p),
            "arg_prov": int(arg_p),
            "tainted": bool(is_tainted_input),
            "reason": dec.reason or clamp_reason,
        }

        if validated.final_stance in (
            InterventionStance.DIGEST,
            InterventionStance.DEFER_TO_BREAKPOINT,
            InterventionStance.IGNORE,
        ):
            return ToolAuthorization(
                False,
                f"CLAMPED_{validated.final_stance.value}",
                dec.level,
                clamp_reason or dec.reason or validated.final_stance.value,
                requires_confirmation=False,
                why_card=why,
            )

        if dec.verdict in ("EXECUTE", "EXECUTE_L3", "OBSERVE"):
            return ToolAuthorization(True, dec.verdict, dec.level, dec.reason, why_card=why)

        if dec.verdict == "SUGGEST_PILL_ONLY":
            return ToolAuthorization(False, dec.verdict, dec.level, "UNTRUSTED_PILL_ONLY", requires_confirmation=True, why_card=why)

        # CONFIRM_MODAL: mint single-use HMAC token bound to exact (tool_name, canonical args)
        ah = self._authority.action_hash(tool_name, args)
        minted = self._authority.mint(ah, curr)
        approved = self.confirmation.request_confirmation(
            tool_name, args, dec.reason or "Confirmation required", why, minted
        )
        if approved and self._authority.verify(minted, ah, time.time()):
            return ToolAuthorization(True, "EXECUTE_CONFIRMED", dec.level, "USER_CONFIRMED", token=minted, why_card=why)
        return ToolAuthorization(False, "DECLINED_OR_PENDING", dec.level, dec.reason or "CONFIRM_REQUIRED", token=minted, requires_confirmation=True, why_card=why)

    def build_context_block(
        self,
        query: str = "",
        *,
        entities: set[str] | None = None,
        token_budget: int = 1200,
        sanitize_for_cloud: bool = True,
    ) -> str:
        """Builds a compact, privacy-scrubbed context injection block for any LLM prompt."""
        parts: list[str] = []
        hw = self.sensor.read_hw_snapshot(time.time())
        parts.append(
            f"[Cognitive Telemetry] idle={hw.idle_s:.1f}s | focus_dnd={hw.dnd} | call={hw.call} | screen_share={hw.screen_share}"
        )

        open_commits = [c for c in self.engine.ledger.items.values() if c.status == "OPEN"]
        if open_commits:
            lines = [f"- [{c.ctype}] {c.title} (with {c.counterparty})" for c in open_commits[:5]]
            parts.append("[Open Commitments]\n" + "\n".join(lines))

        digest_pending = self.engine.digest.pending()
        if digest_pending:
            d_lines = [
                f"- {p.payload.get('text', p.payload.get('title', p.pid))}"
                for p in digest_pending[:5]
                if isinstance(p.payload, dict)
            ]
            if d_lines:
                parts.append("[Queued Digest Updates]\n" + "\n".join(d_lines))

        if query:
            q_vec = self.embedder.embed(query, mode="query")
            items = self.retriever.retrieve_context(
                query_text=query,
                query_vector=q_vec,
                query_entities=entities,
                token_budget=token_budget,
            )
            if items:
                parts.append(self.retriever.format_prompt_context(items))

        block = "\n\n".join(parts)
        if sanitize_for_cloud and self.knobs.privacy_mode != "STRICT_LOCAL":
            scrubbed, _ = self.pseudonymizer.scrub_and_pseudonymize(block)
            return scrubbed
        return scrub_secrets(block)[0]

    def get_anomalous_absences(self, now: float | None = None) -> list[tuple[str, float]]:
        """Return contacts with statistically significant communication silence."""
        with self._lock:
            fn = getattr(self.engine, "get_anomalous_absences", None)
            return fn(now=now) if callable(fn) else []

    def observe_window_dwell(
        self,
        app_name: str,
        window_title: str,
        dwell_seconds: float,
        now: float | None = None,
    ) -> None:
        """Feed live desktop window dwell into TheoryOfMindModel."""
        if dwell_seconds <= 0.0:
            return
        with self._lock:
            curr = time.time() if now is None else now
            thread_key = f"{(app_name or '').strip().lower()}:{(window_title or '')[:40].strip().lower()}".strip(":")
            if thread_key and hasattr(self.tom_model, "observe_thread_dwell"):
                try:
                    self.tom_model.observe_thread_dwell(
                        thread_id=thread_key,
                        dwell_seconds=float(dwell_seconds),
                        had_interaction=(dwell_seconds >= 3.0),
                        now=curr,
                    )
                except Exception:
                    pass
            if window_title and hasattr(self.tom_model, "observe_visual_exposure"):
                try:
                    self.tom_model.observe_visual_exposure(
                        item_id=thread_key or app_name or "window",
                        dwell_seconds=float(dwell_seconds),
                        match_q=0.75,
                        now=curr,
                    )
                except Exception:
                    pass

    def record_feedback(self, decision_id: str, feedback_label: str, now: float | None = None) -> dict[str, Any]:
        """Routes user feedback (ACTED / DISMISS_FAST / SNOOZED / MUTED / MISSED / helpful / noisy) to AyuEngine."""
        with self._lock:
            curr = now if now is not None else time.time()
            hw = self.sensor.read_hw_snapshot(curr)
            r_soft, _ = receptivity(hw, 0.6)
            return self.engine.record_feedback(decision_id, feedback_label, r_soft=r_soft, now=curr)

    def reindex_embeddings(self, batch_size: int = 64) -> int:
        """Upgrades legacy hash vectors in SQLite to current semantic embedder_id."""
        with self._lock:
            target_ver = self.embedder.model_version
            rows = self.db_conn.execute(
                """
                SELECT e.rid, e.content
                FROM events e
                LEFT JOIN embeddings m ON m.rid = e.rid
                WHERE e.content_mode = 'FULL' AND e.content != ''
                  AND (m.model_version IS NULL OR m.model_version != ?)
                LIMIT ?
                """,
                (target_ver, int(batch_size)),
            ).fetchall()
            if not rows:
                return 0
            texts = [str(r[1]) for r in rows]
            vecs = self.embedder.embed_batch(texts, mode="passage")
            with self.db_conn:
                for (rid, _), vec in zip(rows, vecs):
                    self.db_conn.execute(
                        "INSERT OR REPLACE INTO embeddings(rid, model_version, dim, vec_int8) VALUES (?, ?, ?, ?)",
                        (rid, target_ver, self.embedder.dim, quantize_int8(vec)),
                    )
            return len(rows)

    def nightly(self, candidate_rules: list[dict[str, Any]] | None = None, now: float | None = None) -> dict[str, Any]:
        """Runs Ebbinghaus hot eviction, digest expiration, situation expiry & anti-hallucination sleep consolidation."""
        with self._lock:
            curr = now if now is not None else time.time()
            res = self.engine.nightly(curr)
            if candidate_rules:
                recent = self.db_conn.execute(
                    "SELECT content, provenance FROM events ORDER BY ts DESC LIMIT 200"
                ).fetchall()
                episodes = [type("_Ep", (), {"content": r[0], "provenance": r[1]})() for r in recent]
                sleep_res = self.semantic.consolidate_sleep(candidate_rules, episodes, now=curr)
                res.update(sleep_res)
            return res

    def get_digest_briefing(self) -> str:
        """Returns a formatted briefing of pending digest items."""
        with self._lock:
            pending = self.engine.digest.pending()
            if not pending:
                return "No pending digest updates."
            lines = []
            for p in pending[:10]:
                if isinstance(p, dict):
                    ch = p.get("channel", "digest")
                    title = p.get("title", "")
                    body = p.get("body", "")
                else:
                    payload = getattr(p, "payload", None) or {}
                    ch = getattr(p, "lane", None) or payload.get("channel", "digest")
                    title = payload.get("title", getattr(p, "pid", ""))
                    body = payload.get("body", payload.get("summary", ""))
                lines.append(f"- [{ch}] {title}: {body}")
            return "\n".join(lines)

    def get_why_explanation(self, decision_id: str) -> str | None:
        """Returns a human-readable explanation for a past cognitive decision."""
        with self._lock:
            card = self.why_reporter.get_card(decision_id) if hasattr(self.why_reporter, "get_card") else None
            if card is not None:
                return getattr(card, "summary", None) or str(card)
            meta = self.engine._decision_index.get(decision_id) if hasattr(self.engine, "_decision_index") else None
            if meta:
                return f"Decision {decision_id}: {meta.get('reason', meta.get('verdict', 'recorded'))}"
            return None

    def complete_prospective_intention(self, intention_id: str) -> None:
        """Marks a prospective memory intention as completed."""
        with self._lock:
            self.prospective.mark_completed(intention_id)

    def close(self) -> None:
        with self._lock:
            if hasattr(self.engine, "bandit") and self.engine.arch.con is not None:
                try:
                    self.engine.bandit.save_to_db(self.engine.arch.con)
                except Exception:
                    pass
            try:
                self.engine.stop_pc_monitor()
            except Exception:
                pass
            if getattr(self, "db_flusher", None) is not None:
                try:
                    self.db_flusher.stop(wait_drain=True)
                except Exception:
                    pass
            if self.db_conn:
                try:
                    self.db_conn.close()
                except Exception:
                    pass
