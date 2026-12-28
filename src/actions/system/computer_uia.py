"""
src/actions/system/computer_uia.py
═══════════════════════════════════════════════════════════════════════════════
Windows UI Automation (UIA) Semantic Tree Inspector & Pattern Invoker for A.Y.U.

Uses `comtypes` + native `UIAutomationCore.dll` (zero extra pip packages) to
expose role/name/AutomationId element discovery and pixel-free actions
(`invoke`, `click`, `focus`, `set_text`, `expand`, `collapse`, `select`, `toggle`).
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import ctypes
import logging
import sys
import threading
from collections import deque
from typing import Any

logger = logging.getLogger("AYU.Actions.ComputerUIA")

_IS_WINDOWS = sys.platform == "win32"

# Standard UIA ControlType IDs -> human-readable names
_CONTROL_TYPE_NAMES: dict[int, str] = {
    50000: "Button",
    50001: "Calendar",
    50002: "CheckBox",
    50003: "ComboBox",
    50004: "Edit",
    50005: "Hyperlink",
    50006: "Image",
    50007: "ListItem",
    50008: "List",
    50009: "Menu",
    50010: "MenuBar",
    50011: "MenuItem",
    50012: "ProgressBar",
    50013: "RadioButton",
    50014: "ScrollBar",
    50015: "Slider",
    50016: "Spinner",
    50017: "StatusBar",
    50018: "Tab",
    50019: "TabItem",
    50020: "Text",
    50021: "ToolBar",
    50022: "ToolTip",
    50023: "Tree",
    50024: "TreeItem",
    50025: "Custom",
    50026: "Group",
    50027: "Thumb",
    50028: "DataGrid",
    50029: "DataItem",
    50030: "Document",
    50031: "SplitButton",
    50032: "Window",
    50033: "Pane",
    50034: "Header",
    50035: "HeaderItem",
    50036: "Table",
    50037: "TitleBar",
    50038: "Separator",
}

_INTERACTIVE_TYPES = frozenset({
    50000,  # Button
    50002,  # CheckBox
    50003,  # ComboBox
    50004,  # Edit
    50005,  # Hyperlink
    50007,  # ListItem
    50011,  # MenuItem
    50013,  # RadioButton
    50015,  # Slider
    50019,  # TabItem
    50024,  # TreeItem
    50029,  # DataItem
    50030,  # Document
    50031,  # SplitButton
})

# UIA Pattern IDs
_UIA_INVOKE_PATTERN = 10000
_UIA_SELECTION_ITEM_PATTERN = 10010
_UIA_EXPAND_COLLAPSE_PATTERN = 10005
_UIA_VALUE_PATTERN = 10002
_UIA_TOGGLE_PATTERN = 10015

_STATE_LOCK = threading.Lock()
_LAST_ELEMENTS: list[dict[str, Any]] = []
_LAST_HWND: int = 0


def _load_uia_client() -> tuple[Any, Any]:
    """Load `comtypes.gen.UIAutomationClient` and instantiate `CUIAutomation`."""
    import comtypes
    import comtypes.client

    comtypes.CoInitialize()
    try:
        from comtypes.gen import UIAutomationClient as uia_mod
    except Exception:
        uia_mod = comtypes.client.GetModule("UIAutomationCore.dll")
    uia = comtypes.client.CreateObject(
        uia_mod.CUIAutomation,
        interface=uia_mod.IUIAutomation,
    )
    return uia, uia_mod


def _safe_rect(el: Any) -> dict[str, int]:
    try:
        r = el.CurrentBoundingRectangle
        left, top, right, bottom = int(r.left), int(r.top), int(r.right), int(r.bottom)
        return {"x": left, "y": top, "width": max(0, right - left), "height": max(0, bottom - top)}
    except Exception:
        return {"x": 0, "y": 0, "width": 0, "height": 0}


def uia_snapshot(
    hwnd: int | None = None,
    *,
    max_elements: int = 60,
    interactive_only: bool = True,
) -> dict[str, Any]:
    """Inspect the foreground (or target HWND) window's Windows UI Automation tree."""
    if not _IS_WINDOWS:
        return {"success": False, "error": "Windows UIA is unavailable on this platform.", "elements": []}

    import comtypes

    target_hwnd = int(hwnd) if hwnd else int(ctypes.windll.user32.GetForegroundWindow())
    if not target_hwnd:
        return {"success": False, "error": "No target or foreground window available.", "elements": []}

    uia = None
    try:
        uia, uia_mod = _load_uia_client()
        root = uia.ElementFromHandle(target_hwnd)
        walker = uia.ControlViewWalker
        max_el = max(1, min(200, int(max_elements)))
        visited = 0
        max_visits = 600
        results: list[dict[str, Any]] = []
        queue: deque[tuple[Any, int]] = deque([(root, 0)])

        while queue and len(results) < max_el and visited < max_visits:
            el, depth = queue.popleft()
            visited += 1
            if depth > 8:
                continue
            try:
                ctype_id = int(el.CurrentControlType)
                name = str(el.CurrentName or "").strip()
                auto_id = str(el.CurrentAutomationId or "").strip()
                is_enabled = bool(el.CurrentIsEnabled)
                is_offscreen = bool(el.CurrentIsOffscreen)
                rect = _safe_rect(el)
            except Exception:
                continue

            include = (
                (not is_offscreen)
                and rect["width"] > 0
                and rect["height"] > 0
                and (not interactive_only or ctype_id in _INTERACTIVE_TYPES)
                and (bool(name) or bool(auto_id) or ctype_id in (50004, 50003, 50030))
            )
            if include and depth > 0:
                idx = len(results)
                try:
                    runtime_id = list(el.GetRuntimeId() or [])
                except Exception:
                    runtime_id = []
                results.append(
                    {
                        "index": idx,
                        "name": name[:100],
                        "control_type": _CONTROL_TYPE_NAMES.get(ctype_id, f"Type_{ctype_id}"),
                        "control_type_id": ctype_id,
                        "automation_id": auto_id[:80],
                        "is_enabled": is_enabled,
                        "rect": rect,
                        "runtime_id": runtime_id,
                    }
                )

            try:
                child = walker.GetFirstChildElement(el)
                while child is not None and visited + len(queue) < max_visits:
                    queue.append((child, depth + 1))
                    child = walker.GetNextSiblingElement(child)
            except Exception:
                pass

        with _STATE_LOCK:
            global _LAST_HWND
            _LAST_HWND = target_hwnd
            _LAST_ELEMENTS.clear()
            _LAST_ELEMENTS.extend(results)

        lines = [
            f"[{e['index']}] {e['control_type']}: {e['name'] or e['automation_id'] or '(unnamed)'}"
            + (" [disabled]" if not e["is_enabled"] else "")
            for e in results[:40]
        ]
        if len(results) > 40:
            lines.append(f"... (+{len(results) - 40} more)")
        return {
            "success": True,
            "hwnd": target_hwnd,
            "elements": results,
            "output": f"UIA hwnd={target_hwnd} ({len(results)} element(s)):\n" + ("\n".join(lines) or "(none)"),
        }
    except Exception as exc:
        logger.debug("[ComputerUIA] Snapshot failed: %s", exc)
        return {"success": False, "error": str(exc), "elements": [], "output": f"UIA snapshot failed: {exc}"}
    finally:
        if _IS_WINDOWS:
            try:
                comtypes.CoUninitialize()
            except Exception:
                pass


