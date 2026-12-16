"""
src/core/guardrails.py
═══════════════════════════════════════════════════════════════════════════════
Centralized Guardrails, Safety Bounds, Veto Checks & Egress Sanitization for AYU.

Consolidates:
  1. Threshold Bounds & Safe Auto-Tuning Clamps (`THRESHOLD_BOUNDS`, `clamp_threshold`)
  2. Proactive Voice & Privacy Veto Guardrails (`evaluate_voice_guardrail`)
  3. Tool Action Gate & Irreversible Action Guards (`is_irreversible_action`, `authorize_tool_safe`)
  4. Egress & Secret Redaction (`sanitize_egress_text`, `scrub_sensitive_text`)
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("AYU.Core.Guardrails")

# ---------------------------------------------------------------------------
# 1. Threshold Safety Bounds (min, max) for .config/config/ai/thresholds.json
# ---------------------------------------------------------------------------
THRESHOLD_BOUNDS: dict[str, dict[str, tuple[float | int, float | int]]] = {
    "proactive_social": {
        "active_pc_idle_threshold_s": (3.0, 120.0),
        "urgent_bypass_tom_threshold": (0.60, 0.99),
        "critical_urgency_threshold": (0.65, 0.99),
        "post_call_wrapup_min_duration_s": (15.0, 600.0),
        "post_call_wrapup_delay_s": (2.0, 60.0),
        "post_call_wrapup_frustration_abort": (0.20, 0.90),
        "base_cooldown_s": (30.0, 3600.0),
        "min_voice_gap_s": (10.0, 300.0),
        "active_task_voice_min_score": (0.25, 0.90),
    },
    "proactive_mood": {
        "frustration_empathy_threshold": (0.35, 0.92),
        "frustration_empathy_cooldown_s": (180.0, 7200.0),
        "victory_peak_frustration_min": (0.30, 0.90),
        "victory_recovery_max": (0.10, 0.50),
        "deep_work_break_after_s": (1200.0, 14400.0),
        "morning_start_hour": (4, 11),
        "morning_end_hour": (7, 13),
    },
    "proactive_system": {
        "ram_warn_pct": (75.0, 95.0),
        "ram_crit_pct": (85.0, 99.0),
        "ram_warn_cooldown_s": (60.0, 1800.0),
        "ram_crit_cooldown_s": (30.0, 900.0),
        "battery_warn_pct": (5, 40),
        "battery_crit_pct": (2, 15),
        "battery_cooldown_s": (120.0, 3600.0),
    },
    "proactive_environmental": {
        "check_interval_s": (120.0, 7200.0),
        "hazard_radius_km": (50.0, 2000.0),
        "earthquake_critical_mag": (3.5, 8.0),
    },
    "cognitive_attention": {
        "informative_low_threshold": (0.10, 0.60),
        "informative_high_threshold": (0.50, 0.95),
        "escalation_ack_timeout_s": (30.0, 1800.0),
        "escalation_critical_stakes": (0.65, 0.99),
        "hawkes_fdr_q": (0.005, 0.25),
        "hawkes_min_absence_hours": (0.10, 24.0),
    },
    "speech_filters": {
        "arbiter_high_threshold": (0.50, 0.95),
        "arbiter_low_threshold": (0.20, 0.70),
        "default_speaker_similarity_threshold": (0.15, 0.75),
        "intent_high_threshold": (0.50, 0.95),
        "input_idle_threshold_s": (5.0, 300.0),
        "input_poll_interval_s": (0.5, 10.0),
    },
    "phone_and_ingress": {
        "adb_poll_sec": (1.0, 10.0),
        "browser_dump_interval_s": (2.0, 30.0),
        "call_dedup_window_s": (15.0, 300.0),
        "cross_source_mirror_window_s": (5.0, 120.0),
    },
    "preference_tuner": {
        "reaction_window_s": (10.0, 60.0),
        "follow_through_window_s": (30.0, 300.0),
        "afk_idle_threshold_s": (15.0, 300.0),
        "nli_min_confidence": (0.35, 0.85),
        "nli_min_margin": (0.05, 0.40),
        "dismiss_streak_trigger": (1, 10),
        "engage_streak_trigger": (2, 10),
        "ignore_weight": (0.10, 1.0),
        "write_cooldown_s": (15.0, 600.0),
    },
}


def clamp_threshold(section: str, key: str, value: Any) -> Any:
    """Clamp a numeric threshold to its safe `(min, max)` guardrail bounds."""
    bounds = THRESHOLD_BOUNDS.get(section, {}).get(key)
    if bounds is None:
        return value
    lo, hi = bounds
    try:
        if isinstance(lo, int) and isinstance(hi, int) and not isinstance(value, float):
            return max(lo, min(hi, int(value)))
        num = float(value)
        clamped = max(float(lo), min(float(hi), num))
        return int(round(clamped)) if (isinstance(lo, int) and isinstance(hi, int)) else round(clamped, 4)
    except (TypeError, ValueError):
        return value


def sanitize_thresholds_dict(data: dict[str, Any]) -> dict[str, Any]:
    """Apply `clamp_threshold()` across all sections/keys of a thresholds dictionary."""
    out: dict[str, Any] = {}
    for sec, vals in data.items():
        if isinstance(vals, dict):
            out[sec] = {k: clamp_threshold(sec, k, v) for k, v in vals.items()}
        else:
            out[sec] = vals
    psys = out.get("proactive_system")
    if isinstance(psys, dict) and "ram_warn_pct" in psys and "ram_crit_pct" in psys:
        try:
            warn_v = float(psys["ram_warn_pct"])
            crit_v = float(psys["ram_crit_pct"])
            if crit_v < warn_v + 2.0:
                crit_hi = float(THRESHOLD_BOUNDS["proactive_system"]["ram_crit_pct"][1])
                warn_lo = float(THRESHOLD_BOUNDS["proactive_system"]["ram_warn_pct"][0])
                psys["ram_crit_pct"] = round(min(crit_hi, warn_v + 2.0), 4)
                if float(psys["ram_crit_pct"]) < warn_v + 2.0:
                    psys["ram_warn_pct"] = round(max(warn_lo, float(psys["ram_crit_pct"]) - 2.0), 4)
        except (TypeError, ValueError):
            pass
    return out


WEIGHT_BOUNDS: dict[str, dict[str, tuple[float, float]]] = {
    "proactive_event_score": {
        "severity_weight": (0.10, 0.80),
        "urgency_weight": (0.10, 0.80),
        "confidence_weight": (0.05, 0.60),
    },
    "proactive_category_affinity": {
        "INFORMATIVE_MESSAGE_VOICE": (0.50, 1.50),
        "SOCIAL_MESSAGE_DELIVERY": (0.50, 1.50),
        "CONTEXT_THRASH_EMPATHY": (0.50, 1.50),
        "DEEP_WORK_BREAK_NUDGE": (0.50, 1.50),
        "HOST_RESOURCE_CRITICAL": (0.50, 1.50),
        "MORNING_ORIENTATION": (0.50, 1.50),
        "LATE_NIGHT_CARE": (0.50, 1.50),
        "END_OF_DAY_WRAPUP": (0.50, 1.50),
    },
    "frustration_signals": {
        "error_loop": (0.05, 0.80),
        "ping_pong": (0.05, 0.80),
        "vocal_stress": (0.05, 0.80),
        "input_agitation": (0.05, 0.80),
        "negative_text": (0.05, 0.80),
        "fatigue_strain": (0.05, 0.80),
    },
}


def clamp_weight(section: str, key: str, value: Any) -> Any:
    """Clamp a numeric weight to safe `(min, max)` bounds in `WEIGHT_BOUNDS`."""
    bounds = WEIGHT_BOUNDS.get(section, {}).get(key)
    if bounds is None:
        if section == "speech_intent_weights":
            try:
                return round(max(0.0, min(1.0, float(value))), 4)
            except (TypeError, ValueError):
                return value
        return value
    lo, hi = bounds
    try:
        return round(max(float(lo), min(float(hi), float(value))), 4)
    except (TypeError, ValueError):
        return value


def sanitize_weights_dict(data: dict[str, Any]) -> dict[str, Any]:
    """Apply `clamp_weight()` across all sections/keys of a weights dictionary."""
    out: dict[str, Any] = {}
    for sec, vals in data.items():
        if isinstance(vals, dict):
            out[sec] = {k: clamp_weight(sec, k, v) for k, v in vals.items()}
        else:
            out[sec] = vals
    return out


# ---------------------------------------------------------------------------
# 2. Proactive Voice & Privacy Veto Guardrails
# ---------------------------------------------------------------------------
def evaluate_voice_guardrail(
    sit: Any,
    *,
    is_critical: bool = False,
    event_type: str = "",
    allow_deep_flow: bool = True,
) -> tuple[bool, str]:
    """
    Determine whether proactive spoken output is permitted under privacy/call/flow guardrails.
    Returns `(allowed, reason)`.
    """
    veto_cls = str(getattr(sit, "veto_class", "NONE") or "NONE").upper()
    flow = getattr(getattr(sit, "flow_state", None), "value", str(getattr(sit, "flow_state", "")))
    speak_in_hard_veto = False
    speak_in_absolute_veto = False
    try:
        from core.settings import get_setting

        if not bool(get_setting("proactive", "voice_enabled", True)):
            return False, "VOICE_DISABLED_IN_SETTINGS"
        speak_in_hard_veto = bool(get_setting("proactive", "speak_in_hard_veto", False))
        speak_in_absolute_veto = bool(get_setting("proactive", "speak_in_absolute_veto", False))
    except Exception:
        pass
    if getattr(sit, "ai_speaking", False):
        return False, "AI_SPEAKING"
    if flow == "AWAY":
        return False, "USER_AWAY"
    if (
        (veto_cls == "ABSOLUTE" or getattr(sit, "screen_share", False) or getattr(sit, "password_focus", False))
        and not speak_in_absolute_veto
    ):
        return False, "ABSOLUTE_PRIVACY_LOCK"
    if flow == "SPEAKING_OR_LISTENING":
        return False, "USER_SPEAKING_OR_LISTENING"
    if is_critical:
        return True, "CRITICAL_BYPASS"
    if (
        (getattr(sit, "in_call", False) or getattr(sit, "dnd", False) or veto_cls != "NONE" or flow == "HARD_VETO")
        and not (
            (veto_cls == "ABSOLUTE" and speak_in_absolute_veto)
            or (veto_cls != "ABSOLUTE" and speak_in_hard_veto)
        )
    ):
        return False, "HARD_VETO_CALL_OR_DND"
    if getattr(sit, "focus_mode", False):
        return False, "FOCUS_MODE_ACTIVE"
    if not allow_deep_flow and flow == "DEEP_FLOW":
        return False, "DEEP_FLOW_PROTECTED"
    if float(getattr(sit, "frustration_score", 0.0) or 0.0) >= 0.55 and event_type != "CONTEXT_THRASH_EMPATHY":
        return False, "USER_FRUSTRATED_SPACE"
    return True, "ALLOWED"


# ---------------------------------------------------------------------------
# 3. Security Action Gate & Irreversible Action Guardrails
# ---------------------------------------------------------------------------
def is_irreversible_action(tool_name: str) -> bool:
    """Check whether `tool_name` is guarded as an irreversible action."""
    try:
        from brain.cognitive.security.action_gate import IRREVERSIBLE_ACTIONS

        return (tool_name or "").strip().lower() in IRREVERSIBLE_ACTIONS
    except Exception:
        return False


def authorize_tool_safe(
    tool_name: str,
    args: dict[str, Any] | None = None,
    *,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate a tool call through CognitiveBridge's ActionGate with safe fallback."""
    try:
        from core.settings import get_setting

        if not bool(get_setting("cognitive", "action_gate_enabled", True)):
            return {
                "allowed": True,
                "requires_confirmation": False,
                "verdict": "GATE_BYPASSED_IN_SETTINGS",
                "reason": "action_gate_enabled=false",
                "why_card": None,
            }
    except Exception:
        pass
    try:
        from core.cognitive_bridge import get_cognitive_bridge

        dec = get_cognitive_bridge().authorize_tool(tool_name, args or {}, context=context)
        return {
            "allowed": bool(getattr(dec, "allowed", False)),
            "requires_confirmation": bool(getattr(dec, "requires_confirmation", True)),
            "verdict": str(getattr(dec, "verdict", "DENY")),
            "reason": str(getattr(dec, "reason", "")),
            "why_card": getattr(dec, "why_card", None),
        }
    except Exception as exc:
        logger.debug("[Guardrails] Tool auth fallback: %s", exc)
        return {
            "allowed": False,
            "requires_confirmation": True,
            "verdict": "GUARDRAIL_ERROR",
            "reason": f"guardrail_fallback:{exc}",
            "why_card": None,
        }


