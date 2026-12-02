r"""
A.Y.U. Dashboard Overseer Package
z:\A.Y.U.bkp\src\dashboard.ts\.overseer\__init__.py
"""

from __future__ import annotations

import logging
from typing import Any

try:
    from .crash_analyzer import WindowsCrashTrap, CrashAnalyzer, EXCEPTION_CODES_MAP
except Exception:
    from crash_analyzer import WindowsCrashTrap, CrashAnalyzer, EXCEPTION_CODES_MAP

logger = logging.getLogger("AYU.Overseer")


def attach_overseer(window: Any, page: Any = None, server: Any = None) -> None:
    """Attaches Overseer telemetry and crash detection hooks to the WebView2 / desktop window."""
    # 1. Install native Windows crash trap
    WindowsCrashTrap.install()

    # 2. Hook pywebview lifecycle events if present
    if hasattr(window, "events") and hasattr(window.events, "closed"):
        def _on_webview_closed() -> None:
            if hasattr(CrashAnalyzer, "record_breadcrumb"):
                CrashAnalyzer.record_breadcrumb(category="lifecycle", action="window_closed", target="webview2")
        window.events.closed += _on_webview_closed
        logger.info("[Overseer] WebView2 lifecycle hooks attached.")

    # 3. Legacy QtWebEngine renderProcessTerminated hook (if a QWebEnginePage is passed)
    if page is not None and hasattr(page, "renderProcessTerminated"):
        def _on_render_process_terminated(status, exit_code):
            status_val = status.value if hasattr(status, "value") else int(status)
            if status_val == 0 and exit_code == 0:
                logger.info("[Overseer] QtWebEngine Render Process cleanly terminated (status=0, exit_code=0).")
                return

            logger.critical(
                f"[OVERSEER ALERT] QtWebEngine Render Process Terminated! Status: {status_val}, ExitCode: {exit_code}"
            )
            report = CrashAnalyzer.analyze_qt_render_process_termination(
                status=status_val,
                exit_code=exit_code,
                page_url=page.url().toString() if hasattr(page, "url") else ""
            )
            logger.critical(f"[OVERSEER RCA] Report generated: {report.get('exception_name')}")

        page.renderProcessTerminated.connect(_on_render_process_terminated)
        logger.info("[Overseer] QtWebEngine renderProcessTerminated hook attached.")


__all__ = [
    "WindowsCrashTrap",
    "CrashAnalyzer",
    "attach_overseer",
    "EXCEPTION_CODES_MAP",
]
