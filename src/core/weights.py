"""
src/core/weights.py
═══════════════════════════════════════════════════════════════════════════════
Centralized, real-time tunable weights ledger backed by:
  `.config/config/ai/weights.json` (JSONC with inline `//` comments)

Distinct live-ledger schema per weight:
  {
    "_meta": {"schema": "ayu.weights.v2", "flush_delay_s": 1.5, "total_updates": 0, "last_updated": ""},
    "<section>": {
      "<key>": {"value": 1.0, "base": 1.0, "bounds": [0.5, 1.5], "delta": 0.0, "updates": 0}
    }
  }

Architecture:
  - Instant RAM updates (<0.05 ms) via `schedule_weights_update()`
  - Dirty-debounced atomic disk flush (`flush_delay_s=1.5s`)
  - Clamped by `core.guardrails.clamp_weight()`
"""

from __future__ import annotations

import copy
import datetime
import json
import os
import re
import tempfile
import threading
from pathlib import Path
from typing import Any

DEFAULT_WEIGHTS: dict[str, dict[str, float]] = {
    "proactive_event_score": {
        "severity_weight": 0.45,
        "urgency_weight": 0.35,
        "confidence_weight": 0.20,
    },
    "proactive_category_affinity": {
        "INFORMATIVE_MESSAGE_VOICE": 1.0,
        "SOCIAL_MESSAGE_DELIVERY": 1.0,
        "CONTEXT_THRASH_EMPATHY": 1.0,
        "DEEP_WORK_BREAK_NUDGE": 1.0,
        "HOST_RESOURCE_CRITICAL": 1.0,
        "MORNING_ORIENTATION": 1.0,
        "LATE_NIGHT_CARE": 1.0,
        "END_OF_DAY_WRAPUP": 1.0,
    },
    "frustration_signals": {
        "error_loop": 0.35,
        "ping_pong": 0.25,
        "vocal_stress": 0.30,
        "input_agitation": 0.25,
        "negative_text": 0.45,
        "fatigue_strain": 0.20,
    },
    "speech_intent_weights": {
        "imperative_first": 0.45,
        "imperative_near": 0.30,
        "interrogative": 0.35,
        "system_target": 0.25,
        "followup": 0.40,
        "peer_vocative_penalty": 0.50,
        "peer_idiom_penalty": 0.45,
        "peer_collision_damping": 0.40,
        "actionability_cap": 0.65,
        "baseline_score": 0.25,
    },
}

