"""
FastAPI Application Assembly for DRONZER Server.
Bridges WebSocket devices, SQLite telemetry persistence, per-device dynamic media storage,
HTTP output forwarding, and industrial middleware layers.
"""

import asyncio
import logging
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

# Ensure local root and src folders are available on sys.path
_CURRENT_DIR = Path(__file__).resolve().parent
_SRC_DIR = _CURRENT_DIR / "src"
for _p in (
    str(_CURRENT_DIR),
    str(_SRC_DIR),
    str(_SRC_DIR / "core"),
    str(_SRC_DIR / "vault"),
    str(_SRC_DIR / "dash"),
    str(_SRC_DIR / "registry"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from middleware import register_middlewares  # noqa: E402
from routes import (  # noqa: E402
    commands_router,
    dashboard_router,
    devices_router,
    dispatch_single_command_flow,
    ws_router,
)
from src.core.forwarder import http_forwarder  # noqa: E402
from src.core.logger_config import setup_logging  # noqa: E402
from src.core.websocket_manager import ws_manager  # noqa: E402
from src.vault import db  # noqa: E402

from src.core.config import API_SECRET_KEY, ASSETS_DIR, LOOT_DIR  # noqa: E402

setup_logging()
logger = logging.getLogger("dronzer_api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Graceful lifespan lifecycle manager with proactive connection heartbeat monitor."""
    logger.info("DRONZER C2 & WebSocket Gateway initializing...")
    heartbeat_task = asyncio.create_task(ws_manager.start_heartbeat_loop(interval_seconds=15.0))
    try:
        yield
    finally:
        logger.info("DRONZER C2 & WebSocket Gateway shutting down. Releasing resources...")
        heartbeat_task.cancel()
        try:
            await heartbeat_task
        except (asyncio.CancelledError, Exception):
            pass

        try:
            await ws_manager.shutdown_all()
        except Exception as e:
            logger.warning(f"Error closing WebSockets during shutdown: {e}")
        try:
            await http_forwarder.close()
        except Exception as e:
            logger.warning(f"Error closing HTTP forwarder: {e}")
        try:
            db.checkpoint_db()
        except Exception as e:
            logger.warning(f"Error checkpointing DB: {e}")
        logger.info("DRONZER shutdown complete. Port and sockets released.")


app = FastAPI(
    title="DRONZER FastAPI & WebSocket Bridge",
    description="High-performance API, SQLite Persistence & WebSocket bridge for remote device management.",
    version="2.1.0",
    lifespan=lifespan,
)

# Register CORS, no-cache, API key auth, and industrial HTTP access logging
register_middlewares(app)

# Mount static asset and loot storage for direct media viewing
if ASSETS_DIR.exists():
    app.mount("/assets", StaticFiles(directory=str(ASSETS_DIR)), name="assets")

if LOOT_DIR.exists():
    app.mount("/loot", StaticFiles(directory=str(LOOT_DIR)), name="loot")

# Register modular routes
app.include_router(dashboard_router)
app.include_router(commands_router)
app.include_router(devices_router)
app.include_router(ws_router)

__all__ = [
    "app",
    "API_SECRET_KEY",
    "http_forwarder",
    "ws_manager",
    "dispatch_single_command_flow",
]
