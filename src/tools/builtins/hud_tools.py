"""
A.Y.U. AI-Controlled Holographic HUD & Terminal Tool (hud_tools.py).

Lets AYU dynamically summon, close, and configure the on-demand left/right
holographic HUD wing panels, spawn/stream/close named holographic terminals,
adjust glass background opacity, and turn Sentinel's head toward any side.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any

from tools.registry.registry import registry

logger = logging.getLogger("AYU.Tools.HUD")

_DASH_DIR = Path(__file__).resolve().parents[2] / "dashboard.ts"

_PANEL_ALIASES: dict[str, str] = {
    "l1": "L1",
    "schematic": "L1",
    "blueprint": "L1",
    "core": "L1",
    "l2": "L2",
    "metrics": "L2",
    "telemetry": "L2",
    "cpu": "L2",
    "ram": "L2",
    "stats": "L2",
    "l3": "L3",
    "timeline": "L3",
    "history": "L3",
    "r1": "R1",
    "status": "R1",
    "system": "R1",
    "system_status": "R1",
    "equalizer": "R1",
    "r2": "R2",
    "spectrum": "R2",
    "fft": "R2",
    "audio": "R2",
    "signal": "R2",
    "r3": "R3",
    "control": "R3",
    "controls": "R3",
    "nav": "R3",
    "matrix": "R3",
}


def _emit(event_type: str, payload: dict[str, Any]) -> None:
    if str(_DASH_DIR) not in sys.path:
        sys.path.insert(0, str(_DASH_DIR))
    from orbital_store import get_orbital_store  # type: ignore[import-not-found]
    store = get_orbital_store()
    if hasattr(store, "emit_event"):
        store.emit_event(event_type, payload)
    else:
        store._broadcast(event_type, payload)


def _resolve_panel(raw: Any) -> str | None:
    key = str(raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    if not key:
        return None
    if key in _PANEL_ALIASES:
        return _PANEL_ALIASES[key]
    for alias, code in _PANEL_ALIASES.items():
        if alias in key:
            return code
    return None


def execute_hud_control(
    args: dict[str, Any] | str = "open",
    context: dict[str, Any] | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Control AI-driven HUD wing panels, on-demand terminals, opacity, and Sentinel gaze."""
    try:
        params = args if isinstance(args, dict) else {"action": args, **kwargs}
        action = str(params.get("action") or "open").strip().lower().replace("-", "_")
        side_raw = str(params.get("side") or "").strip().lower()
        side = side_raw if side_raw in ("left", "right", "center") else None

        if action in ("terminal_spawn", "spawn_terminal"):
            term_id = str(params.get("terminal_id") or params.get("id") or "sys_log").strip().lower()
            term_side = side if side in ("left", "right") else "right"
            title = str(params.get("title") or f"{term_id.replace('_', ' ').upper()}").strip()
            tag = str(params.get("tag") or "LIVE").strip()
            lines_raw = params.get("lines")
            lines = [str(x) for x in lines_raw] if isinstance(lines_raw, list) else (
                [str(params["text"])] if params.get("text") else ["[OK] Holographic terminal online"]
            )
            _emit("hud_terminal", {
                "action": "spawn",
                "id": term_id,
                "title": title,
                "side": term_side,
                "tag": tag,
                "lines": lines,
                "stream": bool(params.get("stream", True)),
            })
            return {"success": True, "action": "terminal_spawn", "id": term_id, "side": term_side, "title": title}

        if action in ("terminal_append", "append_terminal"):
            term_id = str(params.get("terminal_id") or params.get("id") or "sys_log").strip().lower()
            text = str(params.get("text") or params.get("line") or "").strip()
            if not text:
                return {"success": False, "error": "text is required for terminal_append."}
            level = str(params.get("level") or "").strip().upper() or None
            payload: dict[str, Any] = {
                "action": "append",
                "id": term_id,
                "text": text,
                "stream": bool(params.get("stream", True)),
            }
            if level in ("INFO", "OK", "WARN", "ERR", "CMD"):
                payload["level"] = level
            _emit("hud_terminal", payload)
            return {"success": True, "action": "terminal_append", "id": term_id}

        if action in ("terminal_clear", "clear_terminal"):
            term_id = str(params.get("terminal_id") or params.get("id") or "sys_log").strip().lower()
            _emit("hud_terminal", {"action": "clear", "id": term_id})
            return {"success": True, "action": "terminal_clear", "id": term_id}

        if action in ("terminal_close_all", "close_all_terminals"):
            _emit("hud_terminal", {"action": "close_all"})
            return {"success": True, "action": "terminal_close_all"}

        if action in ("terminal_close", "close_terminal"):
            raw_id = str(params.get("terminal_id") or params.get("id") or "sys_log").strip().lower()
            if raw_id == "all":
                _emit("hud_terminal", {"action": "close_all"})
                return {"success": True, "action": "terminal_close_all"}
            _emit("hud_terminal", {"action": "close", "id": raw_id})
            return {"success": True, "action": "terminal_close", "id": raw_id}

        if action == "open_all":
            _emit("hud_control", {"action": "open_all"})
            return {"success": True, "action": "open_all", "panels": ["L1", "L2", "L3", "R1", "R2", "R3"]}

        if action == "close_all":
            _emit("hud_control", {"action": "close_all"})
            return {"success": True, "action": "close_all"}

        if action in ("open_side", "close_side"):
            target_side = side if side in ("left", "right") else "left"
            _emit("hud_control", {"action": action, "side": target_side})
            return {"success": True, "action": action, "side": target_side}

        if action == "toggle_side":
            target_side = side if side in ("left", "right") else "left"
            _emit("hud_control", {"action": "toggle_side", "side": target_side})
            return {"success": True, "action": "toggle_side", "side": target_side}

        if action in ("set_bg_alpha", "set_opacity", "opacity"):
            raw_alpha = params.get("alpha", params.get("opacity"))
            if raw_alpha is None:
                return {"success": False, "error": "alpha (0.05..0.95 or 5..95) is required."}
            alpha = float(raw_alpha)
            if alpha > 1.0:
                alpha = alpha / 100.0
            alpha = max(0.05, min(0.95, alpha))
            _emit("hud_control", {"action": "set_bg_alpha", "alpha": round(alpha, 2)})
            return {"success": True, "action": "set_bg_alpha", "alpha": round(alpha, 2)}

        if action == "look_at":
            target_side = side or "center"
            ty = float(params.get("ty", 0.0) or 0.0)
            duration_ms = int(params.get("duration_ms", 3000) or 3000)
            _emit("hud_control", {
                "action": "look_at",
                "side": target_side,
                "ty": max(-0.55, min(0.55, ty)),
                "duration_ms": max(400, min(10000, duration_ms)),
            })
            return {"success": True, "action": "look_at", "side": target_side, "duration_ms": duration_ms}

        if action in ("open", "close", "toggle"):
            panels_raw = params.get("panels")
            if isinstance(panels_raw, list) and panels_raw:
                resolved = [p for p in (_resolve_panel(x) for x in panels_raw) if p]
                if not resolved:
                    return {"success": False, "error": "No valid panel names found in panels list."}
                _emit("hud_control", {"action": action, "panels": resolved})
                return {"success": True, "action": action, "panels": resolved}
            panel = _resolve_panel(params.get("panel") or params.get("query"))
            if not panel:
                return {
                    "success": False,
                    "error": "Unknown panel. Use L1/schematic, L2/metrics, L3/timeline, R1/status, R2/spectrum, R3/control, or action='open_all'.",
                }
            _emit("hud_control", {"action": action, "panel": panel})
            return {"success": True, "action": action, "panel": panel}

        return {"success": False, "error": f"Unsupported HUD action '{action}'."}
    except Exception as exc:
        logger.warning("[HudTool] Error: %s", exc)
        return {"success": False, "error": str(exc)}