_WEIGHT_COMMENTS: dict[tuple[str, str], str] = {
    ("proactive_event_score", "severity_weight"): "Weight of event severity in ProactiveEvent.decayed_priority()",
    ("proactive_event_score", "urgency_weight"): "Weight of event urgency in ProactiveEvent.decayed_priority()",
    ("proactive_event_score", "confidence_weight"): "Weight of event confidence in ProactiveEvent.decayed_priority()",
    ("proactive_category_affinity", "INFORMATIVE_MESSAGE_VOICE"): "Real-time affinity multiplier for informative chat voice alerts",
    ("proactive_category_affinity", "SOCIAL_MESSAGE_DELIVERY"): "Real-time affinity multiplier for social message alerts",
    ("proactive_category_affinity", "CONTEXT_THRASH_EMPATHY"): "Real-time affinity multiplier for frustration empathy check-ins",
    ("proactive_category_affinity", "DEEP_WORK_BREAK_NUDGE"): "Real-time affinity multiplier for deep work break nudges",
    ("proactive_category_affinity", "HOST_RESOURCE_CRITICAL"): "Real-time affinity multiplier for RAM/battery warnings",
    ("proactive_category_affinity", "MORNING_ORIENTATION"): "Real-time affinity multiplier for morning briefing",
    ("proactive_category_affinity", "LATE_NIGHT_CARE"): "Real-time affinity multiplier for late-night care reminders",
    ("proactive_category_affinity", "END_OF_DAY_WRAPUP"): "Real-time affinity multiplier for end-of-day wrap-up",
    ("frustration_signals", "error_loop"): "Weight of repeated tool/error loops in frustration score",
    ("frustration_signals", "ping_pong"): "Weight of rapid window thrashing in frustration score",
    ("frustration_signals", "vocal_stress"): "Weight of acoustic vocal stress in frustration score",
    ("frustration_signals", "input_agitation"): "Weight of typing/mouse agitation in frustration score",
    ("frustration_signals", "negative_text"): "Weight of negative spoken/text cues in frustration score",
    ("frustration_signals", "fatigue_strain"): "Weight of sustained session fatigue in frustration score",
    ("speech_intent_weights", "imperative_first"): "Addressee weight when sentence starts with an imperative AI verb",
    ("speech_intent_weights", "imperative_near"): "Addressee weight when imperative AI verb appears near start",
    ("speech_intent_weights", "interrogative"): "Addressee weight for question phrasing",
    ("speech_intent_weights", "system_target"): "Addressee weight when targeting files/terminal/system entities",
    ("speech_intent_weights", "followup"): "Addressee weight for follow-up turn continuity",
    ("speech_intent_weights", "peer_vocative_penalty"): "Penalty when utterance addresses a human peer (e.g. bhai/bro)",
    ("speech_intent_weights", "peer_idiom_penalty"): "Penalty for casual peer-to-peer idioms",
    ("speech_intent_weights", "peer_collision_damping"): "Damping factor when both AI and peer cues collide",
    ("speech_intent_weights", "actionability_cap"): "Cap on combined actionability boost",
    ("speech_intent_weights", "baseline_score"): "Prior baseline intent score before feature adjustments",
}

_RE_JSONC_COMMENT = re.compile(r'("(?:\\.|[^"\\])*")|//[^\r\n]*')
_LOCK = threading.RLock()
_CACHED_PATH: Path | None = None
_CACHED_MTIME: float = -1.0
_CACHED_DATA: dict[str, Any] = {}
_PENDING_UPDATES: dict[str, dict[str, float]] = {}
_PENDING_PATH: Path | None = None
_FLUSH_TIMER: threading.Timer | None = None


def _strip_jsonc_comments(text: str) -> str:
    return _RE_JSONC_COMMENT.sub(lambda m: m.group(1) if m.group(1) is not None else "", text)


def _get_bounds(section: str, key: str) -> list[float]:
    try:
        from core.guardrails import WEIGHT_BOUNDS

        b = WEIGHT_BOUNDS.get(section, {}).get(key)
        if b is not None:
            return [float(b[0]), float(b[1])]
        if section == "speech_intent_weights":
            return [0.0, 1.0]
    except Exception:
        pass
    return [0.0, 2.0]


def _clamp_val(section: str, key: str, value: float) -> float:
    try:
        from core.guardrails import clamp_weight

        return float(clamp_weight(section, key, value))
    except Exception:
        return round(float(value), 4)


def _make_entry(section: str, key: str, value: float, *, base: float | None = None, updates: int = 0) -> dict[str, Any]:
    b_val = round(float(base if base is not None else DEFAULT_WEIGHTS.get(section, {}).get(key, value)), 4)
    c_val = _clamp_val(section, key, value)
    return {
        "value": c_val,
        "base": b_val,
        "bounds": _get_bounds(section, key),
        "delta": round(c_val - b_val, 4),
        "updates": int(max(0, updates)),
    }


def _default_ledger() -> dict[str, Any]:
    out: dict[str, Any] = {
        "_meta": {
            "schema": "ayu.weights.v2",
            "flush_delay_s": 1.5,
            "total_updates": 0,
            "last_updated": "",
        }
    }
    for sec, vals in DEFAULT_WEIGHTS.items():
        out[sec] = {k: _make_entry(sec, k, v, base=v, updates=0) for k, v in vals.items()}
    return out


