"""
A.Y.U. Cognitive Engine — Autonomous PC Hardware & OS Telemetry Daemon
══════════════════════════════════════════════════════════════════════
Continuous, ultra-low-overhead PC environment watcher:
  1. Win32 Input Idle Monitor: Detects micro-pauses (2-10s) vs active work vs away.
  2. Active Task & Window Focus: Tracks context switches between Dev, Chat, and Browsers.
  3. Visual Task Breakpoint Detection: Perceptual pHash downsampled screen diffs.
  4. Real-time Meeting & Call Vetoes: Protects focus during Zoom, Teams, Discord, Meets.
  5. Presentation & Fullscreen Guards: Detects screen-sharing and DND state.
  6. Shared Memory Lockless Seqlock: Keeps SharedHwState updated at sub-millisecond speeds.
  7. Cognitive Event Spine & Watcher Integration: Streams live events to .ayu/logs/cognitive.jsonl.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from typing import Any

import psutil

from brain.cognitive.arbitration.timing import SharedHwState
from brain.cognitive.core.config import get_cognitive_config
from brain.cognitive.sensory.bus import EventSpine, SensorEvent, get_event_spine
from brain.cognitive.sensory.screen_diff import PerceptualScreenDiffDetector
from brain.cognitive.watcher import CognitiveWatcher, get_cognitive_watcher

from .win32_sensors import (
    detect_active_calls,
    detect_password_focus,
    ensure_default_desktop,
    get_foreground_window_info,
    get_idle_seconds,
    get_user_notification_state,
)

logger = logging.getLogger("AYU.Cognitive.PCDaemon")


def _resolve_shm_name() -> str:
    return get_cognitive_config().shm_name


def get_shared_hw_state(create: bool = False, shm_name: str | None = None) -> tuple[SharedHwState, Any | None]:
    """
    Returns an atomic SharedHwState backed by multiprocessing.shared_memory.
    Safely falls back to local bytearray if shared memory is unavailable.
    """
    target_shm = shm_name or _resolve_shm_name()
    try:
        from multiprocessing import shared_memory
        if create:
            try:
                shm = shared_memory.SharedMemory(name=target_shm, create=True, size=64)
            except FileExistsError:
                shm = shared_memory.SharedMemory(name=target_shm, create=False, size=64)
        else:
            shm = shared_memory.SharedMemory(name=target_shm, create=False, size=64)
        return SharedHwState(buf=shm.buf), shm
    except Exception as e:
        logger.debug("[PCDaemon] SharedMemory fallback to in-process memory: %s", e)
        return SharedHwState(), None


def _sync_pc_monitor_file_state(is_running: bool, fg: dict[str, Any] | None = None) -> None:
    """Optionally syncs PC monitor PID and state when host configured state_sync_file / pids_sync_file."""
    try:
        cfg = get_cognitive_config()
        PIDS_FILE = cfg.pids_sync_file
        STATE_FILE = cfg.state_sync_file
        if PIDS_FILE is None and STATE_FILE is None:
            return
        my_pid = os.getpid()

        if PIDS_FILE is not None:
            pids = {}
            if PIDS_FILE.is_file():
                try:
                    pids = json.loads(PIDS_FILE.read_text(encoding="utf-8"))
                except Exception:
                    pids = {}
            if is_running:
                pids["pc-monitor"] = my_pid
            else:
                pids.pop("pc-monitor", None)
            PIDS_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp_pids = PIDS_FILE.with_suffix(".tmp")
            tmp_pids.write_text(json.dumps(pids, indent=2), encoding="utf-8")
            tmp_pids.replace(PIDS_FILE)

        if STATE_FILE is None:
            return
        state = {}
        if STATE_FILE.is_file():
            try:
                state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            except Exception:
                state = {}

        if is_running:
            proc = psutil.Process(my_pid)
            mem_mb = round(proc.memory_info().rss / (1024 * 1024), 1)
            create_t = proc.create_time()
            uptime = max(0.0, time.time() - create_t)
            extra_msg = f" | Active: {fg['process_name']}" if fg and fg.get("process_name") else ""

            latest_lines = []
            log_p = STATE_FILE.parent / "logs" / "pc-monitor.log"
            if log_p.is_file():
                try:
                    fsize = log_p.stat().st_size
                    rsize = min(fsize, 8192)
                    with open(log_p, "rb") as lf:
                        lf.seek(fsize - rsize)
                        chunk = lf.read(rsize)
                    l_cleaned = [
                        l.strip()
                        for l in chunk.decode("utf-8", errors="ignore").splitlines()
                        if l.strip() and not l.strip().startswith("---")
                    ]
                    latest_lines = l_cleaned[-5:]
                except Exception:
                    latest_lines = []

            state["pc-monitor"] = {
                "name": "pc-monitor",
                "display_name": "Cognitive PC Telemetry Daemon",
                "status": "HEALTHY",
                "state": "running",
                "working_condition": f"Operational (Active: {fg['process_name']})" if fg and fg.get("process_name") else "Operational (Active)",
                "last_state": "HEALTHY",
                "pid": my_pid,
                "port": None,
                "port_open": False,
                "uptime_seconds": round(uptime, 1),
                "cpu_percent": round(proc.cpu_percent(interval=None), 1),
                "memory_mb": mem_mb,
                "restarts": 0,
                "window_mode": "in_process",
                "message": f"Active stdio daemon (PID {my_pid}){extra_msg}",
                "latest_logs": latest_lines,
                "start_time": create_t,
                "updated_at": round(time.time(), 3),
            }
        else:
            if "pc-monitor" in state:
                state["pc-monitor"]["status"] = "UNHEALTHY"
                state["pc-monitor"]["state"] = "stopped"
                state["pc-monitor"]["working_condition"] = "Offline (Stopped)"
                state["pc-monitor"]["last_state"] = "STOPPED"
                state["pc-monitor"]["pid"] = None
                state["pc-monitor"]["uptime_seconds"] = 0.0
                state["pc-monitor"]["cpu_percent"] = 0.0
                state["pc-monitor"]["memory_mb"] = 0.0
                state["pc-monitor"]["message"] = "Daemon is stopped"
                state["pc-monitor"]["updated_at"] = round(time.time(), 3)

        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp_state = STATE_FILE.with_suffix(".tmp")
        tmp_state.write_text(json.dumps(state, indent=2), encoding="utf-8")
        tmp_state.replace(STATE_FILE)
    except Exception:
        pass


class PCMonitorDaemon:
    """
    Autonomous PC telemetry daemon collecting live desktop state and streaming it
    into the A.Y.U. Cognitive Engine and .ayu/logs/cognitive.jsonl.
    """

    def __init__(
        self,
        poll_interval_sec: float | None = None,
        screen_diff_interval_sec: float | None = None,
        enable_screen_diff: bool = True,
        vad_provider: Any | None = None,
    ):
        cfg = get_cognitive_config()
        self.poll_interval = float(poll_interval_sec if poll_interval_sec is not None else cfg.poll_interval_sec)
        self.screen_diff_interval = float(screen_diff_interval_sec if screen_diff_interval_sec is not None else cfg.screen_diff_interval_sec)
        self.enable_screen_diff = enable_screen_diff
        self.vad_provider = vad_provider

        self._running = False
        self._thread: threading.Thread | None = None
        self._shm_handle: Any | None = None

        # Core subsystems
        self.spine: EventSpine = get_event_spine()
        self.watcher: CognitiveWatcher = get_cognitive_watcher()
        self.screen_detector = PerceptualScreenDiffDetector()
        self.hw_state, self._shm_handle = get_shared_hw_state(create=True)

        # State tracking
        self._prev_hwnd: int = 0
        self._prev_title: str = ""
        self._prev_app: str = ""
        self._window_start_time: float = time.time()
        self._prev_idle_category: str = "ACTIVE"
        self._prev_call_active: bool = False
        self._prev_screen_sharing: bool = False
        self._prev_dnd: bool = False
        self._last_screen_diff_time: float = 0.0
        self._last_tick_time: float = 0.0
        self._last_vis_score: float = 0.0
        self._visual_breakpoint_until: float = 0.0
        self._last_state_sync_time: float = 0.0

    @property
    def is_running(self) -> bool:
        return self._running and self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        """Starts the autonomous PC monitor loop in a background daemon thread."""
        if self._running:
            return

        self._running = True
        self._thread = threading.Thread(
            target=self._monitor_loop,
            daemon=True,
            name="AYU-PC-Monitor-Daemon",
        )
        self._thread.start()

        _sync_pc_monitor_file_state(is_running=True)

        try:
            self.watcher.log("PC_MONITOR_STARTED", {
                "poll_interval_s": self.poll_interval,
                "screen_diff_enabled": self.enable_screen_diff,
            })
        except Exception:
            pass

        logger.info("[PCDaemon] PC Monitoring Daemon actively running (poll=%.1fs).", self.poll_interval)

    def stop(self) -> None:
        """Stops the daemon and cleans up shared resources."""
        if not self._running:
            return

        self._running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None

        _sync_pc_monitor_file_state(is_running=False)

        if self._shm_handle:
            try:
                self._shm_handle.close()
            except Exception:
                pass
            self._shm_handle = None

        try:
            self.watcher.log("PC_MONITOR_STOPPED", {"timestamp": time.time()})
        except Exception:
            pass

        logger.info("[PCDaemon] PC Monitoring Daemon stopped.")

    def _monitor_loop(self) -> None:
        """Main non-blocking sampling loop."""
        ensure_default_desktop()
        while self._running:
            start_t = time.time()
            try:
                self._sample_pc_state(now=start_t)
            except Exception as e:
                logger.debug("[PCDaemon] Exception in sample loop: %s", e)

            # Sleep remaining interval to maintain steady cadence
            elapsed = time.time() - start_t
            sleep_time = max(0.05, self.poll_interval - elapsed)
            time.sleep(sleep_time)

    def _sample_pc_state(self, now: float) -> None:
        """Performs a single telemetry pass across all sensory probes."""
        # 1. Idle Time & Transition State
        idle_s = get_idle_seconds()
        idle_cat = self._classify_idle_state(idle_s)

        if idle_cat != self._prev_idle_category:
            self._on_idle_transition(prev_cat=self._prev_idle_category, new_cat=idle_cat, idle_s=idle_s, now=now)
            self._prev_idle_category = idle_cat

        # 2. Foreground Window & Application Switch
        fg = get_foreground_window_info()
        curr_hwnd = fg["hwnd"]
        curr_title = fg["title"]
        curr_app = fg["process_name"]

        if curr_hwnd != self._prev_hwnd or curr_title != self._prev_title:
            dwell_s = max(0.0, now - self._window_start_time)
            self._on_window_switch(fg=fg, prev_app=self._prev_app, prev_title=self._prev_title, dwell_s=dwell_s, now=now)
            self._prev_hwnd = curr_hwnd
            self._prev_title = curr_title
            self._prev_app = curr_app
            self._window_start_time = now

        # 3. Active Call & Meeting Detection
        call_info = detect_active_calls(fg)
        call_active = bool(call_info["active_call"])
        if call_active != self._prev_call_active:
            self._on_call_transition(call_info=call_info, now=now)
            self._prev_call_active = call_active

        # 4. Presentation & Focus Assist / DND State
        notif_state = get_user_notification_state(curr_hwnd)
        screen_sharing = bool(notif_state["is_screen_sharing"])
        dnd_active = bool(notif_state["is_dnd"])

        if screen_sharing != self._prev_screen_sharing:
            try:
                self.watcher.log("PC_PRESENTATION_MODE", {
                    "is_fullscreen_or_presentation": screen_sharing,
                    "raw_state": notif_state["raw_state"],
                })
            except Exception:
                pass
            self._prev_screen_sharing = screen_sharing

        if dnd_active != self._prev_dnd:
            try:
                self.watcher.log("PC_DND_STATE", {
                    "is_dnd_active": dnd_active,
                    "dnd_profile": notif_state.get("dnd_profile", "UNKNOWN"),
                })
            except Exception:
                pass
            self._prev_dnd = dnd_active

        # 5. Password / Sensitive Field Focus
        is_password = detect_password_focus(curr_hwnd)

        # 6. Visual Screen Diff & Task Breakpoints
        if self.enable_screen_diff and (now - self._last_screen_diff_time >= self.screen_diff_interval):
            self._last_screen_diff_time = now
            diff_res = self.screen_detector.capture_and_process_desktop(user_idle_seconds=idle_s)
            kind = diff_res.get("kind")
            if kind == "screen_diff":
                delta = diff_res.get("visual_delta", 0)
                is_bp = diff_res.get("breakpoint", False)
                self._last_vis_score = 1.0 if is_bp else (min(1.0, float(delta) / 25.0))
                if is_bp:
                    self._visual_breakpoint_until = now + 12.0
                    try:
                        self.watcher.log("PC_BREAKPOINT_DETECTED", {
                            "visual_delta": delta,
                            "idle_seconds": round(idle_s, 2),
                            "active_app": curr_app,
                        })
                    except Exception:
                        pass
                    try:
                        self.spine.publish(SensorEvent(
                            source="visual",
                            kind="visual_breakpoint",
                            timestamp=now,
                            content=curr_app,
                            features={"delta": float(delta), "idle_s": round(idle_s, 2)},
                            metadata={"active_app": curr_app},
                        ))
                    except Exception:
                        pass
            elif kind in ("screen_diff_init", "screen_diff_unavailable"):
                # Do not penalize user receptivity on initial frame or headless environments
                self._last_vis_score = 1.0

        # 7. Update Atomic Shared Hardware Seqlock (SharedHwState)
        flags = 0
        if call_active:
            flags |= SharedHwState.FLAG_CALL
        if screen_sharing:
            flags |= SharedHwState.FLAG_SCREEN
        if dnd_active:
            flags |= SharedHwState.FLAG_DND
        if is_password:
            flags |= SharedHwState.FLAG_PASSWORD
        if now <= self._visual_breakpoint_until:
            flags |= SharedHwState.FLAG_BREAKPOINT

        vad_level = 0.0
        if self.vad_provider is not None:
            try:
                vad_level = float(self.vad_provider() if callable(self.vad_provider) else getattr(self.vad_provider, "current_vad", lambda: 0.0)())
            except Exception:
                vad_level = 0.0

        self.hw_state.write(
            ts=now,
            flags=flags,
            idle_s=idle_s,
            vad=vad_level,
            vis=self._last_vis_score,
        )

        # 7b. Sync real-time daemon state and PID to .ayu/pids.json and .ayu/state.json (every 5s)
        if now - self._last_state_sync_time >= 5.0:
            self._last_state_sync_time = now
            _sync_pc_monitor_file_state(is_running=True, fg=fg)

        # 8. Periodic Telemetry Heartbeat (every 60s)
        if now - self._last_tick_time >= 60.0:
            self._last_tick_time = now
            try:
                self.watcher.log("PC_TELEMETRY_HEARTBEAT", {
                    "active_app": curr_app,
                    "category": fg.get("category", "UNKNOWN"),
                    "confidence": fg.get("confidence", 0.0),
                    "tags": fg.get("tags", []),
                    "description": fg.get("description", ""),
                    "idle_seconds": round(idle_s, 1),
                    "idle_category": idle_cat,
                    "call_active": call_active,
                    "screen_sharing": screen_sharing,
                    "dnd_active": dnd_active,
                    "dnd_profile": notif_state.get("dnd_profile", "UNRESTRICTED"),
                })
            except Exception:
                pass

    @staticmethod
    def _classify_idle_state(idle_s: float) -> str:
        if idle_s < 2.0:
            return "ACTIVE"
        elif idle_s < 10.0:
            return "MICRO_PAUSE"
        elif idle_s < 60.0:
            return "SHORT_BREAK"
        else:
            return "AWAY"

    def _on_idle_transition(self, prev_cat: str, new_cat: str, idle_s: float, now: float) -> None:
        """Emitted when user transitions between active typing, micro-pauses, or breaks."""
        try:
            self.watcher.log("PC_IDLE_TRANSITION", {
                "previous_state": prev_cat,
                "current_state": new_cat,
                "idle_seconds": round(idle_s, 2),
                "is_receptive_micropause": (new_cat == "MICRO_PAUSE"),
            })
        except Exception:
            pass

        # Publish to event spine
        self.spine.publish(SensorEvent(
            source="os",
            kind="idle_transition",
            timestamp=now,
            features={"idle_s": idle_s},
            metadata={"prev": prev_cat, "curr": new_cat},
        ))

    def _on_window_switch(
        self,
        fg: dict[str, Any],
        prev_app: str,
        prev_title: str,
        dwell_s: float,
        now: float,
    ) -> None:
        """Emitted when the user switches foreground application or tab."""
        clean_title = fg["title"][:60]
        doc = fg.get("active_document", "")
        try:
            self.watcher.log("PC_WINDOW_SWITCH", {
                "active_app": fg["process_name"],
                "window_title": clean_title,
                "active_document": doc,
                "category": fg.get("category", "UNKNOWN"),
                "confidence": fg.get("confidence", 0.0),
                "tags": fg.get("tags", []),
                "description": fg.get("description", ""),
                "company": fg.get("company", ""),
                "is_dev": fg.get("is_dev", False),
                "is_comm": fg.get("is_comm", False),
                "previous_app": prev_app,
                "previous_dwell_s": round(dwell_s, 1),
            })
        except Exception:
            pass

        # Publish to EventSpine
        win_meta = dict(fg)
        win_meta["previous_app"] = prev_app
        win_meta["previous_title"] = prev_title[:80] if prev_title else ""
        win_meta["previous_dwell_s"] = round(dwell_s, 1)
        self.spine.publish(SensorEvent(
            source="os",
            kind="window_switch",
            timestamp=now,
            content=clean_title,
            features={"dwell_s": dwell_s},
            metadata=win_meta,
        ))

        # Check if application is unmapped and notify EventSpine
        try:
            from .app_profiler import load_app_map
            from .map_evolution import is_outside_map
            current_map = load_app_map()
            if is_outside_map(fg, current_map):
                self.spine.publish(SensorEvent(
                    source="os",
                    kind="unmapped_app_discovered",
                    timestamp=now,
                    content=fg.get("process_name", ""),
                    metadata=fg,
                ))
        except Exception:
            pass

    def _on_call_transition(self, call_info: dict[str, Any], now: float) -> None:
        """Emitted when meeting/call starts or concludes."""
        active = bool(call_info["active_call"])
        try:
            self.watcher.log("PC_CALL_STATE", {
                "call_active": active,
                "app": call_info.get("app", ""),
                "title": call_info.get("title", ""),
                "reason": call_info.get("reason", ""),
            }, level="WARNING" if active else "INFO")
        except Exception:
            pass

        self.spine.publish(SensorEvent(
            source="os",
            kind="call_state",
            timestamp=now,
            is_critical=active,
            metadata=call_info,
        ))


# Singleton instance
_DAEMON_INSTANCE: PCMonitorDaemon | None = None
_DAEMON_LOCK = threading.Lock()


def get_pc_monitor() -> PCMonitorDaemon:
    """Returns the singleton PCMonitorDaemon instance."""
    global _DAEMON_INSTANCE
    with _DAEMON_LOCK:
        if _DAEMON_INSTANCE is None:
            _DAEMON_INSTANCE = PCMonitorDaemon()
        return _DAEMON_INSTANCE


def start_pc_monitor() -> PCMonitorDaemon:
    """Convenience helper to get and immediately start the PCMonitorDaemon."""
    daemon = get_pc_monitor()
    if not daemon.is_running:
        daemon.start()
    return daemon


def stop_pc_monitor() -> None:
    """Convenience helper to stop the running daemon."""
    global _DAEMON_INSTANCE
    with _DAEMON_LOCK:
        if _DAEMON_INSTANCE is not None:
            _DAEMON_INSTANCE.stop()
            _DAEMON_INSTANCE = None
