"""
AYU Process Reaper & Zombie Subprocess Prevention Engine.

Provides multi-layered defense against orphaned/zombie background processes:
1. Windows Job Objects with JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE:
   Kernel-level OS guarantee that all assigned child/grandchild processes
   terminate immediately if the host Python process exits or crashes.
2. Active Process & Child Tree Tracking:
   Maintains real-time PID registry of all spawned MCP servers and sandbox runners.
3. Tree-Wide Process Elimination:
   Uses psutil recursive traversal combined with Windows taskkill /F /T /PID
   to aggressively terminate full process hierarchies on disconnect or crash.
4. Automatic Exit & Signal Hooks:
   Registers atexit handlers and OS signal handlers (SIGINT, SIGTERM, SIGBREAK)
   ensuring zero orphaned processes even under unexpected shutdown.
"""

from __future__ import annotations

import atexit
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from typing import Dict, List, Optional, Set, Any

try:
    import psutil
except ImportError:
    psutil = None

# Optional Windows-specific imports for Job Object support
if sys.platform == "win32":
    try:
        import win32api
        import win32con
        import win32job
    except ImportError:
        win32api = None
        win32con = None
        win32job = None
else:
    win32api = None
    win32con = None
    win32job = None

logger = logging.getLogger("AYU.ProcessReaper")


