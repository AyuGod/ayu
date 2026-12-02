"""
Host Integration Ports for Plug-and-Use Cognitive Adapter
═════════════════════════════════════════════════════════
Defines clean Protocol boundaries so `src/brain/cognitive` stays 100% independent
of any host application (A.Y.U., CLI tools, web servers, or test harnesses).
"""

from __future__ import annotations

import logging
import os
import time
from typing import Any, Callable, Dict, Optional, Protocol, runtime_checkable

from brain.cognitive.arbitration.timing import HwSnapshot, SharedHwState

logger = logging.getLogger("AYU.Cognitive.Ports")


@runtime_checkable
class SensorPort(Protocol):
    """Provides hardware & host-activity telemetry snapshots without Win32 coupling."""

    def read_hw_snapshot(self, now: Optional[float] = None) -> HwSnapshot: ...

    def set_voice_state(
        self,
        *,
        is_speaking: Optional[bool] = None,
        vad: Optional[float] = None,
        focus_mode: Optional[bool] = None,
    ) -> None: ...


@runtime_checkable
class DeliveryPort(Protocol):
    """Receives cognitive deliveries (voice interrupt, HUD notice, aura pulse, digest)."""

    def deliver(self, payload: Dict[str, Any]) -> None: ...


@runtime_checkable
class ConfirmationPort(Protocol):
    """Prompts operator for explicit L2 tool confirmation."""

    def request_confirmation(
        self,
        action_type: str,
        args: Dict[str, Any],
        reason: str,
        why_card: Optional[Dict[str, Any]] = None,
        token: Optional[str] = None,
    ) -> bool: ...


@runtime_checkable
class CallWatcherPort(Protocol):
    """Optional external call watcher injected by host into TUI/daemon."""

    def start(self) -> None: ...

    def stop(self) -> None: ...


class DefaultLocalSensorPort:
    """
    Default portable SensorPort:
    - Reads shared memory seqlock if present.
    - Tracks live host-pushed VAD / speaking / focus overrides cleanly (eliminating hardcoded vad=0.0).
    - Safe on Linux, macOS, Windows, and headless CI.
    """

    def __init__(self, shared_hw_state: Optional[SharedHwState] = None):
        self.shared_hw_state = shared_hw_state
        self._is_speaking = False
        self._vad = 0.0
        self._focus_mode = False
        self._call_override: Optional[bool] = None

    def set_voice_state(
        self,
        *,
        is_speaking: Optional[bool] = None,
        vad: Optional[float] = None,
        focus_mode: Optional[bool] = None,
        is_active_call: Optional[bool] = None,
    ) -> None:
        if is_speaking is not None:
            self._is_speaking = bool(is_speaking)
            if vad is None:
                self._vad = 1.0 if self._is_speaking else 0.0
        if vad is not None:
            self._vad = max(0.0, min(1.0, float(vad)))
        if focus_mode is not None:
            self._focus_mode = bool(focus_mode)
        if is_active_call is not None:
            self._call_override = bool(is_active_call)

    def current_vad(self) -> float:
        return self._vad

    def is_focus_mode(self) -> bool:
        return self._focus_mode

    def read_hw_snapshot(self, now: Optional[float] = None) -> HwSnapshot:
        curr = now if now is not None else time.time()
        snap: Optional[HwSnapshot] = None
        if self.shared_hw_state is not None:
            try:
                candidate = self.shared_hw_state.read(curr)
                if candidate.valid:
                    snap = candidate
            except Exception:
                snap = None

        if snap is None:
            # Attempt non-blocking one-shot local sensor poll only if Windows desktop exists
            if os.name == "nt":
                try:
                    from brain.cognitive.daemon.win32_sensors import (
                        detect_active_calls,
                        detect_password_focus,
                        get_foreground_window_info,
                        get_idle_seconds,
                        get_user_notification_state,
                    )
                    fg = get_foreground_window_info()
                    notif = get_user_notification_state(fg.get("hwnd", 0))
                    call_info = detect_active_calls(fg)
                    snap = HwSnapshot(
                        valid=True,
                        ts=curr,
                        call=bool(call_info.get("active_call", False)),
                        screen_share=bool(notif.get("is_screen_sharing", False)),
                        dnd=bool(notif.get("is_dnd", False)) or self.is_focus_mode(),
                        password=bool(detect_password_focus(fg.get("hwnd", 0))),
                        idle_s=float(get_idle_seconds()),
                        vad=self._vad,
                        vis=1.0,
                    )
                except Exception:
                    snap = None

        if snap is None:
            snap = HwSnapshot(
                valid=True,
                ts=curr,
                call=bool(self._call_override) if self._call_override is not None else False,
                screen_share=False,
                dnd=self._focus_mode,
                password=False,
                idle_s=3.0,
                vad=self._vad,
                vis=1.0,
            )
        else:
            snap.vad = max(snap.vad, self._vad)
            if self._focus_mode:
                snap.dnd = True
            if self._call_override is not None:
                snap.call = self._call_override
        return snap


class CallbackDeliveryPort:
    """Adapts a simple callable `(payload: dict) -> None` to DeliveryPort."""

    def __init__(self, callback: Optional[Callable[[Dict[str, Any]], Any]] = None):
        self._callback = callback

    def deliver(self, payload: Dict[str, Any]) -> None:
        if self._callback is not None:
            self._callback(payload)


class CallbackConfirmationPort:
    """Adapts a host approval callable to ConfirmationPort (fail-closed by default)."""

    def __init__(
        self,
        callback: Optional[Callable[[str, Dict[str, Any], str, Optional[Dict[str, Any]], Optional[str]], bool]] = None,
        *,
        default_allow: bool = False,
    ):
        self._callback = callback
        self._default_allow = default_allow

    def request_confirmation(
        self,
        action_type: str,
        args: Dict[str, Any],
        reason: str,
        why_card: Optional[Dict[str, Any]] = None,
        token: Optional[str] = None,
    ) -> bool:
        if self._callback is not None:
            return bool(self._callback(action_type, args, reason, why_card, token))
        return self._default_allow

