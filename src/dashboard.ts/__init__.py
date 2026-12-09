"""
A.Y.U. Holo Orb - TypeScript Dashboard Package
Hardware-accelerated WebGL 2 Neural Dashboard.
"""

import sys
from pathlib import Path

from core.config import DASHBOARD_DIR as DASHBOARD_TS_DIR

if str(DASHBOARD_TS_DIR) not in sys.path:
    sys.path.insert(0, str(DASHBOARD_TS_DIR))

from .window import DashWindow, launch_dash  # type: ignore[import-not-found]

__all__ = ["DashWindow", "launch_dash"]

