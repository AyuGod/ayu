"""
DRONZER Server & WebSocket Bridge Package.
Modular package providing WebSocket connectivity, SQLite persistence,
dynamic filesystem storage, and HTTP forwarding.
"""

__version__ = "2.1.0"

import sys
from pathlib import Path

_SERVER_DIR = Path(__file__).resolve().parent
_SRC_DIR = _SERVER_DIR / "src"
for _p in (
    str(_SERVER_DIR),
    str(_SRC_DIR),
    str(_SRC_DIR / "core"),
    str(_SRC_DIR / "vault"),
    str(_SRC_DIR / "dash"),
    str(_SRC_DIR / "registry"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from app import app, dispatch_single_command_flow, http_forwarder  # type: ignore  # noqa: E402
from src.core.websocket_manager import ws_manager  # noqa: E402
from src.registry import COMMAND_REGISTRY  # noqa: E402
from src.vault import db, storage_manager  # noqa: E402

from src.core.config import (  # noqa: E402
    ASSETS_DIR,
    DB_PATH,
    DEFAULT_TARGET_SERVER_URL,
    LOOT_DIR,
    SERVER_HOST,
    SERVER_PORT,
)

__all__ = [
    "LOOT_DIR",
    "ASSETS_DIR",
    "DB_PATH",
    "SERVER_HOST",
    "SERVER_PORT",
    "DEFAULT_TARGET_SERVER_URL",
    "COMMAND_REGISTRY",
    "db",
    "storage_manager",
    "ws_manager",
    "app",
    "http_forwarder",
    "dispatch_single_command_flow",
]
