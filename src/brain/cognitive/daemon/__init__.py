"""
A.Y.U. Cognitive Engine — Autonomous PC Hardware & Telemetry Daemon
════════════════════════════════════════════════════════════════════
Exports daemon coordinator, sensor primitives, and lifecycle helpers.
"""

from __future__ import annotations

from .app_profiler import AppProfile, DynamicAppProfiler, get_app_profiler
from .chat_tap import (
    ActiveCognitiveTap,
    ChatIngressDaemon,
    ICognitiveTap,
    NullCognitiveTap,
    get_cognitive_tap,
)
from .hardware_probes import (
    detect_hardware_call_state,
    get_fullscreen_and_presentation_state,
    is_password_field_focused,
    query_active_device_sessions,
)
from .map_evolution import (
    LLMMapDecision,
    MapEvolutionWorker,
    UnmappedAppPayload,
    apply_decision_to_app_map,
    get_map_evolution_worker,
    is_outside_map,
    log_map_evolution_event,
    query_gemini_for_map_decision,
)
from .monitor import (
    PCMonitorDaemon,
    get_pc_monitor,
    get_shared_hw_state,
    start_pc_monitor,
    stop_pc_monitor,
)
from .win32_sensors import (
    detect_active_calls,
    detect_password_focus,
    ensure_default_desktop,
    get_foreground_window_info,
    get_idle_seconds,
    get_user_notification_state,
)

__all__ = [
    "ActiveCognitiveTap",
    "AppProfile",
    "ChatIngressDaemon",
    "DynamicAppProfiler",
    "ICognitiveTap",
    "LLMMapDecision",
    "MapEvolutionWorker",
    "NullCognitiveTap",
    "PCMonitorDaemon",
    "UnmappedAppPayload",
    "apply_decision_to_app_map",
    "detect_active_calls",
    "detect_hardware_call_state",
    "detect_password_focus",
    "ensure_default_desktop",
    "get_app_profiler",
    "get_cognitive_tap",
    "get_foreground_window_info",
    "get_fullscreen_and_presentation_state",
    "get_idle_seconds",
    "get_map_evolution_worker",
    "get_pc_monitor",
    "get_shared_hw_state",
    "get_user_notification_state",
    "is_outside_map",
    "is_password_field_focused",
    "log_map_evolution_event",
    "query_active_device_sessions",
    "query_gemini_for_map_decision",
    "start_pc_monitor",
    "stop_pc_monitor",
]
