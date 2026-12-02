"""
connections/instagram/mcp/schemas.py
═══════════════════════════════════════════════════════════════════════════════
Tool declarations, input schemas, and metadata for MCP and Luna action discovery.
"""

from __future__ import annotations

from typing import Any, Dict, List

MCP_TOOLS: List[Dict[str, Any]] = [
    {
        "name": "instagram_get_inbox",
        "description": "Checks your Instagram inbox for recent direct messages and conversation threads.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {
                    "type": "integer",
                    "description": "Number of recent threads to retrieve (default: 5)",
                },
                "recipient": {
                    "type": "string",
                    "description": "Optional: filter messages for a specific username or alias (e.g. 'sister')",
                },
            },
        },
    },
    {
        "name": "instagram_get_messages",
        "description": "Reads conversation history and direct messages with a specific person (by Instagram handle, alias like 'sister', or thread ID).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "recipient": {
                    "type": "string",
                    "description": "Instagram handle (e.g. 'invisibleinreallife'), alias (e.g. 'sister'), or numeric thread ID",
                },
                "limit": {
                    "type": "integer",
                    "description": "Number of recent messages to retrieve (default: 10)",
                },
            },
            "required": ["recipient"],
        },
    },
    {
        "name": "instagram_send_dm",
        "description": "Sends an Instagram direct message to a username, alias, or conversation thread, and opens the thread in your browser.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "recipient": {
                    "type": "string",
                    "description": "The Instagram username (e.g. 'john_doe'), alias, or numeric thread ID",
                },
                "message": {
                    "type": "string",
                    "description": "The message text to send",
                },
                "open_in_browser": {
                    "type": "boolean",
                    "description": "Whether to auto-open the chat thread in your browser (default: true)",
                },
            },
            "required": ["recipient", "message"],
        },
    },
    {
        "name": "instagram_post_photo",
        "description": "Publishes a photo directly to your Instagram feed and automatically opens the live post in your browser.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "image_path": {
                    "type": "string",
                    "description": "Absolute path to the JPG or PNG image file",
                },
                "caption": {
                    "type": "string",
                    "description": "Caption text with optional hashtags",
                },
                "open_in_browser": {
                    "type": "boolean",
                    "description": "Whether to auto-open the published post in your browser (default: true)",
                },
            },
            "required": ["image_path"],
        },
    },
    {
        "name": "instagram_post_reel",
        "description": "Publishes a video/Reel directly to your Instagram account and automatically opens the live Reel in your browser.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "video_path": {
                    "type": "string",
                    "description": "Absolute path to the MP4 video file",
                },
                "caption": {
                    "type": "string",
                    "description": "Caption text with optional hashtags",
                },
                "thumbnail_path": {
                    "type": "string",
                    "description": "Optional path to cover image",
                },
                "open_in_browser": {
                    "type": "boolean",
                    "description": "Whether to auto-open the published Reel in your browser (default: true)",
                },
            },
            "required": ["video_path"],
        },
    },
    {
        "name": "instagram_get_user_info",
        "description": "Looks up profile intelligence for any Instagram account (follower count, following, bio, verified status).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "username": {
                    "type": "string",
                    "description": "The Instagram handle to look up (e.g. 'natgeo')",
                }
            },
            "required": ["username"],
        },
    },
]

TOOL_SPEC: Dict[str, Any] = {
    "name": "instagram_mcp",
    "description": (
        "Controls your Instagram account using direct API, autonomous browser automation, and persistent insta.db storage: "
        "read direct messages with a specific person or alias (get_messages, e.g. recipient='sister'), read general inbox conversations (get_inbox), send DMs (send_dm), "
        "publish feed photos (post_photo) and video Reels (post_reel) with captions, "
        "look up profile metrics and follower stats (get_user_info), "
        "monitor and notify when allowed users post stories (watch_story, unwatch_story, watched_stories, check_stories), "
        "query stored message/story history in insta.db (search_messages, db_stories), "
        "and authenticate account via browser automation (login). Automatically logs in using saved credentials in config/insta.json, CAPTCHA solver, and 2FA whenever session is expired or unauthenticated. "
        "INSTAGRAM RECIPIENT ALIASES (FOR INSTAGRAM ONLY): For all Instagram DMs and actions, always resolve recipient names using the user's configured Instagram aliases in config/insta.json (e.g. 'sister' -> 'invisibleinreallife', 'girlfriend' -> '_.unkwn_desire._', 'abhishek' -> '_abhishek1610_', 'aman' -> 'aps_aman0001')."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "get_inbox | get_messages | send_dm | post_photo | post_reel | get_user_info | watch_story | unwatch_story | watched_stories | check_stories | set_alias | remove_alias | list_aliases | search_messages | db_stories | start_daemon | stop_daemon | login",
            },
            "alias": {
                "type": "STRING",
                "description": "Conversational alias name (e.g. 'bro', 'mom') when using 'set_alias' or 'remove_alias'.",
            },
            "recipient": {
                "type": "STRING",
                "description": (
                    "Instagram handle (e.g. 'invisibleinreallife'), configured Instagram alias (e.g. 'sister', 'girlfriend', 'abhishek', 'aman'), or numeric thread ID."
                ),
            },
            "message": {
                "type": "STRING",
                "description": "Message text to send to the recipient, or search query when using 'search_messages'.",
            },
            "image_path": {
                "type": "STRING",
                "description": "Absolute path to a JPG or PNG image file to publish to feed.",
            },
            "video_path": {
                "type": "STRING",
                "description": "Absolute path to an MP4 video file to publish as a Reel.",
            },
            "caption": {
                "type": "STRING",
                "description": "Optional caption and hashtags for photo or Reel post.",
            },
            "thumbnail_path": {
                "type": "STRING",
                "description": "Optional path to cover thumbnail image for Reel.",
            },
            "username": {
                "type": "STRING",
                "description": "Instagram handle to look up for profile intelligence or story watching.",
            },
            "limit": {
                "type": "INTEGER",
                "description": "Number of recent inbox threads or database records to retrieve (default: 5).",
            },
            "open_in_browser": {
                "type": "BOOLEAN",
                "description": "Whether to auto-open the chat or published post in the browser (default: true).",
            },
        },
        "required": ["action"],
    },
}
