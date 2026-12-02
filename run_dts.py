#!/usr/bin/env python3
"""
A.Y.U. Holo Orb TypeScript Dashboard Launcher
Launches the hardware-accelerated WebGL 2 Holo Orb window using PySide6 and TypeScript assets.

Usage:
    python run_dts.py
"""

import sys
import os
import signal
import atexit
import subprocess
import faulthandler
import traceback
import importlib.util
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

from src.core.config import (
    DASHBOARD_TS_DIR as DASH_TS_DIR,
    DASH_TS_PID_FILE as PID_FILE,
    PROJECT_ROOT,
    SRC_DIR,
    VENV_PYTHON,
)

# Always forward execution to project's virtual environment python if available
if VENV_PYTHON.exists() and Path(sys.executable).resolve() != VENV_PYTHON.resolve():
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    result = subprocess.run([str(VENV_PYTHON)] + sys.argv, cwd=str(PROJECT_ROOT), env=env)
    if result.returncode != 0:
        print(f"[ERROR] DashTS subprocess exited with code {result.returncode} (hex: 0x{result.returncode & 0xFFFFFFFF:08X})", file=sys.stderr)
    sys.exit(result.returncode)

for _p in (str(PROJECT_ROOT), str(SRC_DIR), str(DASH_TS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

_NO_TABS = "--no-tabs" in sys.argv or "--no-services" in sys.argv
_IN_WT = "--in-wt" in sys.argv or os.environ.get("_DTS_TABS_SPAWNED") == "1"

def _load_dts_launcher():
    launcher_init = DASH_TS_DIR / ".launcher" / "__init__.py"
    spec_l = importlib.util.spec_from_file_location(
        "dts_launcher",
        str(launcher_init),
        submodule_search_locations=[str(launcher_init.parent)],
    )
    if spec_l is None or spec_l.loader is None:
        raise ImportError(f"Cannot load DashTS launcher from {launcher_init}")
    mod_l = importlib.util.module_from_spec(spec_l)
    sys.modules["dts_launcher"] = mod_l
    spec_l.loader.exec_module(mod_l)
    return mod_l

# Handle lightweight launcher CLI flags (`--doctor`, `--status`, `--logs`) without booting GUI
if any(flag in sys.argv for flag in ("--doctor", "--status", "--logs")):
    _cli_init = DASH_TS_DIR / ".launcher" / "cli" / "__init__.py"
    _cli_spec = importlib.util.spec_from_file_location(
        "dts_launcher_cli",
        str(_cli_init),
        submodule_search_locations=[str(_cli_init.parent)],
    )
    assert _cli_spec is not None and _cli_spec.loader is not None
    _cli_mod = importlib.util.module_from_spec(_cli_spec)
    sys.modules["dts_launcher_cli"] = _cli_mod
    _cli_spec.loader.exec_module(_cli_mod)
    if "--doctor" in sys.argv:
        sys.exit(_cli_mod.main(["doctor"]))
    if "--status" in sys.argv:
        sys.exit(_cli_mod.main(["status"]))
    _idx = sys.argv.index("--logs")
    _rest = sys.argv[_idx + 1 :]
    sys.exit(_cli_mod.main(["logs", *_rest]))

_LAUNCHER_MOD = None
if not _NO_TABS and not _IN_WT and os.environ.get("_DTS_CLEANED") != "1":
    try:
        _LAUNCHER_MOD = _load_dts_launcher()
        if _LAUNCHER_MOD.bootstrap_dts_services(Path(__file__).resolve(), sys.argv):
            sys.exit(0)
    except Exception as _tab_err:
        print(f"[WARN] Launcher bootstrap notice: {_tab_err}", file=sys.stderr)


def _kill_pid(pid: int) -> None:
    """Force kill a specific PID on Windows or Unix."""
    try:
        if sys.platform == "win32":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
                check=False,
            )
        else:
            os.kill(pid, signal.SIGKILL)
    except Exception:
        pass


def _remove_pid_file() -> None:
    """Remove lockfile on process exit."""
    try:
        if PID_FILE.exists():
            PID_FILE.unlink(missing_ok=True)
    except Exception:
        pass


def clean_old_processes() -> None:
    """Terminate stale or lingering instances of run_dts.py / dashboard.ts."""
    current_pid = os.getpid()
    parent_pid = os.getppid() if hasattr(os, "getppid") else None
    cleaned_pids = set()

    # 1. Clean PID recorded in lockfile
    if PID_FILE.exists():
        try:
            content = PID_FILE.read_text(encoding="utf-8").strip()
            if content.isdigit():
                old_pid = int(content)
                if old_pid not in (current_pid, parent_pid):
                    print(f"[DashTS] Terminating stale PID {old_pid} from lockfile...", file=sys.stderr)
                    _kill_pid(old_pid)
                    cleaned_pids.add(old_pid)
        except Exception as e:
            print(f"[DashTS] Notice reading lockfile: {e}", file=sys.stderr)
        try:
            PID_FILE.unlink(missing_ok=True)
        except Exception:
            pass

    # 2. Scan system processes via psutil
    try:
        import psutil
        for proc in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                pid = proc.info["pid"]
                if pid in (current_pid, parent_pid) or pid in cleaned_pids:
                    continue
                name = (proc.info.get("name") or "").lower()
                cmdline = " ".join(proc.info.get("cmdline") or []).lower()

                if "python" in name and (
                    "run_dts.py" in cmdline
                    or "dashboard.ts" in cmdline
                    or "dashboard_ts" in cmdline
                    or ("pyside6" in cmdline and "window.py" in cmdline)
                ):
                    print(f"[DashTS] Terminating lingering process PID {pid} ({proc.info.get('name')})...", file=sys.stderr)
                    try:
                        proc.kill()
                        proc.wait(timeout=1.5)
                    except Exception:
                        _kill_pid(pid)
                    cleaned_pids.add(pid)
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
    except ImportError:
        pass

    if cleaned_pids:
        print(f"[DashTS] Cleaned {len(cleaned_pids)} stale process(es). Ready for fresh launch.", file=sys.stderr)

    # 3. Write active PID and register exit cleanup
    try:
        PID_FILE.write_text(str(current_pid), encoding="utf-8")
        atexit.register(_remove_pid_file)
    except Exception:
        pass


# Run process cleanup before forwarding or launching
if os.environ.get("_DTS_CLEANED") != "1":
    clean_old_processes()
    os.environ["_DTS_CLEANED"] = "1"
else:
    # Update PID file to child process PID
    try:
        PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
        atexit.register(_remove_pid_file)
    except Exception:
        pass

# Always forward execution to project's virtual environment python if available
if VENV_PYTHON.exists() and Path(sys.executable).resolve() != VENV_PYTHON.resolve():
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["_DTS_CLEANED"] = "1"
    result = subprocess.run([str(VENV_PYTHON)] + sys.argv, cwd=str(PROJECT_ROOT), env=env)
    if result.returncode != 0:
        print(f"[ERROR] DashTS subprocess exited with code {result.returncode} (hex: 0x{result.returncode & 0xFFFFFFFF:08X})", file=sys.stderr)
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

for p in (str(PROJECT_ROOT), str(SRC_DIR), str(DASH_TS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

# Initialize native Windows crash trap (MiniDumpWriteDump + RCA)
try:
    overseer_file = DASH_TS_DIR / ".overseer" / "crash_analyzer.py"
    if overseer_file.exists():
        spec_ov = importlib.util.spec_from_file_location("overseer_crash", str(overseer_file))
        if spec_ov and spec_ov.loader:
            mod_ov = importlib.util.module_from_spec(spec_ov)
            spec_ov.loader.exec_module(mod_ov)
            getattr(mod_ov, "WindowsCrashTrap").install()
except Exception:
    pass

# Load launch_dash from src/dashboard.ts/window.py
window_file = DASH_TS_DIR / "window.py"
spec = importlib.util.spec_from_file_location("dashboard_ts_window", str(window_file))
if spec is None or spec.loader is None:
    raise ImportError(f"Cannot load dashboard.ts window from {window_file}")

window_module = importlib.util.module_from_spec(spec)
sys.modules["dashboard_ts_window"] = window_module
spec.loader.exec_module(window_module)

# Ensure compiled TypeScript assets exist in src/dashboard.ts/compiled
compiled_orb = DASH_TS_DIR / "compiled" / "web" / "orb.js"
if not compiled_orb.exists():
    try:
        subprocess.run(["cmd", "/c", "npx", "-p", "typescript", "tsc", "-p", str(DASH_TS_DIR)], check=True)
    except Exception as e:
        print(f"[WARN] Automatic TypeScript compilation check notice: {e}", file=sys.stderr)

launch_dash = getattr(window_module, "launch_dash")

if __name__ == "__main__":
    # Plug in and wake up the unified Cognitive, PC-Monitor & MGC Bridge
    try:
        from core.cognitive_bridge import get_cognitive_bridge, reset_cognitive_bridge
        bridge = get_cognitive_bridge()
        bridge.mgc.start()
        if _NO_TABS:
            bridge.start_pc_monitor()
        atexit.register(reset_cognitive_bridge)
    except Exception as bridge_err:
        print(f"[WARN] Cognitive / MGC Bridge initialization notice: {bridge_err}", file=sys.stderr)

    exit_code = 0
    try:
        exit_code = launch_dash()
    finally:
        try:
            from core.cognitive_bridge import reset_cognitive_bridge
            reset_cognitive_bridge()
        except Exception:
            pass
        if _LAUNCHER_MOD is not None:
            try:
                _LAUNCHER_MOD.shutdown_headless_services()
            except Exception:
                pass
    sys.exit(exit_code)


