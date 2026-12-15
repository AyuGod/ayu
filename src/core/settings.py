"""
src/core/settings.py
═══════════════════════════════════════════════════════════════════════════════
Centralized, mtime hot-reloading feature switches & tunable settings backed by:
  `.config/config/ai/settings.json`

- Auto-creates `.config/config/ai/settings.json` with `DEFAULT_SETTINGS` if missing.
- Deep-merges partial user overrides so omitted keys always fall back to defaults.
- Thread-safe and zero-overhead (cached by file mtime).
"""

from __future__ import annotations

import copy
import json
import os
import re
import tempfile
import threading
from pathlib import Path
from typing import Any

_SETTING_COMMENTS: dict[tuple[str, str], str] = {
    ("preference_tuner", "enabled"): "Master switch for automatic preference & threshold learning",
    ("preference_tuner", "auto_write_thresholds"): "Allow PreferenceAutoTuner to persist learned nudges to thresholds.json",
    ("preference_tuner", "count_barge_in_as_dismiss"): "Treat interrupting AYU mid-alert as a dismiss signal (false by default)",
    ("preference_tuner", "nli_verbal_reaction_enabled"): "Analyze spoken post-alert reactions via multilingual NLI (zero keywords)",
    ("preference_tuner", "cross_device_acted_enabled"): "Treat opening the alerted PC/Phone app or replying as positive ACTED",
    ("preference_tuner", "silent_ignore_enabled"): "Count 90s of no action while active at PC as a soft ignore",
    ("preference_tuner", "skip_silent_ignore_when_afk"): "Never penalize alerts when user is AFK / AWAY (AFK_NO_PENALTY)",
    ("proactive", "voice_enabled"): "Allow proactive alerts to speak aloud when timing/privacy guardrails pass",
    ("proactive", "startup_briefing_enabled"): "Speak startup briefing summary on boot",
    ("proactive", "social_alerts_enabled"): "Enable proactive chat, call, and social message alerts",
    ("proactive", "mood_empathy_enabled"): "Enable frustration/empathy check-ins from mood engine",
    ("proactive", "deep_work_break_nudge_enabled"): "Enable sustained deep-work break reminders",
    ("proactive", "system_resource_alerts_enabled"): "Enable PC RAM, CPU, and battery alerts",
    ("proactive", "environmental_alerts_enabled"): "Enable weather, hazard, and satellite pass alerts",
    ("proactive", "cross_device_tom_enabled"): "Suppress chat alerts when user is already viewing that platform on PC/Phone",
    ("proactive", "speak_routine_notifications"): "Promote routine/low-urgency notifications & emails to Tier 3 voice",
    ("proactive", "speak_short_afk_return"): "Promote short AFK returns (< 300s) to Tier 3 voice",
    ("proactive", "speak_ambient_world_cues"): "Promote mild weather/ambient world cues to Tier 3 voice",
    ("proactive", "speak_memory_associations"): "Promote passive memory associations to Tier 3 voice",
    ("proactive", "speak_quiet_phone_status"): "Promote quiet phone-status pings to Tier 3 voice",
    ("proactive", "speak_in_deep_flow"): "Allow non-critical Tier 3 voice nudges during DEEP_FLOW",
    ("proactive", "speak_in_hard_veto"): "Allow Tier 3 voice nudges during HARD_VETO (in_call, screen_share, password_focus)",
    ("proactive", "speak_in_absolute_veto"): "Allow Tier 3 voice nudges during ABSOLUTE veto (OS DND / privacy lock)",
    ("speech_filters", "addressee_gate_enabled"): "Enable 5-pillar addressee filter (speaker + intent) on voice turns",
    ("speech_filters", "speaker_verification_enabled"): "Enable biometric voiceprint verification in addressee gate",
    ("speech_filters", "wake_word_enabled"): "Enable local wake-word detector",
    ("speech_filters", "semantic_zero_keyword_mode"): "Use zero-keyword neural/NLI intent classification instead of static word lists",
    ("speech_filters", "nn_telemetry_save_audio"): "Save 16 kHz WAV clips for Gate-2 NN turn telemetry labeling",
    ("speech_filters", "nn_telemetry_max_clips"): "Maximum WAV clips retained in .telemetry/clips (0 = unlimited)",
    ("cognitive", "action_gate_enabled"): "Enable Cognitive Security ActionGate before risky/tainted tool calls",
    ("cognitive", "egress_redaction_enabled"): "Scrub secrets and defang dangerous URLs in outbound proactive text",
    ("cognitive", "hawkes_absence_enabled"): "Track unusual silence anomalies for expected contacts/events",
    ("cognitive", "sleep_consolidation_enabled"): "Allow periodic memory consolidation into semantic/epistemic graph",
    ("phone_and_ingress", "adb_phone_bridge_enabled"): "Enable Android ADB phone notification & focus bridge",
    ("phone_and_ingress", "browser_focus_tracking_enabled"): "Track active browser tab/site for cross-device Theory of Mind",
    ("phone_and_ingress", "ignore_persistent_browser_notifications"): "Drop noisy persistent browser notifications (e.g. incognito/media)",
    ("tools", "mcp_tools_enabled"): "Allow external MCP server tools (WhatsApp, Windows-MCP, etc.)",
    ("tools", "preflight_interceptor_enabled"): "Run pre-flight semantic argument/tool normalization before execution",
    ("tools", "doubt_grounding_enabled"): "Run DoubtEngine entity grounding & clarification before risky/ambiguous tools",
    ("tools", "fallback_routing_enabled"): "Enable automatic strict mirror fallback when a primary tool fails",
    ("tools", "exec_tools_enabled"): "Allow shell/terminal command execution tools",
    ("tools", "web_tools_enabled"): "Allow web search, fetch, and browser tools",
    ("tools", "social_tools_enabled"): "Allow messaging/social platform tools (WhatsApp, Instagram, etc.)",
    ("tools", "phone_adb_tools_enabled"): "Allow Android ADB device control tools",
    ("tools", "file_tools_enabled"): "Allow file read/write/edit/delete tools",
    ("tools", "globe_tools_enabled"): "Allow globe/location/satellite tools",
    ("tools", "memory_tools_enabled"): "Allow explicit memory read/write tools",
    ("tools", "system_tools_enabled"): "Allow PC system inspection and process tools",
}

