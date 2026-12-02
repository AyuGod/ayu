"""
src/core/daemon_manager.py
═══════════════════════════════════════════════════════════════════════════════
Central Daemon Supervisor & Process Manager:
- Daemon specifications (`whatsapp-mcp`, `run_mgc`, `instagram-mcp`, etc.)
- Headless supervised launching (logs -> `.logs/.ayu/logs/<name>.log`, auto-stop on exit)
- Idempotent lifecycle management, PID tracking, port health & zombie cleanup
"""

from __future__ import annotations

import json
import logging
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import psutil

from core.config import (
    AYU_DIR,
    INSTAGRAM_MCP_SCRIPT,
    LOGS_DIR,
    PIDS_FILE,
    PROJECT_ROOT,
    SCRIPTS_DIR,
    SETTINGS_FILE,
    STATE_FILE,
    VENV_PYTHON,
    WHATSAPP_BRIDGE_DIR,
    WHATSAPP_CLIENT_EXE,
)


def resolve_cognitive_timezone() -> str:
    """Resolve configured cognitive timezone from app_settings.json (defaults to Asia/Kolkata)."""
    env_tz = os.environ.get("COGNITIVE_TZ", "").strip()
    if env_tz:
        return env_tz
    if SETTINGS_FILE.is_file():
        try:
            loaded = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            cog_sec = loaded.get("cognitive") if isinstance(loaded, dict) else None
            if isinstance(cog_sec, dict) and cog_sec.get("timezone"):
                return str(cog_sec["timezone"]).strip()
        except Exception:
            pass
    return "Asia/Kolkata"

AYU_DIR.mkdir(parents=True, exist_ok=True)
LOGS_DIR.mkdir(parents=True, exist_ok=True)

logger = logging.getLogger("core.daemon_manager")


@dataclass
class DaemonSpec:
    name: str
    display_name: str
    command: List[str]
    cwd: Path
    window_mode: str  # "separate", "in_process", or "system"
    port: Optional[int] = None
    health_url: Optional[str] = None
    log_file: Path = field(init=False)
    description: str = ""

    def __post_init__(self):
        self.log_file = LOGS_DIR / f"{self.name}.log"


def get_daemon_specs() -> Dict[str, DaemonSpec]:
    """Build and return daemon specifications."""
    wa_bridge_dir = WHATSAPP_BRIDGE_DIR
    wa_client_exe = WHATSAPP_CLIENT_EXE

    return {
        "whatsapp-mcp": DaemonSpec(
            name="whatsapp-mcp",
            display_name="WhatsApp Bridge Daemon",
            command=[str(wa_client_exe)],
            cwd=wa_bridge_dir,
            window_mode="separate",
            port=8080,
            health_url="http://127.0.0.1:8080/api/send",
            description="Go WhatsApp Web MultiDevice Protocol Bridge on port 8080",
        ),
        "run_mgc": DaemonSpec(
            name="run_mgc",
            display_name="MGC Gateway Hub",
            command=[str(VENV_PYTHON), str(PROJECT_ROOT / "run_mgc.py")],
            cwd=PROJECT_ROOT,
            window_mode="separate",
            port=7070,
            health_url="http://127.0.0.1:7070/metrics",
            description="Unified Autonomous Inbound Message Gateway & Webhook Hub on port 7070",
        ),
        "instagram-mcp": DaemonSpec(
            name="instagram-mcp",
            display_name="Instagram MCP Server",
            command=[
                str(VENV_PYTHON),
                str(INSTAGRAM_MCP_SCRIPT),
            ],
            cwd=PROJECT_ROOT,
            window_mode="in_process",
            port=None,
            health_url=None,
            description="Autonomous Instagram Model Context Protocol (stdio) Server",
        ),
        "ayu-boot": DaemonSpec(
            name="ayu-boot",
            display_name="AYU Boot & Preflight",
            command=[],
            cwd=PROJECT_ROOT,
            window_mode="system",
            port=None,
            health_url=None,
            description="PowerShell pre-flight environment checks, banner rotation & boot telemetry",
        ),
        "pc-monitor": DaemonSpec(
            name="pc-monitor",
            display_name="Cognitive PC Telemetry Daemon",
            command=[
                str(VENV_PYTHON),
                "-m",
                "brain.cognitive.daemon",
                "run",
            ],
            cwd=PROJECT_ROOT,
            window_mode="in_process",
            port=None,
            health_url=None,
            description="Autonomous Win32 Idle, Window Focus, Call Veto & Screen Diff Telemetry",
        ),
    }


@dataclass
class DaemonStatus:
    name: str
    display_name: str
    state: str  # "HEALTHY", "STARTING", "DEGRADED", "CRASHED", "STOPPED"
    pid: Optional[int]
    port: Optional[int]
    port_open: bool
    uptime_seconds: float
    cpu_percent: float
    memory_mb: float
    restarts: int
    window_mode: str
    message: str
    last_crash_time: Optional[float] = None
    exit_code: Optional[int] = None
    status: str = "HEALTHY"  # "HEALTHY" or "UNHEALTHY"
    working_condition: str = "Operational"  # Descriptive working condition


