"""
Routes Package for DRONZER Server.
Modular APIRouters for Commands, Devices, WebSockets, and Dashboard.
"""

from .commands import dispatch_single_command_flow
from .commands import router as commands_router
from .dashboard import router as dashboard_router
from .devices import router as devices_router
from .ws_gateway import router as ws_router

__all__ = [
    "commands_router",
    "devices_router",
    "ws_router",
    "dashboard_router",
    "dispatch_single_command_flow",
]
