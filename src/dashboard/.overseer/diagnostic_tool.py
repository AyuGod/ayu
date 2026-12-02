r"""
A.Y.U. Dashboard Overseer - Standalone GPU & Crash Diagnostics Tool
z:\A.Y.U.bkp\src\dashboard.ts\.overseer\diagnostic_tool.py

Usage:
    python src/dashboard.ts/.overseer/diagnostic_tool.py
"""

from __future__ import annotations

import sys
import os
import json
from pathlib import Path

_SRC = Path(__file__).resolve().parents[2]
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from core.config import DASHBOARD_OVERSEER_DIR as OVERSEER_DIR

try:
    from .crash_analyzer import CrashAnalyzer, LAST_REPORT_MD, LAST_REPORT_JSON
except ImportError:
    from crash_analyzer import CrashAnalyzer, LAST_REPORT_MD, LAST_REPORT_JSON  # type: ignore[no-redef]


def run_diagnostics() -> None:
    print("\n" + "="*70)
    print("  🔍 A.Y.U. OVERSEER - WEBGL 2 & CRASH DIAGNOSTIC SCANNER")
    print("="*70 + "\n")

    # 1. Scan Windows Application Event Log for recent crashes
    print("[1/3] Scanning Windows Event Log for recent application crashes...")
    event_report = CrashAnalyzer.generate_report_from_windows_event_log()
    if event_report:
        mod = event_report.get("faulting_module", "Unknown")
        code = event_report.get("exception_code_hex", "Unknown")
        name = event_report.get("exception_name", "Unknown")
        print(f"  🚨 FOUND CRASH EVENT: Module [{mod}] Exception [{code}] ({name})")
        print(f"  📝 Explanation: {event_report.get('explanation')}")
        print(f"\n  💡 Actionable Remedy:\n  {event_report.get('remedy')}\n")
    else:
        print("  ✓ No recent native Windows application crashes recorded.")

    # 2. Check if a last crash report exists
    print("[2/3] Checking latest Overseer crash report...")
    if LAST_REPORT_JSON.exists():
        try:
            with open(LAST_REPORT_JSON, "r", encoding="utf-8") as f:
                data = json.load(f)
            print(f"  📄 Report Timestamp: {data.get('timestamp')}")
            print(f"  💥 Event Type: {data.get('event_type')}")
            print(f"  📁 Markdown Report: {LAST_REPORT_MD}")
        except Exception as e:
            print(f"  ⚠️ Error reading report: {e}")
    else:
        print("  ✓ No previous Overseer crash report found.")

    # 3. GPU Hardware & System Information
    print("\n[3/3] Inspecting Graphics Subsystem & ANGLE capabilities...")
    if sys.platform == "win32":
        try:
            import subprocess
            cmd = "Get-CimInstance Win32_VideoController | Select-Object Name, DriverVersion, Status | Format-List"
            res = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True, timeout=5)
            print(res.stdout.strip())
        except Exception as e:
            print(f"  Could not query Win32_VideoController: {e}")

    print("\n" + "="*70)
    print("  SCAN COMPLETE.")
    print("="*70 + "\n")


if __name__ == "__main__":
    run_diagnostics()
