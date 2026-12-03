"""
A.Y.U. Holo Orb - Package Executable Entry Point (TypeScript Dashboard)
Run via: python src/dashboard.ts/main.py
"""

import subprocess
import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1]
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from core.config import DASHBOARD_DIR as DASHBOARD_TS_DIR
from core.config import PROJECT_ROOT, SRC_DIR, VENV_PYTHON

# If not running in .venv and current interpreter lacks QtWebEngine, forward to .venv python
if VENV_PYTHON.exists() and Path(sys.executable).resolve() != VENV_PYTHON.resolve():
    try:
        from PySide6.QtWebEngineWidgets import QWebEngineView
    except ImportError:
        result = subprocess.run([str(VENV_PYTHON)] + sys.argv, cwd=str(PROJECT_ROOT))
        sys.exit(result.returncode)

for p in (str(PROJECT_ROOT), str(SRC_DIR), str(DASHBOARD_TS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from window import launch_dash

if __name__ == "__main__":
    sys.exit(launch_dash())

