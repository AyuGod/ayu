"""
connections/instagram/utils.py
═══════════════════════════════════════════════════════════════════════════════
Notification helpers and browser process management utilities.
"""

from __future__ import annotations

from typing import Any

from .config import load_unified_config


def speak_native(
    text: str,
    sender: str = "INSTAGRAM STORY",
    message: str = "",
    extra: dict[str, Any] | None = None,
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


def clear_browser_profile_cache(
    profile_dir: Any,
    *,
    include_http_cache: bool = False,
) -> int:
    """
    Removes stale GPU/shader/CHROME_DELETE cache folders (and optionally HTTP/Code caches)
    from `ig_browser_profile` to recover from Chromium downgrade locks or stale auth caches.
    """
    import shutil
    from pathlib import Path

    root = Path(profile_dir)
    if not root.exists():
        return 0

    targets: list[Path] = list(root.glob("*.CHROME_DELETE"))
    for name in (
        "GPUPersistentCache",
        "ShaderCache",
        "GrShaderCache",
        "GraphiteDawnCache",
    ):
        targets.append(root / name)

    if include_http_cache:
        for rel in (
            Path("Default") / "Cache",
            Path("Default") / "Code Cache",
            Path("Default") / "GPUCache",
        ):
            targets.append(root / rel)

    removed = 0
    for target in targets:
        try:
            if target.exists():
                shutil.rmtree(target, ignore_errors=True)
                if not target.exists():
                    removed += 1
        except Exception:
            pass
    return removed
