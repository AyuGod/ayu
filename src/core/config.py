"""
src/core/config.py
═══════════════════════════════════════════════════════════════════════════════
Central Configuration Path & Resource Locator for AYU.

Locates and provides canonical paths to:
  • Project root (Z:\\A.Y.U.bkp)
  • Primary action configs: .config/config
  • Sub-configurations (user, insta, plugins, sdk, skills, etc.)
  • Safe JSON config read/write helpers for any action module.
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Project & Directory Resolution
# ---------------------------------------------------------------------------

# Resolve repository root (supports AYU_PROJECT_ROOT env override)
_ENV_ROOT = os.environ.get("AYU_PROJECT_ROOT")
if _ENV_ROOT and Path(_ENV_ROOT).is_dir():
    PROJECT_ROOT = Path(_ENV_ROOT).resolve()
else:
    # __file__ is in src/core/config.py -> parent: core, parent.parent: src, parent.parent.parent: PROJECT_ROOT
    PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

# Virtual environment Python executable (falls back to current interpreter)
VENV_PYTHON = PROJECT_ROOT / ".venv" / "Scripts" / "python.exe"
if not VENV_PYTHON.is_file():
    VENV_PYTHON = Path(sys.executable)

# Ensure project root and 'src' are discoverable on sys.path
SRC_DIR = PROJECT_ROOT / "src"
CORE_DIR = SRC_DIR / "core"
PACKAGES_DIR = SRC_DIR / "packages"
ACTIONS_DIR = SRC_DIR / "actions"
ASSETS_DIR = PROJECT_ROOT / "assets"
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
TESTS_DIR = PROJECT_ROOT / "tests"
SECRETS_DIR = PROJECT_ROOT / "secrets"

# Load .env variables if present
ENV_FILE = PROJECT_ROOT / ".env"
_ENV_FILE = ENV_FILE
if ENV_FILE.is_file():
    try:
        from dotenv import load_dotenv
        load_dotenv(_ENV_FILE, override=False)
    except ImportError:
        pass

for _p in (str(PROJECT_ROOT), str(SRC_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# Base .config directory
DOT_CONFIG_DIR = PROJECT_ROOT / ".config"

# Target .config/config directory (canonical actions & integrations config root)
CONFIG_DIR = DOT_CONFIG_DIR / "config"
ACTIONS_CONFIG_DIR = CONFIG_DIR

# Standard subdirectories inside .config/config
AI_CONFIG_DIR = CONFIG_DIR / "ai"
THRESHOLDS_FILE = AI_CONFIG_DIR / "thresholds.json"
AI_SETTINGS_FILE = AI_CONFIG_DIR / "settings.json"
WEIGHTS_FILE = AI_CONFIG_DIR / "weights.json"
AGENT_DATA_DIR = AI_CONFIG_DIR / "agent"
AGENT_DB_PATH = AGENT_DATA_DIR / "agent_runs.db"
AGENT_SESSION_SEARCH_DB_PATH = AGENT_DATA_DIR / "session_search.db"
AGENT_ARCHIVE_DIR = AGENT_DATA_DIR / "archives"
AGENT_MEMORY_DIR = AGENT_DATA_DIR / "memory"
AGENT_EXEC_CACHE_DIR = AGENT_DATA_DIR / "exec_cache"
AGENT_EXEC_SPILL_DIR = AGENT_DATA_DIR / "exec_spill"
AGENT_SPILL_DIR = AGENT_DATA_DIR / "spill"
AGENT_CHECKPOINTS_DIR = AGENT_DATA_DIR / "checkpoints"
USER_CONFIG_DIR = CONFIG_DIR / "user"
INSTA_CONFIG_DIR = CONFIG_DIR / "insta"
INSTA_CACHE_DIR = INSTA_CONFIG_DIR / ".cache"
WHATSAPP_CONFIG_DIR = CONFIG_DIR / "whatsapp"

# Standard file paths
SETTINGS_FILE = USER_CONFIG_DIR / "app_settings.json"
ROOT_SETTINGS_FILE = CONFIG_DIR / "app_settings.json"
LOCATION_CACHE_FILE = USER_CONFIG_DIR / "device_location_cache.json"
WHATSAPP_CONFIG_FILE = WHATSAPP_CONFIG_DIR / "whatsapp.json"

# Broader subsystem paths under src/packages, .config, .cache, and .logs
PLUGINS_DIR = PACKAGES_DIR / "plugins"
SDK_DIR = PACKAGES_DIR / "sdk"
TERMINAL_SDK_ROOT = SDK_DIR / "terminal"
TERMINAL_SDK_SRC = TERMINAL_SDK_ROOT / "src"
SKILLS_DIR = PACKAGES_DIR / "skills"
CREATED_SKILLS_DIR = SKILLS_DIR / "created"
CREATED_SCRIPTS_DIR = PACKAGES_DIR / "scripts"
CREATED_SKILLS_DIR.mkdir(parents=True, exist_ok=True)
CREATED_SCRIPTS_DIR.mkdir(parents=True, exist_ok=True)
MODELS_DIR = DOT_CONFIG_DIR / "models"
MODELS_DIR.mkdir(parents=True, exist_ok=True)
MEDIAPIPE_MODELS_DIR = MODELS_DIR / "mediapipe"
FACE_LANDMARKER_MODEL_PATH = MEDIAPIPE_MODELS_DIR / "face_landmarker.task"
HAND_LANDMARKER_MODEL_PATH = MEDIAPIPE_MODELS_DIR / "hand_landmarker.task"
SILERO_VAD_MODEL_PATH = MODELS_DIR / "silero_vad.onnx"
SPEAKER_VERIFIER_MODEL_PATH = MODELS_DIR / "voxceleb_CAM2B_LM.onnx"
SEMANTIC_EMBEDDER_DIR = MODELS_DIR / "multilingual-e5-small"
INTENT_CLASSIFIER_MAP_FALLBACK = MODELS_DIR / "intent_classifier.map"

CACHE_DIR = PROJECT_ROOT / ".cache"
MCP_STORAGE_DIR = CACHE_DIR / ".mcp"

DOT_LOGS_DIR = PROJECT_ROOT / ".logs"
AYU_DIR = DOT_LOGS_DIR / ".ayu"
LOGS_DIR = AYU_DIR / "logs"
STATE_DIR = DOT_LOGS_DIR / ".state"
LIVE_SESSION_STATE_FILE = STATE_DIR / "live-session.json"
PIDS_FILE = AYU_DIR / "pids.json"
STATE_FILE = AYU_DIR / "state.json"
DELIVERABLES_DIR = AYU_DIR / "deliverables"
AGENT_WORKSPACE_DIR = AYU_DIR / "workspace"
CALL_REPORTS_DIR = DELIVERABLES_DIR / "call_reports"
STUDY_SESSIONS_DIR = DELIVERABLES_DIR / "study_sessions"
STUDY_HISTORY_FILE = STUDY_SESSIONS_DIR / "study_history.json"
COGNITIVE_LOG_FILE = LOGS_DIR / "cognitive.jsonl"
AMBIENT_SPEECH_LOG_FILE = LOGS_DIR / "ambient_speech.jsonl"
APP_MAP_EVOLUTION_LOG = LOGS_DIR / "app_map_evolution.log"
INFORMATIVE_DETECTOR_LOG = LOGS_DIR / "informative_detector.jsonl"
DASH_TS_PID_FILE = PROJECT_ROOT / ".dash_ts.pid"

# Overseer Central Logs (.logs/.overseer)
OVERSEER_LOGS_DIR = DOT_LOGS_DIR / ".overseer"
OVERSEER_DASH_DIR = OVERSEER_LOGS_DIR / "dash"
OVERSEER_DASH_LAST_DIR = OVERSEER_DASH_DIR / "last"
OVERSEER_DASH_LAST_JSON = OVERSEER_DASH_LAST_DIR / "last_crash_report.json"
OVERSEER_DASH_LAST_MD = OVERSEER_DASH_LAST_DIR / "last_crash_report.md"

OVERSEER_GLOBE_DIR = OVERSEER_LOGS_DIR / "globe"
OVERSEER_GLOBE_LAST_DIR = OVERSEER_GLOBE_DIR / "last"
OVERSEER_GLOBE_LAST_JSON = OVERSEER_GLOBE_LAST_DIR / "last_crash_report.json"
OVERSEER_GLOBE_LAST_MD = OVERSEER_GLOBE_LAST_DIR / "last_crash_report.md"
OVERSEER_DUMPS_DIR = OVERSEER_LOGS_DIR / "dumps"

# Ensure core configuration directories exist
CONFIG_DIR.mkdir(parents=True, exist_ok=True)
USER_CONFIG_DIR.mkdir(parents=True, exist_ok=True)

# ---------------------------------------------------------------------------
# AYU Package, GUI & TUI Paths
# ---------------------------------------------------------------------------
AYU_PKG_DIR = SRC_DIR / "ayu"
AYU_GUI_DIR = AYU_PKG_DIR / "gui"
AYU_TUI_DIR = AYU_PKG_DIR / "tui"

# ---------------------------------------------------------------------------
# Brain, Cognitive & Memory Paths
# ---------------------------------------------------------------------------
BRAIN_DIR = SRC_DIR / "brain"
COGNITIVE_DIR = BRAIN_DIR / "cognitive"
COGNITIVE_CONFIG_FILE = COGNITIVE_DIR / "config.json"
COGNITIVE_DB_PATH = COGNITIVE_DIR / "cognitive.db"
COGNITIVE_RUNTIME_CONFIG_DIR = DOT_CONFIG_DIR / "cognitive"
COGNITIVE_KNOBS_FILE = COGNITIVE_RUNTIME_CONFIG_DIR / "knobs.json"
COGNITIVE_JOURNAL_FILE = AYU_DIR / "cognitive_journal.jsonl"
MGC_DIR = DOT_CONFIG_DIR / "mgc"
PHONE_NOTIF_SEEN_FILE = LOGS_DIR / "phone_notif_seen.json"
COGNITIVE_DAEMON_DIR = COGNITIVE_DIR / "daemon"
APP_MAP_FILE = COGNITIVE_DAEMON_DIR / "app.map"
APP_MAP_ALT_FILE = COGNITIVE_DIR / "config" / "app.map"

MEMORY_DIR = BRAIN_DIR / "memory"
ROUTINE_DIR = MEMORY_DIR / "routine"
DAILY_ROUTINE_FILE = ROUTINE_DIR / "daily_routine.json"
MEMORY_VAULT_DIR = MEMORY_DIR / "vault"
MEMORY_DB_PATH = MEMORY_VAULT_DIR / "memory.db"
MEMORY_MAP_PATH = MEMORY_VAULT_DIR / "memory.map"
USER_VAULT_FILE = MEMORY_VAULT_DIR / "raw" / "USER.md"
INSTA_DB_PATH = MEMORY_VAULT_DIR / "social" / "insta.db"
ROOT_INSTA_DB_PATH = PROJECT_ROOT / "insta.db"

AWARENESS_DIR = BRAIN_DIR / "awareness"
PROACTIVE_DIR = AWARENESS_DIR / "proactive"
PROACTIVE_HOOKS_DIR = PROACTIVE_DIR / "hooks"
PROACTIVE_SENSORY_DIR = PROACTIVE_DIR / "sensory"
PROACTIVE_COMMUNICATION_DIR = PROACTIVE_DIR / "communication"
PROACTIVE_MEMORY_DIR = PROACTIVE_DIR / "memory"
PROACTIVE_SYSTEM_DIR = PROACTIVE_DIR / "system"
PROACTIVE_ENVIRONMENTAL_DIR = PROACTIVE_DIR / "environmental"
PROACTIVE_TEMPORAL_DIR = PROACTIVE_DIR / "temporal"
PROACTIVE_DELIVERY_DIR = PROACTIVE_DIR / "delivery"

PROACTIVE_CONFIG_FILE = CONFIG_DIR / "proactive_policy.json"
PROACTIVE_RULES_FILE = USER_CONFIG_DIR / "proactive_rules.json"
PROACTIVE_STATE_FILE = STATE_DIR / "proactive_state.json"
PROACTIVE_EMOTION_FILE = STATE_DIR / "proactive_emotion.json"
PROACTIVE_EVENTS_LOG = LOGS_DIR / "proactive_events.jsonl"
PROACTIVE_REASONING_LOG = LOGS_DIR / "proactive_reasoning.jsonl"
CORE_SITUATION_FILE = CORE_DIR / "situation.py"

# ---------------------------------------------------------------------------
# Connections & Instagram Subsystem Paths
# ---------------------------------------------------------------------------
CONNECTIONS_DIR = SRC_DIR / "connections"
SOCIAL_MEDIA_MAP_FILE = CONNECTIONS_DIR / "socialmedia.map"
INSTAGRAM_DIR = CONNECTIONS_DIR / "instagram"
INSTAGRAM_MCP_SCRIPT = CONNECTIONS_DIR / "instagram_mcp.py"
INSTA_SESSION_PATH = INSTA_CACHE_DIR / "ig_session.json"
INSTA_BROWSER_PROFILE_DIR = INSTA_CACHE_DIR / "ig_browser_profile"
INSTA_LOG_PATH = INSTA_CACHE_DIR / "ig_debug.log"
INSTA_STORY_CACHE_PATH = INSTA_CACHE_DIR / "ig_seen_stories.json"

# ---------------------------------------------------------------------------
# Dashboard & Overseer Paths
# ---------------------------------------------------------------------------
DASHBOARD_DIR = SRC_DIR / "dashboard.ts"
DASHBOARD_TS_DIR = DASHBOARD_DIR
DASHBOARD_WEB_DIR = DASHBOARD_DIR / "web"
DASHBOARD_CHAT_DIR = DASHBOARD_DIR / "chat"
DASHBOARD_OVERSEER_DIR = DASHBOARD_DIR / ".overseer"
DASHBOARD_COMPILED_DIR = DASHBOARD_DIR / "compiled"
DASHBOARD_TS_WEB_DIR = DASHBOARD_WEB_DIR
DASHBOARD_TS_CHAT_DIR = DASHBOARD_CHAT_DIR
DASHBOARD_TS_OVERSEER_DIR = DASHBOARD_OVERSEER_DIR
DASHBOARD_TS_COMPILED_DIR = DASHBOARD_COMPILED_DIR

# ---------------------------------------------------------------------------
# Assets & Globe Paths
# ---------------------------------------------------------------------------
GLOBE_DIR = ASSETS_DIR / "globe"
GLOBE_HOOKS_DIR = GLOBE_DIR / "hooks"
GLOBE_WEB_DIR = GLOBE_DIR / "web"
GLOBE_CORE_DIR = GLOBE_DIR / "core"
GLOBE_SHADERS_DIR = GLOBE_DIR / "shaders"
GLOBE_COMPILED_DIR = GLOBE_DIR / "compiled"
GLOBE_CACHE_DIR = GLOBE_DIR / ".caches"
GLOBE_CATALOGS_DIR = GLOBE_DIR / "catalogs"
GLOBE_CONFIG_DIR = CONFIG_DIR / "globe"
GLOBE_SATELLITES_JSON = GLOBE_CATALOGS_DIR / "satellites.json"
GLOBE_ACTIVE_SATELLITES_JSON = GLOBE_CONFIG_DIR / "active_satellites.json"
GLOBE_STATE_JSON = GLOBE_CONFIG_DIR / "globe_state.json"
GLOBE_SAVED_PLACES_JSON = GLOBE_CONFIG_DIR / "saved_places.json"
GLOBE_RUNNER_SCRIPT = ACTIONS_DIR / "globe.py"
GLOBE_OVERSEER_DIR = OVERSEER_GLOBE_DIR
GLOBE_OVERSEER_LAST_DIR = OVERSEER_GLOBE_LAST_DIR
GLOBE_OVERSEER_HISTORY_DIR = OVERSEER_GLOBE_DIR

# ---------------------------------------------------------------------------
# Speech, Filters & Face Paths
# ---------------------------------------------------------------------------
SPEECH_DIR = SRC_DIR / "speech"
SPEECH_FILTERS_DIR = SPEECH_DIR / "filters"
SPEECH_LEGACY_VAD_MODEL_PATH = SPEECH_DIR / "models" / "silero_vad.onnx"
INTENT_CLASSIFIER_MAP_PATH = SPEECH_FILTERS_DIR / "intent_classifier.map"
SPEECH_TELEMETRY_DIR = SPEECH_FILTERS_DIR / ".telemetry"
SPEECH_TELEMETRY_LOG_FILE = SPEECH_TELEMETRY_DIR / "addressee_events.jsonl"
INTENT_LEARNED_WEIGHTS_FILE = SPEECH_TELEMETRY_DIR / "learned_weights.json"
SEMANTIC_HEAD_FILE = SPEECH_TELEMETRY_DIR / "semantic_head.json"
SEMANTIC_MEMORY_FILE = SPEECH_TELEMETRY_DIR / "semantic_memory.npz"
VOICEPRINTS_DIR = SPEECH_FILTERS_DIR / ".voiceprints"
FACE_DIR = SRC_DIR / "face"

# ---------------------------------------------------------------------------
# Helpers, Providers & MGC Paths
# ---------------------------------------------------------------------------
HELPERS_DIR = SRC_DIR / "helpers"
LEARNING_DB_DIR = HELPERS_DIR / "ai" / "learning" / ".db"
LEARNING_DB_PATH = LEARNING_DB_DIR / "learning.db"
PROVIDERS_DIR = SRC_DIR / "providers"
MGC_PKG_DIR = SRC_DIR / "mgc"
MGC_DIR = DOT_CONFIG_DIR / "mgc"

# ---------------------------------------------------------------------------
# Tools, MCP & Registry Paths
# ---------------------------------------------------------------------------
TOOLS_DIR = SRC_DIR / "tools"
TOOLS_MCP_DIR = TOOLS_DIR / "mcp"
MCP_CONFIG_FILE = TOOLS_MCP_DIR / "mcp_config.json"
MCP_CACHED_DECLARATIONS_FILE = TOOLS_MCP_DIR / "cached_declarations.json"
WHATSAPP_MCP_DIR = TOOLS_MCP_DIR / "whatsapp-mcp"
WHATSAPP_BRIDGE_DIR = WHATSAPP_MCP_DIR / "whatsapp-bridge"
WHATSAPP_CLIENT_EXE = WHATSAPP_BRIDGE_DIR / "whatsapp-client.exe"
WHATSAPP_MESSAGES_DB = WHATSAPP_BRIDGE_DIR / "store" / "messages.db"
TOOLS_REGISTRY_DIR = TOOLS_DIR / "registry"
TOOLS_REGISTRY_PRIVATE_DIR = TOOLS_REGISTRY_DIR / "private"

# ---------------------------------------------------------------------------
# DRONZER C2 & Mobile Fleet Paths
# ---------------------------------------------------------------------------
SERVER_DIR = SRC_DIR / "server"
DRONZER_SERVER_DIR = SERVER_DIR / "dronzer"
DRONZER_VAULT_DIR = DRONZER_SERVER_DIR / "src" / "vault"
DRONZER_ASSETS_DIR = DRONZER_SERVER_DIR / "assets"

DRONZER_DB_PATH = Path(
    os.environ.get("DRONZER_DB_PATH", DRONZER_VAULT_DIR / "dronzer_c2.db")
)
DRONZER_LOOT_DIR = Path(
    os.environ.get("DRONZER_LOOT_DIR", DRONZER_ASSETS_DIR / "loot")
)
DRONZER_SERVER_URL = os.environ.get("DRONZER_SERVER_URL", "https://api.dronzer.me")
DRONZER_API_KEY = os.environ.get("DRONZER_API_KEY", "")


# ---------------------------------------------------------------------------
# Global User & AI Callsigns
# ---------------------------------------------------------------------------
DEFAULT_USER_CALLSIGN = "Boss"
DEFAULT_BOT_CALLSIGN = "AYU"


def _resolve_callsign(
    env_key: str,
    settings_keys: tuple[str, ...],
    default: str,
) -> str:
    env_val = os.environ.get(env_key, "").strip()
    if env_val:
        return env_val
    p = SETTINGS_FILE
    if p.is_file():
        try:
            with open(p, encoding="utf-8") as f:
                settings = json.load(f)
            if isinstance(settings, dict):
                for k in settings_keys:
                    val = settings.get(k)
                    if isinstance(val, str) and val.strip():
                        return val.strip()
        except Exception:
            pass
    return default


def get_user_callsign() -> str:
    """Return the configured user callsign (env -> app_settings.json -> DEFAULT_USER_CALLSIGN)."""
    return _resolve_callsign(
        "AYU_USER_CALLSIGN",
        ("user_callsign", "user_name", "name", "operator"),
        DEFAULT_USER_CALLSIGN,
    )


def get_bot_callsign() -> str:
    """Return the configured AI/bot callsign (env -> app_settings.json -> DEFAULT_BOT_CALLSIGN)."""
    return _resolve_callsign(
        "AYU_BOT_CALLSIGN",
        ("bot_callsign", "assistant_name", "ai_name"),
        DEFAULT_BOT_CALLSIGN,
    )


def _upsert_env_file(env_path: Path, updates: dict[str, str]) -> None:
    """Insert or update KEY=VALUE lines in a .env file without clobbering other entries."""
    lines: list[str] = []
    if env_path.is_file():
        lines = env_path.read_text(encoding="utf-8", errors="replace").splitlines()
    remaining = dict(updates)
    new_lines: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            k = stripped.split("=", 1)[0].strip()
            if k in remaining:
                val = remaining.pop(k)
                new_lines.append(f"{k}={val}")
                continue
        new_lines.append(line)
    for k, val in remaining.items():
        new_lines.append(f"{k}={val}")
    env_path.parent.mkdir(parents=True, exist_ok=True)
    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")


def set_callsigns(
    *,
    user_callsign: str | None = None,
    bot_callsign: str | None = None,
    persist_env: bool = True,
    persist_settings: bool = True,
    env_path: Path | None = None,
    settings_path: Path | None = None,
) -> tuple[str, str]:
    """Update global USER_CALLSIGN / BOT_CALLSIGN, process env, .env, and app_settings.json."""
    global USER_CALLSIGN, BOT_CALLSIGN

    new_user = (user_callsign or "").strip() or get_user_callsign()
    new_bot = (bot_callsign or "").strip() or get_bot_callsign()

    is_global_target = env_path is None and settings_path is None
    if is_global_target:
        USER_CALLSIGN = new_user
        BOT_CALLSIGN = new_bot
        os.environ["AYU_USER_CALLSIGN"] = new_user
        os.environ["AYU_BOT_CALLSIGN"] = new_bot

    if persist_settings:
        s_path = settings_path or SETTINGS_FILE
        existing = load_json_config(s_path, default={})
        data = dict(existing) if isinstance(existing, dict) else {}
        data["user_callsign"] = new_user
        data["user_name"] = new_user
        data["bot_callsign"] = new_bot
        data["assistant_name"] = new_bot
        save_json_config(s_path, data)

    if persist_env:
        e_path = env_path or ENV_FILE
        _upsert_env_file(
            e_path,
            {"AYU_USER_CALLSIGN": new_user, "AYU_BOT_CALLSIGN": new_bot},
        )

    return new_user, new_bot


USER_CALLSIGN: str = get_user_callsign()
BOT_CALLSIGN: str = get_bot_callsign()


# ---------------------------------------------------------------------------
# Path Helper Functions
# ---------------------------------------------------------------------------

def get_project_root() -> Path:
    """Return the AYU project root directory."""
    return PROJECT_ROOT


def get_config_dir() -> Path:
    """Return the canonical actions config directory (.config/config)."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    return CONFIG_DIR


