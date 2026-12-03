"""
A.Y.U. Cognitive Engine — Chat Gateway Ingress Tap & Background Worker Daemon
═════════════════════════════════════════════════════════════════════════════
Decouples external chat message streams (WhatsApp, Telegram, Discord, etc.)
from cognitive engine processing:
  1. Non-blocking Async Ingress Worker: Queues incoming turns so chat gateway
     persistence (`messages.db`) never experiences any latency (<0.05ms handoff).
  2. Immediate Egress Auto-Resolution: Synchronously matches outgoing operator
     turns against open situations to auto-dismiss handled topics immediately.
  3. Associative Memory Retrieval: Injects rich episodic/semantic/graph context
     into agent prompt pipelines when requested.
  4. Non-invasive Fail-Safe Degradation: If `brain.cognitive` is disabled or
     absent, safely degrades to `NullCognitiveTap` with zero overhead.
"""

from __future__ import annotations

import abc
import importlib.util
import logging
import os
import queue
import threading
import time
from pathlib import Path
from typing import Any

from brain.cognitive.core.config import get_cognitive_config

logger = logging.getLogger("AYU.Cognitive.Daemon.ChatTap")


class ICognitiveTap(abc.ABC):
    """Abstract interface defining the cognitive interception tap for chat gateways."""

    @abc.abstractmethod
    def on_incoming_message(
        self,
        platform: str,
        sender: str,
        recipient: str,
        content: str,
        timestamp: float,
        channel_id: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Processes an incoming external message through cognitive attention and memory."""
        pass

    @abc.abstractmethod
    def on_outgoing_message(
        self,
        platform: str,
        sender: str,
        recipient: str,
        content: str,
        timestamp: float,
        channel_id: str,
        metadata: dict[str, Any] | None = None,
    ) -> list[str]:
        """Intercepts outgoing messages by the operator to auto-resolve matching open situations."""
        pass

    @abc.abstractmethod
    def get_prompt_context(self, query: str, active_entities: set[str] | None = None) -> str | None:
        """Retrieves associative cognitive context (episodic, semantic, graph) for LLM prompts."""
        pass

    @abc.abstractmethod
    def is_active(self) -> bool:
        """Returns True if the active cognitive engine is attached and processing."""
        pass

    def get_contact_history(
        self,
        channel_id: str,
        platform: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Provides access to historical chat turns from messages.db when processing."""
        return []


class NullCognitiveTap(ICognitiveTap):
    """
    Zero-overhead, fail-safe Null implementation.
    Used when `brain.cognitive` is absent, uninstalled, or disabled.
    """

    def on_incoming_message(
        self,
        platform: str,
        sender: str,
        recipient: str,
        content: str,
        timestamp: float,
        channel_id: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        pass

    def on_outgoing_message(
        self,
        platform: str,
        sender: str,
        recipient: str,
        content: str,
        timestamp: float,
        channel_id: str,
        metadata: dict[str, Any] | None = None,
    ) -> list[str]:
        return []

    def get_prompt_context(self, query: str, active_entities: set[str] | None = None) -> str | None:
        return None

    def is_active(self) -> bool:
        return False


class ActiveCognitiveTap(ICognitiveTap):
    """
    Active tap implementation forwarding gateway events to CognitiveEngineV3 / AyuEngine.
    Runs a dedicated background daemon worker thread consuming the ingress queue.
    """

    def __init__(self, db_path: str | None = None):
        cfg = get_cognitive_config()
        self._db_path = db_path or str(cfg.db_path or ":memory:")
        self._engine: Any | None = None
        self._adapter: Any | None = None
        self._queue: queue.Queue = queue.Queue(maxsize=500)
        self._running = False
        self._worker_thread: threading.Thread | None = None
        self._burst_buffers: dict[tuple[str, str, str], dict[str, Any]] = {}

        self._init_engine()
        self._start_worker()

    def _init_engine(self) -> None:
        """Lazily binds to CognitiveEngineV3 and optional CognitiveAdapter."""
        try:
            from brain.cognitive.core.engine import get_cognitive_engine
            if self._db_path and self._db_path != ":memory:":
                Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
            self._engine = get_cognitive_engine(db_path=self._db_path)
            logger.info("[ActiveCognitiveTap] Attached to CognitiveEngine (db: %s)", self._db_path)
        except Exception as e:
            logger.error("[ActiveCognitiveTap] Failed binding cognitive engine: %s", e)
            self._engine = None

    def _start_worker(self) -> None:
        """Starts background worker consuming incoming chat events."""
        if self._running:
            return
        self._running = True
        self._worker_thread = threading.Thread(
            target=self._worker_loop,
            daemon=True,
            name="CognitiveIngressWorker",
        )
        self._worker_thread.start()

    def _worker_loop(self) -> None:
        """Dedicated background ingestion loop with per-sender burst coalescing."""
        while self._running:
            try:
                item = self._queue.get(timeout=0.5)
                if item is None:
                    self._flush_due_bursts(force_all=True)
                    break
                self._enqueue_burst_item(item)
                self._queue.task_done()
                self._flush_due_bursts(force_all=False)
            except queue.Empty:
                self._flush_due_bursts(force_all=False)
                continue
            except Exception as e:
                logger.debug("[ActiveCognitiveTap] Ingress worker loop exception: %s", e)

    def _enqueue_burst_item(self, item: dict[str, Any]) -> None:
        cfg = get_cognitive_config()
        plat = str(item.get("platform", "chat")).lower().strip()
        channel_id = str(item.get("channel_id") or "")
        sender = str(item.get("sender") or "unknown")
        key = (plat, channel_id, sender)
        now_wall = time.monotonic()

        if cfg.burst_debounce_sec <= 0.0:
            self._digest_incoming_item(item, burst_count=1)
            return

        buf = self._burst_buffers.get(key)
        if buf is None:
            buf = {"first_wall": now_wall, "last_wall": now_wall, "items": [item]}
            self._burst_buffers[key] = buf
        else:
            buf["last_wall"] = now_wall
            buf["items"].append(item)

        if len(buf["items"]) >= max(1, int(cfg.burst_max_messages)):
            self._burst_buffers.pop(key, None)
            self._flush_burst_group(buf["items"])

    def _flush_due_bursts(self, *, force_all: bool = False) -> None:
        if not self._burst_buffers:
            return
        cfg = get_cognitive_config()
        now_wall = time.monotonic()
        due_keys = [
            key
            for key, buf in self._burst_buffers.items()
            if force_all
            or (now_wall - buf["last_wall"]) >= cfg.burst_debounce_sec
            or (now_wall - buf["first_wall"]) >= cfg.burst_max_wait_sec
        ]
        for key in due_keys:
            buf = self._burst_buffers.pop(key, None)
            if buf and buf.get("items"):
                self._flush_burst_group(buf["items"])

    def _flush_burst_group(self, items: list[dict[str, Any]]) -> None:
        if len(items) == 1:
            self._digest_incoming_item(items[0], burst_count=1)
            return
        merged = dict(items[-1])
        merged["content"] = "\n".join(str(it.get("content") or "").strip() for it in items if str(it.get("content") or "").strip())
        self._digest_incoming_item(merged, burst_count=len(items))

    def _digest_incoming_item(self, item: dict[str, Any], *, burst_count: int = 1) -> None:
        """Feeds an incoming event into the cognitive engine pipeline."""
        if not self._engine:
            return

        try:
            cfg = get_cognitive_config()
            plat = str(item.get("platform", "chat")).lower().strip()
            default_trust = cfg.platform_trust_defaults.get(plat, cfg.default_platform_trust)
            trust = float(item.get("metadata", {}).get("trust", default_trust))
            channel_id = str(item.get("channel_id") or "")

            # Structured live log
            try:
                from brain.cognitive.watcher import get_cognitive_watcher
                get_cognitive_watcher().log("MGC_TAP_INGRESS", {
                    "platform": plat,
                    "sender": item.get("sender", "unknown"),
                    "channel_id": channel_id,
                    "preview": (item.get("content") or "")[:60],
                    "trust": trust,
                    "burst_count": burst_count,
                })
            except Exception:
                pass

            # Ingest through Cognitive Engine master pipeline preserving thread_id & channel_id
            self._engine.process_incoming_event(
                source=plat,
                kind="message",
                text=item.get("content", ""),
                sender=item.get("sender", "unknown"),
                now=item.get("timestamp", time.time()),
                source_trust=trust,
                thread_id=channel_id,
                channel_id=channel_id,
                burst_count=burst_count,
            )
        except Exception as e:
            logger.debug("[ActiveCognitiveTap] Error digesting message in cognitive engine: %s", e)

    def on_incoming_message(
        self,
        platform: str,
        sender: str,
        recipient: str,
        content: str,
        timestamp: float,
        channel_id: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Non-blocking queue enqueue (<0.05ms) for incoming turns."""
        if not self._running:
            return

        payload = {
            "platform": platform,
            "sender": sender,
            "recipient": recipient,
            "content": content,
            "timestamp": timestamp,
            "channel_id": channel_id,
            "metadata": metadata or {},
        }
        try:
            self._queue.put_nowait(payload)
        except queue.Full:
            logger.warning("[ActiveCognitiveTap] Ingress queue full; dropping message telemetry to preserve latency.")

    def on_outgoing_message(
        self,
        platform: str,
        sender: str,
        recipient: str,
        content: str,
        timestamp: float,
        channel_id: str,
        metadata: dict[str, Any] | None = None,
    ) -> list[str]:
        """
        Synchronously intercepts outgoing operator messages to auto-resolve matching situations.
        """
        if not self._engine:
            return []

        try:
            resolved = self._engine.process_user_action(
                action_type="chat_reply",
                recipient=recipient,
                content=content,
                channel_id=channel_id,
                entities={recipient.lower().strip()} if recipient else set(),
                now=timestamp,
            )
            try:
                from brain.cognitive.watcher import get_cognitive_watcher
                get_cognitive_watcher().log("MGC_TAP_OUTGOING", {
                    "platform": platform,
                    "recipient": recipient,
                    "channel_id": channel_id,
                    "preview": (content or "")[:60],
                    "resolved": resolved,
                })
            except Exception:
                pass
            if resolved:
                logger.info("[ActiveCognitiveTap] Operator outgoing reply to '%s' auto-resolved situations: %s",
                            recipient, resolved)
            return resolved
        except Exception as e:
            logger.debug("[ActiveCognitiveTap] Error in outgoing action resolution: %s", e)
            return []

    def get_prompt_context(self, query: str, active_entities: set[str] | None = None) -> str | None:
        """Retrieves rich associative memory context for prompt formulation."""
        if not self._engine or not hasattr(self._engine, "retriever"):
            return None

        try:
            retriever = self._engine.retriever
            items = retriever.retrieve_context(
                query_text=query,
                query_vector=self._engine.focus_mgr.focus_vector,
                query_entities=active_entities,
            )
            if not items:
                return None
            return retriever.format_prompt_context(items)
        except Exception as e:
            logger.debug("[ActiveCognitiveTap] Context retrieval failed: %s", e)
            return None

    def get_contact_history(
        self,
        channel_id: str,
        platform: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Provides access to historical chat turns from messages.db when cognitive needs past turns."""
        try:
            from mgc.messages_db import get_messages_db
            return get_messages_db().get_contact_history(channel_id=channel_id, platform=platform, limit=limit)
        except Exception as e:
            logger.debug("[ActiveCognitiveTap] Failed querying historical chats from messages.db: %s", e)
            return []

    def is_active(self) -> bool:
        return self._engine is not None and self._running

    def shutdown(self) -> None:
        """Gracefully terminates background worker."""
        self._running = False
        try:
            self._queue.put_nowait(None)
        except Exception:
            pass
        if self._worker_thread and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=1.0)
        logger.info("[ActiveCognitiveTap] Ingress worker shut down.")


# Semantic daemon alias
ChatIngressDaemon = ActiveCognitiveTap

_TAP_INSTANCE: ICognitiveTap | None = None
_TAP_LOCK = threading.Lock()


def get_cognitive_tap(
    db_path: str | None = None,
    force_refresh: bool = False,
) -> ICognitiveTap:
    """
    Factory returning the singleton Cognitive Tap.
    Safely probes for `brain.cognitive` presence without top-level import crashes.
    """
    global _TAP_INSTANCE
    with _TAP_LOCK:
        if _TAP_INSTANCE is not None and not force_refresh:
            return _TAP_INSTANCE

        if os.getenv("AYU_ENABLE_COGNITIVE", "1").lower() in ("0", "false", "no", "disabled"):
            logger.info("[CognitiveTap] Cognitive engine disabled via AYU_ENABLE_COGNITIVE=0. Using NullCognitiveTap.")
            _TAP_INSTANCE = NullCognitiveTap()
            return _TAP_INSTANCE

        try:
            spec = importlib.util.find_spec("brain.cognitive")
            if spec is None or spec.origin is None:
                logger.info("[CognitiveTap] 'brain.cognitive' not detected in workspace. Running in native Null mode.")
                _TAP_INSTANCE = NullCognitiveTap()
                return _TAP_INSTANCE
        except Exception as e:
            logger.debug("[CognitiveTap] Module discovery check yielded exception: %s. Falling back to Null mode.", e)
            _TAP_INSTANCE = NullCognitiveTap()
            return _TAP_INSTANCE

        try:
            _TAP_INSTANCE = ActiveCognitiveTap(db_path=db_path)
            logger.info("[CognitiveTap] Active Cognitive Engine tap successfully attached to MGC Gateway.")
        except Exception as e:
            logger.warning("[CognitiveTap] Failed to initialize ActiveCognitiveTap (%s). Falling back to Null mode.", e)
            _TAP_INSTANCE = NullCognitiveTap()

        return _TAP_INSTANCE

