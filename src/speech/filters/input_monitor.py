"""
src/speech/filters/input_monitor.py
═══════════════════════════════════════════════════════════════════════════════
Keyboard & Mouse Activity Monitor for A.Y.U.

Monitors physical workstation engagement (keystrokes and mouse movement) in a
background daemon thread and reports activity to the SoftCuesEngine.

Platform: Windows (ctypes user32.dll). Falls back to no-op on other platforms.

Usage:
    monitor = InputActivityMonitor(pipeline)
    monitor.start()   # Begins background monitoring
    # ... pipeline runs ...
    monitor.stop()    # Graceful shutdown
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import logging
import platform
import threading
from collections.abc import Callable

logger = logging.getLogger("AYU.Speech.Filters.InputMonitor")

_IS_WINDOWS = platform.system() == "Windows"


class InputActivityMonitor:
    """
    Background daemon that tracks keyboard/mouse activity and notifies
    the addressee pipeline when physical workstation engagement is detected.

    On Windows, uses ctypes to call GetLastInputInfo() — a lightweight
    syscall that returns the tick count of the last input event without
    hooking individual keystrokes (zero privacy concern, zero overhead).

    On non-Windows platforms, operates as a no-op with manual trigger support.
    """

    def __init__(
        self,
        on_input_detected: Callable[[], None] | None = None,
        poll_interval: float | None = None,
        idle_threshold: float | None = None,
    ):
        """
        Args:
            on_input_detected: Callback fired when physical input is detected.
                               Typically pipeline.record_physical_input.
            poll_interval: Seconds between activity checks (default 2s).
            idle_threshold: Seconds of inactivity before marking workstation idle.
        """
        try:
            from core.thresholds import get_threshold

            def_poll = float(get_threshold("speech_filters", "input_poll_interval_s", 2.0))
            def_idle = float(get_threshold("speech_filters", "input_idle_threshold_s", 30.0))
        except Exception:
            def_poll, def_idle = 2.0, 30.0
        self._callback = on_input_detected
        self._poll_interval = max(0.5, def_poll if poll_interval is None else float(poll_interval))
        self._idle_threshold = def_idle if idle_threshold is None else float(idle_threshold)
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._running = False
        self._last_reported_idle = True
        self._lastinputinfo_size = 8  # Default; overwritten by _init_windows_api

        # Windows-specific: GetLastInputInfo
        self._get_last_input_info: Callable | None = None
        self._get_tick_count: Callable | None = None
        if _IS_WINDOWS:
            self._init_windows_api()

    def _init_windows_api(self) -> None:
        """Initializes Windows user32.dll API for input activity detection."""
        try:
            import ctypes
            import ctypes.wintypes

            class LASTINPUTINFO(ctypes.Structure):
                _fields_ = [
                    ("cbSize", ctypes.wintypes.UINT),
                    ("dwTime", ctypes.wintypes.DWORD),
                ]

            self._LASTINPUTINFO = LASTINPUTINFO
            # Cache the correct struct size (varies by platform/alignment)
            self._lastinputinfo_size = ctypes.sizeof(LASTINPUTINFO)
            self._get_last_input_info = ctypes.windll.user32.GetLastInputInfo
            self._get_last_input_info.argtypes = [ctypes.POINTER(LASTINPUTINFO)]
            self._get_last_input_info.restype = ctypes.wintypes.BOOL
            self._get_tick_count = ctypes.windll.kernel32.GetTickCount
            self._get_tick_count.restype = ctypes.wintypes.DWORD
            logger.debug("Windows input activity API initialized (struct size=%d).", self._lastinputinfo_size)
        except Exception as e:
            logger.warning("Could not initialize Windows input API: %s", e)
            self._get_last_input_info = None

    def _get_idle_seconds(self) -> float:
        """Returns seconds since last keyboard/mouse input on Windows."""
        if self._get_last_input_info is None or self._get_tick_count is None:
            return float("inf")

        try:
            lii = self._LASTINPUTINFO()
            lii.cbSize = self._lastinputinfo_size
            if self._get_last_input_info(lii):
                current_tick = self._get_tick_count()
                elapsed_ms = current_tick - lii.dwTime
                # Handle tick count wraparound (every ~49.7 days)
                if elapsed_ms < 0:
                    elapsed_ms += 0xFFFFFFFF
                return elapsed_ms / 1000.0
        except Exception as e:
            logger.debug("GetLastInputInfo failed: %s", e)

        return float("inf")

    @property
    def is_running(self) -> bool:
        return self._running

    def start(self) -> None:
        """Starts the background input monitoring daemon thread."""
        if self._running:
            return

        if not _IS_WINDOWS:
            logger.info("InputActivityMonitor: non-Windows platform, running in manual-trigger mode.")
            self._running = True
            return

        if self._get_last_input_info is None:
            logger.warning("InputActivityMonitor: Windows API unavailable, running in manual-trigger mode.")
            self._running = True
            return

        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._monitor_loop,
            name="AYU-InputMonitor",
            daemon=True,
        )
        self._running = True
        self._thread.start()
        logger.info("Input activity monitor started (poll=%.1fs, idle_threshold=%.0fs)", self._poll_interval, self._idle_threshold)

    def stop(self) -> None:
        """Stops the background monitoring thread gracefully."""
        if not self._running:
            return
        self._stop_event.set()
        self._running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5.0)
        self._thread = None
        logger.info("Input activity monitor stopped.")

    def _monitor_loop(self) -> None:
        """Background polling loop that checks GetLastInputInfo."""
        while not self._stop_event.is_set():
            try:
                idle_seconds = self._get_idle_seconds()
                is_active = idle_seconds <= self._idle_threshold

                if is_active and self._callback:
                    self._callback()

                if is_active and self._last_reported_idle:
                    logger.debug("Workstation active (idle=%.1fs)", idle_seconds)
                    self._last_reported_idle = False
                elif not is_active and not self._last_reported_idle:
                    logger.debug("Workstation idle (%.1fs since last input)", idle_seconds)
                    self._last_reported_idle = True

            except Exception as e:
                logger.debug("Input monitor poll error: %s", e)

            self._stop_event.wait(self._poll_interval)

    def trigger_manual(self) -> None:
        """Manually signals physical input activity (for non-Windows or testing)."""
        if self._callback:
            self._callback()


__all__ = ["InputActivityMonitor"]