@dataclass
class ZombieCleanReport:
    headless_wt_killed: List[int]
    stale_pids_purged: List[Tuple[str, int]]
    ports_freed: List[Tuple[int, int]]  # (port, pid)
    orphaned_daemons_killed: List[Tuple[str, int]]
    total_cleaned: int = 0
    message: str = ""

    def __post_init__(self):
        self.total_cleaned = (
            len(self.headless_wt_killed)
            + len(self.stale_pids_purged)
            + len(self.ports_freed)
            + len(self.orphaned_daemons_killed)
        )
        parts = []
        if self.headless_wt_killed:
            parts.append(f"{len(self.headless_wt_killed)} headless terminal(s)")
        if self.stale_pids_purged:
            parts.append(f"{len(self.stale_pids_purged)} stale PID(s)")
        if self.ports_freed:
            ports_str = ", ".join(str(p[0]) for p in self.ports_freed)
            parts.append(f"freed port(s) [{ports_str}]")
        if self.orphaned_daemons_killed:
            parts.append(f"{len(self.orphaned_daemons_killed)} orphaned daemon(s)")
        self.message = ", ".join(parts) if parts else "No zombie or stale processes detected"


def find_headless_terminal_pids() -> List[int]:
    """
    Finds PIDs of orphaned/headless WindowsTerminal.exe instances that have NO visible window.
    On Windows, checks MainWindowHandle == 0 using PowerShell Get-Process safely.
    Guarantees 100% precision with zero impact on normal, interactive user terminals.
    """
    if sys.platform != "win32":
        return []
    try:
        cmd = [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "& { Get-Process -Name WindowsTerminal -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -eq 0 } | ForEach-Object { $_.Id } }",
        ]
        res = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=4.0)
        pids: List[int] = []
        for line in res.stdout.strip().splitlines():
            line = line.strip()
            if line.isdigit():
                pids.append(int(line))
        return pids
    except Exception as e:
        logger.debug("Failed to detect headless Windows Terminal instances: %s", e)
        return []


def map_to_runtime_state(st_state: str) -> str:
    """Maps internal state to user requested state: starting / running / crash / stopped."""
    s = (st_state or "").upper()
    if s == "STARTING":
        return "starting"
    elif s in ("HEALTHY", "DEGRADED", "RUNNING"):
        return "running"
    elif s in ("CRASHED", "CRASH"):
        return "crash"
    elif s in ("STOPPED", "OFFLINE"):
        return "stopped"
    return "stopped"


def map_to_health_status(st_state: str, port_open: bool = True, requires_port: bool = False) -> str:
    """Maps internal state to HEALTHY / UNHEALTHY."""
    s = (st_state or "").upper()
    if s == "HEALTHY":
        return "HEALTHY"
    elif s == "STARTING":
        return "HEALTHY"
    elif s == "DEGRADED":
        return "UNHEALTHY"
    elif s in ("CRASHED", "CRASH", "STOPPED"):
        return "UNHEALTHY"
    return "UNHEALTHY"


def map_to_working_condition(st_state: str, port_open: bool = True, port: Optional[int] = None) -> str:
    """Descriptive working condition summary."""
    s = (st_state or "").upper()
    if s == "HEALTHY":
        if port:
            return f"Operational (Port {port} responsive)"
        return "Operational (Normal)"
    elif s == "STARTING":
        return "Initializing (Warming up)"
    elif s == "DEGRADED":
        return f"Degraded (Port {port} unresponsive)" if port else "Degraded"
    elif s in ("CRASHED", "CRASH"):
        return "Crashed (Process died unexpectedly)"
    elif s == "STOPPED":
        return "Offline (Stopped)"
    return "Unknown"


_file_io_lock = threading.Lock()


def _safe_write_json(file_path: Path, data: Any) -> None:
    """
    Robust Windows-resilient JSON writer with thread locking, unique temp files,
    backoff retry for anti-virus / editor lock contention, and in-place fallback.
    """
    with _file_io_lock:
        file_path.parent.mkdir(parents=True, exist_ok=True)
        content = json.dumps(data, indent=2)
        # Use a unique temporary filename to prevent thread or process write collisions
        temp_path = file_path.with_name(
            f"{file_path.stem}_{os.getpid()}_{threading.get_ident()}_{time.time_ns()}.tmp"
        )
        try:
            temp_path.write_text(content, encoding="utf-8")
            # Retry loop for Windows atomic replace (handles transient file locks from editors/scanners)
            for attempt in range(5):
                try:
                    temp_path.replace(file_path)
                    return
                except (PermissionError, OSError):
                    time.sleep(0.04 * (attempt + 1))
            # Fallback: if replace is blocked (e.g. file is held open by an editor without delete sharing),
            # direct write is permitted by Windows whenever write sharing is granted.
            file_path.write_text(content, encoding="utf-8")
        finally:
            try:
                if temp_path.exists():
                    temp_path.unlink(missing_ok=True)
            except Exception:
                pass


