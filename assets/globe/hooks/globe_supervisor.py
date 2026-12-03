"""
Supervised Launcher for A.Y.U. Globe.
Runs `assets/globe/run_globe.py` with Chromium stderr logging and invokes
`src/dashboard.ts/.overseer` CrashAnalyzer if the process terminates abnormally.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[3]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from src.core.config import GLOBE_DIR, GLOBE_HOOKS_DIR as HOOKS_DIR, PROJECT_ROOT, VENV_PYTHON

if str(HOOKS_DIR) not in sys.path:
    sys.path.insert(0, str(HOOKS_DIR))

from overseer_hook import CrashAnalyzer, write_globe_crash_report  # noqa: E402


def run_supervised_globe(timeout_seconds: int | None = None) -> int:
    py_exec = str(VENV_PYTHON if VENV_PYTHON.exists() else sys.executable)
    from core.config import GLOBE_RUNNER_SCRIPT
    target = GLOBE_RUNNER_SCRIPT

    print(f"\n{'=' * 70}\n[GLOBE OVERSEER] Starting Supervised WebGL 2 Globe Session...\n{'=' * 70}")
    print(f"Target: {target}")
    print(f"Interpreter: {py_exec}\n")

    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["QTWEBENGINE_CHROMIUM_FLAGS"] = "--enable-logging=stderr --v=1"

    proc = subprocess.Popen(
        [py_exec, str(target)],
        cwd=str(PROJECT_ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )

    def _pump(stream, out):
        if stream:
            for line in stream:
                out.write(line)
                out.flush()

    t_out = threading.Thread(target=_pump, args=(proc.stdout, sys.stdout), daemon=True)
    t_err = threading.Thread(target=_pump, args=(proc.stderr, sys.stderr), daemon=True)
    t_out.start()
    t_err.start()

    try:
        exit_code = proc.wait(timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        print(f"\n[GLOBE OVERSEER] Timeout ({timeout_seconds}s) reached; terminating cleanly.")
        proc.terminate()
        exit_code = 0

    t_out.join(timeout=1.0)
    t_err.join(timeout=1.0)

    if exit_code != 0:
        hex_code = f"0x{exit_code & 0xFFFFFFFF:08X}"
        print(f"\n[GLOBE OVERSEER CRITICAL] Process exited with {exit_code} ({hex_code})")
        report = CrashAnalyzer.analyze_qt_render_process_termination(
            status=2,
            exit_code=exit_code,
            page_url="http://127.0.0.1/index.html",
        )
        if not report:
            report = {
                "event_type": "SUPERVISOR_NONZERO_EXIT",
                "exit_code": exit_code,
                "hex_code": hex_code,
            }
        write_globe_crash_report(report)
    else:
        print("\n[GLOBE OVERSEER] Globe session ended with code 0.")
    return exit_code


if __name__ == "__main__":
    sys.exit(run_supervised_globe())

