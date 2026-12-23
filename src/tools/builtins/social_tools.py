"""Self-registering social / Instagram automation tool."""

from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from tools.registry.registry import registry

logger = logging.getLogger("AYU.Tools.Social")


def _playwright_chromium_installed() -> bool:
    """Return True strictly when bundled Playwright Chromium exists on disk."""
    custom_dir = os.getenv("PLAYWRIGHT_BROWSERS_PATH", "").strip()
    if custom_dir and custom_dir != "0":
        browsers_root = Path(custom_dir)
    else:
        browsers_root = Path(os.getenv("LOCALAPPDATA", "")) / "ms-playwright"

    if any(browsers_root.glob("chromium-*/chrome-win*/chrome.exe")):
        return True
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            exe = Path(p.chromium.executable_path)
            if exe.is_file():
                return True
    except Exception:
        pass

    return False


async def execute_instagram_mcp(
    args: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Executes an Instagram action via instagram_action dispatcher."""
    speak = None
    has_chromium = await asyncio.to_thread(_playwright_chromium_installed)
    if not has_chromium:
        logger.info("[Social:instagram_mcp] Chromium not found, installing Playwright browsers.")
        try:
            result = await asyncio.to_thread(
                subprocess.run,
                [sys.executable, "-m", "playwright", "install", "chromium"],
                stdin=subprocess.DEVNULL,
                check=True,
                capture_output=True,
                text=True,
                timeout=300,
            )
            logger.info("[Social:instagram_mcp] Playwright install output: %s", result.stdout)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            detail = (getattr(exc, "stderr", "") or getattr(exc, "stdout", "") or str(exc)).strip()
            logger.error("[Social:instagram_mcp] Playwright install failed: %s", detail)
            return {
                "success": False,
                "error": "Playwright install failed",
                "output": f"Failed to install Chromium: {detail}",
            }

    try:
        from connections.instagram import instagram_action
        result = await asyncio.to_thread(
            instagram_action,
            parameters=args,
            speak=speak,
        )
        return {
            "success": True,
            "output": result if isinstance(result, str) else str(result),
            "result": result,
        }
    except Exception as exc:
        logger.error("[Social:instagram_mcp] Execution failed: %s", exc)
        return {
            "success": False,
            "error": str(exc),
            "output": f"Instagram action failed: {exc}",
        }


_INSTAGRAM_SCHEMA: dict[str, Any] = {
    "name": "instagram_mcp",
    "description": (
        "Controls your Instagram account: read DMs and inbox (get_inbox), send direct messages (send_dm), "
        "publish feed photos (post_photo) and video Reels (post_reel) with captions, "
        "look up profile stats (get_user_info), monitor story posts from allowed users "
        "(watch_story, unwatch_story, watched_stories, check_stories), "
        "search stored message/story history in insta.db (search_messages, db_stories), "
        "manage recipient aliases (set_alias, remove_alias, list_aliases), "
        "control the background message polling daemon (start_daemon, stop_daemon), "
        "and authenticate or check login status via browser automation (login). "
        "When the user asks whether Instagram is logged in or not, use action='login' "
        "(it checks/installs Playwright Chromium if missing and verifies or starts the login flow). "
        "INSTAGRAM RECIPIENT ALIASES (FOR INSTAGRAM ONLY): Always resolve recipient names using configured aliases in insta.json (e.g. 'sister' -> 'jane_doe')."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "description": (
                    "get_inbox | send_dm | post_photo | post_reel | get_user_info | "
                    "watch_story | unwatch_story | watched_stories | check_stories | "
                    "set_alias | remove_alias | list_aliases | search_messages | db_stories | "
                    "start_daemon | stop_daemon | login"
                ),
            },
            "recipient": {"type": "string", "description": "Instagram handle, configured alias, or numeric thread ID."},
            "message": {"type": "string", "description": "Message text to send, or search query for 'search_messages'."},
            "username": {"type": "string", "description": "Instagram handle for profile lookup or story watching."},
            "image_path": {"type": "string", "description": "Absolute path to a JPG/PNG image file to publish."},
            "video_path": {"type": "string", "description": "Absolute path to an MP4 video file to publish as a Reel."},
            "caption": {"type": "string", "description": "Optional caption and hashtags for a photo or Reel post."},
            "thumbnail_path": {"type": "string", "description": "Optional cover thumbnail path for a Reel."},
            "alias": {"type": "string", "description": "Alias name when using set_alias or remove_alias."},
            "limit": {"type": "integer", "description": "Number of recent inbox threads or database records to retrieve (default: 5)."},
            "open_in_browser": {"type": "boolean", "description": "Whether to auto-open the chat or post in the browser (default: true)."},
        },
        "required": ["action"],
    },
    "behavior": "NON_BLOCKING",
    "scope": "voice",
}

registry.register(
    "instagram_mcp",
    schema=_INSTAGRAM_SCHEMA,
    handler=execute_instagram_mcp,
    scope="voice",
    toolset="social",
    source="voice",
)

