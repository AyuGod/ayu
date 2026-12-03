"""
A.Y.U. Cognitive Engine — PC Telemetry Daemon Service Runner & CLI
═════════════════════════════════════════════════════════════════
Usage:
    python -m brain.cognitive.daemon run      # Run in foreground with real-time UI
    python -m brain.cognitive.daemon start    # Start background daemon
    python -m brain.cognitive.daemon status   # Inspect live hardware snapshot
    python -m brain.cognitive.daemon stop     # Stop running daemon
"""

from __future__ import annotations

import argparse
import signal
import sys
import time

from brain.cognitive.arbitration.timing import receptivity, veto_class

from .monitor import get_pc_monitor, get_shared_hw_state, start_pc_monitor, stop_pc_monitor
from .win32_sensors import (
    detect_active_calls,
    get_foreground_window_info,
    get_idle_seconds,
    get_user_notification_state,
)


def cmd_run() -> None:
    """Runs the PC telemetry daemon in foreground with live terminal feedback."""
    daemon = get_pc_monitor()
    daemon.start()

    print("\n  ╔══════════════════════════════════════════════════════════════════╗")
    print("  ║       A.Y.U. COGNITIVE ENGINE — LIVE PC TELEMETRY DAEMON         ║")
    print("  ║       Win32 Idle • Active Windows • Call Vetoes • Breakpoints    ║")
    print("  ╚══════════════════════════════════════════════════════════════════╝\n")
    print("  Streaming live PC telemetry to .ayu/logs/cognitive.jsonl ...")
    print("  Press Ctrl+C to exit.\n")

    def handle_sigint(sig, frame):
        print("\n\n  Stopping PC Monitor Daemon...")
        daemon.stop()
        sys.exit(0)

    signal.signal(signal.SIGINT, handle_sigint)
    signal.signal(signal.SIGTERM, handle_sigint)

    try:
        while True:
            fg = get_foreground_window_info()
            idle_s = get_idle_seconds()
            call = detect_active_calls()
            notif = get_user_notification_state()

            app = fg["process_name"][:20]
            cat = fg["category"]
            doc = fg.get("active_document", "")
            doc_str = f" | Doc: {doc[:16]:<16}" if doc else ""
            call_str = f"CALL ({call['app']})" if call["active_call"] else "CLEAR"
            fs_str = "PRESENTATION" if notif["is_screen_sharing"] else "NORMAL"

            sys.stdout.write(
                f"\r  [PC TICK] App: {app:<15} | Cat: {cat:<11}{doc_str} | Idle: {idle_s:>5.1f}s | Meeting: {call_str:<8} | Mode: {fs_str:<10} "
            )
            sys.stdout.flush()
            time.sleep(1.0)
    except KeyboardInterrupt:
        daemon.stop()


def cmd_status() -> None:
    """Inspects the current live state without running the daemon."""
    fg = get_foreground_window_info()
    idle_s = get_idle_seconds()
    call = detect_active_calls(fg)
    notif = get_user_notification_state(fg.get("hwnd", 0))
    hw, _ = get_shared_hw_state(create=False)
    snap = hw.read(now=time.time())
    v_class = veto_class(snap)
    r_soft, _ = receptivity(snap, 0.6)

    cat_str = f"{fg['category']} ({fg.get('confidence', 0.0) * 100:.1f}%)"
    tags_str = ", ".join(fg.get("tags", [])) or "none"
    vendor_desc = fg.get("description") or fg.get("product") or "Unspecified PE"
    call_display = f"YES ({call.get('reason', call.get('app', ''))})" if call.get("active_call") else "NO (Clear)"

    doc = fg.get("active_document", "")
    print("\n┌─ LIVE PC HARDWARE & TELEMETRY SNAPSHOT ─────────────────────────────┐")
    print(f"│  Active Window:      {fg['title'][:55]:<55} │")
    if doc:
        print(f"│  Active Document:    {doc[:55]:<55} │")
    print(f"│  Process & PID:      {fg['process_name']} (PID: {fg['pid']}){' ' * max(0, 37 - len(fg['process_name']) - len(str(fg['pid'])))}│")
    print(f"│  Vendor & Product:   {vendor_desc[:55]:<55} │")
    print(f"│  Dynamic Category:   {cat_str:<55} │")
    print(f"│  Semantic Tags:      {tags_str[:55]:<55} │")
    print(f"│  User Idle Seconds:  {idle_s:.2f}s{' ' * max(0, 50 - len(f'{idle_s:.2f}s'))}│")
    print(f"│  Hardware Call Veto: {call_display[:55]:<55} │")
    print(f"│  Display Mode:       {'Presentation / Borderless FS' if notif['is_screen_sharing'] else 'Normal Windowed':<55} │")
    print(f"│  Focus Assist (DND): {'ACTIVE' if notif['is_dnd'] else 'INACTIVE':<55} │")
    print(f"│  Seqlock Shm Health: {'SYNCED (Valid)' if snap.valid else 'STALE / TORN':<55} │")
    print(f"│  Effective Veto:     {v_class:<55} │")
    print(f"│  Soft Receptivity:   {r_soft:.3f} ({'Receptive' if r_soft >= 0.5 else 'Distracted / Busy'}){' ' * max(0, 36 - len(f'{r_soft:.3f}'))}│")
    print("└─────────────────────────────────────────────────────────────────────┘\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="A.Y.U. Cognitive PC Telemetry Daemon")
    parser.add_argument("command", choices=["run", "start", "stop", "status"], default="run", nargs="?")
    args = parser.parse_args()

    if args.command == "run":
        cmd_run()
    elif args.command == "start":
        daemon = start_pc_monitor()
        print(f"PC Monitor Daemon started in background (running={daemon.is_running}).")
    elif args.command == "stop":
        stop_pc_monitor()
        print("PC Monitor Daemon stopped.")
    elif args.command == "status":
        cmd_status()


if __name__ == "__main__":
    main()
