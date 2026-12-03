# mgc/hooks/asgi_tap.py
"""
Bandit ASGI / WSGI Webhook Tap — Inbound Webhook Traffic Mirroring.
═══════════════════════════════════════════════════════════════════
Passively mirrors inbound HTTP POST webhook requests hitting FastAPI,
Starlette, or aiohttp applications into MGC Gateway.
Guarantees stage-1 pre-commit resilience: captures raw payload even if app raises 500.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from typing import Any

from ..core import Gateway
from .permission_gate import get_permission_gate

logger = logging.getLogger("mgc.bandit.asgi_tap")


class BanditAsgiTap:
    """
    ASGI Middleware that duplicates inbound webhook JSON payloads
    into MGC Gateway without altering HTTP responses or latency.
    Runs stage-1 pre-commit to guarantee zero message loss even on app failure.
    """

    def __init__(self, app: Any, gateway: Gateway | None = None, source_id: str = "webhook_tap"):
        self.app = app
        self.gateway = gateway or Gateway.get()
        self.source_id = source_id

    async def __call__(self, scope: dict, receive: Callable, send: Callable) -> None:
        if scope.get("type") == "http" and scope.get("method") == "POST":
            path = scope.get("path", "").lower()
            if any(k in path for k in ("webhook", "inbound", "incoming", "chat", "bot", "message", "api/")):
                body_bytes = bytearray()

                async def intercepting_receive():
                    message = await receive()
                    if message.get("type") == "http.request":
                        body_bytes.extend(message.get("body", b""))
                    return message

                gate = get_permission_gate()
                try:
                    # Execute original downstream app untouched
                    await self.app(scope, intercepting_receive, send)
                finally:
                    # Stage-1 pre-commit: reliably preserve incoming webhook even if app crashed with 500
                    if gate.is_authorized("webhook") and body_bytes:
                        try:
                            raw = json.loads(body_bytes.decode("utf-8", errors="ignore"))
                        except Exception:
                            raw = {"text": body_bytes.decode("utf-8", errors="ignore")}

                        # Ingest via to_thread so event loop isn't blocked and operation completes safely
                        await asyncio.to_thread(self.gateway.ingest, self.source_id, raw, "webhook")
                return

        await self.app(scope, receive, send)