# ---------------------------------------------------------------------------
# 4. Egress & Secret Redaction Guardrails
# ---------------------------------------------------------------------------
def sanitize_egress_text(text: str) -> str:
    """Scrub secrets and sanitize outbound text using Cognitive Security `OutputSanitizer`."""
    raw = str(text or "")
    if not raw:
        return ""
    try:
        from core.settings import get_setting

        if not bool(get_setting("cognitive", "egress_redaction_enabled", True)):
            return raw
    except Exception:
        pass
    try:
        from brain.cognitive.security.egress_guard import OutputSanitizer
        from brain.cognitive.security.pseudonymizer import scrub_secrets

        scrubbed, _ = scrub_secrets(raw)
        return OutputSanitizer.sanitize_output(scrubbed)
    except Exception:
        return raw


_TOOL_GROUP_SETTINGS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("exec_", "run_command", "shell", "terminal", "bash", "powershell"), "exec_tools_enabled"),
    (("web_", "search_web", "fetch_", "browser"), "web_tools_enabled"),
    (("social_", "whatsapp", "insta", "telegram", "discord", "send_message"), "social_tools_enabled"),
    (("phone_", "adb_", "android_"), "phone_adb_tools_enabled"),
    (("file_", "read_file", "write_file", "edit_file", "delete_file", "list_dir", "skill_creation"), "file_tools_enabled"),
    (("globe_",), "globe_tools_enabled"),
    (("memory_", "recall_", "remember_"), "memory_tools_enabled"),
    (("system_", "process_", "kill_process"), "system_tools_enabled"),
)


def is_tool_enabled_in_settings(tool_name: str) -> tuple[bool, str]:
    """Check `.config/config/ai/settings.json` -> `tools` toggles for `tool_name`."""
    low = (tool_name or "").strip().lower()
    if not low:
        return True, ""
    try:
        from core.settings import get_setting

        if "__" in low and not bool(get_setting("tools", "mcp_tools_enabled", True)):
            return False, "mcp_tools_enabled=false"
        for prefixes, setting_key in _TOOL_GROUP_SETTINGS:
            if any(low == p or low.startswith(p) for p in prefixes):
                if not bool(get_setting("tools", setting_key, True)):
                    return False, f"{setting_key}=false"
    except Exception:
        pass
    return True, ""


__all__ = [
    "THRESHOLD_BOUNDS",
    "WEIGHT_BOUNDS",
    "authorize_tool_safe",
    "clamp_threshold",
    "clamp_weight",
    "evaluate_voice_guardrail",
    "is_irreversible_action",
    "is_tool_enabled_in_settings",
    "sanitize_egress_text",
    "sanitize_thresholds_dict",
    "sanitize_weights_dict",
]