def _format_weights_jsonc(data: dict[str, Any]) -> str:
    lines: list[str] = ["{"]
    sections = list(data.items())
    for s_idx, (sec, vals) in enumerate(sections):
        sec_comma = "," if s_idx < len(sections) - 1 else ""
        if sec == "_meta" and isinstance(vals, dict):
            lines.append(f'  "_meta": {json.dumps(vals)}{sec_comma}  // Live weight ledger metadata')
            continue
        if not isinstance(vals, dict):
            lines.append(f"  {json.dumps(sec)}: {json.dumps(vals)}{sec_comma}")
            continue
        lines.append(f"  {json.dumps(sec)}: {{")
        items = list(vals.items())
        for k_idx, (k, v) in enumerate(items):
            comma = "," if k_idx < len(items) - 1 else ""
            comment = _WEIGHT_COMMENTS.get((sec, k), "")
            pad = f"  // {comment}" if comment else ""
            lines.append(f"    {json.dumps(k)}: {json.dumps(v)}{comma}{pad}")
        lines.append(f"  }}{sec_comma}")
    lines.append("}")
    return "\n".join(lines) + "\n"


def _resolve_weights_path(path: Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    try:
        from core.config import WEIGHTS_FILE

        return Path(WEIGHTS_FILE)
    except Exception:
        return Path(__file__).resolve().parents[2] / ".config" / "config" / "ai" / "weights.json"


def _merge_defaults(user_data: dict[str, Any]) -> dict[str, Any]:
    merged = _default_ledger()
    meta = user_data.get("_meta")
    if isinstance(meta, dict):
        merged["_meta"]["total_updates"] = int(meta.get("total_updates", 0) or 0)
        merged["_meta"]["last_updated"] = str(meta.get("last_updated", "") or "")

    for sec, vals in user_data.items():
        if sec == "_meta" or not isinstance(vals, dict):
            continue
        sec_dst = merged.setdefault(sec, {})
        for k, raw_entry in vals.items():
            base_def = DEFAULT_WEIGHTS.get(sec, {}).get(k)
            if isinstance(raw_entry, dict):
                val = float(raw_entry.get("value", base_def if base_def is not None else 1.0))
                base = float(raw_entry.get("base", base_def if base_def is not None else val))
                upd = int(raw_entry.get("updates", 0) or 0)
                sec_dst[k] = _make_entry(sec, k, val, base=base, updates=upd)
            elif isinstance(raw_entry, (int, float)):
                val = float(raw_entry)
                base = float(base_def if base_def is not None else val)
                sec_dst[k] = _make_entry(sec, k, val, base=base, updates=0)
    return merged


def load_weights(
    *,
    path: Path | None = None,
    ensure_file: bool = True,
) -> dict[str, Any]:
    """Load and hot-reload `.config/config/ai/weights.json`, auto-creating defaults if absent."""
    global _CACHED_PATH, _CACHED_MTIME, _CACHED_DATA
    target = _resolve_weights_path(path)
    with _LOCK:
        if ensure_file and not target.is_file():
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(_format_weights_jsonc(_default_ledger()), encoding="utf-8")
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


def get_weight(
    section: str,
    key: str,
    default: float = 1.0,
    *,
    path: Path | None = None,
) -> float:
    """Return the numeric `value` for a weight from `weights.json` (in-memory cached)."""
    try:
        data = load_weights(path=path, ensure_file=(path is None))
        sec = data.get(section)
        if isinstance(sec, dict) and key in sec:
            entry = sec[key]
            if isinstance(entry, dict):
                return float(entry.get("value", default))
            return float(entry)
    except Exception:
        pass
    sec_def = DEFAULT_WEIGHTS.get(section, {})
    if key in sec_def:
        return float(sec_def[key])
    return float(default)


def get_weight_entry(
    section: str,
    key: str,
    *,
    path: Path | None = None,
) -> dict[str, Any] | None:
    """Return the full `{value, base, bounds, delta, updates}` ledger entry for a weight."""
    data = load_weights(path=path, ensure_file=(path is None))
    sec = data.get(section)
    if isinstance(sec, dict) and isinstance(sec.get(key), dict):
        return copy.deepcopy(sec[key])
    return None


def save_weights(
    data: dict[str, Any],
    *,
    path: Path | None = None,
) -> dict[str, Any]:
    """Sanitize and atomically persist the weights ledger to `.config/config/ai/weights.json`."""
    global _CACHED_PATH, _CACHED_MTIME, _CACHED_DATA
    target = _resolve_weights_path(path)
    sanitized = _merge_defaults(data if isinstance(data, dict) else {})
    with _LOCK:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".weights_", suffix=".tmp", dir=str(target.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(_format_weights_jsonc(sanitized))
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


def _apply_updates_to_ledger(current: dict[str, Any], updates: dict[str, dict[str, float]]) -> int:
    changed = 0
    for sec, vals in (updates or {}).items():
        if sec == "_meta" or not isinstance(vals, dict):
            continue
        sec_dst = current.setdefault(sec, {})
        for k, raw_v in vals.items():
            prev = sec_dst.get(k)
            prev_upd = int(prev.get("updates", 0)) if isinstance(prev, dict) else 0
            prev_base = (
                float(prev.get("base", raw_v))
                if isinstance(prev, dict)
                else float(DEFAULT_WEIGHTS.get(sec, {}).get(k, raw_v))
            )
            new_entry = _make_entry(sec, k, float(raw_v), base=prev_base, updates=prev_upd + 1)
            sec_dst[k] = new_entry
            changed += 1
    if changed > 0:
        meta = current.setdefault("_meta", {"schema": "ayu.weights.v2", "flush_delay_s": 1.5, "total_updates": 0, "last_updated": ""})
        meta["total_updates"] = int(meta.get("total_updates", 0) or 0) + changed
        meta["last_updated"] = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    return changed


def update_weights(
    updates: dict[str, dict[str, float]],
    *,
    path: Path | None = None,
) -> dict[str, Any]:
    """Merge partial weight updates into the ledger, clamp via guardrails, and save atomically."""
    target = _resolve_weights_path(path)
    with _LOCK:
        current = copy.deepcopy(load_weights(path=target, ensure_file=True))
        _apply_updates_to_ledger(current, updates)
        return save_weights(current, path=target)


def flush_pending_weights() -> None:
    """Immediately flush any queued in-RAM weight updates to disk."""
    global _PENDING_UPDATES, _PENDING_PATH, _FLUSH_TIMER
    with _LOCK:
        if _FLUSH_TIMER is not None:
            _FLUSH_TIMER.cancel()
            _FLUSH_TIMER = None
        if not _PENDING_UPDATES:
            return
        pending = copy.deepcopy(_PENDING_UPDATES)
        target = _PENDING_PATH
        _PENDING_UPDATES = {}
        _PENDING_PATH = None
    update_weights(pending, path=target)


def schedule_weights_update(
    updates: dict[str, dict[str, float]],
    *,
    path: Path | None = None,
    flush_delay_s: float = 1.5,
) -> dict[str, Any]:
    """
    Update weights in RAM immediately (<0.05 ms) and schedule a dirty-debounced
    atomic write to `weights.json` (default ~1.5s).
    """
    global _CACHED_DATA, _CACHED_PATH, _PENDING_UPDATES, _PENDING_PATH, _FLUSH_TIMER
    target = _resolve_weights_path(path)
    with _LOCK:
        current = copy.deepcopy(load_weights(path=target, ensure_file=True))
        _apply_updates_to_ledger(current, updates)
        for sec, vals in (updates or {}).items():
            if sec == "_meta" or not isinstance(vals, dict):
                continue
            pend_sec = _PENDING_UPDATES.setdefault(sec, {})
            for k, v in vals.items():
                pend_sec[k] = float(v)
        _CACHED_DATA = current
        _CACHED_PATH = target
        _PENDING_PATH = target

        if _FLUSH_TIMER is not None:
            _FLUSH_TIMER.cancel()
        _FLUSH_TIMER = threading.Timer(max(0.05, float(flush_delay_s)), flush_pending_weights)
        _FLUSH_TIMER.daemon = True
        _FLUSH_TIMER.start()
        return copy.deepcopy(_CACHED_DATA)
