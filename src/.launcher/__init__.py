"""
src/dashboard.ts/.launcher
═══════════════════════════════════════════════════════════════════════════════
DashTS launch orchestration (4-tab Windows Terminal debug mode, headless bootstrap,
and environment diagnostics).
"""

from .bootstrap import bootstrap_dts_services, shutdown_headless_services
from .doctor import AyuDoctor, DiagnosticItem
from .global_shim import ensure_global_shims
from .wt_tabs import TAB_META, WindowLauncher

__all__ = [
    "AyuDoctor",
    "DiagnosticItem",
    "TAB_META",
    "WindowLauncher",
    "bootstrap_dts_services",
    "ensure_global_shims",
    "shutdown_headless_services",
]

