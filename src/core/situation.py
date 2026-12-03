"""
src/core/situation.py
═══════════════════════════════════════════════════════════════════════════════
Core Host Integration for Contextual Awareness & Proactive Timing.
Hosts the unified plug-and-use `ProactiveAdapter` alongside `SituationEngine`
and `ProactiveCoordinator` for `AyuCognitiveBridge`, `LiveSessionEngine`, and `DashUI`.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from brain.awareness.proactive import (
    ProactiveAdapter,
    ProactiveCoordinator,
    SituationEngine,
    SituationSnapshot,
)

_SITUATION_LOCK = threading.RLock()
_PROACTIVE_ADAPTER: ProactiveAdapter | None = None


def get_proactive_adapter(
    *,
    cognitive_adapter: Any | None = None,
    allow_network_env: bool = True,
    persist_telemetry: bool | None = None,
    state_file: Path | None = None,
    events_log: Path | None = None,
) -> ProactiveAdapter:
    """Return the process-wide plug-and-play `ProactiveAdapter` singleton."""
    global _PROACTIVE_ADAPTER
    with _SITUATION_LOCK:
        if _PROACTIVE_ADAPTER is None:
            _PROACTIVE_ADAPTER = ProactiveAdapter.auto(
                cognitive=cognitive_adapter,
                allow_network=allow_network_env,
                persist_telemetry=True if persist_telemetry is None else bool(persist_telemetry),
                subscribe_spine=True,
                state_file=state_file,
                events_log=events_log,
            )
        elif cognitive_adapter is not None:
            _PROACTIVE_ADAPTER.mount(cognitive=cognitive_adapter)
        return _PROACTIVE_ADAPTER


def get_situation_engine() -> SituationEngine:
    """Return the live `SituationEngine` owned by the `ProactiveAdapter`."""
    return get_proactive_adapter().coordinator.situation


def get_proactive_coordinator(
    *,
    cognitive_adapter: Any | None = None,
    allow_network_env: bool = True,
) -> ProactiveCoordinator:
    """Return the live `ProactiveCoordinator` owned by the `ProactiveAdapter`."""
    return get_proactive_adapter(
        cognitive_adapter=cognitive_adapter,
        allow_network_env=allow_network_env,
    ).coordinator


def evaluate_current_situation() -> SituationSnapshot:
    """Convenience helper for any `src/core` or `src/tools` module to inspect live flow/vetoes."""
    return get_proactive_adapter().evaluate_situation()


def reset_situation_runtime() -> None:
    """Cleanly tear down singletons (useful in shutdown and test isolation)."""
    global _PROACTIVE_ADAPTER
    with _SITUATION_LOCK:
        if _PROACTIVE_ADAPTER is not None:
            _PROACTIVE_ADAPTER.close()
            _PROACTIVE_ADAPTER = None


__all__ = [
    "ProactiveAdapter",
    "ProactiveCoordinator",
    "SituationEngine",
    "SituationSnapshot",
    "evaluate_current_situation",
    "get_proactive_adapter",
    "get_proactive_coordinator",
    "get_situation_engine",
    "reset_situation_runtime",
]
