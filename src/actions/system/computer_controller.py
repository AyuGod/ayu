"""
src/actions/system/computer_controller.py
═══════════════════════════════════════════════════════════════════════════════
Native Windows Desktop & Input Controller for A.Y.U. (hands-free voice control).

Adapted from NOCA-0.0.2's `computer_controller/platforms/windows/native.py`,
`core/physical_input.py`, and `agent/src/noca_agent/interaction.py` using only
stdlib `ctypes`, `PIL`, and `mss` (zero extra dependencies).

Capabilities:
  - Window discovery (`list_windows`) & stable identity focus (`focus_window`)
  - State-bound DPI-aware screenshot capture (`capture_screen`) with geometry
  - Normalized 0–1000 grid coordinate mapping (`grid_point`, `grid_region`)
  - Mouse & keyboard actions (`click`, `move`, `scroll`, `type_text`, `hotkey`)
  - `PhysicalInputGuard` tracking held keys/buttons with `release_all()` safety
    cleanup on exception, voice cancel, or session shutdown.
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import atexit
import ctypes
import logging
import sys
import threading
import time
import uuid
from ctypes import wintypes
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any

logger = logging.getLogger("AYU.Actions.ComputerController")

_IS_WINDOWS = sys.platform == "win32"

# Win32 constants
_DWMWA_EXTENDED_FRAME_BOUNDS = 9
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_SW_RESTORE = 9
_INPUT_MOUSE = 0
_INPUT_KEYBOARD = 1

_MOUSEEVENTF_MOVE = 0x0001
_MOUSEEVENTF_LEFTDOWN = 0x0002
_MOUSEEVENTF_LEFTUP = 0x0004
_MOUSEEVENTF_RIGHTDOWN = 0x0008
_MOUSEEVENTF_RIGHTUP = 0x0010
_MOUSEEVENTF_MIDDLEDOWN = 0x0020
_MOUSEEVENTF_MIDDLEUP = 0x0040
_MOUSEEVENTF_WHEEL = 0x0800
_MOUSEEVENTF_ABSOLUTE = 0x8000
_MOUSEEVENTF_VIRTUALDESK = 0x4000

_KEYEVENTF_KEYUP = 0x0002
_KEYEVENTF_UNICODE = 0x0004

_SM_XVIRTUALSCREEN = 76
_SM_YVIRTUALSCREEN = 77
_SM_CXVIRTUALSCREEN = 78
_SM_CYVIRTUALSCREEN = 79

_VK_MAP: dict[str, int] = {
    "ctrl": 0x11,
    "control": 0x11,
    "shift": 0x10,
    "alt": 0x12,
    "win": 0x5B,
    "windows": 0x5B,
    "super": 0x5B,
    "enter": 0x0D,
    "return": 0x0D,
    "tab": 0x09,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "backspace": 0x08,
    "delete": 0x2E,
    "del": 0x2E,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pgup": 0x21,
    "pagedown": 0x22,
    "pgdn": 0x22,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "insert": 0x2D,
    "capslock": 0x14,
    "printscreen": 0x2C,
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
}


# ── Normalized Grid Coordinate Mapping (from NOCA interaction.py) ────────────

def grid_point(size: tuple[int, int], scale: int, x: float, y: float) -> tuple[int, int]:
    """Map inclusive 0..scale coordinates to exact addressable pixel coordinates."""
    if not (0 <= x <= scale and 0 <= y <= scale):
        raise ValueError(f"Coordinates ({x}, {y}) must be within the 0-{scale} grid.")
    width, height = int(size[0]), int(size[1])
    if width <= 0 or height <= 0:
        raise ValueError(f"Invalid screen size: {size}")
    return min(round(x * width / scale), width - 1), min(round(y * height / scale), height - 1)


def grid_region(
    size: tuple[int, int],
    scale: int,
    x: float,
    y: float,
    width: float,
    height: float,
) -> tuple[int, int, int, int]:
    """Map a normalized 0..scale region to (left, top, pixel_w, pixel_h)."""
    if not (
        0 <= x < scale
        and 0 <= y < scale
        and width > 0
        and height > 0
        and x + width <= scale
        and y + height <= scale
    ):
        raise ValueError(f"Region ({x}, {y}, {width}, {height}) must fit within 0-{scale}.")
    left, top = grid_point(size, scale, x, y)
    right = round((x + width) * size[0] / scale)
    bottom = round((y + height) * size[1] / scale)
    return left, top, max(1, right - left), max(1, bottom - top)


# ── Win32 Structures ─────────────────────────────────────────────────────────

if _IS_WINDOWS:
    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class _INPUT_UNION(ctypes.Union):
        _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]

    class _INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("union", _INPUT_UNION)]

    def _send_key_raw(vk: int, key_up: bool = False) -> None:
        flags = _KEYEVENTF_KEYUP if key_up else 0
        inp = _INPUT(type=_INPUT_MOUSE)
        inp.type = _INPUT_KEYBOARD
        inp.union.ki = _KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=0)
        ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))

    def _send_unicode_char(ch: str) -> None:
        code = ord(ch)
        down = _INPUT(type=_INPUT_KEYBOARD)
        down.union.ki = _KEYBDINPUT(wVk=0, wScan=code, dwFlags=_KEYEVENTF_UNICODE, time=0, dwExtraInfo=0)
        up = _INPUT(type=_INPUT_KEYBOARD)
        up.union.ki = _KEYBDINPUT(wVk=0, wScan=code, dwFlags=_KEYEVENTF_UNICODE | _KEYEVENTF_KEYUP, time=0, dwExtraInfo=0)
        arr = (_INPUT * 2)(down, up)
        ctypes.windll.user32.SendInput(2, arr, ctypes.sizeof(_INPUT))

    def _send_mouse_flags(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> None:
        inp = _INPUT(type=_INPUT_MOUSE)
        inp.union.mi = _MOUSEINPUT(dx=dx, dy=dy, mouseData=data, dwFlags=flags, time=0, dwExtraInfo=0)
        ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))
else:
    def _send_key_raw(vk: int, key_up: bool = False) -> None:
        raise RuntimeError("Windows native input is unavailable on this platform.")

    def _send_unicode_char(ch: str) -> None:
        raise RuntimeError("Windows native input is unavailable on this platform.")

    def _send_mouse_flags(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> None:
        raise RuntimeError("Windows native input is unavailable on this platform.")


def _resolve_vk(key: str) -> int:
    clean = str(key or "").strip().lower()
    if clean in _VK_MAP:
        return _VK_MAP[clean]
    if len(clean) == 1:
        ch = clean.upper()
        if "A" <= ch <= "Z" or "0" <= ch <= "9":
            return ord(ch)
    raise ValueError(f"Unsupported key name: '{key}'")


def _button_flags(button: str) -> tuple[int, int]:
    b = str(button or "left").strip().lower()
    if b == "right":
        return _MOUSEEVENTF_RIGHTDOWN, _MOUSEEVENTF_RIGHTUP
    if b == "middle":
        return _MOUSEEVENTF_MIDDLEDOWN, _MOUSEEVENTF_MIDDLEUP
    return _MOUSEEVENTF_LEFTDOWN, _MOUSEEVENTF_LEFTUP


# ── Held-Input Ownership Guard (from NOCA physical_input.py) ────────────────

class PhysicalInputGuard:
    """Tracks every held key/mouse button and guarantees clean release on abort/exit."""

    def __init__(self, *, key_sender=None, mouse_sender=None) -> None:
        self._lock = threading.Lock()
        self._held_keys: list[int] = []
        self._held_buttons: list[str] = []
        self._key_sender = key_sender or _send_key_raw
        self._mouse_sender = mouse_sender or _send_mouse_flags

    @property
    def held_keys(self) -> list[int]:
        with self._lock:
            return list(self._held_keys)

    @property
    def held_buttons(self) -> list[str]:
        with self._lock:
            return list(self._held_buttons)

    def key_down(self, vk: int) -> None:
        self._key_sender(vk, False)
        with self._lock:
            if vk not in self._held_keys:
                self._held_keys.append(vk)

    def key_up(self, vk: int) -> None:
        try:
            self._key_sender(vk, True)
        finally:
            with self._lock:
                if vk in self._held_keys:
                    self._held_keys.remove(vk)

    def mouse_down(self, button: str = "left") -> None:
        down_flag, _ = _button_flags(button)
        self._mouse_sender(down_flag)
        with self._lock:
            if button not in self._held_buttons:
                self._held_buttons.append(button)

    def mouse_up(self, button: str = "left") -> None:
        _, up_flag = _button_flags(button)
        try:
            self._mouse_sender(up_flag)
        finally:
            with self._lock:
                if button in self._held_buttons:
                    self._held_buttons.remove(button)

    def release_all(self) -> dict[str, int]:
        """Release all tracked keys and mouse buttons in LIFO order."""
        with self._lock:
            keys = list(reversed(self._held_keys))
            buttons = list(reversed(self._held_buttons))
            self._held_keys.clear()
            self._held_buttons.clear()

        released_keys = 0
        for vk in keys:
            try:
                self._key_sender(vk, True)
                released_keys += 1
            except Exception as exc:
                logger.debug("[ComputerController] Failed releasing vk=%s: %s", vk, exc)

        released_buttons = 0
        for btn in buttons:
            try:
                _, up_flag = _button_flags(btn)
                self._mouse_sender(up_flag)
                released_buttons += 1
            except Exception as exc:
                logger.debug("[ComputerController] Failed releasing button=%s: %s", btn, exc)

        return {"released_keys": released_keys, "released_buttons": released_buttons}


_INPUT_GUARD = PhysicalInputGuard()
atexit.register(_INPUT_GUARD.release_all)


def release_all_inputs() -> dict[str, int]:
    """Best-effort cleanup invoked on voice interrupt, cancel, or shutdown."""
    return _INPUT_GUARD.release_all()


# ── Screen Geometry & Capture ────────────────────────────────────────────────

def get_virtual_screen_bounds() -> dict[str, int]:
    if not _IS_WINDOWS:
        return {"origin_x": 0, "origin_y": 0, "width": 1920, "height": 1080}
    u = ctypes.windll.user32
    return {
        "origin_x": int(u.GetSystemMetrics(_SM_XVIRTUALSCREEN)),
        "origin_y": int(u.GetSystemMetrics(_SM_YVIRTUALSCREEN)),
        "width": int(u.GetSystemMetrics(_SM_CXVIRTUALSCREEN)) or 1920,
        "height": int(u.GetSystemMetrics(_SM_CYVIRTUALSCREEN)) or 1080,
    }


def _abs_mouse_coords(x: int, y: int) -> tuple[int, int]:
    bounds = get_virtual_screen_bounds()
    w = max(1, bounds["width"] - 1)
    h = max(1, bounds["height"] - 1)
    ax = int(round((x - bounds["origin_x"]) * 65535 / w))
    ay = int(round((y - bounds["origin_y"]) * 65535 / h))
    return max(0, min(65535, ax)), max(0, min(65535, ay))


def _resolve_target_point(x: float, y: float, *, grid: bool = False, scale: int = 1000) -> tuple[int, int]:
    bounds = get_virtual_screen_bounds()
    if grid:
        px, py = grid_point((bounds["width"], bounds["height"]), scale, x, y)
        return bounds["origin_x"] + px, bounds["origin_y"] + py
    return int(round(x)), int(round(y))


def _ensure_per_monitor_dpi_aware() -> None:
    """Enable per-monitor-v2 DPI awareness once so Win32 coords match physical pixels."""
    if not _IS_WINDOWS:
        return
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except Exception:
        pass
    try:
        # PROCESS_PER_MONITOR_DPI_AWARE = 2
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass


_ensure_per_monitor_dpi_aware()

_RETAINED_LOCK = threading.Lock()
_RETAINED_SHOTS: dict[str, dict[str, Any]] = {}
_MAX_RETAINED_SHOTS = 16


def _get_cursor_pos() -> tuple[int, int] | None:
    if not _IS_WINDOWS:
        return None
    pt = wintypes.POINT()
    if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
        return int(pt.x), int(pt.y)
    return None


def _get_foreground_hwnd() -> int:
    if not _IS_WINDOWS:
        return 0
    return int(ctypes.windll.user32.GetForegroundWindow())


def _composite_cursor_marker(img: Any, origin_x: int, origin_y: int) -> tuple[int, int] | None:
    """Draw a subtle high-contrast crosshair cursor marker at the live cursor position."""
    pos = _get_cursor_pos()
    if pos is None:
        return None
    cx, cy = pos[0] - origin_x, pos[1] - origin_y
    if not (0 <= cx < img.width and 0 <= cy < img.height):
        return None
    try:
        from PIL import ImageDraw

        draw = ImageDraw.Draw(img)
        r = 10
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(255, 60, 60), width=2)
        draw.line((cx - r - 4, cy, cx + r + 4, cy), fill=(255, 255, 255), width=1)
        draw.line((cx, cy - r - 4, cx, cy + r + 4), fill=(255, 255, 255), width=1)
        return pos
    except Exception:
        return None


def check_state_freshness(
    expected_state_id: str | None = None,
    expected_hwnd: int | None = None,
) -> tuple[bool, str | None]:
    """Verify the foreground window has not changed since a referenced screenshot state."""
    if not expected_state_id and not expected_hwnd:
        return True, None
    cur_hwnd = _get_foreground_hwnd()
    if expected_hwnd and cur_hwnd != int(expected_hwnd):
        return False, f"Foreground window changed (expected hwnd={expected_hwnd}, current hwnd={cur_hwnd}). Re-capture first."
    if expected_state_id:
        with _RETAINED_LOCK:
            rec = _RETAINED_SHOTS.get(str(expected_state_id))
        if rec is None:
            return False, f"Unknown or expired screenshot state_id '{expected_state_id}'. Re-capture first."
        saved_hwnd = int(rec.get("hwnd") or 0)
        if saved_hwnd and cur_hwnd != saved_hwnd:
            return False, f"Active window changed since state '{expected_state_id}' (was {saved_hwnd}, now {cur_hwnd}). Re-capture first."
    return True, None


def capture_screen(
    save_path: str | Path | None = None,
    *,
    draw_cursor: bool = True,
) -> dict[str, Any]:
    """Capture the primary/virtual display and return PNG bytes metadata + geometry + cursor."""
    import mss
    from PIL import Image

    state_id = f"scr_{uuid.uuid4().hex[:12]}"
    fg_hwnd = _get_foreground_hwnd()
    with mss.MSS() as sct:
        mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
        raw = sct.grab(mon)
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

    cursor_pos = _composite_cursor_marker(img, int(mon["left"]), int(mon["top"])) if draw_cursor else _get_cursor_pos()

    out_path: str | None = None
    buf = BytesIO()
    img.save(buf, format="PNG")
    png_bytes = buf.getvalue()

    if save_path:
        target = Path(save_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(png_bytes)
        out_path = str(target)

    geometry = {
        "origin_x": int(mon["left"]),
        "origin_y": int(mon["top"]),
        "width": int(img.width),
        "height": int(img.height),
    }

    with _RETAINED_LOCK:
        _RETAINED_SHOTS[state_id] = {
            "png_bytes": png_bytes,
            "geometry": geometry,
            "hwnd": fg_hwnd,
            "captured_at": time.time(),
        }
        while len(_RETAINED_SHOTS) > _MAX_RETAINED_SHOTS:
            oldest = next(iter(_RETAINED_SHOTS))
            _RETAINED_SHOTS.pop(oldest, None)

    return {
        "success": True,
        "state_id": state_id,
        "hwnd": fg_hwnd,
        "cursor": {"x": cursor_pos[0], "y": cursor_pos[1]} if cursor_pos else None,
        "geometry": geometry,
        "byte_size": len(png_bytes),
        "saved_path": out_path,
        "png_bytes": png_bytes,
    }


def zoom_screenshot(
    state_id: str,
    x: float,
    y: float,
    width: float,
    height: float,
    *,
    output_width: int = 1024,
    grid: bool = False,
    scale: int = 1000,
    save_path: str | Path | None = None,
) -> dict[str, Any]:
    """Crop & enlarge a retained screenshot region with exact coordinate back-mapping."""
    from PIL import Image

    with _RETAINED_LOCK:
        rec = _RETAINED_SHOTS.get(str(state_id))
    if rec is None:
        return {"success": False, "error": f"Screenshot state_id '{state_id}' not found. Capture a fresh screenshot first."}

    with Image.open(BytesIO(rec["png_bytes"])) as img:
        orig_w, orig_h = img.size
        if grid:
            px, py, pw, ph = grid_region((orig_w, orig_h), scale, x, y, width, height)
        else:
            px, py, pw, ph = int(round(x)), int(round(y)), int(round(width)), int(round(height))
        if px < 0 or py < 0 or pw <= 0 or ph <= 0 or px + pw > orig_w or py + ph > orig_h:
            return {"success": False, "error": f"Crop ({px},{py},{pw},{ph}) exceeds screenshot {orig_w}x{orig_h}."}
        out_w = max(1, min(2048, int(output_width)))
        out_h = max(1, min(2048, round(ph * out_w / pw)))
        crop = img.crop((px, py, px + pw, py + ph)).resize((out_w, out_h), Image.Resampling.LANCZOS)
        buf = BytesIO()
        crop.save(buf, format="PNG")
        png_bytes = buf.getvalue()

    out_path: str | None = None
    if save_path:
        target = Path(save_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(png_bytes)
        out_path = str(target)

    geo = rec["geometry"]
    mapping = {
        "origin_x": int(geo["origin_x"]) + px,
        "origin_y": int(geo["origin_y"]) + py,
        "original_pixels_per_crop_pixel_x": pw / out_w,
        "original_pixels_per_crop_pixel_y": ph / out_h,
    }
    return {
        "success": True,
        "source_state_id": state_id,
        "original_size": {"width": orig_w, "height": orig_h},
        "crop_size": {"width": out_w, "height": out_h},
        "coordinate_mapping": mapping,
        "byte_size": len(png_bytes),
        "saved_path": out_path,
        "output": (
            f"Zoomed state '{state_id}' crop=({px},{py},{pw},{ph}) -> {out_w}x{out_h} "
            f"(origin=({mapping['origin_x']},{mapping['origin_y']}), {len(png_bytes)} bytes)."
        ),
    }


# ── Window Discovery & Focus ─────────────────────────────────────────────────

@dataclass(frozen=True)
class WindowDescriptor:
    hwnd: int
    pid: int
    title: str
    class_name: str
    rect: dict[str, int]


def _get_window_rect(hwnd: int) -> dict[str, int]:
    rect = wintypes.RECT()
    try:
        res = ctypes.windll.dwmapi.DwmGetWindowAttribute(
            hwnd,
            _DWMWA_EXTENDED_FRAME_BOUNDS,
            ctypes.byref(rect),
            ctypes.sizeof(rect),
        )
        if res != 0:
            ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect))
    except Exception:
        ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return {
        "x": int(rect.left),
        "y": int(rect.top),
        "width": max(0, int(rect.right - rect.left)),
        "height": max(0, int(rect.bottom - rect.top)),
    }


def list_windows(*, limit: int = 30) -> list[dict[str, Any]]:
    """Enumerate visible top-level titled Windows applications."""
    if not _IS_WINDOWS:
        return []
    user32 = ctypes.windll.user32
    items: list[dict[str, Any]] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _enum_cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if not title:
            return True
        cls_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls_buf, 256)
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        rect = _get_window_rect(hwnd)
        if rect["width"] <= 0 or rect["height"] <= 0:
            return True
        items.append(
            {
                "hwnd": int(hwnd),
                "pid": int(pid.value),
                "title": title,
                "class_name": cls_buf.value,
                "rect": rect,
            }
        )
        return len(items) < max(1, min(100, int(limit)))

    user32.EnumWindows(_enum_cb, 0)
    return items


def focus_window(target: str | int) -> dict[str, Any]:
    """Restore and focus a window by exact HWND or case-insensitive title substring."""
    if not _IS_WINDOWS:
        return {"success": False, "error": "Windows only"}
    user32 = ctypes.windll.user32
    hwnd: int | None = None
    matched_title = ""

    if isinstance(target, int) or (isinstance(target, str) and target.strip().isdigit()):
        cand = int(target)
        if user32.IsWindow(cand):
            hwnd = cand
            length = user32.GetWindowTextLengthW(cand)
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(cand, buf, length + 1)
            matched_title = buf.value.strip()
    else:
        needle = str(target or "").strip().lower()
        if needle:
            for win in list_windows(limit=80):
                if needle in win["title"].lower() or needle in win["class_name"].lower():
                    hwnd = int(win["hwnd"])
                    matched_title = win["title"]
                    break

    if not hwnd:
        return {"success": False, "error": f"No visible window matching '{target}'."}

    try:
        user32.ShowWindow(hwnd, _SW_RESTORE)
        user32.SetForegroundWindow(hwnd)
    except Exception as exc:
        return {"success": False, "error": f"Failed focusing window '{matched_title}': {exc}"}
    return {"success": True, "hwnd": hwnd, "title": matched_title, "output": f"Focused window: {matched_title} (hwnd={hwnd})"}


# ── Input Actions ────────────────────────────────────────────────────────────

def move_mouse(x: float, y: float, *, grid: bool = False, scale: int = 1000) -> dict[str, Any]:
    px, py = _resolve_target_point(x, y, grid=grid, scale=scale)
    ax, ay = _abs_mouse_coords(px, py)
    _send_mouse_flags(_MOUSEEVENTF_MOVE | _MOUSEEVENTF_ABSOLUTE | _MOUSEEVENTF_VIRTUALDESK, dx=ax, dy=ay)
    return {"success": True, "x": px, "y": py, "output": f"Moved cursor to ({px}, {py})."}


def click_mouse(
    x: float | None = None,
    y: float | None = None,
    *,
    button: str = "left",
    double: bool = False,
    grid: bool = False,
    scale: int = 1000,
) -> dict[str, Any]:
    moved = None
    if x is not None and y is not None:
        moved = move_mouse(x, y, grid=grid, scale=scale)
    clicks = 2 if double else 1
    try:
        for _ in range(clicks):
            _INPUT_GUARD.mouse_down(button)
            time.sleep(0.02)
            _INPUT_GUARD.mouse_up(button)
            if double:
                time.sleep(0.05)
    finally:
        _INPUT_GUARD.release_all()
    loc = f" at ({moved['x']}, {moved['y']})" if moved else ""
    kind = "Double-clicked" if double else "Clicked"
    return {"success": True, "output": f"{kind} {button} button{loc}."}


def scroll_mouse(delta: int = -3, *, x: float | None = None, y: float | None = None, grid: bool = False) -> dict[str, Any]:
    if x is not None and y is not None:
        move_mouse(x, y, grid=grid)
    wheel_units = int(delta) * 120
    _send_mouse_flags(_MOUSEEVENTF_WHEEL, data=wheel_units & 0xFFFFFFFF)
    direction = "up" if delta > 0 else "down"
    return {"success": True, "output": f"Scrolled {direction} ({abs(int(delta))} notches)."}


def type_text(text: str) -> dict[str, Any]:
    if not text:
        return {"success": False, "error": "text is required"}
    try:
        for ch in str(text):
            if ch == "\n":
                _INPUT_GUARD.key_down(_VK_MAP["enter"])
                _INPUT_GUARD.key_up(_VK_MAP["enter"])
            else:
                _send_unicode_char(ch)
            time.sleep(0.004)
    finally:
        _INPUT_GUARD.release_all()
    return {"success": True, "output": f"Typed {len(text)} character(s)."}


def press_hotkey(keys: list[str] | str) -> dict[str, Any]:
    if isinstance(keys, str):
        parts = [p.strip() for p in keys.replace("-", "+").split("+") if p.strip()]
    else:
        parts = [str(p).strip() for p in keys if str(p).strip()]
    if not parts:
        return {"success": False, "error": "keys is required"}
    vks = [_resolve_vk(p) for p in parts]
    try:
        for vk in vks:
            _INPUT_GUARD.key_down(vk)
            time.sleep(0.015)
        time.sleep(0.02)
        for vk in reversed(vks):
            _INPUT_GUARD.key_up(vk)
    finally:
        _INPUT_GUARD.release_all()
    combo = "+".join(parts)
    return {"success": True, "output": f"Pressed hotkey: {combo}."}


# ── Unified Tool Entrypoint ──────────────────────────────────────────────────

def computer_control_structured(
    args: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Unified structured entrypoint for A.Y.U.'s `computer_control` voice tool."""
    action = str(args.get("action") or "").strip().lower()
    use_grid = bool(args.get("grid", False))
    scale = int(args.get("scale", 1000) or 1000)

    try:
        if action in ("list_windows", "windows"):
            wins = list_windows(limit=int(args.get("limit", 25) or 25))
            lines = [f"- [{w['hwnd']}] {w['title']} ({w['rect']['width']}x{w['rect']['height']})" for w in wins]
            return {"success": True, "windows": wins, "output": "\n".join(lines) or "No visible windows found."}

        if action == "focus_window":
            target = args.get("hwnd") or args.get("title") or args.get("target") or ""
            return focus_window(target)

        if action == "screenshot":
            res = capture_screen(save_path=args.get("save_path"), draw_cursor=bool(args.get("draw_cursor", True)))
            res.pop("png_bytes", None)
            geo = res["geometry"]
            cur = f", cursor=({res['cursor']['x']},{res['cursor']['y']})" if res.get("cursor") else ""
            res["output"] = (
                f"Captured screen {geo['width']}x{geo['height']} "
                f"(state_id={res['state_id']}, hwnd={res['hwnd']}{cur}, {res['byte_size']} bytes)."
            )
            return res

        if action == "zoom_screenshot":
            return zoom_screenshot(
                str(args.get("state_id") or ""),
                float(args.get("x", 0)),
                float(args.get("y", 0)),
                float(args.get("width", 100)),
                float(args.get("height", 100)),
                output_width=int(args.get("output_width", 1024) or 1024),
                grid=use_grid,
                scale=scale,
                save_path=args.get("save_path"),
            )

        if action == "uia_snapshot":
            from actions.system.computer_uia import uia_snapshot

            return uia_snapshot(
                hwnd=int(args["hwnd"]) if args.get("hwnd") else None,
                max_elements=int(args.get("limit", 60) or 60),
                interactive_only=bool(args.get("interactive_only", True)),
            )

        if action == "uia_action":
            from actions.system.computer_uia import uia_action

            return uia_action(
                index=int(args["index"]) if args.get("index") is not None else None,
                name=str(args.get("name") or ""),
                operation=str(args.get("operation") or "invoke"),
                text=str(args.get("text") or ""),
                hwnd=int(args["hwnd"]) if args.get("hwnd") else None,
            )

        if action in ("click", "move", "scroll", "type", "hotkey"):
            fresh, reason = check_state_freshness(
                expected_state_id=args.get("expected_state_id"),
                expected_hwnd=int(args["expected_hwnd"]) if args.get("expected_hwnd") else None,
            )
            if not fresh:
                return {"success": False, "stale_state": True, "error": reason, "output": reason}

        if action == "click":
            return click_mouse(
                args.get("x"),
                args.get("y"),
                button=str(args.get("button") or "left"),
                double=bool(args.get("double", False)),
                grid=use_grid,
                scale=scale,
            )

        if action == "move":
            return move_mouse(float(args["x"]), float(args["y"]), grid=use_grid, scale=scale)

        if action == "scroll":
            return scroll_mouse(
                int(args.get("delta", -3)),
                x=args.get("x"),
                y=args.get("y"),
                grid=use_grid,
            )

        if action == "type":
            return type_text(str(args.get("text") or ""))

        if action == "hotkey":
            return press_hotkey(args.get("keys") or "")

        if action == "release_all":
            rel = release_all_inputs()
            return {"success": True, **rel, "output": f"Released {rel['released_keys']} key(s) and {rel['released_buttons']} button(s)."}

        return {
            "success": False,
            "error": (
                f"Unknown computer_control action '{action}'. "
                "Use: list_windows, focus_window, screenshot, zoom_screenshot, uia_snapshot, "
                "uia_action, click, move, scroll, type, hotkey, release_all."
            ),
            "output": f"Unknown computer_control action: {action}",
        }
    except Exception as exc:
        release_all_inputs()
        logger.warning("[ComputerController] Action '%s' failed: %s", action, exc)
        return {"success": False, "error": str(exc), "output": f"computer_control error ({action}): {exc}"}


__all__ = [
    "PhysicalInputGuard",
    "capture_screen",
    "check_state_freshness",
    "click_mouse",
    "computer_control_structured",
    "focus_window",
    "get_virtual_screen_bounds",
    "grid_point",
    "grid_region",
    "list_windows",
    "move_mouse",
    "press_hotkey",
    "release_all_inputs",
    "scroll_mouse",
    "type_text",
    "zoom_screenshot",
]

