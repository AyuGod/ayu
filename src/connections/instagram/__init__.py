"""
connections/instagram package
═══════════════════════════════════════════════════════════════════════════════
Production-Grade Instagram Model Context Protocol (MCP), Autonomous Browser
Engine, and Persistent SQLite Intelligence Database (insta.db) for Luna.
"""

from .auth import (
    fetch_hermes_whatsapp_2fa_code,
    generate_totp_code,
    launch_browser_login,
    solve_text_captcha_with_gemini,
)
from .browser import BrowserInstagramWorker
from .config import (
    BASE_DIR,
    BROWSER_PROFILE_DIR,
    CONFIG_PATH,
    DEFAULT_UNIFIED_CONFIG,
    INSTA_CACHE_DIR,
    INSTA_CONFIG_DIR,
    INSTA_DB_PATH,
    LOG_PATH,
    ROOT_INSTA_DB_PATH,
    SESSION_PATH,
    STORY_CACHE_PATH,
    ig_log,
    load_unified_config,
    save_unified_config,
)
from .database import (
    InstagramDB,
    get_all_threads,
    get_insta_db,
    get_known_insta_message_hashes,
    get_thread_by_id,
    get_thread_by_user,
    get_thread_watermark,
    is_insta_message_recorded,
    normalize_msg_keys,
    record_insta_message,
    record_insta_messages_batch,
    record_insta_profile,
    record_insta_story,
    record_messages_batch,
    record_thread,
    set_thread_watermark,
)
from .exceptions import InstagramSessionExpired
from .mcp import (
    MCP_TOOLS,
    TOOL,
    instagram_action,
    instagram_mcp,
    run_mcp_stdio,
)
from .service import InstagramService
from .utils import kill_browser_processes, speak_native

__all__ = [
    # Config & Paths
    "BASE_DIR",
    "INSTA_CONFIG_DIR",
    "INSTA_CACHE_DIR",
    "SESSION_PATH",
    "BROWSER_PROFILE_DIR",
    "LOG_PATH",
    "STORY_CACHE_PATH",
    "INSTA_DB_PATH",
    "ROOT_INSTA_DB_PATH",
    "DEFAULT_UNIFIED_CONFIG",
    "CONFIG_PATH",
    "ig_log",
    "load_unified_config",
    "save_unified_config",
    # Database
    "InstagramDB",
    "get_insta_db",
    "record_insta_message",
    "record_messages_batch",
    "record_insta_messages_batch",
    "record_insta_story",
    "record_insta_profile",
    "is_insta_message_recorded",
    "get_known_insta_message_hashes",
    "normalize_msg_keys",
    "get_thread_watermark",
    "set_thread_watermark",
    "record_thread",
    "get_thread_by_id",
    "get_thread_by_user",
    "get_all_threads",
    # Exceptions & Utilities
    "InstagramSessionExpired",
    "kill_browser_processes",
    "speak_native",
    # Auth
    "generate_totp_code",
    "fetch_hermes_whatsapp_2fa_code",
    "solve_text_captcha_with_gemini",
    "launch_browser_login",
    # Browser & Service
    "BrowserInstagramWorker",
    "InstagramService",
    # MCP & Tool
    "MCP_TOOLS",
    "TOOL",
    "run_mcp_stdio",
    "instagram_action",
    "instagram_mcp",
]
