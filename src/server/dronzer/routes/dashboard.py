"""
System & Dashboard Routes for DRONZER Server.
Serves web interface, health checks, and system diagnostics.
"""

from datetime import datetime, timezone
from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from src.core.websocket_manager import ws_manager
from src.dash.dashboard import get_dashboard_html

router = APIRouter()


@router.get("/health", tags=["System"])
async def health_check():
    """Health and status check for DRONZER server."""
    return {
        "status": "online",
        "service": "dronzer-c2-gateway",
        "version": "2.1.0",
        "active_devices": len(ws_manager.device_connections),
        "active_operators": len(ws_manager.operator_connections),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@router.get("/", response_class=HTMLResponse, tags=["Dashboard"])
@router.get("/dashboard", response_class=HTMLResponse, tags=["Dashboard"])
async def dashboard_page():
    """Renders the comprehensive real-time web dashboard for operators."""
    return HTMLResponse(content=get_dashboard_html(), status_code=200)