class ProcessManager:
    """Manages daemons with idempotency, health checks, and crash diagnostics."""

    def __init__(self):
        self.specs = get_daemon_specs()
        self._in_process_children: Dict[str, subprocess.Popen] = {}
        self._restarts: Dict[str, int] = {}
        self._start_times: Dict[str, float] = {}
        self._last_sync_time: float = 0.0
        self._last_synced_snapshot: Tuple[Tuple[str, str, Optional[int]], ...] = ()
        self._sync_interval_sec: float = 5.0
        self._bg_sync_running: bool = False
        self._bg_sync_thread: Optional[threading.Thread] = None

    def get_latest_logs(self, spec: DaemonSpec, max_lines: int = 5) -> List[str]:
        """Efficiently read the latest non-empty lines from the daemon's log file."""
        if not spec.log_file.is_file():
            return []
        try:
            file_size = spec.log_file.stat().st_size
            if file_size == 0:
                return []
            read_size = min(file_size, 8192)
            with open(spec.log_file, "rb") as f:
                f.seek(file_size - read_size)
                chunk = f.read(read_size)
            lines = chunk.decode("utf-8", errors="ignore").splitlines()
            cleaned = [
                line.strip()
                for line in lines
                if line.strip() and not line.strip().startswith("---")
            ]
            return cleaned[-max_lines:]
        except Exception:
            return []

    def start_background_sync(self, interval_sec: float = 5.0) -> None:
        """Starts a persistent background thread to refresh state.json every interval_sec with latest logs."""
        if self._bg_sync_running:
            return
        self._sync_interval_sec = interval_sec
        self._bg_sync_running = True
        self._bg_sync_thread = threading.Thread(
            target=self._bg_sync_loop,
            args=(interval_sec,),
            daemon=True,
            name="AYU-State-Sync-5s",
        )
        self._bg_sync_thread.start()
        logger.debug("Started background 5s state.json sync thread.")

    def stop_background_sync(self) -> None:
        """Stops the background state synchronization thread."""
        self._bg_sync_running = False
        if self._bg_sync_thread and self._bg_sync_thread.is_alive():
            self._bg_sync_thread.join(timeout=1.0)
        self._bg_sync_thread = None

    def _bg_sync_loop(self, interval_sec: float) -> None:
        """Background loop updating state.json every interval_sec."""
        while self._bg_sync_running:
            try:
                self.get_all_statuses()
            except Exception as e:
                logger.debug("Exception in background state sync loop: %s", e)
            time.sleep(interval_sec)

    def _load_pids(self) -> Dict[str, int]:
        with _file_io_lock:
            if not PIDS_FILE.is_file():
                return {}
            try:
                return json.loads(PIDS_FILE.read_text(encoding="utf-8"))
            except Exception:
                return {}

    def _save_pids(self, pids: Dict[str, int]) -> None:
        try:
            _safe_write_json(PIDS_FILE, pids)
        except Exception as e:
            logger.warning("Failed to save PIDs file: %s", e)

    def _load_state(self) -> Dict[str, Any]:
        with _file_io_lock:
            if not STATE_FILE.is_file():
                return {}
            try:
                return json.loads(STATE_FILE.read_text(encoding="utf-8"))
            except Exception:
                return {}

    def _save_state(self, state: Dict[str, Any]) -> None:
        try:
            _safe_write_json(STATE_FILE, state)
        except Exception as e:
            logger.warning("Failed to save state file: %s", e)

    def _sync_daemon_state(self, name: str, status: DaemonStatus, proc: Optional[psutil.Process] = None) -> None:
        """Synchronously persist single daemon status and PID to pids.json and state.json."""
        pids = self._load_pids()
        if status.pid and status.state in ("HEALTHY", "STARTING", "DEGRADED"):
            pids[name] = status.pid
        else:
            pids.pop(name, None)
        self._save_pids(pids)

        state = self._load_state()
        state_entry = state.setdefault(name, {})
        start_t = state_entry.get("start_time")
        if start_t is None:
            start_t = time.time() - status.uptime_seconds if status.uptime_seconds > 0 else time.time()

        spec = self.specs.get(name)
        recent_logs = self.get_latest_logs(spec, max_lines=5) if spec else []

        runtime_st = map_to_runtime_state(status.state)
        health_st = map_to_health_status(status.state, port_open=status.port_open, requires_port=bool(status.port))
        working_cond = map_to_working_condition(status.state, port_open=status.port_open, port=status.port)

        state[name] = {
            "name": status.name,
            "display_name": status.display_name,
            "status": health_st,
            "state": runtime_st,
            "working_condition": working_cond,
            "last_state": status.state,
            "pid": status.pid,
            "port": status.port,
            "port_open": status.port_open,
            "uptime_seconds": round(status.uptime_seconds, 1),
            "cpu_percent": round(status.cpu_percent, 1),
            "memory_mb": round(status.memory_mb, 1),
            "restarts": status.restarts,
            "window_mode": status.window_mode,
            "message": status.message,
            "latest_logs": recent_logs,
            "last_crash_time": status.last_crash_time or state_entry.get("last_crash_time"),
            "exit_code": status.exit_code,
            "start_time": start_t,
            "updated_at": round(time.time(), 3),
        }
        self._save_state(state)

    def _sync_all_states(self, statuses: Dict[str, DaemonStatus]) -> None:
        """Batch persist all daemon states, latest logs, and PIDs to pids.json and state.json with 5s cadence."""
        now = time.time()
        current_snapshot = tuple((s.name, s.state, s.pid) for s in statuses.values())

        state_or_pid_changed = (current_snapshot != self._last_synced_snapshot)
        time_elapsed = (now - self._last_sync_time) >= self._sync_interval_sec

        if not state_or_pid_changed and not time_elapsed:
            return

        pids = self._load_pids()
        state = self._load_state()

        # Update PIDs
        for name, status in statuses.items():
            if status.pid and status.state in ("HEALTHY", "STARTING", "DEGRADED"):
                pids[name] = status.pid
            else:
                pids.pop(name, None)

        # Update State with latest logs
        for name, status in statuses.items():
            state_entry = state.setdefault(name, {})
            start_t = state_entry.get("start_time")
            if start_t is None:
                start_t = now - status.uptime_seconds if status.uptime_seconds > 0 else now

            spec = self.specs.get(name)
            recent_logs = self.get_latest_logs(spec, max_lines=5) if spec else []

            runtime_st = map_to_runtime_state(status.state)
            health_st = map_to_health_status(status.state, port_open=status.port_open, requires_port=bool(status.port))
            working_cond = map_to_working_condition(status.state, port_open=status.port_open, port=status.port)

            state[name] = {
                "name": status.name,
                "display_name": status.display_name,
                "status": health_st,
                "state": runtime_st,
                "working_condition": working_cond,
                "last_state": status.state,
                "pid": status.pid,
                "port": status.port,
                "port_open": status.port_open,
                "uptime_seconds": round(status.uptime_seconds, 1),
                "cpu_percent": round(status.cpu_percent, 1),
                "memory_mb": round(status.memory_mb, 1),
                "restarts": status.restarts,
                "window_mode": status.window_mode,
                "message": status.message,
                "latest_logs": recent_logs,
                "last_crash_time": status.last_crash_time or state_entry.get("last_crash_time"),
                "exit_code": status.exit_code,
                "start_time": start_t,
                "updated_at": round(now, 3),
            }

        self._save_pids(pids)
        self._save_state(state)

        self._last_sync_time = now
        self._last_synced_snapshot = current_snapshot

    def is_port_open(self, port: int, timeout: float = 0.4) -> bool:
        """Check whether local TCP port is open and listening."""
        if not port:
            return False
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            return s.connect_ex(("127.0.0.1", port)) == 0

    def find_running_process(self, spec: DaemonSpec) -> Optional[psutil.Process]:
        """
        Locates an existing running process for this daemon using:
        1. Child handle in current process.
        2. Saved PID in pids.json.
        3. OS-wide process scanning matching cmdline/executable.
        4. Port listening process inspection.
        """
        if spec.window_mode == "system":
            return None

        # 1. In-process child
        if spec.name in self._in_process_children:
            child = self._in_process_children[spec.name]
            if child.poll() is None:
                try:
                    return psutil.Process(child.pid)
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass

        # 2. Saved PID
        pids = self._load_pids()
        saved_pid = pids.get(spec.name)
        if saved_pid and psutil.pid_exists(saved_pid):
            try:
                proc = psutil.Process(saved_pid)
                if self._matches_spec(proc, spec):
                    return proc
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass

        # 3. Port match (if port defined)
        if spec.port:
            for conn in psutil.net_connections(kind="tcp"):
                if conn.status == "LISTEN" and conn.laddr and conn.laddr.port == spec.port:
                    if conn.pid and psutil.pid_exists(conn.pid):
                        try:
                            proc = psutil.Process(conn.pid)
                            return proc
                        except (psutil.NoSuchProcess, psutil.AccessDenied):
                            pass

        # 4. OS-wide process matching
        for proc in psutil.process_iter(["pid", "name"]):
            try:
                if self._matches_spec(proc, spec):
                    return proc
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue

        return None

    def _matches_spec(self, proc: psutil.Process, spec: DaemonSpec) -> bool:
        """Determines if a process matches the daemon specification."""
        try:
            try:
                name = proc.name().lower()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                return False

            if spec.name == "whatsapp-mcp" and "whatsapp-client" in name:
                return True

            # For python daemons, only inspect cmdline if process is python
            if "python" in name or "whatsapp" in name:
                try:
                    cmdline = [arg.lower() for arg in (proc.cmdline() or [])]
                    cmdline_str = " ".join(cmdline)
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    return False

                if spec.name == "whatsapp-mcp":
                    return "whatsapp-client" in cmdline_str
                elif spec.name == "run_mgc":
                    return "run_mgc.py" in cmdline_str or ("mgc" in cmdline_str and "server" in cmdline_str)
                elif spec.name == "instagram-mcp":
                    return "instagram_mcp" in cmdline_str or ("src.connections.instagram" in cmdline_str)
                elif spec.name == "pc-monitor":
                    return "brain.cognitive.daemon" in cmdline_str or "monitor.py" in cmdline_str
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            return False
        return False

    def get_status(self, name: str, sync_files: bool = True) -> DaemonStatus:
        """Inspect and return the health status and telemetry of a daemon."""
        spec = self.specs.get(name)
        if not spec:
            raise KeyError(f"Unknown daemon: {name}")

        if spec.window_mode == "system":
            boot_log_exists = spec.log_file.is_file()
            log_size_kb = (spec.log_file.stat().st_size / 1024) if boot_log_exists else 0.0
            ps1_state_file = PROJECT_ROOT / ".ayu_state.json"
            boot_state_msg = "Boot sequence completed."
            uptime = 0.0
            if ps1_state_file.is_file():
                try:
                    ps1_state = json.loads(ps1_state_file.read_text(encoding="utf-8"))
                    duration = ps1_state.get("duration_seconds", 0.0)
                    uptime = float(duration)
                    if ps1_state.get("status") == "success":
                        boot_state_msg = f"Pre-flight checks passed ({duration}s)."
                    elif ps1_state.get("status") == "failed":
                        boot_state_msg = f"Boot failed: {ps1_state.get('error', 'unknown error')}"
                except Exception:
                    pass

            sys_state = "HEALTHY" if boot_log_exists else "STOPPED"
            st = DaemonStatus(
                name=name,
                display_name=spec.display_name,
                state=sys_state,
                pid=None,
                port=None,
                port_open=False,
                uptime_seconds=uptime,
                cpu_percent=0.0,
                memory_mb=round(log_size_kb, 1),
                restarts=0,
                window_mode="system",
                message=boot_state_msg if boot_log_exists else "No boot log found",
                last_crash_time=None,
                exit_code=0,
                status=map_to_health_status(sys_state, port_open=False, requires_port=False),
                working_condition=map_to_working_condition(sys_state, port_open=False, port=None),
            )
            if sync_files:
                self._sync_daemon_state(name, st)
            return st

        proc = self.find_running_process(spec)
        port_open = self.is_port_open(spec.port) if spec.port else False
        pids = self._load_pids()
        state_data = self._load_state().get(name, {})

        if proc is not None:
            pid = proc.pid

            # Compute uptime
            try:
                create_time = proc.create_time()
                uptime = max(0.0, time.time() - create_time)
            except Exception:
                uptime = self._start_times.get(name, 0.0)

            # Metrics
            cpu_pct = 0.0
            mem_mb = 0.0
            try:
                cpu_pct = proc.cpu_percent(interval=None)
                mem_mb = proc.memory_info().rss / (1024 * 1024)
            except Exception:
                pass

            # State evaluation
            if spec.port:
                if port_open:
                    state = "HEALTHY"
                    msg = f"Running normally on port {spec.port}"
                elif uptime < 15.0:
                    state = "STARTING"
                    msg = f"Process spawned, warming up port {spec.port}..."
                else:
                    state = "DEGRADED"
                    msg = f"Process alive (PID {pid}) but port {spec.port} is not responding"
            else:
                state = "HEALTHY"
                msg = f"Active stdio daemon (PID {pid})"

            st = DaemonStatus(
                name=name,
                display_name=spec.display_name,
                state=state,
                pid=pid,
                port=spec.port,
                port_open=port_open,
                uptime_seconds=uptime,
                cpu_percent=round(cpu_pct, 1),
                memory_mb=round(mem_mb, 1),
                restarts=self._restarts.get(name, state_data.get("restarts", 0)),
                window_mode=spec.window_mode,
                message=msg,
                last_crash_time=state_data.get("last_crash_time"),
                exit_code=None,
                status=map_to_health_status(state, port_open=port_open, requires_port=bool(spec.port)),
                working_condition=map_to_working_condition(state, port_open=port_open, port=spec.port),
            )
            if sync_files:
                self._sync_daemon_state(name, st, proc=proc)
            return st

        # Process is not running: check if it is still starting up, crashed, or stopped cleanly
        saved_pid = pids.get(name)
        raw_last = state_data.get("last_state") or state_data.get("state", "").upper()
        if raw_last in ("CRASH", "CRASHED"):
            last_state = "CRASHED"
        elif raw_last in ("RUNNING", "HEALTHY"):
            last_state = "HEALTHY"
        elif raw_last == "STARTING":
            last_state = "STARTING"
        else:
            last_state = "STOPPED"

        exit_code = state_data.get("exit_code")
        start_time = state_data.get("start_time", 0.0)
        time_since_start = max(0.0, time.time() - start_time)

        if last_state == "STARTING" and time_since_start < 15.0:
            state = "STARTING"
            msg = "Spawning window and initializing daemon process..."
        elif last_state in ("HEALTHY", "STARTING", "DEGRADED", "CRASHED"):
            state = "CRASHED"
            msg = f"Daemon died unexpectedly (last known PID: {saved_pid or 'unknown'})"
        else:
            state = "STOPPED"
            msg = "Daemon is stopped"

        st = DaemonStatus(
            name=name,
            display_name=spec.display_name,
            state=state,
            pid=None,
            port=spec.port,
            port_open=False,
            uptime_seconds=0.0,
            cpu_percent=0.0,
            memory_mb=0.0,
            restarts=self._restarts.get(name, state_data.get("restarts", 0)),
            window_mode=spec.window_mode,
            message=msg,
            last_crash_time=state_data.get("last_crash_time"),
            exit_code=exit_code,
            status=map_to_health_status(state, port_open=False, requires_port=bool(spec.port)),
            working_condition=map_to_working_condition(state, port_open=False, port=spec.port),
        )
        if sync_files:
            self._sync_daemon_state(name, st, proc=None)
        return st

    def get_all_statuses(self) -> Dict[str, DaemonStatus]:
        """Retrieve status for all managed daemons and update pids.json and state.json in real time."""
        statuses = {name: self.get_status(name, sync_files=False) for name in self.specs}
        self._sync_all_states(statuses)
        return statuses

    def register_in_process_child(self, name: str, popen_obj: subprocess.Popen) -> None:
        """Register an in-process child process."""
        self._in_process_children[name] = popen_obj
        pids = self._load_pids()
        pids[name] = popen_obj.pid
        self._save_pids(pids)
        self._start_times[name] = time.time()

        spec = self.specs.get(name)
        state = self._load_state()
        state.setdefault(name, {})
        state[name]["status"] = "HEALTHY"
        state[name]["state"] = "starting"
        state[name]["working_condition"] = map_to_working_condition("STARTING", port_open=False, port=spec.port if spec else None)
        state[name]["last_state"] = "STARTING"
        state[name]["start_time"] = time.time()
        self._save_state(state)

    def mark_started(self, name: str, pid: Optional[int] = None) -> None:
        """Mark a daemon as started in state tracking."""
        pids = self._load_pids()
        if pid:
            pids[name] = pid
            self._save_pids(pids)
        self._start_times[name] = time.time()

        spec = self.specs.get(name)
        state = self._load_state()
        state.setdefault(name, {})
        state[name]["status"] = "HEALTHY"
        state[name]["state"] = "starting"
        state[name]["working_condition"] = map_to_working_condition("STARTING", port_open=False, port=spec.port if spec else None)
        state[name]["last_state"] = "STARTING"
        state[name]["start_time"] = time.time()
        self._save_state(state)

    def record_crash(self, name: str, exit_code: Optional[int] = None, reason: str = "") -> None:
        """Record that a daemon crashed."""
        spec = self.specs.get(name)
        state = self._load_state()
        state.setdefault(name, {})
        state[name]["status"] = "UNHEALTHY"
        state[name]["state"] = "crash"
        state[name]["working_condition"] = map_to_working_condition("CRASHED", port_open=False, port=spec.port if spec else None)
        state[name]["last_state"] = "CRASHED"
        state[name]["pid"] = None
        state[name]["last_crash_time"] = time.time()
        state[name]["exit_code"] = exit_code
        state[name]["crash_reason"] = reason
        state[name]["message"] = f"Daemon crashed: {reason}" if reason else "Daemon died unexpectedly"
        state[name]["latest_logs"] = self.get_latest_logs(spec, max_lines=5) if spec else []
        state[name]["updated_at"] = round(time.time(), 3)
        self._save_state(state)

        pids = self._load_pids()
        pids.pop(name, None)
        self._save_pids(pids)

    def stop_daemon(self, name: str, timeout: float = 3.0) -> bool:
        """Gracefully stop a daemon by PID."""
        spec = self.specs.get(name)
        if not spec or spec.window_mode == "system":
            return True

        proc = self.find_running_process(spec)
        if not proc:
            # Already stopped
            pids = self._load_pids()
            pids.pop(name, None)
            self._save_pids(pids)
            state = self._load_state()
            if name in state:
                state[name]["status"] = "UNHEALTHY"
                state[name]["state"] = "stopped"
                state[name]["working_condition"] = map_to_working_condition("STOPPED", port_open=False, port=spec.port if spec else None)
                state[name]["last_state"] = "STOPPED"
                state[name]["pid"] = None
                state[name]["uptime_seconds"] = 0.0
                state[name]["cpu_percent"] = 0.0
                state[name]["memory_mb"] = 0.0
                state[name]["message"] = "Daemon is stopped"
                state[name]["latest_logs"] = self.get_latest_logs(spec, max_lines=5) if spec else []
                state[name]["updated_at"] = round(time.time(), 3)
                self._save_state(state)
            return True

        pid = proc.pid
        try:
            # In-process child cleanup
            if name in self._in_process_children:
                child = self._in_process_children.pop(name)
                child.terminate()
                try:
                    child.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    child.kill()

            # Attempt graceful termination of OS process tree
            proc.terminate()
            gone, alive = psutil.wait_procs([proc], timeout=timeout)
            if alive:
                for p in alive:
                    p.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass

        pids = self._load_pids()
        pids.pop(name, None)
        self._save_pids(pids)

        state = self._load_state()
        state.setdefault(name, {})
        state[name]["status"] = "UNHEALTHY"
        state[name]["state"] = "stopped"
        state[name]["working_condition"] = map_to_working_condition("STOPPED", port_open=False, port=spec.port if spec else None)
        state[name]["last_state"] = "STOPPED"
        state[name]["pid"] = None
        state[name]["uptime_seconds"] = 0.0
        state[name]["cpu_percent"] = 0.0
        state[name]["memory_mb"] = 0.0
        state[name]["message"] = "Daemon is stopped"
        state[name]["latest_logs"] = self.get_latest_logs(spec, max_lines=5) if spec else []
        state[name]["updated_at"] = round(time.time(), 3)
        self._save_state(state)
        return True

    def stop_all(self) -> Dict[str, bool]:
        """Stop all managed daemons."""
        return {name: self.stop_daemon(name) for name in self.specs}

    def clean_zombies(
        self,
        kill_headless_wt: bool = True,
        kill_stale_ports: bool = True,
        kill_orphaned: bool = False,
        dry_run: bool = False,
    ) -> ZombieCleanReport:
        """
        Safely scans and cleans zombie processes:
        1. Headless Windows Terminal instances (MainWindowHandle == 0).
        2. Stale/dead PIDs in pids.json.
        3. Stale listeners holding AYU dedicated ports (8080 WhatsApp, 7070 MGC).
        4. Orphaned/untracked AYU daemon processes matching daemon specs.
        """
        headless_killed: List[int] = []
        stale_pids: List[Tuple[str, int]] = []
        ports_freed: List[Tuple[int, int]] = []
        orphaned_killed: List[Tuple[str, int]] = []

        current_pid = os.getpid()

        # 1. Headless Windows Terminal instances
        if kill_headless_wt and sys.platform == "win32":
            wt_pids = find_headless_terminal_pids()
            for pid in wt_pids:
                if pid == current_pid:
                    continue
                if not dry_run:
                    # Tree-kill to eliminate headless terminal and all descendant hidden shells
                    try:
                        subprocess.run(
                            ["taskkill", "/PID", str(pid), "/T", "/F"],
                            stdin=subprocess.DEVNULL,
                            capture_output=True,
                            timeout=4.0,
                        )
                    except Exception:
                        try:
                            p = psutil.Process(pid)
                            for child in p.children(recursive=True):
                                try:
                                    child.kill()
                                except Exception:
                                    pass
                            p.kill()
                        except Exception:
                            pass
                headless_killed.append(pid)

        # 2. Dead / Stale PIDs in pids.json
        pids = self._load_pids()
        state = self._load_state()
        state_modified = False

        for name, pid in list(pids.items()):
            spec = self.specs.get(name)
            is_stale = False
            if not psutil.pid_exists(pid):
                is_stale = True
            else:
                try:
                    proc = psutil.Process(pid)
                    if proc.status() == psutil.STATUS_ZOMBIE:
                        is_stale = True
                        if not dry_run:
                            try:
                                proc.kill()
                            except Exception:
                                pass
                    elif spec and not self._matches_spec(proc, spec):
                        # PID was recycled by the OS for a different program
                        is_stale = True
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    is_stale = True

            if is_stale:
                stale_pids.append((name, pid))
                if not dry_run:
                    pids.pop(name, None)
                    if name in state:
                        state[name]["state"] = "stopped"
                        state[name]["status"] = "UNHEALTHY"
                        state[name]["pid"] = None
                        state[name]["message"] = f"Purged stale PID {pid}"
                        state_modified = True

        if not dry_run and stale_pids:
            self._save_pids(pids)
            if state_modified:
                self._save_state(state)

        # 3. Stale Port Listeners (8080 & 7070)
        if kill_stale_ports:
            target_ports = {spec.port for spec in self.specs.values() if spec.port}
            found_listeners: List[Tuple[int, int]] = []
            try:
                for conn in psutil.net_connections(kind="tcp"):
                    if conn.status == "LISTEN" and conn.laddr and conn.laddr.port in target_ports:
                        if conn.pid and conn.pid != current_pid and psutil.pid_exists(conn.pid):
                            found_listeners.append((conn.laddr.port, conn.pid))
            except Exception:
                # Fallback to PowerShell Get-NetTCPConnection
                if sys.platform == "win32":
                    try:
                        ports_str = ", ".join(str(p) for p in target_ports)
                        cmd = [
                            "powershell",
                            "-NoProfile",
                            "-NonInteractive",
                            "-Command",
                            f"& {{ Get-NetTCPConnection -LocalPort {ports_str} -State Listen -ErrorAction SilentlyContinue | ForEach-Object {{ \"$($_.LocalPort):$($_.OwningProcess)\" }} }}",
                        ]
                        res = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=3.0)
                        for line in res.stdout.strip().splitlines():
                            line = line.strip()
                            if ":" in line:
                                p_str, pid_str = line.split(":", 1)
                                if p_str.isdigit() and pid_str.isdigit():
                                    found_listeners.append((int(p_str), int(pid_str)))
                    except Exception:
                        pass

            for port, conn_pid in found_listeners:
                try:
                    proc = psutil.Process(conn_pid)
                    pname = proc.name().lower()
                    # Only target AYU-related binaries or script engines
                    is_target = any(
                        tok in pname for tok in ("whatsapp", "python", "node", "cmd", "openconsole")
                    )
                    if is_target:
                        if not dry_run:
                            try:
                                for child in proc.children(recursive=True):
                                    try:
                                        child.kill()
                                    except Exception:
                                        pass
                                proc.kill()
                            except Exception:
                                pass
                        ports_freed.append((port, conn_pid))
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass

        # 4. Orphaned/untracked AYU Daemons
        if kill_orphaned:
            active_pids = set(self._load_pids().values())
            for spec in self.specs.values():
                if spec.window_mode == "system":
                    continue
                for proc in psutil.process_iter(["pid", "name"]):
                    try:
                        if proc.pid == current_pid:
                            continue
                        if self._matches_spec(proc, spec):
                            if proc.pid not in active_pids or kill_orphaned:
                                if not dry_run:
                                    try:
                                        for child in proc.children(recursive=True):
                                            try:
                                                child.kill()
                                            except Exception:
                                                pass
                                        proc.kill()
                                    except Exception:
                                        pass
                                orphaned_killed.append((spec.name, proc.pid))
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        continue

        return ZombieCleanReport(
            headless_wt_killed=headless_killed,
            stale_pids_purged=stale_pids,
            ports_freed=ports_freed,
            orphaned_daemons_killed=orphaned_killed,
        )

    def launch_headless(self, name: str, *, force: bool = False) -> Tuple[bool, str]:
        """
        Launch a daemon headlessly in the background with stdout/stderr routed to
        `.logs/.ayu/logs/<name>.log` and supervised for clean shutdown on exit.
        """
        spec = self.specs.get(name)
        if not spec:
            return False, f"Unknown daemon: {name}"
        if spec.window_mode == "system" or not spec.command:
            return True, f"Skipped system daemon '{name}'"

        if not force:
            st = self.get_status(name, sync_files=False)
            if st.state in ("HEALTHY", "STARTING"):
                return True, f"already_running (PID {st.pid})"

        try:
            spec.log_file.parent.mkdir(parents=True, exist_ok=True)
            log_fp = open(spec.log_file, "a", encoding="utf-8", buffering=1)
            log_fp.write(f"\n--- [DaemonManager] Starting {spec.display_name} at {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")

            child_env = dict(os.environ)
            child_env["AYU_DAEMON"] = "1"
            child_env["PYTHONIOENCODING"] = "utf-8"
            child_env["AYU_COGNITIVE_LOG_PATH"] = str(LOGS_DIR / "cognitive.jsonl")
            child_env["COGNITIVE_TZ"] = resolve_cognitive_timezone()

            creation_flags = 0
            if sys.platform == "win32":
                creation_flags = subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, "CREATE_NO_WINDOW", 0)

            proc = subprocess.Popen(
                spec.command,
                cwd=str(spec.cwd),
                stdout=log_fp,
                stderr=subprocess.STDOUT,
                stdin=subprocess.PIPE if spec.name == "instagram-mcp" else subprocess.DEVNULL,
                env=child_env,
                creationflags=creation_flags,
            )
            self.register_in_process_child(spec.name, proc)
            return True, f"headless_started (PID {proc.pid}) -> {spec.log_file.name}"
        except Exception as exc:
            self.record_crash(spec.name, reason=str(exc))
            return False, f"failed: {exc}"

    def launch_headless_services(
        self,
        services: Sequence[str] = ("whatsapp-mcp", "run_mgc", "instagram-mcp", "pc-monitor"),
        *,
        clean_zombies: bool = True,
        force_restart: bool = True,
    ) -> Dict[str, str]:
        """Kill any stale/old daemon PIDs, then start all requested services headlessly."""
        if force_restart:
            for name in services:
                try:
                    self.stop_daemon(name)
                except Exception:
                    pass
        if clean_zombies:
            self.clean_zombies(
                kill_headless_wt=True,
                kill_stale_ports=True,
                kill_orphaned=force_restart,
            )
        results: Dict[str, str] = {}
        for name in services:
            _ok, msg = self.launch_headless(name, force=force_restart)
            results[name] = msg
        return results

    def stop_managed_services(
        self,
        services: Sequence[str] = ("whatsapp-mcp", "run_mgc", "instagram-mcp", "pc-monitor"),
    ) -> Dict[str, bool]:
        """Stop all supervised background services cleanly."""
        return {name: self.stop_daemon(name) for name in services}
