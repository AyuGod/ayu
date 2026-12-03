# mgc/sinks.py
from __future__ import annotations

import abc
import json
import logging
import pathlib
import threading
import time
from collections.abc import Callable
from typing import Any, cast

import httpx


class Sink(abc.ABC):
    """Abstract sink. Implement write(envelope) -> bool."""

    @abc.abstractmethod
    def write(self, envelope: dict) -> bool:
        ...

    @abc.abstractmethod
    def close(self) -> None:
        ...


_ON_MESSAGE_HOOKS: list[Callable[[dict], None]] = []


def register_on_message_hook(hook: Callable[[dict], None]) -> None:
    """Register a callback invoked whenever a message envelope is persisted into messages.db."""
    if hook not in _ON_MESSAGE_HOOKS:
        _ON_MESSAGE_HOOKS.append(hook)


def unregister_on_message_hook(hook: Callable[[dict], None]) -> None:
    """Unregister an on-message callback."""
    if hook in _ON_MESSAGE_HOOKS:
        _ON_MESSAGE_HOOKS.remove(hook)


def get_on_message_hooks() -> list[Callable[[dict], None]]:
    """Return a copy of registered on-message callbacks."""
    return list(_ON_MESSAGE_HOOKS)


def _resolve_local_sink_path(p: str | pathlib.Path) -> pathlib.Path:
    raw = pathlib.Path(p)
    if raw.is_absolute():
        return raw
    try:
        from . import mgcfile

        # Strip redundant leading .mgc/ prefix if already resolving against MGC_DIR
        if len(raw.parts) > 1 and raw.parts[0] == ".mgc":
            raw = pathlib.Path(*raw.parts[1:])

        return mgcfile.MGC_DIR / raw
    except Exception:  # noqa: BLE001
        return raw


class FileSink(Sink):
    def __init__(self, path: str | pathlib.Path):
        self.path = _resolve_local_sink_path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def write(self, envelope: dict) -> bool:
        with self._lock, self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(envelope, ensure_ascii=False) + "\n")
        return True

    def close(self) -> None:
        pass


class SqliteSink(Sink):
    """Persists envelopes into the authoritative messages.db using MessagesDBManager."""

    def __init__(self, db_path: str | pathlib.Path):
        self.db_path = _resolve_local_sink_path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        from .messages_db import get_messages_db
        self.db = get_messages_db(self.db_path)

    def write(self, envelope: dict) -> bool:
        try:
            sender_obj = envelope.get("sender") or {}
            sender_id = sender_obj.get("id") if isinstance(sender_obj, dict) else str(sender_obj)
            sender_name = (sender_obj.get("name") if isinstance(sender_obj, dict) else str(sender_obj)) or "unknown"

            ts_raw = envelope.get("ts")
            try:
                ts = float(ts_raw) if ts_raw is not None else time.time()
            except (ValueError, TypeError):
                ts = time.time()

            self.db.insert_message(
                msg_id=envelope.get("id"),
                source=envelope.get("source") or envelope.get("platform") or "chat",
                platform=envelope.get("platform") or envelope.get("source") or "chat",
                channel_id=envelope.get("channel_id") or envelope.get("thread") or sender_name,
                sender_id=sender_id,
                sender_name=sender_name,
                recipient=envelope.get("recipient") or "owner",
                direction=envelope.get("direction") or "incoming",
                content=envelope.get("text", ""),
                timestamp=ts,
                thread=envelope.get("thread") or envelope.get("channel_id") or sender_name,
                attachments=envelope.get("attachments", []),
                metadata=envelope.get("meta") or envelope.get("raw") or {},
                provenance=int(envelope.get("provenance", 0)),
            )

            # Forward to registered on-message hooks (e.g. Cognitive Tap, external consumers)
            for hook in _ON_MESSAGE_HOOKS:
                try:
                    hook(envelope)
                except Exception as hook_err:
                    logging.getLogger("mgc.sink.sqlite").debug("On-message hook error: %s", hook_err)

            return True
        except Exception:
            return False

    def close(self) -> None:
        pass


