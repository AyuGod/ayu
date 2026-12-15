"""
src/brain/awareness/proactive/coordinator.py
═══════════════════════════════════════════════════════════════════════════════
Central Proactive Awareness Coordinator.
Fuses all 6 POVs -> SituationEngine -> SocialPolicyEngine -> CompanionPhrasing,
subscribes to `EventSpine`, writes state/events to `core.config` paths, and
notifies registered async/sync delivery listeners (LiveSessionEngine & DashUI).
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from brain.awareness.proactive.communication import CommunicationSocialSignals
from brain.awareness.proactive.contracts import (
    CompanionTurn,
    ProactiveEvent,
    SituationSnapshot,
)
from brain.awareness.proactive.delivery import CompanionPhrasing
from brain.awareness.proactive.emotion import AffectiveStateEngine
from brain.awareness.proactive.environmental import EnvironmentalWorldSignals
from brain.awareness.proactive.hooks.cognitive_hooks import SensorEvent, get_event_spine
from brain.awareness.proactive.hooks.user_and_focus_hooks import safe_get_user_name
from brain.awareness.proactive.memory import MemoryCognitiveSignals
from brain.awareness.proactive.memory.curiosity_signals import CuriositySignalProducer
from brain.awareness.proactive.memory.speculative_prep import SpeculativePrepEngine
from brain.awareness.proactive.preference_tuner import PreferenceAutoTuner
from brain.awareness.proactive.reasoning import PreSpeechReasoner
from brain.awareness.proactive.sensory import SensoryPresenceSignals
from brain.awareness.proactive.situation import SituationEngine
from brain.awareness.proactive.social_policy import SocialPolicyEngine
from brain.awareness.proactive.system import SystemRuntimeSignals
from brain.awareness.proactive.temporal import TemporalRhythmSignals
from brain.memory.routine import DailyRoutineStore, get_daily_routine_store
from core.config import (
    PROACTIVE_EMOTION_FILE,
    PROACTIVE_EVENTS_LOG,
    PROACTIVE_REASONING_LOG,
    PROACTIVE_STATE_FILE,
    save_json_config,
)

logger = logging.getLogger("AYU.Awareness.ProactiveCoordinator")


class ProactiveCoordinator:
    """
    Orchestrates continuous multi-dimensional proactiveness with zero duplicate logic.
    Can be driven either synchronously (`step()`) or event-driven via `EventSpine` + `wakeup_event`.
    """

    def __init__(
        self,
        *,
        situation_engine: SituationEngine | None = None,
        social_policy: SocialPolicyEngine | None = None,
        cognitive_adapter: Any | None = None,
        allow_network_env: bool = True,
        persist_telemetry: bool = True,
        state_file: Path | None = None,
        events_log: Path | None = None,
        routine_store: DailyRoutineStore | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self.situation = situation_engine or SituationEngine()
        self.policy = social_policy or SocialPolicyEngine()
        self.emotion = AffectiveStateEngine()
        self.reasoner = PreSpeechReasoner()
        self.allow_network_env = allow_network_env
        self.persist_telemetry = persist_telemetry
        self.state_file = state_file or PROACTIVE_STATE_FILE
        self.events_log = events_log or PROACTIVE_EVENTS_LOG
        self.emotion_file = self.state_file.parent / PROACTIVE_EMOTION_FILE.name
        self.reasoning_log = self.events_log.parent / PROACTIVE_REASONING_LOG.name
        self.routine_store = routine_store or get_daily_routine_store()
        self.tuner = PreferenceAutoTuner(
            state_file=self.state_file.parent / "preference_tuner_state.json",
        )

        # 6 POV Signal Producers
        self.sensory = SensoryPresenceSignals()
        self.communication = CommunicationSocialSignals()
        self.memory = MemoryCognitiveSignals(cognitive_adapter=cognitive_adapter)
        self.curiosity = CuriositySignalProducer(cognitive_adapter=cognitive_adapter)
        self.speculative_prep = SpeculativePrepEngine(cognitive_adapter=cognitive_adapter)
        self.system = SystemRuntimeSignals()
        self.environmental = EnvironmentalWorldSignals()
        self.temporal = TemporalRhythmSignals(routine_store=self.routine_store)
        self._last_routine_sync_ts: float = 0.0
        self._bind_cognitive_state_from_adapter(cognitive_adapter)

        self._listeners: list[Callable[[CompanionTurn], Any]] = []
        self._spine_unsub: Callable[[], None] | None = None
        self._async_wakeup: asyncio.Event | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._recent_turns: list[dict[str, Any]] = []
        self._last_state_persist_ts: float = 0.0
        self._last_persisted_sig: tuple[str, str] | None = None
        self._load_persisted_state()

    def _load_persisted_state(self) -> None:
        """Restore temporal daily flags and active policy cooldowns across restarts."""
        if not self.persist_telemetry or not self.state_file.is_file():
            return
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self.temporal.load_state(data.get("temporal"))
                self.policy.load_state(data.get("policy"))
        except Exception as exc:
            logger.debug("[ProactiveCoordinator] State restore skipped: %s", exc)

    def _build_state_payload(self, sit: SituationSnapshot, affect_dict: Any, now: float) -> dict[str, Any]:
        return {
            "situation": sit.to_dict(),
            "affect": affect_dict,
            "staged_count": self.policy.get_staging_count(),
            "recent_turns": self._recent_turns[-10:],
            "temporal": self.temporal.export_state(),
            "policy": self.policy.export_state(now),
        }

    def _bind_cognitive_state_from_adapter(self, cognitive_adapter: Any) -> None:
        state_mgr = getattr(getattr(cognitive_adapter, "engine", None), "state_manager", None)
        if state_mgr is not None:
            self.situation.bind_cognitive_state(state_mgr)

    def bind_cognitive(self, cognitive_adapter: Any) -> None:
        self.memory.bind_cognitive(cognitive_adapter)
        self.curiosity.bind_cognitive(cognitive_adapter)
        self.speculative_prep.bind_cognitive(cognitive_adapter)
        self._bind_cognitive_state_from_adapter(cognitive_adapter)

    def add_listener(self, callback: Callable[[CompanionTurn], Any]) -> None:
        with self._lock:
            if callback not in self._listeners:
                self._listeners.append(callback)

    def remove_listener(self, callback: Callable[[CompanionTurn], Any]) -> None:
        with self._lock:
            if callback in self._listeners:
                self._listeners.remove(callback)

    def bind_async_loop(self, loop: asyncio.AbstractEventLoop | None = None) -> asyncio.Event:
        """Bind an asyncio.Event so external EventSpine impulses wake up the loop in <50ms."""
        target_loop = loop or asyncio.get_running_loop()
        self._loop = target_loop
        if self._async_wakeup is None:
            self._async_wakeup = asyncio.Event()
        return self._async_wakeup

    def _signal_wakeup(self) -> None:
        ev = self._async_wakeup
        lp = self._loop
        if ev is not None and lp is not None and not lp.is_closed():
            try:
                lp.call_soon_threadsafe(ev.set)
            except Exception:
                pass

    def subscribe_event_spine(self) -> None:
        """Listen to `brain.cognitive.sensory.bus.EventSpine` for instant OS/chat impulses."""
        if self._spine_unsub is not None:
            return
        spine = get_event_spine()

        def _on_sensor_event(sev: SensorEvent) -> None:
            if sev.kind == "window_switch":
                meta = sev.metadata or {}
                self.situation.notify_window_switch(
                    str(meta.get("process_name") or sev.content or ""),
                    str(meta.get("category") or "GENERAL"),
                )
                cog = getattr(self.memory, "_cog", None)
                dwell_s = float(meta.get("previous_dwell_s") or (sev.features or {}).get("dwell_s") or 0.0)
                prev_app = str(meta.get("previous_app") or "")
                prev_title = str(meta.get("previous_title") or "")
                if cog is not None and dwell_s > 0.0 and hasattr(cog, "observe_window_dwell"):
                    try:
                        cog.observe_window_dwell(prev_app, prev_title, dwell_s, now=sev.timestamp)
                    except Exception:
                        pass
                self._signal_wakeup()
            elif sev.kind == "visual_breakpoint":
                if not (sev.metadata or {}).get("_from_adapter"):
                    delta = int((sev.features or {}).get("delta", 0))
                    self.situation.notify_visual_diff(delta, is_breakpoint=True)
                self._signal_wakeup()
            elif sev.kind == "input_agitation":
                if not (sev.metadata or {}).get("_from_adapter"):
                    intensity = float((sev.features or {}).get("intensity", 0.5))
                    self.situation.notify_input_agitation(intensity)
                self._signal_wakeup()
            elif sev.kind == "user_text":
                if not (sev.metadata or {}).get("_from_adapter"):
                    self.situation.notify_user_text(str(sev.content or ""))
            elif sev.kind == "vad_state":
                meta = sev.metadata or {}
                feats = sev.features or {}
                if not meta.get("_from_adapter"):
                    self.situation.update_voice_state(
                        ai_speaking=meta.get("ai_speaking"),
                        focus_mode=meta.get("focus_mode"),
                        vad_prob=feats.get("vad_prob", meta.get("vad_prob")),
                        user_mood_valence=feats.get("user_mood_valence", meta.get("user_mood_valence")),
                        rms_energy=feats.get("rms_energy", meta.get("rms_energy")),
                        speech_burst_rate=feats.get("speech_burst_rate", meta.get("speech_burst_rate")),
                        ai_turn_completed=bool(meta.get("ai_turn_completed", False)),
                    )
                self._signal_wakeup()
            elif sev.kind == "idle_transition":
                meta = sev.metadata or {}
                if meta.get("is_receptive_micropause"):
                    self.situation.notify_visual_diff(0, is_breakpoint=True)
                self._signal_wakeup()
            elif sev.kind in ("call_state", "unmapped_app_discovered") or sev.is_critical:
                self._signal_wakeup()

        self._spine_unsub = spine.subscribe(_on_sensor_event)

    def emit_event(self, event: ProactiveEvent, *, now: float | None = None) -> bool:
        """Directly stage a `ProactiveEvent` from any host hook and trigger instant wakeup."""
        accepted = self.policy.stage_event(event, now=now)
        if accepted:
            self._signal_wakeup()
        return accepted

    def ingest_cognitive_delivery(self, payload: dict[str, Any]) -> bool:
        """Convert a `CognitiveAdapter` delivery payload into a staged `ProactiveEvent`."""
        ev = self.communication.from_cognitive_delivery(payload)
        if ev is None:
            return False
        return self.emit_event(ev)

    def _log_turn(self, turn: CompanionTurn, sit: SituationSnapshot) -> None:
        record = {
            "turn_id": turn.turn_id,
            "ts": round(turn.created_at, 3),
            "channel": turn.channel_name,
            "tier": int(turn.tier),
            "flow_state": sit.flow_state.value,
            "title": turn.display_title,
            "body": turn.display_body,
            "events": [e.event_type for e in turn.events],
        }
        with self._lock:
            self._recent_turns.append(record)
            if len(self._recent_turns) > 50:
                self._recent_turns = self._recent_turns[-50:]

        if not self.persist_telemetry:
            return
        try:
            self.events_log.parent.mkdir(parents=True, exist_ok=True)
            with open(self.events_log, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
            save_json_config(
                self.state_file,
                self._build_state_payload(sit, turn.metadata.get("affect"), turn.created_at),
            )
            if turn.metadata.get("affect") is not None:
                save_json_config(self.emotion_file, turn.metadata["affect"])
            if turn.metadata.get("reasoning") is not None:
                with open(self.reasoning_log, "a", encoding="utf-8") as rf:
                    rf.write(
                        json.dumps(
                            {"ts": round(turn.created_at, 3), "turn_id": turn.turn_id, **turn.metadata["reasoning"]},
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
        except Exception as exc:
            logger.debug("[ProactiveCoordinator] Telemetry write notice: %s", exc)

    def _persist_snapshot(self, sit: SituationSnapshot, affect: Any, now: float) -> None:
        """Persist live situation & affective state even during quiet cycles (throttled 10s)."""
        if not self.persist_telemetry:
            return
        sig = (sit.flow_state.value, affect.care_stance.value)
        if sig == self._last_persisted_sig and (now - self._last_state_persist_ts) < 10.0:
            return
        self._last_persisted_sig = sig
        self._last_state_persist_ts = now
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            save_json_config(
                self.state_file,
                self._build_state_payload(sit, affect.to_dict(), now),
            )
            save_json_config(self.emotion_file, affect.to_dict())
        except Exception as exc:
            logger.debug("[ProactiveCoordinator] Snapshot write notice: %s", exc)

    def step(
        self,
        *,
        now: float | None = None,
        hw_override: Any | None = None,
        window_override: dict[str, Any] | None = None,
        study_override: dict[str, Any] | None = None,
        allow_network: bool | None = None,
    ) -> list[CompanionTurn]:
        """
        Execute one full proactive perception -> situation -> social -> phrasing cycle.
        Thread-safe and fast when network checks are throttled.
        """
        curr = float(now if now is not None else time.time())
        net = self.allow_network_env if allow_network is None else bool(allow_network)

        # Periodically sync tomorrow-morning commitments into DailyRoutineStore (every 10m)
        if (curr - self._last_routine_sync_ts) >= 600.0:
            self._last_routine_sync_ts = curr
            cog = getattr(self.memory, "_cog", None)
            if cog is not None:
                try:
                    self.routine_store.sync_from_commitments(cog, now=curr)
                except Exception:
                    pass

        sit = self.situation.evaluate(
            hw_override=hw_override,
            window_override=window_override,
            study_override=study_override,
            now=curr,
        )
        self.tuner.poll_implicit_outcomes(sit, now=curr)

        # Collect signals from all 6 POV producers (gated by settings.json)
        def _pro_on(key: str) -> bool:
            try:
                from core.settings import get_setting

                return bool(get_setting("proactive", key, True))
            except Exception:
                return True

        candidates: list[ProactiveEvent] = []
        if _pro_on("mood_empathy_enabled") or _pro_on("deep_work_break_nudge_enabled"):
            candidates.extend(self.sensory.poll(sit, now=curr))
        if _pro_on("social_alerts_enabled"):
            candidates.extend(self.communication.poll(sit, now=curr))
        candidates.extend(self.memory.poll(sit, now=curr))
        candidates.extend(self.curiosity.poll(sit, now=curr))
        candidates.extend(self.speculative_prep.poll(sit, now=curr))
        if _pro_on("system_resource_alerts_enabled"):
            candidates.extend(self.system.poll(sit, now=curr))
        if _pro_on("environmental_alerts_enabled"):
            candidates.extend(self.environmental.poll(sit, now=curr, allow_network=net))
        candidates.extend(self.temporal.poll(sit, now=curr))

        for ev in candidates:
            self.policy.stage_event(ev, now=curr)

        decisions = self.policy.evaluate_staging(sit, now=curr, auto_commit=False)
        has_critical = any(e.severity >= 0.85 for d in decisions for e in d.events)
        self.emotion.set_critical_alert_active(has_critical)
        affect = self.emotion.update(sit, now=curr)

        if not decisions:
            self._persist_snapshot(sit, affect, curr)
            return []

        user_name = safe_get_user_name()
        turns: list[CompanionTurn] = []
        with self._lock:
            listeners = list(self._listeners)

        for dec in decisions:
            trace = self.reasoner.deliberate(dec, sit, affect)
            if not trace.should_deliver:
                self.policy.defer_decision(dec)
                continue
            self.policy.commit_decision(dec, final_tier=trace.chosen_tier, now=curr)
            self.temporal.confirm_delivered(dec.events, now=curr)
            turn = CompanionPhrasing.render(
                dec,
                sit,
                user_name=user_name,
                affect=affect,
                reasoning=trace,
            )
            turns.append(turn)
            primary_ev = dec.events[0] if dec.events else None
            if primary_ev is not None:
                plat = str((primary_ev.metadata or {}).get("platform") or (primary_ev.metadata or {}).get("app") or "")
                scr = getattr(sit, "screen", None)
                active_app = f"{getattr(scr, 'process_name', '')} {getattr(scr, 'window_title', '')}".strip()
                self.tuner.register_delivery(
                    primary_ev.dedup_key,
                    primary_ev.event_type,
                    platform=plat,
                    summary=turn.spoken_prompt or turn.display_body,
                    active_app=active_app,
                    now=curr,
                )
            self._auto_snooze_dispatched_commitments(dec.events, curr)
            self._log_turn(turn, sit)
            for cb in listeners:
                try:
                    cb(turn)
                except Exception as exc:
                    logger.debug("[ProactiveCoordinator] Listener error: %s", exc)

        return turns

    def _auto_snooze_dispatched_commitments(self, events: list[ProactiveEvent], now: float) -> None:
        """Bump next_eval_ts by +1h in CommitmentLedger when a commitment reminder fires."""
        cog = getattr(self.memory, "_cog", None)
        ledger = getattr(getattr(cog, "engine", None), "ledger", None)
        if ledger is None or not hasattr(ledger, "proactive_snooze"):
            return
        for ev in events:
            cid = str((ev.metadata or {}).get("commitment_id") or "")
            if not cid and ev.dedup_key.startswith("mem:sla:"):
                cid = ev.dedup_key.removeprefix("mem:sla:")
            if cid:
                try:
                    ledger.proactive_snooze(cid, now=now, delta_s=3600.0)
                    self.policy._cooldown_until[ev.dedup_key] = max(
                        self.policy._cooldown_until.get(ev.dedup_key, 0.0),
                        now + 3600.0,
                    )
                except Exception:
                    pass

    def get_status(self) -> dict[str, Any]:
        sit = self.situation.get_latest_snapshot()
        eff = self.emotion.get_latest()
        return {
            "situation": sit.to_dict() if sit is not None else None,
            "affect": eff.to_dict() if eff is not None else None,
            "staged_count": self.policy.get_staging_count(),
            "recent_turns": list(self._recent_turns[-10:]),
        }

    def close(self) -> None:
        if self._spine_unsub is not None:
            try:
                self._spine_unsub()
            except Exception:
                pass
            self._spine_unsub = None


__all__ = ["ProactiveCoordinator"]
