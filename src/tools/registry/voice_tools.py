"""
Voice Tool Specifications for AYU (Gemini Live Full-Duplex Multimodal Session).

Defines lightweight, low-latency tools callable during live speech turns:
- Hardware and platform metrics inspection
- Screen and camera multimodal frame capture
- Persistent memory storage and retrieval (USER.md / MEMORIES.md)
- Reversal / undo operations
- Non-blocking handoff to autonomous background developer agents
"""

from __future__ import annotations

from typing import Any, Dict, List

VOICE_TOOL_DEFINITIONS: List[Dict[str, Any]] = [
    {
        "name": "set_focus_mode",
        "description": (
            "Enables or disables AI Focus Mode (neural voice isolation). "
            "When enabled, the system uses deep neural VAD to filter out all mechanical keyboard typing, "
            "background chatter, and room noise, reacting only to clean high-confidence speech. "
            "Call this when the user asks to enter, enable, switch to, exit, leave, or turn off focus mode."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "enabled": {
                    "type": "boolean",
                    "description": "True to activate Focus Mode, False to deactivate.",
                },
                "reason": {
                    "type": "string",
                    "description": "Optional context or user request explanation.",
                },
            },
            "required": ["enabled"],
        },
        "behavior": "NON_BLOCKING",
        "scope": "voice",
    },
    {
        "name": "system_status",
        "description": (
            "Returns current host machine resource metrics (CPU load, RAM usage, platform) AND live status "
            "(running/stopped/crashed, PID, port) of all A.Y.U. managed daemons "
            "(whatsapp-mcp / WhatsApp daemon, run_mgc / MGC gateway, instagram-mcp, pc-monitor, ayu-boot). "
            "ALWAYS call this tool when asked whether WhatsApp daemon, MGC, Instagram MCP, or PC monitor is running; "
            "do NOT use windows_mcp__Process(mode='list') for daemon checks because it only shows the top 20 processes by memory."
        ),
        "parameters": {
            "type": "object",
            "properties": {},
        },
        "behavior": "NON_BLOCKING",
        "scope": "voice",
    },
    {
        "name": "screen_process",
        "description": (
            "Captures the desktop screen or webcam snapshot for visual analysis. "
            "Must be called when the user asks what is on screen, look at camera, or check display."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "angle": {
                    "type": "string",
                    "description": "'screen' to capture desktop display, 'camera' for webcam snapshot.",
                },
                "text": {
                    "type": "string",
                    "description": "Specific question or visual inspection focus.",
                },
            },
        },
        "behavior": "NON_BLOCKING",
        "scope": "voice",
    },
    {
        "name": "save_memory",
        "description": (
            "Records an important fact, preference, or system decision for persistent recall across sessions. "
            "Set target='operator' for facts about the human user/operator (saved to USER.md), "
            "or target='memory' for everything else not related to the operator itself, including codebase, architecture, bugs, notes, and general facts (saved to MEMORIES.md)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "target": {
                    "type": "string",
                    "description": "'operator' for the human user (profile, habits, life facts, family, education) or 'memory' for everything else (codebase, architecture, bugs, notes, general knowledge).",
                    "enum": ["operator", "memory"],
                },
                "section": {
                    "type": "string",
                    "description": "Subtopic or category (e.g., 'identity', 'preferences', 'architecture', 'bugfix').",
                },
                "key": {
                    "type": "string",
                    "description": "Clear title or identifier for the fact (e.g. 'Favorite Editor', 'Python Version').",
                },
                "value": {
                    "type": "string",
                    "description": "The exact fact, preference, or decision to store.",
                },
                "category": {
                    "type": "string",
                    "description": "Legacy fallback category name.",
                },
            },
            "required": ["target", "key", "value"],
        },
        "behavior": "NON_BLOCKING",
        "scope": "voice",
    },
    {
        "name": "recall_memory",
        "description": "Searches stored user preferences, notes, and historical facts across memory vaults.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Search keyword or topic.",
                },
            },
            "required": ["query"],
        },
        "behavior": "NON_BLOCKING",
        "scope": "voice",
    },
    {
        "name": "undo",
        "description": "Reverses the previous reversible system or file modification where supported.",
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "description": "'list' to view history, 'undo' to revert.",
                },
            },
        },
        "behavior": "NON_BLOCKING",
        "scope": "voice",
    },
    {
        "name": "instagram_mcp",
        "description": (
            "Controls your Instagram account: read DMs and inbox (get_inbox), send direct messages (send_dm), "
            "publish feed photos (post_photo) and video Reels (post_reel) with captions, "
            "look up profile stats (get_user_info), monitor story posts from allowed users "
            "(watch_story, unwatch_story, watched_stories, check_stories), "
            "search stored message/story history in insta.db (search_messages, db_stories), "
            "manage recipient aliases (set_alias, remove_alias, list_aliases), "
            "control the background message polling daemon (start_daemon, stop_daemon), "
            "and authenticate via browser automation (login). "
            "INSTAGRAM RECIPIENT ALIASES (FOR INSTAGRAM ONLY): Always resolve recipient names using configured aliases in config/insta.json (e.g. 'sister' -> 'invisibleinreallife', 'girlfriend' -> '_.unkwn_desire._', 'abhishek' -> '_abhishek1610_', 'aman' -> 'aps_aman0001')."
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
                "recipient": {
                    "type": "string",
                    "description": "Instagram handle, configured alias, or numeric thread ID.",
                },
                "message": {
                    "type": "string",
                    "description": "Message text to send, or search query for 'search_messages'.",
                },
                "username": {
                    "type": "string",
                    "description": "Instagram handle for profile lookup or story watching.",
                },
                "image_path": {
                    "type": "string",
                    "description": "Absolute path to a JPG/PNG image file to publish.",
                },
                "video_path": {
                    "type": "string",
                    "description": "Absolute path to an MP4 video file to publish as a Reel.",
                },
                "caption": {
                    "type": "string",
                    "description": "Optional caption and hashtags for a photo or Reel post.",
                },
                "thumbnail_path": {
                    "type": "string",
                    "description": "Optional cover thumbnail path for a Reel.",
                },
                "alias": {
                    "type": "string",
                    "description": "Alias name when using set_alias or remove_alias.",
                },
                "limit": {
                    "type": "integer",
                    "description": "Number of recent inbox threads or database records to retrieve (default: 5).",
                },
                "open_in_browser": {
                    "type": "boolean",
                    "description": "Whether to auto-open the chat or post in the browser (default: true).",
                },
            },
            "required": ["action"],
        },
        "behavior": "NON_BLOCKING",
        "scope": "voice",
    },
    {
        "name": "spawn_dev_agent",
        "description": (
            "Launches an autonomous background developer agent ONLY for complex, multi-step engineering tasks "
            "(e.g. building whole features, multi-file architectural refactoring, running and fixing test suites). "
            "STRICT RULE: NEVER use for simple single-turn tasks, finding or locating files, scanning drives, "
            "running shell commands, or opening apps — use locate_file, search_files, or open_app directly. "
            "Returns immediately while the agent works in the background and announces [DEV_AGENT_DONE] upon completion."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "goal": {
                    "type": "string",
                    "description": "Clear, detailed technical task description for the agent.",
                },
                "max_turns": {
                    "type": "integer",
                    "description": "Maximum number of iterations before timing out (default 15).",
                },
            },
            "required": ["goal"],
        },
        "behavior": "NON_BLOCKING",
        "scope": "voice",
    },
    {
        "name": "open_app",
        "description": (
            "[PRIMARY SOVEREIGN ACTION] Opens, starts, launches, or switches to any desktop application on the computer "
            "or mobile app on connected Android phone (e.g. 'Brave', 'Chrome', 'Spotify', 'Settings', 'VS Code'). "
            "Uses ultra-fast local Win32 execution, 58+ aliases, and app.map caching. Call once per user launch request."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "app_name": {
                    "type": "string",
                    "description": "Exact name or alias of the application (e.g. 'WhatsApp', 'Chrome', 'Spotify', 'Settings', 'VS Code', 'Notepad', 'Calculator').",
                },
                "target": {
                    "type": "string",
                    "description": "Target device environment: 'pc' (desktop computer) or 'phone' (connected smartphone). Defaults to 'auto'.",
                    "enum": ["pc", "phone", "auto"],
                },
            },
            "required": ["app_name"],
        },
        "behavior": "NON_BLOCKING",
        "scope": "voice",
        "tier": "primary_native",
        "mcp_mirror": "windows_mcp__App",
    },
    {
        "name": "device_location",
        "description": (
            "[PRIMARY ACTION] Returns current physical device geolocation (city, region, country, timezone, IP) "
            "using Wi-Fi and IP hardware geolocation with local caching and manual override support. "
            "Use when the user asks where the device/operator is located, current city, or timezone."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "force_refresh": {
                    "type": "boolean",
                    "description": "Force fresh network lookup bypassing disk cache (default: False).",
                },
            },
        },
        "behavior": "NON_BLOCKING",
        "scope": "voice",
        "tier": "primary_native",
        "mcp_mirror": None,
    },
    {
        "name": "call_assistant",
        "description": (
            "[PRIMARY ACTION] Autonomously answers, screens, takes over, or ends live incoming or active voice/video calls "
            "(Discord, WhatsApp, Google Meet, Telegram, Teams, Phone Link, Zoom, Skype, and browser web calls). "
            "Use action='answer' (or 'screen') whenever the user says 'incoming call', 'call aa raha hai', 'pick up', 'answer', or mentions an incoming call (e.g. from Discord, WhatsApp). "
            "Use action='check' or 'status' to verify if a call is currently incoming or ringing. "
            "Use action='take_over' when operator intervenes. "
            "Use action='hang_up' to conclude and disconnect."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "description": "Action to perform: 'answer' / 'screen' (to pick up and talk to caller as AI proxy), 'check' / 'status' (to check if a call is currently incoming or active), 'take_over' (hand call back to operator), 'hang_up' (courteously conclude and disconnect), 'start_auto_pickup' (enable background 10s auto-pickup watcher), or 'stop_auto_pickup'. Defaults to 'answer'.",
                    "enum": ["screen", "answer", "check", "status", "take_over", "hang_up", "start_auto_pickup", "stop_auto_pickup"],
                },
                "delay": {
                    "type": "number",
                    "description": "Seconds to wait before auto-pickup triggers when auto-pickup watcher is enabled (default: 10.0).",
                },
                "app": {
                    "type": "string",
                    "description": "Target call application (e.g. 'Discord', 'WhatsApp', 'Google Meet', 'Teams', 'Phone Link', 'Zoom', 'Skype').",
                },
                "caller": {
                    "type": "string",
                    "description": "Caller name or phone number if available.",
                },
                "message": {
                    "type": "string",
                    "description": "Optional closing message if ending the call.",
                },
            },
            "required": ["action"],
        },
        "behavior": "NON_BLOCKING",
        "scope": "voice",
        "tier": "primary_native",
        "mcp_mirror": None,
    },
    {
        "name": "study_guard",
        "description": (
            "[PRIMARY ACTION] Manages AI StudyGuard & Focus Sentinel study sessions. "
            "Supervises deep work sprints using real-time webcam vision (MediaPipe Face Mesh & Hands) "
            "to detect drowsiness/sleep (Eye Aspect Ratio), anti-doomscroll phone distractions, and desk absence, "
            "or pure Pomodoro timers without camera. "
            "Use action='start' when user asks to study, start a study sprint/session, focus session, or Pomodoro timer. "
            "Use action='stop' to finish session and generate interactive HTML focus report. "
            "Use action='status' to check remaining time or focus efficiency score. "
            "Use action='pause' or 'resume' to pause or resume."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "description": "Action to perform: 'start' (begin sprint), 'stop' (end & generate report), 'status' (check time/score), 'pause', 'resume', 'check_camera'. Defaults to 'start'.",
                    "enum": ["start", "stop", "status", "pause", "resume", "check_camera"],
                },
                "duration": {
                    "type": "integer",
                    "description": "Target duration in minutes (default: 25).",
                },
                "subject": {
                    "type": "string",
                    "description": "Subject, topic, or task being studied (default: 'Deep Focus Sprint').",
                },
                "timer_only": {
                    "type": "boolean",
                    "description": "If true, runs a pure camera-free Pomodoro timer without webcam tracking (default: false).",
                },
                "lofi": {
                    "type": "boolean",
                    "description": "Whether to launch background Lofi focus music stream (default: false).",
                },
            },
            "required": ["action"],
        },
        "behavior": "NON_BLOCKING",
        "scope": "voice",
        "tier": "primary_native",
        "mcp_mirror": None,
    },
    {
        "name": "map_imagery",
        "description": (
            "[PRIMARY ACTION] Fetches crisp, sub-meter street-level and campus satellite imagery "
            "using Mapbox (Maxar optical imagery). Automatically geocodes place names, landmarks, "
            "universities, or coordinates, selects optimal zoom, and saves the high-DPI image "
            "and metadata to .config/.mcp/images/. Use this whenever the user asks for a "
            "satellite image, street map, aerial view, or to show a location on a map."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "location": {
                    "type": "string",
                    "description": "Place name, university, landmark, address, or 'lat, lon' string (e.g. 'Galgotias University').",
                },
                "latitude": {
                    "type": "number",
                    "description": "Optional explicit latitude if known.",
                },
                "longitude": {
                    "type": "number",
                    "description": "Optional explicit longitude if known.",
                },
                "style": {
                    "type": "string",
                    "description": "Map layer style: 'satellite_streets' (satellite + labels, default), 'satellite' (pure aerial), 'streets', 'outdoors', 'dark', or 'light'.",
                    "enum": ["satellite_streets", "satellite", "streets", "outdoors", "dark", "light"],
                },
                "zoom": {
                    "type": "number",
                    "description": "Optional zoom level (0-22). If omitted, dynamically inferred (e.g. 17.5 for campuses/buildings).",
                },
                "show_image": {
                    "type": "boolean",
                    "description": "If true, opens the saved satellite image in the desktop image viewer (default: true when user says 'show me').",
                },
                "marker": {
                    "type": "boolean",
                    "description": "Whether to drop a pin marker at the target location (default: true).",
                },
            },
        },
        "behavior": "NON_BLOCKING",
        "scope": "voice",
        "tier": "primary_native",
        "mcp_mirror": None,
    },
    {
        "name": "open_globe",
        "description": (
            "[PRIMARY ACTION] Opens the interactive A.Y.U. WebGL 2 3D/2D Globe window, "
            "optionally displaying up to 5 real-time NASA Earth-orbiting satellites on launch. "
            "Use whenever the user asks to open the globe, 3D Earth, or view satellites on the globe."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "satellites": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional list of up to 5 NASA satellite names/IDs to track immediately (e.g. ['ISS', 'Aqua', 'Landsat 8']).",
                },
            },
        },
        "behavior": "NON_BLOCKING",
        "scope": "voice",
        "tier": "primary_native",
        "mcp_mirror": None,
    },
    {
        "name": "track_satellites",
        "description": (
            "[PRIMARY ACTION] Tracks up to 5 real-time NASA Earth-orbiting satellites on the A.Y.U. Globe "
            "(in both 3D and 2D modes) using `assets/globe/catalogs/satellites.json` and NASA SSCWeb live positions, "
            "lists/searches available satellites when `list_only=true`, or predicts exact pass/approach ETA over a `location`. "
            "Use whenever the user asks to track, show, find satellites, or ask when a satellite will pass over a city/country."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "satellites": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Up to 5 satellite names or IDs to track (e.g. ['ISS', 'Aqua']).",
                },
                "query": {
                    "type": "string",
                    "description": "Optional search keyword when listing available satellites.",
                },
                "list_only": {
                    "type": "boolean",
                    "description": "If true, lists/searches matching satellites in the catalog without changing active tracking.",
                },
                "hemisphere": {
                    "type": "string",
                    "enum": ["all", "night"],
                    "description": "Set to 'night' to find satellites currently in Earth's night hemisphere.",
                },
                "location": {
                    "type": "string",
                    "description": "Optional country or city (e.g. 'India', 'Japan') to find approaching satellites or predict exact pass ETA for `satellites`.",
                },
                "open_window": {
                    "type": "boolean",
                    "description": "If true, also opens the Globe window if it is not already running (default: true).",
                },
            },
        },
        "behavior": "NON_BLOCKING",
        "scope": "voice",
        "tier": "primary_native",
        "mcp_mirror": None,
    },
    {
        "name": "globe_control",
        "description": (
            "[PRIMARY ACTION] Full AI control over the A.Y.U. WebGL 2 3D/2D Globe window. "
            "IMPORTANT: Only call when the user EXPLICITLY asks to change or view something on the Globe. "
            "Execute ONLY the single requested action — NEVER chain or trigger unrequested actions like focus_flight, "
            "next_earthquake, or next_wildfire. "
            "Use action='fly_to' with location='<city>' and flights=True to show live flights OVER a city/region "
            "(e.g. 'Show me flights over Delhi'). Use action='find_flight_to' ONLY to find which flight is flying TO a destination "
            "(with optional origin/country). "
            "Can fly to any city/landmark/saved-place/coordinates, switch map style or tactical vision shader, "
            "switch 3D/2D/Real-Earth, zoom, toggle layers, focus flights/hazards, chase satellites, or manage saved places."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "description": (
                        "Control action: 'open', 'close', 'fly_to', 'set_style', 'set_vision', 'set_mode', "
                        "'zoom_in', 'zoom_out', 'set_zoom', 'reset', 'set_grid', 'set_atmosphere', 'set_spin', "
                        "'fullscreen', 'satellites_panel', 'track_satellites', 'clear_satellites', 'chase_satellite', "
                        "'chase_night_satellite', 'set_flights', 'focus_flight', 'find_flight_to', 'set_hazards', "
                        "'show_earthquakes', 'show_wildfires', 'show_cyclones', 'show_volcanoes', 'show_all_hazards', "
                        "'focus_earthquake', 'next_earthquake', "
                        "'focus_wildfire', 'next_wildfire', 'focus_cyclone', 'next_cyclone', 'focus_volcano', 'next_volcano', "
                        "'save_place', 'list_places', 'delete_place', 'show_places', 'hide_places', 'toggle_places', 'set_real_earth', "
                        "'real_earth', 'holo_globe', 'clear_cache', 'reload', 'focus', 'get_state'."
                    ),
                },
                "location": {
                    "type": "string",
                    "description": "City, street, landmark, saved place name (e.g. 'Home', 'Office'), or 'lat, lon' to fly to (e.g. 'Tokyo', 'Eiffel Tower'). For saved places like 'Home', pass location='Home' and omit zoom so it flies to exact saved coordinates at max zoom.",
                },
                "lat": {
                    "type": "number",
                    "description": "Target latitude (-85 to 85) for fly_to.",
                },
                "lon": {
                    "type": "number",
                    "description": "Target longitude (-180 to 180) for fly_to.",
                },
                "zoom": {
                    "type": "number",
                    "description": "Zoom level (1.1 to 19.6; >=5.0 enters 2D street tiles, <4.45 returns to 3D).",
                },
                "style": {
                    "type": "string",
                    "enum": ["dark", "street", "satellite", "hybrid"],
                    "description": "Map style to switch to.",
                },
                "mode": {
                    "type": "string",
                    "enum": ["3d", "2d", "toggle"],
                    "description": "View mode: '3d', '2d', or 'toggle'.",
                },
                "grid": {
                    "type": "boolean",
                    "description": "Enable/disable lat-lon graticule grid.",
                },
                "atmosphere": {
                    "type": "boolean",
                    "description": "Enable/disable 3D atmospheric glow.",
                },
                "spin": {
                    "type": "boolean",
                    "description": "Enable/disable 3D auto-rotation.",
                },
                "fullscreen": {
                    "type": "boolean",
                    "description": "Enable/disable fullscreen mode.",
                },
                "satellites_panel": {
                    "type": "boolean",
                    "description": "Open/close the NASA satellites drawer.",
                },
                "satellites": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional list of up to 5 NASA satellites to track.",
                },
                "cache_style": {
                    "type": "string",
                    "description": "Optional style name when clearing disk tile cache.",
                },
                "vision": {
                    "type": "string",
                    "enum": ["normal", "flir", "nvg", "crt"],
                    "description": "Tactical vision shader mode: 'normal', 'flir' (thermal), 'nvg' (night-vision), 'crt'.",
                },
                "flights": {
                    "type": "boolean",
                    "description": "Enable/disable live ADS-B aircraft overlay.",
                },
                "hazards": {
                    "type": "boolean",
                    "description": "Enable/disable live USGS earthquakes & NASA EONET wildfires overlay.",
                },
                "place_name": {
                    "type": "string",
                    "description": "Name of a saved coordinate marker (e.g. 'Home', 'Office') or flight callsign.",
                },
                "real_earth": {
                    "type": "boolean",
                    "description": "True for Real Earth mode (day/night hemisphere, clouds, night city lights), False for default Holo Globe.",
                },
                "origin": {
                    "type": "string",
                    "description": "Origin/boarding city or country for find_flight_to (e.g. 'Delhi', 'India').",
                },
                "country": {
                    "type": "string",
                    "description": "Country airspace to search for flights in find_flight_to (e.g. 'India', 'UK').",
                },
            },
            "required": ["action"],
        },
        "behavior": "NON_BLOCKING",
        "scope": "voice",
        "tier": "primary_native",
        "mcp_mirror": None,
    },
    {
        "name": "focus_satellite",
        "description": (
            "[PRIMARY ACTION] Focuses or chases a specific NASA satellite on the A.Y.U. Globe. "
            "Use mode='2d_lock' when the user asks to focus/lock onto a satellite in 2D view. "
            "Use mode='3d_chase' when the user asks to enable chase mode, 3D chase cam, or cockpit view on a satellite. "
            "Set exit=true to exit focus/chase mode."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "satellite": {
                    "type": "string",
                    "description": "Name or ID of the NASA satellite (e.g. 'ISS', 'Aqua', 'Landsat 8').",
                },
                "mode": {
                    "type": "string",
                    "enum": ["2d_lock", "3d_chase"],
                    "description": "'2d_lock' for 2D top-down orbital lock, '3d_chase' for 3D cockpit chase mode.",
                },
                "exit": {
                    "type": "boolean",
                    "description": "If true, exits satellite focus/chase mode.",
                },
            },
        },
        "behavior": "NON_BLOCKING",
        "scope": "voice",
        "tier": "primary_native",
        "mcp_mirror": None,
    },
    {
        "name": "manage_commitment",
        "description": (
            "Updates or lists tracked commitments/promises from chat or proactive voice reminders. "
            "Use ONLY when the user explicitly responds to complete, dismiss, or reschedule a commitment "
            "(e.g. 'I will send it tomorrow' -> action='reschedule', new_due='tomorrow'). "
            "If the user ignores a reminder or changes topic, do NOT call this tool (commitments auto-snooze 1 hour)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["reschedule", "complete", "dismiss", "snooze", "list"],
                    "description": "Action to perform on the commitment ledger.",
                },
                "commitment_id": {
                    "type": "string",
                    "description": "Commitment ID (from [commitment_ids=...] context) for reschedule/complete/dismiss/snooze.",
                },
                "new_due": {
                    "type": "string",
                    "description": "Natural timeframe ('tomorrow', 'tonight', 'kal 6 pm') or ISO-8601 timestamp when rescheduling.",
                },
                "offset_hours": {
                    "type": "number",
                    "description": "Optional explicit hours from now to snooze/reschedule.",
                },
                "reason": {
                    "type": "string",
                    "description": "Brief note about why the commitment changed.",
                },
            },
            "required": ["action"],
        },
        "behavior": "NON_BLOCKING",
        "scope": "voice",
        "tier": "primary_native",
        "mcp_mirror": None,
    },
    {
        "name": "configure_env",
        "description": (
            "Configure any LLM provider (cloudflare, gemini, openrouter, groq, openai, deepseek, "
            "anthropic, mistral, together, xai, perplexity, cohere, edenai, ollama) or modify any "
            "`.env` key/value on demand. Persists changes to `.env`, updates `os.environ` live, "
            "auto-discovers Cloudflare AI Gateway IDs when possible, resets circuit breakers, "
            "and optionally verifies provider health."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["configure_provider", "set", "get", "list", "unset"],
                    "description": "Operation: 'configure_provider' (setup provider key/model/priority), 'set' (set .env key), 'get' (read masked value), 'list' (show all providers & .env keys), 'unset' (remove key).",
                },
                "provider": {
                    "type": "string",
                    "description": "Provider name for 'configure_provider' (e.g. 'cloudflare', 'groq', 'openai', 'gemini', 'openrouter', 'anthropic', 'deepseek').",
                },
                "api_key": {
                    "type": "string",
                    "description": "API key or token for the provider.",
                },
                "model": {
                    "type": "string",
                    "description": "Optional preferred default model for the provider.",
                },
                "account_id": {
                    "type": "string",
                    "description": "Optional account ID (e.g. Cloudflare Account ID).",
                },
                "gateway_id": {
                    "type": "string",
                    "description": "Optional gateway ID (e.g. Cloudflare AI Gateway ID).",
                },
                "base_url": {
                    "type": "string",
                    "description": "Optional custom base URL.",
                },
                "priority": {
                    "type": "string",
                    "enum": ["first", "default"],
                    "description": "Set to 'first' to move this provider to the top of LLM_PROVIDER_ORDER.",
                },
                "verify": {
                    "type": "boolean",
                    "description": "Run a live health check after configuring (default: true).",
                },
                "key": {
                    "type": "string",
                    "description": "Environment variable name for 'set', 'get', or 'unset'.",
                },
                "value": {
                    "type": "string",
                    "description": "Environment variable value for 'set'.",
                },
                "entries": {
                    "type": "object",
                    "description": "Optional dictionary of multiple key-value pairs for 'set'.",
                },
            },
            "required": [],
        },
        "behavior": "NON_BLOCKING",
        "scope": "voice",
        "tier": "primary_native",
        "mcp_mirror": None,
    },
]

__all__ = ["VOICE_TOOL_DEFINITIONS"]