def get_user_config_dir(ensure: bool = True) -> Path:
    """Return the action user configuration directory (.config/config/user)."""
    if ensure:
        USER_CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    return USER_CONFIG_DIR


def resolve_whatsapp_config_path(workspace_root: Path | None = None) -> Path:
    """Return `WHATSAPP_CONFIG_FILE` (or workspace-relative `.config/config/whatsapp/whatsapp.json`)."""
    if workspace_root is None:
        return WHATSAPP_CONFIG_FILE
    rel = WHATSAPP_CONFIG_FILE.relative_to(PROJECT_ROOT)
    return Path(workspace_root) / rel


def get_config_path(*subpaths: str | Path, ensure_parent: bool = False) -> Path:
    """
    Resolve a relative path inside .config/config.
    
    Example:
        get_config_path("user", "my_settings.json")
        -> Z:\\A.Y.U.bkp\\.config\\config\\user\\my_settings.json
    """
    resolved = CONFIG_DIR.joinpath(*subpaths)
    if ensure_parent:
        resolved.parent.mkdir(parents=True, exist_ok=True)
    return resolved


def ensure_config_dirs() -> None:
    """Ensure all standard config directories exist on disk."""
    for d in (
        CONFIG_DIR,
        USER_CONFIG_DIR,
        INSTA_CONFIG_DIR,
        AI_CONFIG_DIR,
        AGENT_DATA_DIR,
        AGENT_ARCHIVE_DIR,
        AGENT_MEMORY_DIR,
        AGENT_EXEC_CACHE_DIR,
        AGENT_EXEC_SPILL_DIR,
        AGENT_SPILL_DIR,
        AGENT_CHECKPOINTS_DIR,
        AYU_DIR,
        AGENT_WORKSPACE_DIR,
        LOGS_DIR,
        STATE_DIR,
        PROACTIVE_DIR,
        ROUTINE_DIR,
    ):
        d.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# Safe JSON Config I/O Helpers
# ---------------------------------------------------------------------------

def load_json_config(
    path_or_subpath: str | Path,
    default: Any | None = None
) -> Any:
    """
    Load JSON from a file located either by relative subpath within .config/config
    or an absolute Path. Returns `default` if the file doesn't exist or on parse error.
    """
    p = path_or_subpath if isinstance(path_or_subpath, Path) and path_or_subpath.is_absolute() \
        else get_config_path(path_or_subpath)

    if not p.is_file():
        return default

    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json_config(
    path_or_subpath: str | Path,
    data: Any,
    indent: int = 2
) -> bool:
    """
    Safely serialize and write JSON to a file in .config/config or an absolute Path.
    Creates any missing parent directories automatically.
    """
    p = path_or_subpath if isinstance(path_or_subpath, Path) and path_or_subpath.is_absolute() \
        else get_config_path(path_or_subpath)

    try:
        import tempfile

        p.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{p.name}.", suffix=".tmp", dir=str(p.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=indent, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_name, p)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        return True
    except Exception:
        return False

