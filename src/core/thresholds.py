"""
src/core/thresholds.py
═══════════════════════════════════════════════════════════════════════════════
Centralized, mtime hot-reloading thresholds registry backed by:
  `.config/config/ai/thresholds.json`

- Auto-creates `.config/config/ai/thresholds.json` with `DEFAULT_THRESHOLDS` if missing.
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

_THRESHOLD_COMMENTS: dict[tuple[str, str], str] = {
    ("proactive_social", "active_pc_idle_threshold_s"): "Seconds of PC inactivity before user is considered idle",
    ("proactive_social", "urgent_bypass_tom_threshold"): "Urgency score needed to bypass Theory-of-Mind suppression",
    ("proactive_social", "critical_urgency_threshold"): "Score above which an alert is treated as critical",
    ("proactive_social", "post_call_wrapup_min_duration_s"): "Minimum call duration (s) to trigger post-call wrap-up",
    ("proactive_social", "post_call_wrapup_delay_s"): "Wait delay (s) after call ends before speaking wrap-up",
    ("proactive_social", "post_call_wrapup_frustration_abort"): "Frustration level above which post-call wrap-up is skipped",
    ("proactive_social", "base_cooldown_s"): "Default cooldown (s) between proactive alerts on same topic",
    ("proactive_social", "min_voice_gap_s"): "Minimum gap (s) between two spoken proactive turns",
    ("proactive_social", "active_task_voice_min_score"): "Minimum score to speak while user is actively working",
    ("proactive_mood", "frustration_empathy_threshold"): "Frustration score (0-1) to trigger empathy check-in",
    ("proactive_mood", "frustration_empathy_cooldown_s"): "Cooldown (s) between empathy check-ins",
    ("proactive_mood", "victory_peak_frustration_min"): "Prior frustration needed to celebrate a recovery milestone",
    ("proactive_mood", "victory_recovery_max"): "Current frustration ceiling to count as recovered",
    ("proactive_mood", "deep_work_break_after_s"): "Continuous work duration (s) before suggesting a break",
    ("proactive_mood", "morning_start_hour"): "Hour (0-23) when morning orientation window starts",
    ("proactive_mood", "morning_end_hour"): "Hour (0-23) when morning orientation window ends",
    ("proactive_system", "ram_warn_pct"): "PC RAM usage (%) for warning alert (auto-tunable up to 96%)",
    ("proactive_system", "ram_crit_pct"): "PC RAM usage (%) for critical alert (never auto-tuned)",
    ("proactive_system", "ram_warn_cooldown_s"): "Cooldown (s) between RAM warning alerts",
    ("proactive_system", "ram_crit_cooldown_s"): "Cooldown (s) between critical RAM alerts",
    ("proactive_system", "battery_warn_pct"): "Battery (%) for low-battery warning",
    ("proactive_system", "battery_crit_pct"): "Battery (%) for critical battery alert",
    ("proactive_system", "battery_cooldown_s"): "Cooldown (s) between battery alerts",
    ("proactive_environmental", "check_interval_s"): "Interval (s) between weather/hazard/satellite checks",
    ("proactive_environmental", "hazard_radius_km"): "Radius (km) for nearby earthquake/hazard alerts",
    ("proactive_environmental", "earthquake_critical_mag"): "Minimum earthquake magnitude to trigger critical alert",
    ("cognitive_attention", "informative_low_threshold"): "Lower NLI/embedding cutoff for informative chat messages",
    ("cognitive_attention", "informative_high_threshold"): "Upper cutoff to surface chat messages proactively by voice",
    ("cognitive_attention", "escalation_ack_timeout_s"): "Seconds before unacknowledged urgent item escalates",
    ("cognitive_attention", "escalation_critical_stakes"): "Stakes score (0-1) for critical escalation",
    ("cognitive_attention", "hawkes_fdr_q"): "False discovery rate q-value for unusual silence alerts",
    ("cognitive_attention", "hawkes_min_absence_hours"): "Minimum absence hours before flagging unusual silence",
    ("speech_filters", "arbiter_high_threshold"): "Confidence above which addressee gate responds immediately",
    ("speech_filters", "arbiter_low_threshold"): "Confidence below which addressee gate stays silent",
    ("speech_filters", "default_speaker_similarity_threshold"): "Voiceprint cosine similarity threshold for Boss",
    ("speech_filters", "intent_high_threshold"): "Intent score cutoff for direct AI addressing",
    ("speech_filters", "input_idle_threshold_s"): "Keyboard/mouse idle seconds for speech input monitor",
    ("speech_filters", "input_poll_interval_s"): "Polling interval (s) for input activity monitor",
    ("phone_and_ingress", "adb_poll_sec"): "Polling interval (s) for Android ADB bridge",
    ("phone_and_ingress", "browser_dump_interval_s"): "Minimum interval (s) between phone browser UI dumps",
    ("phone_and_ingress", "call_dedup_window_s"): "Window (s) to suppress duplicate incoming call alerts",
    ("phone_and_ingress", "cross_source_mirror_window_s"): "Window (s) to deduplicate phone vs desktop mirror messages",
    ("preference_tuner", "reaction_window_s"): "Seconds after proactive speech to evaluate spoken reaction / barge-in",
    ("preference_tuner", "follow_through_window_s"): "Seconds to wait for app open/reply before silent-ignore check",
    ("preference_tuner", "afk_idle_threshold_s"): "PC idle seconds above which user is treated as AFK (no penalty)",
    ("preference_tuner", "nli_min_confidence"): "Minimum NLI probability to accept a spoken reaction label",
    ("preference_tuner", "nli_min_margin"): "Minimum NLI probability margin over runner-up label",
    ("preference_tuner", "dismiss_streak_trigger"): "Weighted dismiss streak needed before nudging thresholds.json",
    ("preference_tuner", "engage_streak_trigger"): "Positive engagement streak needed to increase responsiveness",
    ("preference_tuner", "ignore_weight"): "Weight per active silent ignore (0.67 => ~3 ignores trigger 1 step)",
    ("preference_tuner", "write_cooldown_s"): "Minimum seconds between automatic writes per event type",
}

_RE_JSONC_COMMENT = re.compile(r'("(?:\\.|[^"\\])*")|//[^\r\n]*')


def _strip_jsonc_comments(text: str) -> str:
    return _RE_JSONC_COMMENT.sub(lambda m: m.group(1) if m.group(1) is not None else "", text)


def _format_thresholds_jsonc(data: dict[str, Any]) -> str:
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
            comment = _THRESHOLD_COMMENTS.get((sec, k), "")
            pad = f"  // {comment}" if comment else ""
            lines.append(f"    {json.dumps(k)}: {json.dumps(v)}{comma}{pad}")
        lines.append(f"  }}{sec_comma}")
    lines.append("}")
    return "\n".join(lines) + "\n"

DEFAULT_THRESHOLDS: dict[str, dict[str, Any]] = {
    "proactive_social": {
        "active_pc_idle_threshold_s": 15.0,
        "urgent_bypass_tom_threshold": 0.90,
        "critical_urgency_threshold": 0.85,
        "post_call_wrapup_min_duration_s": 60.0,
        "post_call_wrapup_delay_s": 10.0,
        "post_call_wrapup_frustration_abort": 0.45,
        "base_cooldown_s": 300.0,
        "min_voice_gap_s": 45.0,
        "active_task_voice_min_score": 0.45,
    },
    "proactive_mood": {
        "frustration_empathy_threshold": 0.62,
        "frustration_empathy_cooldown_s": 1200.0,
        "victory_peak_frustration_min": 0.55,
        "victory_recovery_max": 0.25,
        "deep_work_break_after_s": 5400.0,
        "morning_start_hour": 6,
        "morning_end_hour": 10,
    },
    "proactive_system": {
        "ram_warn_pct": 92.0,
        "ram_crit_pct": 95.0,
        "ram_warn_cooldown_s": 300.0,
        "ram_crit_cooldown_s": 120.0,
        "battery_warn_pct": 15,
        "battery_crit_pct": 7,
        "battery_cooldown_s": 900.0,
    },
    "proactive_environmental": {
        "check_interval_s": 900.0,
        "hazard_radius_km": 400.0,
        "earthquake_critical_mag": 5.5,
    },
    "cognitive_attention": {
        "informative_low_threshold": 0.28,
        "informative_high_threshold": 0.74,
        "escalation_ack_timeout_s": 180.0,
        "escalation_critical_stakes": 0.85,
        "hawkes_fdr_q": 0.05,
        "hawkes_min_absence_hours": 0.5,
    },
    "speech_filters": {
        "arbiter_high_threshold": 0.75,
        "arbiter_low_threshold": 0.45,
        "default_speaker_similarity_threshold": 0.28,
        "intent_high_threshold": 0.75,
        "input_idle_threshold_s": 30.0,
        "input_poll_interval_s": 2.0,
    },
    "phone_and_ingress": {
        "adb_poll_sec": 1.5,
        "browser_dump_interval_s": 4.0,
        "call_dedup_window_s": 60.0,
        "cross_source_mirror_window_s": 30.0,
    },
    "preference_tuner": {
        "reaction_window_s": 20.0,
        "follow_through_window_s": 90.0,
        "afk_idle_threshold_s": 45.0,
        "nli_min_confidence": 0.48,
        "nli_min_margin": 0.12,
        "dismiss_streak_trigger": 2,
        "engage_streak_trigger": 3,
        "ignore_weight": 0.67,
        "write_cooldown_s": 60.0,
    },
}

_LOCK = threading.RLock()
_CACHED_PATH: Path | None = None
_CACHED_MTIME: float = -1.0
_CACHED_DATA: dict[str, Any] = {}


def _resolve_thresholds_path(path: Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    try:
        from core.config import THRESHOLDS_FILE

        return Path(THRESHOLDS_FILE)
    except Exception:
        return Path(__file__).resolve().parents[2] / ".config" / "config" / "ai" / "thresholds.json"


def _merge_defaults(user_data: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(DEFAULT_THRESHOLDS)
    for sec, vals in user_data.items():
        if isinstance(vals, dict) and isinstance(merged.get(sec), dict):
            merged[sec].update(vals)
        elif isinstance(vals, dict):
            merged[sec] = dict(vals)
    try:
        from core.guardrails import sanitize_thresholds_dict

        return sanitize_thresholds_dict(merged)
    except Exception:
        return merged


def load_thresholds(
    *,
    path: Path | None = None,
    ensure_file: bool = True,
) -> dict[str, Any]:
    """Load and hot-reload `.config/config/ai/thresholds.json`, auto-creating defaults if absent."""
    global _CACHED_PATH, _CACHED_MTIME, _CACHED_DATA
    target = _resolve_thresholds_path(path)
    with _LOCK:
        if ensure_file and not target.is_file():
            try:
                from core.config import save_json_config

                save_json_config(target, DEFAULT_THRESHOLDS)
            except Exception:
                try:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(_format_thresholds_jsonc(DEFAULT_THRESHOLDS), encoding="utf-8")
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


def get_threshold(
    section: str,
    key: str,
    default: Any = None,
    *,
    path: Path | None = None,
) -> Any:
    """Return a single threshold value from `thresholds.json` with safe fallback."""
    try:
        data = load_thresholds(path=path, ensure_file=(path is None))
        sec = data.get(section)
        if isinstance(sec, dict) and key in sec:
            return sec[key]
    except Exception:
        pass
    sec_def = DEFAULT_THRESHOLDS.get(section, {})
    if key in sec_def:
        return sec_def[key]
    return default


def save_thresholds(
    data: dict[str, Any],
    *,
    path: Path | None = None,
) -> dict[str, Any]:
    """Sanitize and atomically persist thresholds to `.config/config/ai/thresholds.json`."""
    global _CACHED_PATH, _CACHED_MTIME, _CACHED_DATA
    target = _resolve_thresholds_path(path)
    sanitized = _merge_defaults(data if isinstance(data, dict) else {})
    with _LOCK:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".thresholds_", suffix=".tmp", dir=str(target.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(_format_thresholds_jsonc(sanitized))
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
        _CACHED_DATA = sanitized
        return copy.deepcopy(sanitized)


def update_thresholds(
    updates: dict[str, dict[str, Any]],
    *,
    path: Path | None = None,
) -> dict[str, Any]:
    """Deep-merge partial updates into `thresholds.json`, clamp via guardrails, and save atomically."""
    target = _resolve_thresholds_path(path)
    with _LOCK:
        current = copy.deepcopy(load_thresholds(path=target, ensure_file=True))
        for sec, vals in (updates or {}).items():
            if not isinstance(vals, dict):
                continue
            if isinstance(current.get(sec), dict):
                current[sec].update(vals)
            else:
                current[sec] = dict(vals)
        return save_thresholds(current, path=target)