_HUD_SCHEMA: dict[str, Any] = {
    "name": "hud_control",
    "description": (
        "Controls the AI-driven holographic HUD wing panels, on-demand in-app holographic terminals, "
        "glass opacity, and Sentinel head gaze. Does NOT control OS/Windows Terminal windows. "
        "ALWAYS prefer action='open_all' to open all 6 panels in ONE call, "
        "'close_all' to close ALL dashboard wing panels (L1-L3, R1-R3) and spawned HUD terminals, "
        "'open_side'/'close_side' for an entire side, or 'open'/'close'/'toggle' with a 'panels' array "
        "instead of repeated calls. "
        "Panel names: 'schematic'/'blueprint' (L1), 'metrics'/'telemetry' (L2), 'timeline' (L3), "
        "'status' (R1), 'spectrum'/'audio' (R2), 'control'/'nav' (R3). "
        "Single panels spawn centered and larger with a 3-4 flash animation while Sentinel turns "
        "to look at that side for 3 seconds. For in-app holographic terminal widgets only: "
        "'terminal_spawn', 'terminal_append', 'terminal_clear', 'terminal_close' (one terminal_id), "
        "and 'terminal_close_all' (all spawned HUD terminals). Also supports 'set_bg_alpha' and 'look_at'."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": [
                    "open",
                    "close",
                    "toggle",
                    "open_all",
                    "close_all",
                    "open_side",
                    "close_side",
                    "toggle_side",
                    "terminal_spawn",
                    "terminal_append",
                    "terminal_clear",
                    "terminal_close",
                    "terminal_close_all",
                    "set_bg_alpha",
                    "look_at",
                ],
                "description": "HUD action to perform. Prefer 'open_all' / 'close_all' / 'panels' batch over repeated calls.",
            },
            "panel": {
                "type": "string",
                "description": "Panel ID or friendly name: L1/schematic, L2/metrics/telemetry, L3/timeline, R1/status, R2/spectrum, R3/control.",
            },
            "panels": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Multiple panel IDs/names to open, close, or toggle in a single call.",
            },
            "side": {
                "type": "string",
                "enum": ["left", "right", "center"],
                "description": "Target side for terminals, toggle_side, or look_at.",
            },
            "terminal_id": {
                "type": "string",
                "description": "Terminal identifier (e.g. 'sys_log', 'cmd_out', 'network').",
            },
            "title": {
                "type": "string",
                "description": "Display title for a spawned terminal.",
            },
            "tag": {
                "type": "string",
                "description": "Short header badge text for a spawned terminal (default: LIVE).",
            },
            "lines": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Initial lines to print into a spawned terminal.",
            },
            "text": {
                "type": "string",
                "description": "Line of text to append into a terminal.",
            },
            "level": {
                "type": "string",
                "enum": ["INFO", "OK", "WARN", "ERR", "CMD"],
                "description": "Severity tag for appended terminal line.",
            },
            "alpha": {
                "type": "number",
                "description": "HUD panel background opacity (0.05 to 0.95, or percentage 5 to 95).",
            },
            "ty": {
                "type": "number",
                "description": "Vertical gaze offset (-0.55 to 0.55) for look_at.",
            },
            "duration_ms": {
                "type": "integer",
                "description": "How long Sentinel holds the gaze in milliseconds (default: 3000).",
            },
        },
        "required": ["action"],
    },
    "behavior": "NON_BLOCKING",
    "scope": "all",
    "tier": "primary_native",
    "mcp_mirror": None,
}

registry.register(
    name="hud_control",
    schema=_HUD_SCHEMA,
    handler=execute_hud_control,
    scope="all",
    toolset="core",
    source="native",
)

