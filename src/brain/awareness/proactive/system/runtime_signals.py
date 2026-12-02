"""
src/brain/awareness/proactive/system/runtime_signals.py
═══════════════════════════════════════════════════════════════════════════════
System Health, Security Sentinel & Async Job Completion Signal Producer.
Monitors RAM/CPU/Battery/Disk via `psutil`, surfaces ActionGate blocks, and emits
job-completion notices via `core/config.py` paths.
"""

from __future__ import annotations

import time
from typing import List, Optional

import psutil

from brain.awareness.proactive.contracts import (
    ModalityTier,
    ProactiveEvent,
    ProactivePOV,
    SituationSnapshot,
)


class SystemRuntimeSignals:
    """Monitors host health thresholds and exposes explicit emitters for security/jobs."""

    def __init__(
        self,
        *,
        ram_warn_pct: float = 92.0,
        ram_crit_pct: float = 95.0,
        battery_warn_pct: int = 12,
    ) -> None:
        self.ram_warn_pct = ram_warn_pct
        self.ram_crit_pct = ram_crit_pct
        self.battery_warn_pct = battery_warn_pct
        self._last_ram_alert: float = 0.0
        self._last_ram_crit_alert: float = 0.0
        self._last_bat_alert: float = 0.0
        self._manual_queue: List[ProactiveEvent] = []
        global _ACTIVE_RUNTIME_SIGNALS
        _ACTIVE_RUNTIME_SIGNALS = self
        try:
            from brain.cognitive.security.action_gate import ActionGate
            ActionGate.register_default_security_alert_callback(emit_security_alert_signal)
        except Exception:
            pass

    def emit_security_alert(self, tool_name: str, reason: str, *, tainted: bool = False) -> None:
        self._manual_queue.append(
            ProactiveEvent(
                pov=ProactivePOV.SYSTEM,
                event_type="SECURITY_INJECTION_BLOCKED" if tainted else "PENDING_CONFIRMATION",
                title=f"Action paused: {tool_name}",
                message=reason[:220],
                severity=0.90 if tainted else 0.65,
                urgency=0.88 if tainted else 0.72,
                confidence=0.95,
                dedup_key=f"sys:sec:{tool_name}:{tainted}",
                ttl_s=300.0,
                requires_breakpoint=not tainted,
                allow_coalesce=not tainted,
                min_tier=ModalityTier.HUD_WHISPER,
                max_tier=ModalityTier.URGENT_VOICE_INTERRUPT if tainted else ModalityTier.SOFT_VOICE_NUDGE,
            )
        )

    def emit_job_completion(self, job_name: str, summary: str, *, success: bool = True) -> None:
        self._manual_queue.append(
            ProactiveEvent(
                pov=ProactivePOV.SYSTEM,
                event_type="BACKGROUND_TASK_DONE",
                title=f"{job_name} {'finished' if success else 'failed'}",
                message=summary[:240],
                severity=0.68 if not success else 0.48,
                urgency=0.60 if not success else 0.45,
                confidence=0.95,
                dedup_key=f"sys:job:{job_name}:{int(time.time() // 30)}",
                ttl_s=600.0,
                requires_breakpoint=True,
                min_tier=ModalityTier.HUD_WHISPER,
                max_tier=ModalityTier.SOFT_VOICE_NUDGE,
            )
        )

    def poll(self, sit: SituationSnapshot, now: Optional[float] = None) -> List[ProactiveEvent]:
        curr = time.time() if now is None else now
        events = list(self._manual_queue)
        self._manual_queue.clear()

        try:
            vmem = psutil.virtual_memory()
            ram_pct = float(vmem.percent)
            if ram_pct >= self.ram_crit_pct and (curr - self._last_ram_crit_alert) > 120.0:
                self._last_ram_crit_alert = curr
                self._last_ram_alert = curr
                events.append(
                    ProactiveEvent(
                        pov=ProactivePOV.SYSTEM,
                        event_type="HOST_RESOURCE_CRITICAL",
                        title=f"Critical memory pressure at {ram_pct:.0f}%",
                        message=f"System RAM is critically high at {ram_pct:.1f}% — close heavy apps or tabs soon to avoid a freeze.",
                        severity=0.86,
                        urgency=0.92,
                        confidence=0.98,
                        dedup_key="sys:ram_critical",
                        ttl_s=300.0,
                        requires_breakpoint=False,
                        allow_coalesce=True,
                        min_tier=ModalityTier.HUD_WHISPER,
                        max_tier=ModalityTier.URGENT_VOICE_INTERRUPT,
                        created_at=curr,
                    )
                )
            elif ram_pct >= self.ram_warn_pct and (curr - self._last_ram_alert) > 300.0:
                self._last_ram_alert = curr
                events.append(
                    ProactiveEvent(
                        pov=ProactivePOV.SYSTEM,
                        event_type="HOST_RESOURCE_CRITICAL",
                        title=f"Memory pressure at {ram_pct:.0f}%",
                        message=f"System RAM is at {ram_pct:.1f}% usage; closing unused tabs or heavy jobs may help.",
                        severity=0.78,
                        urgency=0.72,
                        confidence=0.96,
                        dedup_key="sys:ram_high",
                        ttl_s=600.0,
                        requires_breakpoint=True,
                        min_tier=ModalityTier.HUD_WHISPER,
                        max_tier=ModalityTier.SOFT_VOICE_NUDGE,
                        created_at=curr,
                    )
                )
        except Exception:
            pass

        try:
            bat = psutil.sensors_battery()
            if (
                bat is not None
                and not bat.power_plugged
                and int(bat.percent) <= self.battery_warn_pct
                and (curr - self._last_bat_alert) > 900.0
            ):
                self._last_bat_alert = curr
                events.append(
                    ProactiveEvent(
                        pov=ProactivePOV.SYSTEM,
                        event_type="LOW_BATTERY_WARNING",
                        title=f"Battery at {bat.percent}%",
                        message=f"Battery is down to {bat.percent}% on battery power — plug in soon so work isn't interrupted.",
                        severity=0.88 if bat.percent <= 7 else 0.72,
                        urgency=0.85,
                        confidence=0.98,
                        dedup_key="sys:low_battery",
                        ttl_s=300.0,
                        requires_breakpoint=bat.percent > 7,
                        min_tier=ModalityTier.HUD_WHISPER,
                        max_tier=ModalityTier.URGENT_VOICE_INTERRUPT if bat.percent <= 7 else ModalityTier.SOFT_VOICE_NUDGE,
                        created_at=curr,
                    )
                )
        except Exception:
            pass

        return events


_ACTIVE_RUNTIME_SIGNALS: Optional["SystemRuntimeSignals"] = None


def get_active_runtime_signals() -> Optional["SystemRuntimeSignals"]:
    return _ACTIVE_RUNTIME_SIGNALS


def emit_job_completion_signal(job_name: str, summary: str, *, success: bool = True) -> bool:
    if _ACTIVE_RUNTIME_SIGNALS is not None:
        _ACTIVE_RUNTIME_SIGNALS.emit_job_completion(job_name, summary, success=success)
        return True
    return False


def emit_security_alert_signal(tool_name: str, reason: str, *, tainted: bool = False) -> bool:
    if _ACTIVE_RUNTIME_SIGNALS is not None:
        _ACTIVE_RUNTIME_SIGNALS.emit_security_alert(tool_name, reason, tainted=tainted)
        return True
    return False


__all__ = [
    "SystemRuntimeSignals",
    "get_active_runtime_signals",
    "emit_job_completion_signal",
    "emit_security_alert_signal",
]