_RE_JSONC_COMMENT = re.compile(r'("(?:\\.|[^"\\])*")|//[^\r\n]*')


def _strip_jsonc_comments(text: str) -> str:
    return _RE_JSONC_COMMENT.sub(lambda m: m.group(1) if m.group(1) is not None else "", text)


def _format_settings_jsonc(data: dict[str, Any]) -> str:
    lines: list[str] = ["{"]
    sections = list(data.items())
    for s_idx, (sec, vals) in enumerate(sections):
        sec_comma = "," if s_idx < len(sections) - 1 else ""
        if not isinstance(vals, dict):
            lines.append(f"  {json.dumps(sec)}: {json.dumps(vals)}{sec_comma}")
            continue
        lines.append(f"  {json.dumps(sec)}: {{")
        items = list(vals.items())
        for k_idx, (k, v) in enumerate(items):
            comma = "," if k_idx < len(items) - 1 else ""
            comment = _SETTING_COMMENTS.get((sec, k), "")
            pad = f"  // {comment}" if comment else ""
            lines.append(f"    {json.dumps(k)}: {json.dumps(v)}{comma}{pad}")
        lines.append(f"  }}{sec_comma}")
    lines.append("}")
    return "\n".join(lines) + "\n"

DEFAULT_SETTINGS: dict[str, dict[str, Any]] = {
    "preference_tuner": {
        "enabled": True,
        "auto_write_thresholds": True,
        "count_barge_in_as_dismiss": False,
        "nli_verbal_reaction_enabled": True,
        "cross_device_acted_enabled": True,
        "silent_ignore_enabled": True,
        "skip_silent_ignore_when_afk": True,
    },
    "proactive": {
        "voice_enabled": True,
        "startup_briefing_enabled": True,
        "social_alerts_enabled": True,
        "mood_empathy_enabled": True,
        "deep_work_break_nudge_enabled": True,
        "system_resource_alerts_enabled": True,
        "environmental_alerts_enabled": True,
        "cross_device_tom_enabled": True,
        "speak_routine_notifications": False,
        "speak_short_afk_return": False,
        "speak_ambient_world_cues": False,
        "speak_memory_associations": False,
        "speak_quiet_phone_status": False,
        "speak_in_deep_flow": False,
        "speak_in_hard_veto": False,
        "speak_in_absolute_veto": False,
    },
    "speech_filters": {
        "addressee_gate_enabled": True,
        "speaker_verification_enabled": True,
        "wake_word_enabled": True,
        "semantic_zero_keyword_mode": True,
        "nn_telemetry_save_audio": True,
        "nn_telemetry_max_clips": 500,
    },
    "cognitive": {
        "action_gate_enabled": True,
        "egress_redaction_enabled": True,
        "hawkes_absence_enabled": True,
        "sleep_consolidation_enabled": True,
    },
    "phone_and_ingress": {
        "adb_phone_bridge_enabled": True,
        "browser_focus_tracking_enabled": True,
        "ignore_persistent_browser_notifications": True,
    },
    "tools": {
        "mcp_tools_enabled": True,
        "preflight_interceptor_enabled": True,
        "doubt_grounding_enabled": True,
        "fallback_routing_enabled": True,
        "exec_tools_enabled": True,
        "web_tools_enabled": True,
        "social_tools_enabled": True,
        "phone_adb_tools_enabled": True,
        "file_tools_enabled": True,
        "globe_tools_enabled": True,
        "memory_tools_enabled": True,
        "system_tools_enabled": True,
    },
}

