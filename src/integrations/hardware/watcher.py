"""
Background USB / serial / UF2 hotplug watcher that emits plug/unplug events
and keeps the HardwareRegistry up to date.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

from integrations.hardware.models import DeviceMetadata
from integrations.hardware.notifications import format_device_announcement
from integrations.hardware.probers import deep_probe_device, probe_all_devices
from integrations.hardware.registry import HardwareRegistry
from tools.registry.task_progress import emit_task_event

logger = logging.getLogger("AYU.Hardware.Watcher")

DeviceCallback = Callable[[DeviceMetadata], Any]


class DeviceWatcher:
    """Polls connected hardware devices and fires on_connect / on_disconnect callbacks."""

    def __init__(
        self,
        *,
        registry: HardwareRegistry | None = None,
        context: dict[str, Any] | None = None,
        poll_interval_s: float = 1.5,
        auto_deep_probe_idle: bool = True,
        on_connect: DeviceCallback | None = None,
        on_disconnect: DeviceCallback | None = None,
        scanner: Callable[..., list[DeviceMetadata]] | None = None,
    ) -> None:
        self.registry = registry or HardwareRegistry()
        self.context = context
        self.poll_interval_s = max(0.3, float(poll_interval_s))
        self.auto_deep_probe_idle = auto_deep_probe_idle
        self._on_connect = on_connect
        self._on_disconnect = on_disconnect
        self._scanner = scanner or probe_all_devices
        self._known: dict[str, DeviceMetadata] = {}
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.RLock()

    def scan_once(self) -> tuple[list[DeviceMetadata], list[DeviceMetadata]]:
        """
        Perform a single scan pass, returning `(connected, disconnected)` lists.
        Thread-safe and directly testable without starting a background thread.
        """
        current_list = self._scanner(deep=False, include_pnp=False)
        current_map: dict[str, DeviceMetadata] = {d.stable_key(): d for d in current_list}

        connected: list[DeviceMetadata] = []
        disconnected: list[DeviceMetadata] = []

        with self._lock:
            prev_keys = set(self._known.keys())
            curr_keys = set(current_map.keys())

            for key in curr_keys - prev_keys:
                dev = current_map[key]
                if self.auto_deep_probe_idle and not dev.busy:
                    try:
                        dev = deep_probe_device(dev)
                    except Exception as probe_err:
                        logger.debug("Deep probe skipped for %s", dev.device_id, exc_info=True)
                        if self.context is not None:
                            loc = dev.port or dev.drive_path or dev.device_id
                            emit_task_event(
                                self.context,
                                phase="failed",
                                task_name="hardware_probe",
                                message=f"[{loc}] probe failed: {probe_err}",
                                speak=True,
                                priority="high",
                            )
                dev = self.registry.upsert(dev)
                current_map[key] = dev
                connected.append(dev)

            for key in prev_keys - curr_keys:
                disconnected.append(self._known[key])

            self._known = current_map

        for dev in connected:
            if self.context is not None:
                emit_task_event(
                    self.context,
                    phase="completed",
                    task_name="hardware_detect",
                    message=format_device_announcement(dev, event="connected", detailed=False),
                    speak=True,
                )
            if self._on_connect is not None:
                try:
                    self._on_connect(dev)
                except Exception:
                    logger.debug("on_connect callback failed for %s", dev.device_id, exc_info=True)

        for dev in disconnected:
            if self.context is not None:
                emit_task_event(
                    self.context,
                    phase="progress",
                    task_name="hardware_detect",
                    message=format_device_announcement(dev, event="disconnected"),
                    speak=True,
                )
            if self._on_disconnect is not None:
                try:
                    self._on_disconnect(dev)
                except Exception:
                    logger.debug("on_disconnect callback failed for %s", dev.device_id, exc_info=True)

        return connected, disconnected

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._loop,
            name="ayu-hardware-watcher",
            daemon=True,
        )
        self._thread.start()
        logger.info("Hardware DeviceWatcher started (interval=%.2fs)", self.poll_interval_s)

    def stop(self, timeout: float = 3.0) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.scan_once()
            except Exception:
                logger.debug("Hardware watcher scan failed", exc_info=True)
            self._stop_event.wait(self.poll_interval_s)

