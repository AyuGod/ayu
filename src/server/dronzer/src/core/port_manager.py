"""
Port Management & Clean Socket Reclamation Utilities.
Ensures ports are cleared of stale processes before server binding,
and provides clean socket release and shutdown helpers.
"""

import os
import re
import sys
import time
import socket
import logging
import subprocess
from typing import Optional

logger = logging.getLogger("dronzer_port")


def is_port_in_use(port: int, host: str = "0.0.0.0") -> bool:
    """Checks if a TCP port is currently occupied."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, port))
            return False
        except OSError:
            return True


def find_pid_using_port(port: int) -> Optional[int]:
    """Finds the process ID (PID) currently listening on the given TCP port."""
    if sys.platform == "win32":
        try:
            res = subprocess.check_output(
                "netstat -ano -p tcp", shell=True, text=True, stderr=subprocess.DEVNULL
            )
            for line in res.splitlines():
                line = line.strip()
                if not line.startswith("TCP"):
                    continue
                parts = re.split(r"\s+", line)
                if len(parts) >= 5:
                    laddr, state, pid_str = parts[1], parts[3], parts[4]
                    if laddr.endswith(f":{port}") and state.upper() == "LISTENING":
                        try:
                            return int(pid_str)
                        except ValueError:
                            pass
        except Exception as e:
            logger.debug(f"netstat PID discovery error: {e}")
    else:
        try:
            res = subprocess.check_output(
                ["lsof", "-t", "-i", f":{port}"], text=True, stderr=subprocess.DEVNULL
            )
            pids = res.strip().split()
            if pids:
                return int(pids[0])
        except Exception:
            pass

    return None


def kill_process_by_pid(pid: int, force: bool = True) -> bool:
    """Terminates a process by its PID."""
    if pid <= 0 or pid == os.getpid():
        return False
    try:
        if sys.platform == "win32":
            flag = "/F" if force else ""
            cmd = f"taskkill {flag} /PID {pid}"
            subprocess.run(cmd, shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        else:
            import signal
            sig = signal.SIGKILL if force else signal.SIGTERM
            os.kill(pid, sig)
        return True
    except Exception as e:
        logger.warning(f"Failed to terminate process PID {pid}: {e}")
        return False


def free_port(port: int, host: str = "0.0.0.0", max_wait_seconds: float = 3.0) -> bool:
    """
    Checks if a port is in use. If occupied by a stale process, automatically
    identifies the PID, terminates it, and waits until the port is cleared.
    """
    if not is_port_in_use(port, host):
        return True

    pid = find_pid_using_port(port)
    current_pid = os.getpid()

    if pid and pid != current_pid:
        print(f"⚠️ Port {port} is occupied by process (PID: {pid}). Terminating process to release port...")
        kill_process_by_pid(pid, force=True)
    else:
        print(f"⚠️ Port {port} appears busy. Waiting for socket release...")

    start_time = time.time()
    while time.time() - start_time < max_wait_seconds:
        time.sleep(0.25)
        if not is_port_in_use(port, host):
            print(f"✅ Port {port} successfully cleared and available.")
            return True

    cleared = not is_port_in_use(port, host)
    if cleared:
        print(f"✅ Port {port} successfully cleared and available.")
    else:
        print(f"❌ Warning: Port {port} could not be cleared within timeout.")
    return cleared