_LOCK = threading.RLock()
_CACHED_PATH: Path | None = None
_CACHED_MTIME: float = -1.0
_CACHED_DATA: dict[str, Any] = {}


def _resolve_settings_path(path: Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    try:
        from core.config import AI_SETTINGS_FILE

        return Path(AI_SETTINGS_FILE)
    except Exception:
        return Path(__file__).resolve().parents[2] / ".config" / "config" / "ai" / "settings.json"


def _merge_defaults(user_data: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(DEFAULT_SETTINGS)
    for sec, vals in user_data.items():
        if isinstance(vals, dict) and isinstance(merged.get(sec), dict):
            merged[sec].update(vals)
        elif isinstance(vals, dict):
            merged[sec] = dict(vals)
    return merged


def load_settings(
    *,
    path: Path | None = None,
    ensure_file: bool = True,
) -> dict[str, Any]:
    """Load and hot-reload `.config/config/ai/settings.json`, auto-creating defaults if absent."""
    global _CACHED_PATH, _CACHED_MTIME, _CACHED_DATA
    target = _resolve_settings_path(path)
    with _LOCK:
        if ensure_file and not target.is_file():
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(_format_settings_jsonc(DEFAULT_SETTINGS), encoding="utf-8")
            except Exception:
                pass

        try:
            mtime = target.stat().st_mtime if target.is_file() else -1.0
        except OSError:
            mtime = -1.0

        if _CACHED_DATA and _CACHED_PATH == target and mtime == _CACHED_MTIME:
            return _CACHED_DATA

        user_data: dict[str, Any] = {}
        if target.is_file():
            try:
                raw = json.loads(_strip_jsonc_comments(target.read_text(encoding="utf-8")))
                if isinstance(raw, dict):
                    user_data = raw
            except Exception:
                user_data = {}

        _CACHED_DATA = _merge_defaults(user_data)
        _CACHED_PATH = target
        _CACHED_MTIME = mtime
        return _CACHED_DATA


def get_setting(
    section: str,
    key: str,
    default: Any = None,
    *,
    path: Path | None = None,
) -> Any:
    """Return a single setting value from `settings.json` with safe fallback."""
    try:
        data = load_settings(path=path, ensure_file=(path is None))
        sec = data.get(section)
        if isinstance(sec, dict) and key in sec:
            return sec[key]
    except Exception:
        pass
    sec_def = DEFAULT_SETTINGS.get(section, {})
    if key in sec_def:
        return sec_def[key]
    return default


def save_settings(
    data: dict[str, Any],
    *,
    path: Path | None = None,
) -> dict[str, Any]:
    """Atomically persist settings to `.config/config/ai/settings.json`."""
    global _CACHED_PATH, _CACHED_MTIME, _CACHED_DATA
    target = _resolve_settings_path(path)
    merged = _merge_defaults(data if isinstance(data, dict) else {})
    with _LOCK:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".settings_", suffix=".tmp", dir=str(target.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(_format_settings_jsonc(merged))
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, target)
        except Exception:
            try:
                if os.path.exists(tmp_name):
                    os.unlink(tmp_name)
            except OSError:
                pass
            raise

        try:
            _CACHED_MTIME = target.stat().st_mtime
        except OSError:
            _CACHED_MTIME = -1.0
        _CACHED_PATH = target
        _CACHED_DATA = merged
        return copy.deepcopy(merged)


def update_settings(
    updates: dict[str, dict[str, Any]],
    *,
    path: Path | None = None,
) -> dict[str, Any]:
    """Deep-merge partial updates into `settings.json` and save atomically."""
    target = _resolve_settings_path(path)
    with _LOCK:
        current = copy.deepcopy(load_settings(path=target, ensure_file=True))
        for sec, vals in (updates or {}).items():
            if not isinstance(vals, dict):
                continue
            if isinstance(current.get(sec), dict):
                current[sec].update(vals)
            else:
                current[sec] = dict(vals)
        return save_settings(current, path=target)

