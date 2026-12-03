"""
A.Y.U. Globe <-> Dashboard .overseer Bridge Hook.

Connects `assets/globe` to `src/dashboard.ts/.overseer` so all WebGL 2 telemetry,
shader/GL errors, user interaction breadcrumbs, Windows SEH minidumps, and
QtWebEngine renderProcessTerminated crashes are captured and analyzed identically
to the main A.Y.U. Holo Orb Dashboard.
"""

from __future__ import annotations

import json
import logging
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger("AYU.Globe.OverseerHook")

_ROOT = Path(__file__).resolve().parents[3]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from src.core.config import (
    DASHBOARD_COMPILED_DIR,
    DASHBOARD_DIR,
    DASHBOARD_OVERSEER_DIR as OVERSEER_DIR,
    GLOBE_DIR,
    GLOBE_HOOKS_DIR as HOOKS_DIR,
    GLOBE_OVERSEER_DIR,
    GLOBE_OVERSEER_HISTORY_DIR,
    GLOBE_OVERSEER_LAST_DIR,
    OVERSEER_DASH_LAST_JSON,
    OVERSEER_GLOBE_DIR,
    OVERSEER_GLOBE_LAST_DIR,
    OVERSEER_GLOBE_LAST_JSON,
    OVERSEER_GLOBE_LAST_MD,
    PROJECT_ROOT,
)
COMPILED_OVERSEER_DIR = DASHBOARD_COMPILED_DIR / ".overseer"

# Ensure overseer output directories exist (.logs/.overseer/globe)
OVERSEER_GLOBE_DIR.mkdir(parents=True, exist_ok=True)
OVERSEER_GLOBE_LAST_DIR.mkdir(parents=True, exist_ok=True)

if OVERSEER_DIR.is_dir() and str(OVERSEER_DIR) not in sys.path:
    sys.path.insert(0, str(OVERSEER_DIR))

try:
    import crash_analyzer as _ca_mod  # type: ignore[import-not-found]
    from crash_analyzer import CrashAnalyzer, WindowsCrashTrap, EXCEPTION_CODES_MAP  # type: ignore[import-not-found]
    from __init__ import attach_overseer  # type: ignore[import-not-found]

    # Redirect CrashAnalyzer (including native WindowsCrashTrap SEH dumps) to .logs/.overseer/globe
    _ca_mod.REPORTS_DIR = OVERSEER_GLOBE_DIR
    _ca_mod.LAST_REPORTS_DIR = OVERSEER_GLOBE_LAST_DIR
    _ca_mod.LAST_REPORT_JSON = OVERSEER_GLOBE_LAST_JSON
    _ca_mod.LAST_REPORT_MD = OVERSEER_GLOBE_LAST_MD
    _HAS_OVERSEER = True
except Exception as exc:
    logger.warning("Could not load dashboard .overseer (%s); using fallback stub.", exc)
    _HAS_OVERSEER = False
    EXCEPTION_CODES_MAP = {}

    class WindowsCrashTrap:  # type: ignore[no-redef]
        @classmethod
        def install(cls) -> bool:
            return False

    class CrashAnalyzer:  # type: ignore[no-redef]
        @staticmethod
        def record_telemetry(data: Any) -> None:
            pass

        @staticmethod
        def record_gl_error(data: Any) -> None:
            pass

        @staticmethod
        def record_breadcrumb(**kwargs: Any) -> None:
            pass

        @staticmethod
        def write_report(data: Any) -> None:
            pass

        @staticmethod
        def query_recent_windows_event_log(within_seconds: int = 180) -> Any:
            return None

        @staticmethod
        def analyze_qt_render_process_termination(**kwargs: Any) -> Dict[str, Any]:
            return {}

    def attach_overseer(window: Any, page: Any, server: Any = None) -> None:  # type: ignore[no-redef]
        pass


def write_globe_crash_report(report: Dict[str, Any]) -> Path:
    """
    Persist a Globe crash report exclusively to .logs/.overseer/globe:
      - Latest: .logs/.overseer/globe/last/last_crash_report.{json,md}
      - History: .logs/.overseer/globe/crash_report_YYYYMMDD_HHMMSS.{json,md}
    """
    OVERSEER_GLOBE_DIR.mkdir(parents=True, exist_ok=True)
    OVERSEER_GLOBE_LAST_DIR.mkdir(parents=True, exist_ok=True)

    stamp = time.strftime("%Y%m%d_%H%M%S")
    json_text = json.dumps(report, indent=2, default=str)

    md_lines = [
        "# A.Y.U. Globe Overseer Crash Report",
        f"- **Timestamp**: {report.get('timestamp', stamp)}",
        f"- **Event Type**: `{report.get('event_type', 'UNKNOWN')}`",
    ]
    if report.get("exception_name"):
        md_lines.append(f"- **Exception**: `{report['exception_name']}`")
    if report.get("explanation"):
        md_lines.append(f"\n## Explanation\n{report['explanation']}")
    if report.get("remedy"):
        md_lines.append(f"\n## Remedy\n{report['remedy']}")
    md_lines.append(f"\n## Raw Details\n```json\n{json_text}\n```")
    md_text = "\n".join(md_lines)

    last_json = OVERSEER_GLOBE_LAST_DIR / "last_crash_report.json"
    last_md = OVERSEER_GLOBE_LAST_DIR / "last_crash_report.md"
    hist_json = OVERSEER_GLOBE_DIR / f"crash_report_{stamp}.json"
    hist_md = OVERSEER_GLOBE_DIR / f"crash_report_{stamp}.md"

    last_json.write_text(json_text, encoding="utf-8")
    last_md.write_text(md_text, encoding="utf-8")
    hist_json.write_text(json_text, encoding="utf-8")
    hist_md.write_text(md_text, encoding="utf-8")

    return last_json


