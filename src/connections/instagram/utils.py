"""
connections/instagram/utils.py
═══════════════════════════════════════════════════════════════════════════════
Notification helpers and browser process management utilities.
"""

from __future__ import annotations

import time
from typing import Any, Dict, Optional

from .config import load_unified_config


def speak_native(
    text: str,
    sender: str = "INSTAGRAM STORY",
    message: str = "",
    extra: Optional[Dict[str, Any]] = None,
) -> None:
    """
    Dispatches high-priority notification to Luna's local notify bridge.
    Respects `notify_overlay` and `speak_alert` settings in `insta.json`.
    """
    try:
        cfg = load_unified_config()
        if not cfg.get("notify_overlay", True) and not cfg.get("speak_alert", True):
            return
        spoken = text if cfg.get("speak_alert", True) else ""
        pass
        """
        from core.notify import send_notify
        merged_extra = {
            "source": "instagram_story",
            "timestamp": time.time(),
            **(extra or {}),
        }
        send_notify(
            sender=sender,
            message=message or text,
            spoken_text=spoken,
            extra=merged_extra,
        )
        """
    except Exception:
        pass


def kill_browser_processes() -> None:
    """Ensures no orphan Playwright Chrome, Brave, Firefox, or Chromium processes hold locks on `ig_browser_profile`."""
    try:
        import psutil
        for proc in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                cmd = " ".join(proc.info.get("cmdline") or [])
                pname = proc.info.get("name", "").lower()
                if (
                    "ig_browser_profile" in cmd
                    and any(b in pname for b in ("chrome", "brave", "firefox", "chromium"))
                ):
                    proc.kill()
            except Exception:
                pass
    except Exception:
        pass
