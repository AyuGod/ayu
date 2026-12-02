"""
A.Y.U. MGC Gateway Models & Contracts
═════════════════════════════════════
Strongly typed data contracts for multi-platform chat ingress,
representing raw normalized messages arriving from WhatsApp, Discord,
Telegram, Instagram, or webhook integrations.
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class IngressMessage:
    """Normalized payload arriving at the central Ingress Gateway."""
    platform: str                    # whatsapp | instagram | discord | telegram | etc.
    sender: str                      # Contact name or identifier
    recipient: str                   # 'User', 'A.Y.U.', or contact handle
    content: str                     # Text content
    channel_id: str                  # Phone number, thread ID, or channel identifier
    direction: str = "incoming"      # incoming | outgoing
    timestamp: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ChatTurn:
    """A single turn inside an intake conversation stream."""
    platform: str
    sender: str
    recipient: str
    content: str
    direction: str                   # incoming | outgoing
    timestamp: float
    channel_id: str
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