def _find_element_by_runtime_id(uia: Any, uia_mod: Any, hwnd: int, runtime_id: list[int]) -> Any | None:
    if not hwnd or not runtime_id:
        return None
    root = uia.ElementFromHandle(hwnd)
    walker = uia.ControlViewWalker
    queue: deque[tuple[Any, int]] = deque([(root, 0)])
    visited = 0
    while queue and visited < 600:
        el, depth = queue.popleft()
        visited += 1
        if depth > 8:
            continue
        try:
            rid = list(el.GetRuntimeId() or [])
            if rid == runtime_id:
                return el
        except Exception:
            pass
        try:
            child = walker.GetFirstChildElement(el)
            while child is not None and visited + len(queue) < 600:
                queue.append((child, depth + 1))
                child = walker.GetNextSiblingElement(child)
        except Exception:
            pass
    return None


def uia_action(
    *,
    index: int | None = None,
    name: str = "",
    operation: str = "invoke",
    text: str = "",
    hwnd: int | None = None,
) -> dict[str, Any]:
    """Perform a semantic UIA pattern action (`invoke`, `click`, `focus`, `set_text`, `expand`, `collapse`, `select`, `toggle`)."""
    if not _IS_WINDOWS:
        return {"success": False, "error": "Windows UIA is unavailable on this platform."}

    import comtypes

    with _STATE_LOCK:
        target_hwnd = int(hwnd) if hwnd else _LAST_HWND
        target_rec: dict[str, Any] | None = None
        if index is not None and 0 <= int(index) < len(_LAST_ELEMENTS):
            target_rec = _LAST_ELEMENTS[int(index)]
        elif name:
            needle = name.strip().lower()
            target_rec = next(
                (e for e in _LAST_ELEMENTS if needle in e["name"].lower() or needle in e["automation_id"].lower()),
                None,
            )

    if target_rec is None:
        return {
            "success": False,
            "error": "Target UIA element not found. Run computer_control(action='uia_snapshot') first.",
            "output": "Target UIA element not found; call uia_snapshot first.",
        }

    op = str(operation or "invoke").strip().lower()
    rect = target_rec["rect"]
    cx = rect["x"] + rect["width"] // 2
    cy = rect["y"] + rect["height"] // 2

    try:
        uia, uia_mod = _load_uia_client()
        el = _find_element_by_runtime_id(uia, uia_mod, target_hwnd, target_rec.get("runtime_id") or [])
        if el is None:
            return {"success": False, "error": "Element is stale or no longer present. Re-run uia_snapshot."}

        if op == "focus":
            el.SetFocus()
            return {"success": True, "output": f"Focused UIA element [{target_rec['index']}] {target_rec['name']!r}."}

        if op == "set_text":
            try:
                pat = el.GetCurrentPattern(_UIA_VALUE_PATTERN).QueryInterface(uia_mod.IUIAutomationValuePattern)
                pat.SetValue(str(text))
                return {"success": True, "output": f"Set text on [{target_rec['index']}] {target_rec['name']!r}."}
            except Exception:
                el.SetFocus()
                from actions.system.computer_controller import type_text
                return type_text(str(text))

        if op in ("invoke", "click"):
            try:
                pat = el.GetCurrentPattern(_UIA_INVOKE_PATTERN).QueryInterface(uia_mod.IUIAutomationInvokePattern)
                pat.Invoke()
                return {"success": True, "output": f"Invoked UIA element [{target_rec['index']}] {target_rec['name']!r}."}
            except Exception:
                from actions.system.computer_controller import click_mouse
                return click_mouse(cx, cy, button="left", grid=False)

        if op == "expand":
            pat = el.GetCurrentPattern(_UIA_EXPAND_COLLAPSE_PATTERN).QueryInterface(uia_mod.IUIAutomationExpandCollapsePattern)
            pat.Expand()
            return {"success": True, "output": f"Expanded [{target_rec['index']}] {target_rec['name']!r}."}

        if op == "collapse":
            pat = el.GetCurrentPattern(_UIA_EXPAND_COLLAPSE_PATTERN).QueryInterface(uia_mod.IUIAutomationExpandCollapsePattern)
            pat.Collapse()
            return {"success": True, "output": f"Collapsed [{target_rec['index']}] {target_rec['name']!r}."}

        if op == "select":
            pat = el.GetCurrentPattern(_UIA_SELECTION_ITEM_PATTERN).QueryInterface(uia_mod.IUIAutomationSelectionItemPattern)
            pat.Select()
            return {"success": True, "output": f"Selected [{target_rec['index']}] {target_rec['name']!r}."}

        if op == "toggle":
            pat = el.GetCurrentPattern(_UIA_TOGGLE_PATTERN).QueryInterface(uia_mod.IUIAutomationTogglePattern)
            pat.Toggle()
            return {"success": True, "output": f"Toggled [{target_rec['index']}] {target_rec['name']!r}."}

        return {"success": False, "error": f"Unknown UIA operation '{op}'."}
    except Exception as exc:
        logger.debug("[ComputerUIA] Action '%s' failed: %s", op, exc)
        return {"success": False, "error": str(exc), "output": f"UIA action failed ({op}): {exc}"}
    finally:
        if _IS_WINDOWS:
            try:
                comtypes.CoUninitialize()
            except Exception:
                pass


__all__ = ["uia_action", "uia_snapshot"]

