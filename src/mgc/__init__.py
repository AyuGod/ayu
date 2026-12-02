# mgc/__init__.py
"""MGC Gateway Core Package."""
__version__ = "2.4.0"

from .adapter import DiscoverySummary, MgcAdapter
from .adapters import Supervisor, adapter_class, auto_wire_adapters
from .bandit import Bandit, attach, detach, get_bandit
from .chat import ChatGateway, get_chat_gateway, ingest_chat_turn
from .core import Gateway, Quarantine, Registry, Source, get_gateway, to_envelope
from .hooks import PermissionGate, get_permission_gate, install_http_tap, uninstall_http_tap
from .messages_db import MessagesDBManager, get_chats_db, get_messages_db
from .models import ChatTurn, IngressMessage
from .sinks import (
    CallableSink,
    CognitiveBusSink,
    FileSink,
    HttpSink,
    Sink,
    SqliteSink,
    build_sink,
    get_on_message_hooks,
    register_consumer,
    register_on_message_hook,
    register_sink,
    unregister_on_message_hook,
)
from .sources import (
    BaseChatSource,
    SourceManager,
    SqliteBridgeSource,
    WhatsAppBridgeSource,
    get_source_manager,
    start_active_chat_sources,
)

__all__ = [
    "Bandit",
    "BaseChatSource",
    "CallableSink",
    "ChatGateway",
    "ChatTurn",
    "CognitiveBusSink",
    "DiscoverySummary",
    "FileSink",
    "Gateway",
    "HttpSink",
    "IngressMessage",
    "MessagesDBManager",
    "MgcAdapter",
    "PermissionGate",
    "Quarantine",
    "Registry",
    "Sink",
    "Source",
    "SourceManager",
    "SqliteBridgeSource",
    "SqliteSink",
    "Supervisor",
    "WhatsAppBridgeSource",
    "adapter_class",
    "attach",
    "auto_wire_adapters",
    "build_sink",
    "detach",
    "get_bandit",
    "get_chat_gateway",
    "get_chats_db",
    "get_gateway",
    "get_messages_db",
    "get_on_message_hooks",
    "get_permission_gate",
    "get_source_manager",
    "ingest_chat_turn",
    "install_http_tap",
    "register_consumer",
    "register_on_message_hook",
    "register_sink",
    "start_active_chat_sources",
    "unregister_on_message_hook",
    "to_envelope",
    "uninstall_http_tap",
]
