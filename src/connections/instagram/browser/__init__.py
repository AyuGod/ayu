"""
connections/instagram/browser package
═══════════════════════════════════════════════════════════════════════════════
Persistent Playwright Chromium browser worker and DOM automation engine.
"""

from .launcher import (
    find_browser_executable,
    get_configured_browser_name,
    launch_instagram_browser_context,
)
from .worker import BrowserInstagramWorker

__all__ = [
    "BrowserInstagramWorker",
    "launch_instagram_browser_context",
    "find_browser_executable",
    "get_configured_browser_name",
]
