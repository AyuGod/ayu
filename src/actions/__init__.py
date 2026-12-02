"""
src/actions package
═══════════════════════════════════════════════════════════════════════════════
AYU Actions Subsystem (lazy submodule loading; avoids importing broken call_assistant).
═══════════════════════════════════════════════════════════════════════════════
"""

import importlib
from typing import Any

_SUBMODULES = {
    "config": "actions.config",
    "user": "actions.user",
    "globe": "actions.globe",
    "globe_satellites": "actions.globe_satellites",
    "map": "actions.map",
    "study_guard": "actions.study_guard",
    "device_location": "actions.system.device_location",
    "open_app": "actions.system.open_app",
}

__all__ = ["config", "user", "globe", "globe_satellites", "map", "study_guard", "device_location", "open_app"]


def __getattr__(name: str) -> Any:
    if name in _SUBMODULES:
        return importlib.import_module(_SUBMODULES[name])
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
