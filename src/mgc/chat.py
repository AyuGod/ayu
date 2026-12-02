"""
A.Y.U. MGC Universal Chat Ingress Gateway
═════════════════════════════════════════
The authoritative intake pipeline for all external communications:
  - Current: WhatsApp (pollers, MCP, webhook)
  - Pluggable: Instagram, Discord, Telegram, Slack
  - Feeds into: `messages.db` and the Cognitive Engine tap.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

from .messages_db import MessagesDBManager, get_messages_db
from .models import IngressMessage

logger = logging.getLogger("AYU.MGC.ChatGateway")

# Optional FastAPI router support
try:
    from fastapi import APIRouter, HTTPException
    from pydantic import BaseModel, Field

    class ChatIngressPayload(BaseModel):
        platform: str = Field(..., description="whatsapp, instagram, discord, telegram, etc.")
        sender: str = Field(..., description="Sender handle or name")
        recipient: str = Field("User", description="Recipient handle or name")
        content: str = Field(..., description="Message text body")
        channel_id: str | None = Field(None, description="Unique thread or contact identifier")
        direction: str = Field("incoming", description="incoming or outgoing")
        timestamp: float | None = Field(None, description="Unix timestamp")
        metadata: dict[str, Any] = Field(default_factory=dict, description="Arbitrary platform payload")

    HAS_FASTAPI = True
except ImportError:
    HAS_FASTAPI = False
    APIRouter = None  # type: ignore
    class _MockHTTPException(Exception):
        def __init__(self, status_code: int = 400, detail: str = ""):
            super().__init__(detail)
    HTTPException = _MockHTTPException  # type: ignore


class ChatGateway:
    """
    Central Message Ingress Gateway singleton.
    Intercepts external communication turns, logs to messages.db, and feeds the Cognitive Tap.
    """

    _instance: ChatGateway | None = None
    _lock = threading.Lock()

    @classmethod
    def get_instance(cls) -> ChatGateway:
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls()
            return cls._instance

    @classmethod
    def reset_instance(cls) -> None:
        """Resets singleton instance (useful for test isolation)."""
        with cls._lock:
            cls._instance = None

    def __init__(self, auto_start_sources: bool = False):
        self._custom_db: MessagesDBManager | None = None
        self._cognitive_tap: Any | None = None
        self._source_manager: Any | None = None
        self._init_cognitive_tap()
        if auto_start_sources:
            self.start_listeners()

    @property
    def _db(self) -> MessagesDBManager:
        return self._custom_db if self._custom_db is not None else get_messages_db()

    @_db.setter
    def _db(self, value: MessagesDBManager) -> None:
        self._custom_db = value

    def _init_cognitive_tap(self) -> None:
        """Lazy-bind via adapter auto-discovery with safe fallback."""
        try:
            from .adapters import auto_wire_adapters
            auto_wire_adapters()
        except Exception as e:
            logger.debug("[ChatGateway] Adapter auto-wire notice: %s", e)
        self._cognitive_tap = None

    def start_listeners(self) -> None:
        """Starts background source watchers (e.g. WhatsApp bridge tailer)."""
        try:
            from .sources import get_source_manager
            self._source_manager = get_source_manager()
            self._source_manager.start_all()
            logger.info("[ChatGateway] Active source listeners started.")
        except Exception as e:
            logger.warning("[ChatGateway] Failed to start active listeners: %s", e)

    def stop_listeners(self) -> None:
        """Stops all active source listeners."""
        if self._source_manager:
            try:
                self._source_manager.stop_all()
            except Exception as e:
                logger.debug("[ChatGateway] Error stopping listeners: %s", e)

    async def ingest(self, message: IngressMessage | dict[str, Any]) -> dict[str, Any]:
        """
        Asynchronously ingest, filter, redact, persist, and observe an external chat turn
        cleanly through Gateway.run_chain() -> MessagesDBManager -> Hooks.
        """
        from .core import Gateway
        gw = Gateway.get()
        default_rec = gw.owner_aliases()[0]

        if isinstance(message, dict):
            msg = IngressMessage(
                platform=str(message.get("platform", "unknown")).lower().strip(),
                sender=str(message.get("sender", "Unknown")).strip(),
                recipient=str(message.get("recipient") or default_rec).strip(),
                content=str(message.get("content", "")).strip(),
                channel_id=str(message.get("channel_id") or message.get("sender") or "general").strip(),
                direction=str(message.get("direction", "incoming")).lower().strip(),
                timestamp=float(message.get("timestamp") or time.time()),
                metadata=message.get("metadata") or {},
            )
        else:
            msg = message

        if not msg.content:
            return {"success": False, "error": "Message content cannot be empty"}

        res = gw.ingest_envelope(
            {
                "id": msg.metadata.get("msg_id") if isinstance(msg.metadata, dict) else None,
                "platform": msg.platform,
                "source": msg.metadata.get("source") if isinstance(msg.metadata, dict) else msg.platform,
                "sender": msg.sender,
                "recipient": msg.recipient,
                "text": msg.content,
                "channel_id": msg.channel_id,
                "thread": msg.channel_id,
                "direction": msg.direction,
                "ts": msg.timestamp,
                "provenance": msg.metadata.get("provenance", 0) if isinstance(msg.metadata, dict) else 0,
                "meta": msg.metadata,
            },
            db=self._db,
            skip_dedupe=not bool(isinstance(msg.metadata, dict) and (msg.metadata.get("external_msg_id") or msg.metadata.get("whatsapp_msg_id") or msg.metadata.get("msg_id"))),
        )

        if self._cognitive_tap and res.get("success"):
            try:
                if msg.direction == "incoming":
                    self._cognitive_tap.on_incoming_message(
                        platform=msg.platform,
                        sender=msg.sender,
                        recipient=msg.recipient,
                        content=msg.content,
                        timestamp=msg.timestamp,
                        channel_id=msg.channel_id,
                        metadata=msg.metadata,
                    )
                elif msg.direction == "outgoing":
                    self._cognitive_tap.on_outgoing_message(
                        platform=msg.platform,
                        sender=msg.sender,
                        recipient=msg.recipient,
                        content=msg.content,
                        timestamp=msg.timestamp,
                        channel_id=msg.channel_id,
                        metadata=msg.metadata,
                    )
            except Exception as e:
                logger.debug("[ChatGateway] Cognitive tap notification bypassed: %s", e)

        return res

    def ingest_raw(
        self,
        platform: str,
        sender: str,
        content: str,
        recipient: str | None = None,
        channel_id: str | None = None,
        direction: str = "incoming",
        timestamp: float | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """
        Synchronous, thread-safe helper routing polls/scripts cleanly through Gateway.run_chain().
        """
        from .core import Gateway
        gw = Gateway.get()
        rec = recipient or gw.owner_aliases()[0]
        meta = dict(metadata or {})
        ext_id = meta.get("external_msg_id") or meta.get("whatsapp_msg_id") or meta.get("msg_id")

        res = gw.ingest_envelope(
            {
                "id": meta.get("msg_id"),
                "platform": platform,
                "source": meta.get("source") or platform,
                "sender": sender,
                "recipient": rec,
                "text": content,
                "channel_id": channel_id or sender,
                "thread": channel_id or sender,
                "direction": direction,
                "ts": timestamp or time.time(),
                "provenance": meta.get("provenance", 0),
                "meta": meta,
            },
            db=self._db,
            skip_dedupe=not bool(ext_id),
        )

        if self._cognitive_tap and res.get("success"):
            try:
                if direction == "incoming":
                    self._cognitive_tap.on_incoming_message(
                        platform=platform,
                        sender=sender,
                        recipient=rec,
                        content=content,
                        timestamp=timestamp or time.time(),
                        channel_id=channel_id or sender,
                        metadata=meta,
                    )
                elif direction == "outgoing":
                    self._cognitive_tap.on_outgoing_message(
                        platform=platform,
                        sender=sender,
                        recipient=rec,
                        content=content,
                        timestamp=timestamp or time.time(),
                        channel_id=channel_id or sender,
                        metadata=meta,
                    )
            except Exception as e:
                logger.debug("[ChatGateway] Cognitive tap notification bypassed: %s", e)

        return res

    def get_contact_history(
        self,
        channel_id: str,
        platform: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Retrieve historical dialogue turns exchanged with a contact directly from messages.db."""
        return self._db.get_contact_history(channel_id=channel_id, platform=platform, limit=limit)

    def get_recent_messages(
        self,
        platform: str | None = None,
        channel_id: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """Retrieve recent messages chronologically from messages.db."""
        return self._db.get_recent_messages(platform=platform, channel_id=channel_id, limit=limit)

    get_recent_chats = get_recent_messages

    def get_chat_stats(self) -> dict[str, Any]:
        """Returns message volume counts grouped by platform from messages.db."""
        return self._db.get_chat_stats()


def get_chat_gateway() -> ChatGateway:
    """Returns the singleton ChatGateway instance."""
    return ChatGateway.get_instance()


def ingest_chat_turn(**kwargs) -> dict[str, Any]:
    """Module-level convenience wrapper for fast synchronous ingestion."""
    return get_chat_gateway().ingest_raw(**kwargs)


# Optional FastAPI Router Export
if HAS_FASTAPI and APIRouter is not None:
    router = APIRouter(prefix="/api/ingress", tags=["Chat Ingress Gateway"])

    @router.post("/chat")
    async def api_ingest_chat(payload: ChatIngressPayload):
        gateway = get_chat_gateway()
        result = await gateway.ingest(payload.model_dump())
        if not result.get("success"):
            raise HTTPException(status_code=400, detail=result.get("error", "Ingestion failed"))
        return result
else:
    router = None

