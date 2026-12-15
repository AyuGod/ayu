"""
src/brain/awareness/proactive/adapter.py
═══════════════════════════════════════════════════════════════════════════════
Plug-and-Use Proactive Awareness Adapter (`ProactiveAdapter`).

Matches the exact plug-and-play pattern of `CognitiveAdapter` & `MgcAdapter`:
    from brain.awareness.proactive import ProactiveAdapter

    pro = ProactiveAdapter.auto(cognitive=cog_adapter)
    pro.mount(speak=my_speak_fn, notify_ui=my_ui_fn)
    pro.attach(speech_engine)   # optional host voice/agent engine binding
    pro.start()                 # optional background heartbeat (or call pro.tick())
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .contracts import (
    CompanionTurn,
    ModalityTier,
    ProactiveEvent,
    ProactivePOV,
    SituationSnapshot,
)
from .coordinator import ProactiveCoordinator
from .hooks import probe_all_hooks_health
from .situation import SituationEngine
from .social_policy import SocialPolicyEngine

logger = logging.getLogger("AYU.Awareness.ProactiveAdapter")


class ProactiveAdapter:
    """
    Host-agnostic plug-and-play adapter over `SituationEngine`, `SocialPolicyEngine`,
    and `ProactiveCoordinator`. Works standalone or plugged into any voice/UI/agent host.
    """

    def __init__(
        self,
        coordinator: ProactiveCoordinator | None = None,
        *,
        poll_interval_s: float = 4.0,
    ) -> None:
        self._lock = threading.RLock()
        self.coordinator = coordinator or ProactiveCoordinator()
        self.poll_interval_s = max(0.5, float(poll_interval_s))

        self._speak_cb: Callable[[CompanionTurn], Any] | None = None
        self._ui_cb: Callable[[CompanionTurn], Any] | None = None
        self._turn_listeners: list[Callable[[CompanionTurn], Any]] = []
        self._attached_engine: Any = None
        self._attached_ui: Any = None

        self._bg_running = False
        self._bg_thread: threading.Thread | None = None
        self._pending_voice_turns: deque[CompanionTurn] = deque(maxlen=16)
        self._last_seq_turn_done_ts: float = 0.0
        self.coordinator.add_listener(self._dispatch_turn)

    @classmethod
    def auto(
        cls,
        *,
        cognitive: Any | None = None,
        allow_network: bool = True,
        persist_telemetry: bool = True,
        subscribe_spine: bool = True,
        poll_interval_s: float = 4.0,
        state_file: Path | None = None,
        events_log: Path | None = None,
    ) -> ProactiveAdapter:
        """Zero-config factory wiring hooks, EventSpine, SituationEngine & SocialPolicy."""
        coord = ProactiveCoordinator(
            situation_engine=SituationEngine(),
            social_policy=SocialPolicyEngine(),
            cognitive_adapter=cognitive,
            allow_network_env=allow_network,
            persist_telemetry=persist_telemetry,
            state_file=state_file,
            events_log=events_log,
        )
        if subscribe_spine:
            coord.subscribe_event_spine()
        return cls(coordinator=coord, poll_interval_s=poll_interval_s)

    @classmethod
    def from_config(cls, **kwargs: Any) -> ProactiveAdapter:
        """Alias matching `CognitiveAdapter.from_config` ergonomics."""
        return cls.auto(**kwargs)

    # ── Plug-and-Play Mounting ───────────────────────────────────────────────

    def mount(
        self,
        *,
        speak: Callable[[CompanionTurn], Any] | None = None,
        notify_ui: Callable[[CompanionTurn], Any] | None = None,
        cognitive: Any | None = None,
        ui: Any | None = None,
    ) -> ProactiveAdapter:
        """Attach host callbacks/ports cleanly in one fluent call."""
        with self._lock:
            if speak is not None:
                self._speak_cb = speak
            if notify_ui is not None:
                self._ui_cb = notify_ui
            if ui is not None:
                self._attached_ui = ui
            if cognitive is not None:
                self.coordinator.bind_cognitive(cognitive)
        return self

    def attach(self, engine: Any) -> ProactiveAdapter:
        """
        Duck-typed plug-in for any voice/agent engine (`LiveSessionEngine` or custom).
        Automatically binds `service_hooks`, `ui`, and `asyncio.Event` instant wakeup.
        """
        with self._lock:
            self._attached_engine = engine
            if getattr(engine, "ui", None) is not None and self._attached_ui is None:
                self._attached_ui = engine.ui

        try:
            loop = getattr(engine, "_loop", None)
            if loop is not None:
                engine._proactive_wakeup = self.coordinator.bind_async_loop(loop)
        except Exception:
            pass

        async def _evaluate_proactive_hook(eng: Any) -> None:
            if getattr(eng, "_proactive_wakeup", None) is None:
                try:
                    eng._proactive_wakeup = self.coordinator.bind_async_loop(asyncio.get_running_loop())
                except Exception:
                    pass
            self.sync_voice_state(
                ai_speaking=bool(getattr(eng, "is_speaking", False)),
                focus_mode=bool(getattr(eng, "focus_mode", False)),
            )
            cog = self.coordinator.memory._cog
            if cog is not None and hasattr(cog, "tick"):
                try:
                    await asyncio.to_thread(cog.tick)
                except Exception:
                    pass

            if self._is_engine_voice_busy(eng):
                return

            def _poll_and_dequeue() -> CompanionTurn | None:
                try:
                    from core.thresholds import get_threshold

                    seq_gap_s = float(get_threshold("proactive_social", "return_sequence_gap_s", 3.5))
                except Exception:
                    seq_gap_s = 3.5
                with self._lock:
                    if not self._pending_voice_turns:
                        turns = self.tick()
                        for turn in turns:
                            if turn.tier >= ModalityTier.SOFT_VOICE_NUDGE:
                                self._pending_voice_turns.append(turn)
                    if not self._pending_voice_turns:
                        return None
                    head = self._pending_voice_turns[0]
                    if head.metadata.get("sequential_drain") and (time.time() - self._last_seq_turn_done_ts) < seq_gap_s:
                        return None
                    return self._pending_voice_turns.popleft()

            next_turn = await asyncio.to_thread(_poll_and_dequeue)

            if next_turn is not None and not self._is_engine_voice_busy(eng):
                send_fn = getattr(eng, "send_text_turn", None)
                if callable(send_fn) and getattr(eng, "session", None) is not None:
                    try:
                        res = send_fn(next_turn.spoken_prompt)
                        if asyncio.iscoroutine(res):
                            await res
                        self._last_seq_turn_done_ts = time.time()
                        self.sync_voice_state(ai_turn_completed=True)
                    except Exception as exc:
                        logger.debug("[ProactiveAdapter] Engine speech send note: %s", exc)

        hooks = getattr(engine, "service_hooks", None)
        if not isinstance(hooks, dict):
            hooks = {}
            try:
                engine.service_hooks = hooks
            except Exception:
                return self
        hooks["evaluate_proactive_assistance"] = _evaluate_proactive_hook
        return self

    @staticmethod
    def _is_engine_voice_busy(eng: Any) -> bool:
        """True while the attached speech engine is speaking, listening, or awaiting turn completion."""
        busy_attr = getattr(eng, "is_proactive_turn_busy", None)
        if busy_attr is not None:
            return bool(busy_attr() if callable(busy_attr) else busy_attr)
        return bool(
            getattr(eng, "is_speaking", False)
            or getattr(eng, "_text_turn_active", False)
            or getattr(eng, "_user_speaking", False)
        )

    def on_turn(self, callback: Callable[[CompanionTurn], Any]) -> ProactiveAdapter:
        """Register an additional listener for every emitted `CompanionTurn`."""
        with self._lock:
            if callback not in self._turn_listeners:
                self._turn_listeners.append(callback)
        return self

    def remove_turn_listener(self, callback: Callable[[CompanionTurn], Any]) -> ProactiveAdapter:
        """Unregister a turn listener from both adapter and underlying coordinator."""
        with self._lock:
            if callback in self._turn_listeners:
                self._turn_listeners.remove(callback)
        self.coordinator.remove_listener(callback)
        return self

    # ── Internal Output Routing ──────────────────────────────────────────────

    def _dispatch_turn(self, turn: CompanionTurn) -> None:
        with self._lock:
            speak_cb = self._speak_cb
            ui_cb = self._ui_cb
            ui_obj = self._attached_ui
            listeners = list(self._turn_listeners)

        if turn.tier >= ModalityTier.SOFT_VOICE_NUDGE and speak_cb is not None:
            try:
                speak_cb(turn)
            except Exception as exc:
                logger.debug("[ProactiveAdapter] speak callback error: %s", exc)

        if turn.tier <= ModalityTier.HUD_WHISPER:
            if ui_cb is not None:
                try:
                    ui_cb(turn)
                except Exception as exc:
                    logger.debug("[ProactiveAdapter] notify_ui callback error: %s", exc)
            elif ui_obj is not None:
                if hasattr(ui_obj, "_emit"):
                    try:
                        from core.config import get_bot_callsign

                        ui_obj._emit(
                            "cognitive_delivery",
                            {
                                "pid": turn.turn_id,
                                "channel": turn.channel_name,
                                "sender": get_bot_callsign(),
                                "preview": f"{turn.display_title}: {turn.display_body}",
                            },
                        )
                    except Exception:
                        pass
                elif hasattr(ui_obj, "write_log"):
                    try:
                        ui_obj.write_log(f"[{turn.channel_name}] {turn.display_title}: {turn.display_body[:100]}")
                    except Exception:
                        pass

        for cb in listeners:
            try:
                cb(turn)
            except Exception as exc:
                logger.debug("[ProactiveAdapter] turn listener error: %s", exc)

    # ── Runtime Controls ─────────────────────────────────────────────────────

    def emit(
        self,
        *,
        pov: ProactivePOV | str = ProactivePOV.SYSTEM,
        event_type: str,
        title: str,
        message: str,
        severity: float = 0.50,
        urgency: float = 0.50,
        confidence: float = 0.85,
        ttl_s: float = 1800.0,
        requires_breakpoint: bool = True,
        allow_coalesce: bool = True,
        min_tier: ModalityTier = ModalityTier.HUD_WHISPER,
        max_tier: ModalityTier = ModalityTier.SOFT_VOICE_NUDGE,
        metadata: dict[str, Any] | None = None,
        now: float | None = None,
    ) -> bool:
        """Emit a custom proactive trigger cleanly from any caller without constructing dataclasses."""
        pov_enum = pov if isinstance(pov, ProactivePOV) else ProactivePOV(str(pov).lower().strip())
        ev = ProactiveEvent(
            pov=pov_enum,
            event_type=event_type,
            title=title,
            message=message,
            severity=severity,
            urgency=urgency,
            confidence=confidence,
            ttl_s=ttl_s,
            requires_breakpoint=requires_breakpoint,
            allow_coalesce=allow_coalesce,
            min_tier=min_tier,
            max_tier=max_tier,
            metadata=dict(metadata or {}),
            created_at=float(now) if now is not None else time.time(),
        )
        return self.coordinator.emit_event(ev, now=now)

    def sync_voice_state(
        self,
        *,
        ai_speaking: bool | None = None,
        focus_mode: bool | None = None,
        vad_prob: float | None = None,
        user_mood_valence: float | None = None,
        rms_energy: float | None = None,
        speech_burst_rate: float | None = None,
        ai_turn_completed: bool = False,
    ) -> None:
        self.coordinator.situation.update_voice_state(
            ai_speaking=ai_speaking,
            focus_mode=focus_mode,
            vad_prob=vad_prob,
            user_mood_valence=user_mood_valence,
            rms_energy=rms_energy,
            speech_burst_rate=speech_burst_rate,
            ai_turn_completed=ai_turn_completed,
        )
        try:
            from brain.cognitive.sensory.bus import SensorEvent, get_event_spine

            feats: dict[str, float] = {}
            if vad_prob is not None:
                feats["vad_prob"] = float(vad_prob)
            if user_mood_valence is not None:
                feats["user_mood_valence"] = float(user_mood_valence)
            if rms_energy is not None:
                feats["rms_energy"] = float(rms_energy)
            if speech_burst_rate is not None:
                feats["speech_burst_rate"] = float(speech_burst_rate)
            get_event_spine().publish(SensorEvent(
                source="acoustic",
                kind="vad_state",
                features=feats,
                metadata={
                    "_from_adapter": True,
                    "ai_speaking": ai_speaking,
                    "focus_mode": focus_mode,
                    "ai_turn_completed": ai_turn_completed,
                },
            ))
        except Exception:
            pass

    def notify_user_text(self, text: str) -> None:
        self.coordinator.situation.notify_user_text(text)
        try:
            from brain.cognitive.sensory.bus import SensorEvent, get_event_spine

            get_event_spine().publish(SensorEvent(
                source="user_action",
                kind="user_text",
                content=str(text or "")[:240],
                metadata={"_from_adapter": True},
            ))
        except Exception:
            pass

    def notify_input_agitation(self, intensity: float) -> None:
        self.coordinator.situation.notify_input_agitation(intensity)
        try:
            from brain.cognitive.sensory.bus import SensorEvent, get_event_spine

            get_event_spine().publish(SensorEvent(
                source="user_action",
                kind="input_agitation",
                features={"intensity": float(intensity)},
                metadata={"_from_adapter": True},
            ))
        except Exception:
            pass

    def ingest_delivery(self, payload: dict[str, Any]) -> bool:
        return self.coordinator.ingest_cognitive_delivery(payload)

    def record_feedback(self, dedup_key: str, interaction: str, r_soft: float = 0.5) -> None:
        self.coordinator.policy.record_user_feedback(dedup_key, interaction, r_soft)
        if hasattr(self.coordinator, "tuner"):
            self.coordinator.tuner.record_feedback(dedup_key, interaction, r_soft)
        inter = (interaction or "").lower().strip()
        if inter in ("accepted", "praised", "engaged", "helpful"):
            self.coordinator.emotion.register_emotional_impulse(valence_delta=0.08, stress_delta=-0.05, warmth_delta=0.05)
        elif inter in ("dismissed", "annoyed", "rejected"):
            self.coordinator.emotion.register_emotional_impulse(valence_delta=-0.08, stress_delta=0.06, warmth_delta=-0.03)

    def record_proactive_barge_in(self) -> str | None:
        """Record a non-UI voice barge-in during proactive speech (gated by settings.json)."""
        if hasattr(self.coordinator, "tuner"):
            return self.coordinator.tuner.record_barge_in()
        return None

    def observe_user_reaction(self, text: str) -> str | None:
        """Analyze post-alert spoken reaction via multilingual NLI (zero keywords)."""
        if hasattr(self.coordinator, "tuner"):
            return self.coordinator.tuner.observe_user_reaction(text)
        return None

    def evaluate_situation(self) -> SituationSnapshot:
        return self.coordinator.situation.evaluate()

    def tick(self, *, now: float | None = None, allow_network: bool | None = None) -> list[CompanionTurn]:
        cog = getattr(self.coordinator.memory, "_cog", None)
        if cog is not None and hasattr(cog, "tick"):
            try:
                cog.tick(now=now)
            except Exception as exc:
                logger.debug("[ProactiveAdapter] Cognitive tick notice: %s", exc)
        return self.coordinator.step(now=now, allow_network=allow_network)

    def start(self) -> ProactiveAdapter:
        """Start optional background polling thread (for hosts without an async loop)."""
        with self._lock:
            if self._bg_running:
                return self
            self._bg_running = True
            self._bg_thread = threading.Thread(
                target=self._bg_loop,
                daemon=True,
                name="AYU-ProactiveAdapter",
            )
            self._bg_thread.start()
        return self

    def _bg_loop(self) -> None:
        while self._bg_running:
            try:
                self.tick()
            except Exception as exc:
                logger.debug("[ProactiveAdapter] Background tick error: %s", exc)
            time.sleep(self.poll_interval_s)

    def stop(self) -> None:
        self._bg_running = False
        th = self._bg_thread
        if th is not None and th.is_alive():
            th.join(timeout=1.5)
        self._bg_thread = None

    def get_status(self) -> dict[str, Any]:
        status = self.coordinator.get_status()
        status["hooks_health"] = probe_all_hooks_health()
        status["background_running"] = self._bg_running
        return status

    def close(self) -> None:
        self.stop()
        self.coordinator.close()


__all__ = ["ProactiveAdapter"]
