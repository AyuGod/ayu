"""
MGC Dynamic Cognitive Adapter
═════════════════════════════
Universal, zero-lock dynamic bridge connecting the MGC Universal Message Gateway
to the A.Y.U. Cognitive Engine, Chat Ingress Tap, and Sensory EventSpine.

Auto-wiring behavior:
- If `brain.cognitive` is present in the Python environment, auto-attaches to
  the Cognitive Tap and registers real-time sensory event dispatching.
- If `brain.cognitive` is absent (e.g. running in an external codebase, microservice,
  or standalone daemon), this adapter cleanly stays dormant with zero errors.
"""
from __future__ import annotations

import importlib.util
import logging
import os
import time
from typing import Any

logger = logging.getLogger("AYU.MGC.Adapters.Cognitive")

_WIRED = False


def _resolve_tap(create: bool = False):
    """Return active Cognitive Tap without eagerly booting CognitiveEngineV3."""
    try:
        import brain.cognitive.daemon.chat_tap as chat_tap_mod
    except ImportError:
        return None
    inst = getattr(chat_tap_mod, "_TAP_INSTANCE", None)
    if inst is not None:
        return inst
    if create or os.getenv("AYU_ENABLE_COGNITIVE_AUTO_TAP", "").lower() in ("1", "true", "yes"):
        try:
            from brain.cognitive.daemon import get_cognitive_tap
            return get_cognitive_tap()
        except Exception:
            return None
    return None


def auto_wire(force: bool = False) -> bool:
    """
    Auto-discovers and wires Cognitive Tap and Sensory EventSpine if available.
    Registers on-message hooks and the 'cognitive' sink scheme lazily so Gateway
    initialization never opens a stray legacy CognitiveEngineV3 database unless requested.
    Returns True if successfully wired, False if brain is absent.
    """
    global _WIRED
    if _WIRED and not force:
        return True

    if importlib.util.find_spec("brain.cognitive.daemon") is None:
        logger.debug("[CognitiveAdapter] brain.cognitive daemon not present; adapter dormant.")
        return False

    register_fns = []
    try:
        from ..sinks import Sink, register_on_message_hook, register_sink
        register_fns.append((register_on_message_hook, register_sink, Sink))
    except (ImportError, ValueError):
        pass

    try:
        from src.mgc.sinks import Sink as S_cls
        from src.mgc.sinks import register_on_message_hook as r_hook
        from src.mgc.sinks import register_sink as r_sink
        if not any(rf[0] is r_hook for rf in register_fns):
            register_fns.append((r_hook, r_sink, S_cls))
    except (ImportError, ValueError):
        pass

    try:
        from mgc.sinks import Sink as S_cls
        from mgc.sinks import register_on_message_hook as r_hook
        from mgc.sinks import register_sink as r_sink
        if not any(rf[0] is r_hook for rf in register_fns):
            register_fns.append((r_hook, r_sink, S_cls))
    except (ImportError, ValueError):
        pass

    if not register_fns:
        return False

    initial_tap = _resolve_tap(create=force)

    def _cognitive_on_message(envelope: dict[str, Any]) -> None:
        """Forward envelope directly into Cognitive Tap if an active tap is mounted."""
        tap = _resolve_tap(create=False) or initial_tap
        if tap is None or not tap.is_active():
            return
        try:
            sender_obj = envelope.get("sender") or {}
            sender_name = (
                sender_obj.get("name")
                if isinstance(sender_obj, dict)
                else str(sender_obj)
            ) or "unknown"

            ts_raw = envelope.get("ts")
            try:
                ts = float(ts_raw) if ts_raw is not None else time.time()
            except (ValueError, TypeError):
                ts = time.time()

            direction = str(envelope.get("direction") or (envelope.get("meta") or {}).get("direction") or "incoming").lower().strip()
            plat = envelope.get("platform") or envelope.get("source") or "chat"
            chan = envelope.get("channel_id") or envelope.get("thread") or sender_name
            rec = envelope.get("recipient") or "owner"

            if direction == "outgoing":
                tap.on_outgoing_message(
                    platform=plat,
                    sender=sender_name,
                    recipient=rec,
                    content=envelope.get("text", ""),
                    timestamp=ts,
                    channel_id=chan,
                    metadata=envelope,
                )
            else:
                tap.on_incoming_message(
                    platform=plat,
                    sender=sender_name,
                    recipient=rec,
                    content=envelope.get("text", ""),
                    timestamp=ts,
                    channel_id=chan,
                    metadata=envelope,
                )
        except Exception as exc:
            logger.debug("[CognitiveAdapter] Error dispatching to cognitive tap: %s", exc)

    # Register on all resolved sink modules
    for r_hook, r_sink, S_cls in register_fns:
        r_hook(_cognitive_on_message)

        class DynamicCognitiveBusSink(S_cls):
            def __init__(self, channel: str = "chat"):
                self.channel = channel
                self._tap = initial_tap
                self._spine = None

            def _get_tap(self):
                if self._tap is None:
                    self._tap = _resolve_tap(create=True)
                return self._tap

            def _get_spine(self):
                if self._spine is None:
                    try:
                        from brain.cognitive.sensory.bus import get_event_spine
                        self._spine = get_event_spine()
                    except Exception:
                        pass
                return self._spine

            def write(self, envelope: dict) -> bool:
                cur_tap = self._get_tap()
                if cur_tap is not None and cur_tap.is_active():
                    _cognitive_on_message(envelope)
                    return True

                spine = self._get_spine()
                if spine is None:
                    return False
                try:
                    from brain.cognitive.sensory.bus import SensorEvent
                    event = SensorEvent(
                        source=envelope.get("platform") or envelope.get("source") or "chat",
                        kind="message",
                        content=envelope.get("text", ""),
                        metadata=envelope,
                        trust=0.25 if envelope.get("untrusted") else 0.85,
                    )
                    return bool(spine.publish(event))
                except Exception:
                    return False

            def close(self) -> None:
                pass

        r_sink("cognitive", DynamicCognitiveBusSink)

    _WIRED = True
    logger.info("[CognitiveAdapter] ⚡ Successfully auto-wired to Cognitive Engine Tap & Sensory Spine.")
    return True