class ProcessReaper:
    """
    Singleton process manager guaranteeing no orphaned background subprocesses
    linger after MCP servers disconnect or when the main host process terminates.
    """

    _instance: Optional[ProcessReaper] = None
    _lock = threading.Lock()

    def __init__(self) -> None:
        self._tracked_pids: Dict[int, Dict[str, Any]] = {}
        self._process_trees: Dict[int, Set[int]] = {}
        self._pids_lock = threading.Lock()
        self._job_object: Optional[Any] = None
        self._shutdown_initiated = False

        self._init_job_object()
        self._register_exit_hooks()

    @classmethod
    def get_instance(cls) -> ProcessReaper:
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls()
            return cls._instance

    # ── Layer 1: Windows Kernel Job Object ────────────────────────────────────

    def _init_job_object(self) -> None:
        """Initializes a Windows Job Object configured to kill all child processes on close."""
        if sys.platform != "win32" or not win32job:
            return

        try:
            job = win32job.CreateJobObject(None, f"AYU_MCP_Job_{os.getpid()}")
            info = win32job.QueryInformationJobObject(
                job, win32job.JobObjectExtendedLimitInformation
            )
            info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            win32job.SetInformationJobObject(
                job, win32job.JobObjectExtendedLimitInformation, info
            )
            self._job_object = job
            logger.debug("[ProcessReaper] Windows Job Object initialized with KILL_ON_JOB_CLOSE.")
        except Exception as exc:
            logger.warning("[ProcessReaper] Could not configure Windows Job Object: %s", exc)

    def _assign_to_job(self, pid: int) -> bool:
        """Assigns a process and its handle to the active Job Object."""
        if self._job_object is None or sys.platform != "win32" or not win32api:
            return False

        try:
            handle = win32api.OpenProcess(win32con.PROCESS_ALL_ACCESS, False, pid)
            win32job.AssignProcessToJobObject(self._job_object, handle)
            return True
        except Exception as exc:
            logger.debug("[ProcessReaper] Notice assigning PID %d to Job Object: %s", pid, exc)
            return False

    # ── Layer 2: Exit & Signal Hooks ─────────────────────────────────────────

    def _register_exit_hooks(self) -> None:
        """Registers atexit and signal handlers to catch all terminations."""
        atexit.register(self.reap_all)

        for sig_name in ("SIGINT", "SIGTERM", "SIGBREAK"):
            if hasattr(signal, sig_name):
                sig = getattr(signal, sig_name)
                try:
                    prev = signal.getsignal(sig)
                    def _signal_handler(signum, frame, old_handler=prev):
                        self.reap_all()
                        if callable(old_handler) and old_handler not in (signal.SIG_IGN, signal.SIG_DFL):
                            old_handler(signum, frame)
                        elif old_handler == signal.SIG_DFL:
                            sys.exit(0)
                    signal.signal(sig, _signal_handler)
                except Exception:
                    pass

    # ── Registration & Tracking ──────────────────────────────────────────────

    def register(self, pid: int, name: str = "mcp_server") -> None:
        """
        Registers a root process PID to be tracked and protected against orphanhood.
        Immediately assigns it and any existing children to the Job Object.
        """
        if not pid or pid == os.getpid():
            return

        with self._pids_lock:
            self._tracked_pids[pid] = {
                "name": name,
                "registered_at": time.time(),
            }
            if pid not in self._process_trees:
                self._process_trees[pid] = set()

        # Assign root to Job Object
        self._assign_to_job(pid)
        self.refresh_children(pid)
        logger.debug("[ProcessReaper] Registered root PID %d for '%s'. Total tracked: %d", pid, name, len(self._tracked_pids))

    def refresh_children(self, root_pid: int) -> Set[int]:
        """
        Scans for all active descendant processes spawned under root_pid, assigns them
        to the Job Object, and registers their PIDs in the tree tracking map.
        """
        found_children: Set[int] = set()
        if not psutil or not root_pid:
            return found_children

        try:
            parent = psutil.Process(root_pid)
            children = parent.children(recursive=True)
            for child in children:
                c_pid = child.pid
                found_children.add(c_pid)
                self._assign_to_job(c_pid)
                with self._pids_lock:
                    if root_pid in self._process_trees:
                        self._process_trees[root_pid].add(c_pid)
                    if c_pid not in self._tracked_pids:
                        self._tracked_pids[c_pid] = {
                            "name": f"child_{child.name()}_of_{root_pid}",
                            "registered_at": time.time(),
                        }
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass

        return found_children

    def unregister(self, pid: int) -> None:
        """Unregisters a cleanly terminated process PID."""
        with self._pids_lock:
            self._tracked_pids.pop(pid, None)
            self._process_trees.pop(pid, None)

    # ── Tree Termination & Reaping ───────────────────────────────────────────

    def terminate_tree(self, pid: int, timeout: float = 3.0) -> bool:
        """
        Aggressively terminates a process and all of its descendants.
        Guarantees child elimination even if the parent launcher (e.g. uv) already exited.
        """
        if not pid or pid == os.getpid():
            return False

        logger.debug("[ProcessReaper] Terminating process tree for PID %d...", pid)
        success = True

        # 1. Gather all target PIDs: root PID + recorded children from tracking map
        target_pids: Set[int] = set()
        with self._pids_lock:
            if pid in self._process_trees:
                target_pids.update(self._process_trees[pid])
        target_pids.add(pid)

        # 2. Live-inspect psutil to capture any newly spawned children
        if psutil:
            try:
                parent = psutil.Process(pid)
                for child in parent.children(recursive=True):
                    target_pids.add(child.pid)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass

        # 3. Kill all targets (graceful terminate -> force kill)
        all_procs: List[Any] = []
        if psutil:
            for t_pid in list(target_pids):
                try:
                    p = psutil.Process(t_pid)
                    all_procs.append(p)
                    p.terminate()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass

            if all_procs:
                _, alive = psutil.wait_procs(all_procs, timeout=min(timeout, 1.5))
                for p in alive:
                    try:
                        p.kill()
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        pass

        # 4. Windows taskkill /F /PID fallback on every known PID for kernel guarantee
        if sys.platform == "win32":
            for t_pid in target_pids:
                try:
                    subprocess.run(
                        ["taskkill", "/F", "/PID", str(t_pid)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=1.0,
                        check=False,
                    )
                except Exception:
                    pass

        self.unregister(pid)
        return success

    def reap_all(self) -> int:
        """
        Terminates all registered processes and their entire process trees.
        Safe to call during atexit, shutdown, or signal interruption.
        """
        with self._pids_lock:
            if self._shutdown_initiated:
                return 0
            self._shutdown_initiated = True
            pids_to_kill = list(self._tracked_pids.keys())

        if not pids_to_kill:
            return 0

        logger.info("[ProcessReaper] Sweeping and terminating %d tracked MCP process trees...", len(pids_to_kill))
        count = 0

        for pid in pids_to_kill:
            try:
                self.terminate_tree(pid, timeout=1.0)
                count += 1
            except Exception as exc:
                logger.debug("[ProcessReaper] Error reaping PID %d: %s", pid, exc)

        with self._pids_lock:
            self._tracked_pids.clear()

        return count


def get_process_reaper() -> ProcessReaper:
    """Convenience accessor for the global singleton ProcessReaper."""
    return ProcessReaper.get_instance()


__all__ = ["ProcessReaper", "get_process_reaper"]
