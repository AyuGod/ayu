r"""
A.Y.U. Dashboard Overseer - Process Supervisor & Flight Recorder
z:\A.Y.U.bkp\src\dashboard.ts\.overseer\supervisor.py

Usage:
    python -m src.dashboard.ts.overseer.supervisor
    or
    python src/dashboard.ts/.overseer/supervisor.py
"""

from __future__ import annotations

import sys
import os
import time
import subprocess
import threading
from pathlib import Path

_SRC = Path(__file__).resolve().parents[2]
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from core.config import (
    DASHBOARD_DIR as DASH_DIR,
    DASHBOARD_OVERSEER_DIR as OVERSEER_DIR,
    PROJECT_ROOT,
    VENV_PYTHON,
)

try:
    from .crash_analyzer import CrashAnalyzer, WindowsCrashTrap
except ImportError:
    from crash_analyzer import CrashAnalyzer, WindowsCrashTrap  # type: ignore[no-redef]


def run_supervised_dashboard() -> int:
    """Launches run_dts.py under active supervisor monitoring."""
    py_exec = str(VENV_PYTHON if VENV_PYTHON.exists() else sys.executable)
    run_dts = PROJECT_ROOT / "run_dts.py"

    print(f"\n{'='*70}\n[OVERSEER] Starting Supervised WebGL 2 Session...\n{'='*70}")
    print(f"Target: {run_dts}")
    print(f"Interpreter: {py_exec}\n")

    # Ring buffer for process stderr
    stderr_lines: list[str] = []
    stdout_lines: list[str] = []

    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    # Ensure Chromium logs errors to stderr
    env["QTWEBENGINE_CHROMIUM_FLAGS"] = "--enable-logging=stderr --v=1"

    proc = subprocess.Popen(
        [py_exec, str(run_dts)],
        cwd=str(PROJECT_ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1
    )

    def _read_stdout():
        if proc.stdout:
            for line in proc.stdout:
                sys.stdout.write(line)
                sys.stdout.flush()
                stdout_lines.append(line)
                if len(stdout_lines) > 200:
                    stdout_lines.pop(0)

    def _read_stderr():
        if proc.stderr:
            for line in proc.stderr:
                sys.stderr.write(line)
                sys.stderr.flush()
                stderr_lines.append(line)
                if len(stderr_lines) > 200:
                    stderr_lines.pop(0)

    t_out = threading.Thread(target=_read_stdout, daemon=True)
    t_err = threading.Thread(target=_read_stderr, daemon=True)
    t_out.start()
    t_err.start()

    exit_code = proc.wait()
    t_out.join(timeout=1.0)
    t_err.join(timeout=1.0)

    if exit_code != 0:
        hex_code = f"0x{exit_code & 0xFFFFFFFF:08X}"
        print(f"\n[OVERSEER CRITICAL] Dashboard process terminated abnormally with code {exit_code} ({hex_code})")

        # Run automated RCA
        CrashAnalyzer.analyze_qt_render_process_termination(
            status=2,  # Crashed
            exit_code=exit_code,
            page_url="http://127.0.0.1/index.html"
        )
    else:
        print("\n[OVERSEER] Dashboard session ended cleanly with code 0.")

    return exit_code


if __name__ == "__main__":
    sys.exit(run_supervised_dashboard())