class HttpSink(Sink):
    def __init__(self, url: str, timeout: float = 8.0, retries: int = 2):
        self.url = url
        self.timeout = timeout
        self.retries = retries

    def write(self, envelope: dict) -> bool:
        for _attempt in range(self.retries):
            try:
                r = httpx.post(self.url, json=envelope, timeout=self.timeout)
                if r.status_code < 500:
                    return True
            except Exception:  # noqa: BLE001
                pass
        return False

    def close(self) -> None:
        pass


class CallableSink(Sink):
    """Sink that forwards the envelope to an in-process callable consumer."""

    def __init__(self, callback: Callable[[dict], Any]):
        self.callback = callback

    def write(self, envelope: dict) -> bool:
        try:
            res = self.callback(envelope)
            return res if isinstance(res, bool) else True
        except Exception as e:
            import logging

            logging.getLogger("mgc.sink.callable").error("Callable sink error: %s", e)
            return False

    def close(self) -> None:
        pass


class CognitiveBusSink(Sink):
    """Bridges the Universal Envelope directly to the Cognitive Tap & Sensory EventSpine."""

    def __init__(self, channel: str = "chat"):
        self.channel = channel
        self._tap = None
        self._spine = None

    def _get_tap(self):
        if self._tap is None:
            try:
                from brain.cognitive.daemon import get_cognitive_tap

                self._tap = get_cognitive_tap()
            except Exception:  # noqa: BLE001
                pass
        return self._tap

    def _get_spine(self):
        if self._spine is None:
            try:
                from brain.cognitive.sensory.bus import get_event_spine

                self._spine = get_event_spine()
            except Exception:  # noqa: BLE001
                pass
        return self._spine

    def write(self, envelope: dict) -> bool:
        # 1. Forward directly into Cognitive Tap for full cognitive pipeline
        tap = self._get_tap()
        if tap is not None and tap.is_active():
            try:
                sender_obj = envelope.get("sender") or {}
                sender_name = (sender_obj.get("name") if isinstance(sender_obj, dict) else str(sender_obj)) or "unknown"
                ts_raw = envelope.get("ts")
                try:
                    ts = float(ts_raw) if ts_raw is not None else time.time()
                except (ValueError, TypeError):
                    ts = time.time()

                direction = str(envelope.get("direction") or "incoming").lower().strip()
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
                return True
            except Exception:  # noqa: BLE001
                pass

        # 2. Fallback to Sensory EventSpine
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
        except Exception:  # noqa: BLE001
            return False

    def close(self) -> None:
        pass


_CONSUMERS: dict[str, Callable[[dict], Any]] = {}


def register_consumer(name: str, callback: Callable[[dict], Any]) -> None:
    """Register an in-memory consumer callback by name (e.g. consumer://my_pipeline)."""
    _CONSUMERS[name] = callback


def get_consumer(name: str) -> Callable[[dict], Any] | None:
    return _CONSUMERS.get(name)


_SINK_REGISTRY: dict[str, type[Sink]] = {
    "file": FileSink,
    "sqlite": SqliteSink,
    "http": HttpSink,
    "https": HttpSink,
    "cognitive": CognitiveBusSink,
}


def register_sink(scheme: str, cls: type[Sink]) -> None:
    _SINK_REGISTRY[scheme.lower()] = cls


def build_sink(target: str) -> Sink | None:
    """Build a sink from a URI-like target string.

    Supported: file:///path, sqlite:///path, http(s)://url, cognitive://channel, consumer://name.
    Bare path defaults to file sink.
    """
    if not target or not target.strip():
        return None
    target = target.strip()
    if "://" not in target:
        return FileSink(target)
    scheme, _, rest = target.partition("://")
    scheme_low = scheme.lower()

    if scheme_low == "consumer":
        cb = get_consumer(rest.strip())
        return CallableSink(cb) if cb else None

    cls = _SINK_REGISTRY.get(scheme_low)
    if cls is None:
        return None
    ctor = cast("Callable[[str], Sink]", cls)
    if scheme_low in ("http", "https"):
        return ctor(target)
    return ctor(rest)
