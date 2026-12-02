#!/usr/bin/env python3
"""
A.Y.U. Holo Orb Dashboard Launcher
Launches the hardware-accelerated WebGL 2 Holo Orb window using PySide6.

Usage:
    python run_dash.py
"""

import sys
import os
import subprocess
import faulthandler
import traceback
from pathlib import Path

faulthandler.enable()

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from src.core.config import PROJECT_ROOT, SRC_DIR, VENV_PYTHON

# Always forward execution to project's virtual environment python if available
if VENV_PYTHON.exists() and Path(sys.executable).resolve() != VENV_PYTHON.resolve():
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    result = subprocess.run([str(VENV_PYTHON)] + sys.argv, cwd=str(PROJECT_ROOT), env=env)
    if result.returncode != 0:
        print(f"[ERROR] Dash subprocess exited with code {result.returncode} (hex: 0x{result.returncode & 0xFFFFFFFF:08X})", file=sys.stderr)
    sys.exit(result.returncode)

# Global crash & unhandled exception diagnostics
def _custom_excepthook(exc_type, exc_val, exc_tb):
    print(f"\n[FATAL EXCEPTION in Main Thread]: {exc_val}", file=sys.stderr)
    traceback.print_exception(exc_type, exc_val, exc_tb, file=sys.stderr)

import threading
def _custom_thread_excepthook(args):
    print(f"\n[FATAL EXCEPTION in Thread {args.thread.name}]: {args.exc_value}", file=sys.stderr)
    traceback.print_exception(args.exc_type, args.exc_value, args.exc_traceback, file=sys.stderr)

sys.excepthook = _custom_excepthook
threading.excepthook = _custom_thread_excepthook

from dashboard.window import launch_dash

if __name__ == "__main__":
    sys.exit(launch_dash())