def attach_globe_overseer(window: Any, page: Any, server: Any = None) -> None:
    """Attach dashboard .overseer crash trap & QtWebEngine renderProcessTerminated hooks."""
    attach_overseer(window, page, server)
    if hasattr(page, "renderProcessTerminated"):
        def _on_globe_render_terminated(status: Any, exit_code: int) -> None:
            status_val = status.value if hasattr(status, "value") else int(status)
            if status_val == 0 and exit_code == 0:
                return
            report = CrashAnalyzer.analyze_qt_render_process_termination(
                status=status_val,
                exit_code=exit_code,
                page_url=page.url().toString() if hasattr(page, "url") else "",
            )
            if not report:
                report = {
                    "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "source": "assets/globe",
                    "event_type": "QT_RENDER_PROCESS_TERMINATED",
                    "status": status_val,
                    "exit_code": exit_code,
                }
            write_globe_crash_report(report)

        page.renderProcessTerminated.connect(_on_globe_render_terminated)

    record_globe_breadcrumb(category="lifecycle", action="globe_window_init", target="GlobeWindow")


def resolve_overseer_asset(rel_path: str) -> Optional[Path]:
    """Resolve `/.overseer/<rel_path>` from dashboard compiled or source .overseer dir."""
    rel = rel_path.lstrip("/")
    for base in (COMPILED_OVERSEER_DIR, OVERSEER_DIR):
        for candidate in (base / rel, base / f"{rel}.js"):
            if candidate.is_file():
                return candidate
    return None


def record_globe_breadcrumb(
    category: str,
    action: str,
    target: str = "",
    value: str = "",
    details: Any = None,
) -> None:
    """Forward a user interaction or lifecycle breadcrumb into CrashAnalyzer."""
    if hasattr(CrashAnalyzer, "record_breadcrumb"):
        try:
            CrashAnalyzer.record_breadcrumb(
                category=category,
                action=action,
                target=target,
                value=value,
                details=details,
            )
        except Exception:
            pass


def handle_overseer_post(path: str, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Handle Overseer Sentinel POST endpoints:
      - /api/overseer/telemetry
      - /api/overseer/error
      - /api/overseer/crash
    Returns a JSON response dict if handled, or None if path is not an overseer route.
    """
    if path == "/api/overseer/telemetry":
        CrashAnalyzer.record_telemetry(data)
        return {"status": "ok"}

    if path == "/api/overseer/error":
        logger.warning("[OVERSEER NOTICE] WebGL 2 Shader/Program Error reported by Globe frontend")
        CrashAnalyzer.record_gl_error(data)
        return {"status": "ok"}

    if path == "/api/overseer/crash":
        logger.critical("[OVERSEER ALERT] WebGL 2 crash reported by Globe frontend sentinel!")
        report = {
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            "source": "assets/globe",
            "event_type": data.get("type", "WEBGL_FRONTEND_CRASH"),
            "crash_data": data.get("data", {}),
            "last_webgl_telemetry": data.get("telemetry", {}),
            "windows_event_log": CrashAnalyzer.query_recent_windows_event_log(within_seconds=180),
            "explanation": "Frontend WebGL2 Context Loss or unhandled JS exception captured by Overseer Sentinel.",
            "remedy": (
                "1. Direct3D 11 ANGLE backend recommended: add --use-angle=d3d11.\n"
                "2. Check GPU texture/buffer memory limits (MAX_GPU_TILES, vertex buffer sizes).\n"
                "3. Check for shader compile errors or WebGL2 context loss."
            ),
        }
        CrashAnalyzer.write_report(report)
        write_globe_crash_report(report)
        return {"status": "ok"}

    return None


def get_latest_crash_report() -> Optional[Dict[str, Any]]:
    """Return the latest Globe or Dashboard Overseer crash report JSON if available."""
    for candidate in (
        OVERSEER_GLOBE_LAST_JSON,
        OVERSEER_DASH_LAST_JSON,
    ):
        if candidate.is_file():
            try:
                return json.loads(candidate.read_text(encoding="utf-8"))
            except Exception:
                pass
    return None

