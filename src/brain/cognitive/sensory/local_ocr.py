"""
A.Y.U. Cognitive Engine — Optional Diff-Gated Local OCR (Ladder Reader #1)
═══════════════════════════════════════════════════════════════════════════
Reads text from the **active foreground window rectangle only** in memory:
  - Never saves screenshots to disk
  - Never calls any cloud API
  - Strictly cooldown-gated (default 60s)
  - Gracefully returns "" if no local OCR backend is installed

Backend priority:
  1. `rapidocr_onnxruntime` (high accuracy on dark-mode IDEs/terminals, local ONNX)
  2. `winrt` (`Windows.Media.Ocr`, built-in Windows 10/11 OCR)
  3. `pytesseract` (fallback if present)
"""

from __future__ import annotations

import asyncio
import io
import logging
import time
from collections.abc import Callable
from typing import Any

logger = logging.getLogger("AYU.Cognitive.LocalOCR")

_RAPID_OCR_INSTANCE: Any | None = None
_LOGGED_MISSING_BACKEND = False


def _capture_active_window_image(hwnd: int = 0, max_width: int = 1280) -> Any | None:
    """Capture the foreground window bbox into an in-memory PIL RGB Image."""
    try:
        import win32gui
        from PIL import Image, ImageGrab

        target = int(hwnd) if hwnd else int(win32gui.GetForegroundWindow() or 0)
        if not target:
            return None
        left, top, right, bottom = win32gui.GetWindowRect(target)
        width = right - left
        height = bottom - top
        if width < 80 or height < 40:
            return None
        img = ImageGrab.grab(bbox=(left, top, right, bottom)).convert("RGB")
        if img.width > max_width:
            new_h = max(1, int(img.height * (max_width / img.width)))
            img = img.resize((max_width, new_h), Image.Resampling.LANCZOS)
        return img
    except Exception as exc:
        logger.debug("[LocalOCR] Active window capture skipped: %s", exc)
        return None


def _run_rapidocr(img: Any) -> str:
    global _RAPID_OCR_INSTANCE
    import numpy as np
    from rapidocr_onnxruntime import RapidOCR  # type: ignore[import-not-found]

    if _RAPID_OCR_INSTANCE is None:
        _RAPID_OCR_INSTANCE = RapidOCR()
    arr = np.asarray(img)
    result, _ = _RAPID_OCR_INSTANCE(arr)
    if not result:
        return ""
    lines = [str(item[1]).strip() for item in result if len(item) >= 2 and str(item[1]).strip()]
    return "\n".join(lines)


def _run_winrt_ocr(img: Any) -> str:
    from winrt.windows.graphics.imaging import BitmapDecoder  # type: ignore[import-not-found]
    from winrt.windows.media.ocr import OcrEngine  # type: ignore[import-not-found]
    from winrt.windows.storage.streams import (  # type: ignore[import-not-found]
        DataWriter,
        InMemoryRandomAccessStream,
    )

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    png_bytes = buf.getvalue()

    async def _recognize() -> str:
        stream = InMemoryRandomAccessStream()
        writer = DataWriter(stream)
        writer.write_bytes(png_bytes)
        await writer.store_async()
        writer.detach_stream()
        stream.seek(0)
        decoder = await BitmapDecoder.create_async(stream)
        bitmap = await decoder.get_software_bitmap_async()
        engine = OcrEngine.try_create_from_user_profile_languages()
        if engine is None:
            return ""
        ocr_res = await engine.recognize_async(bitmap)
        return str(ocr_res.text or "")

    try:
        asyncio.get_running_loop()
        # Avoid nested event-loop crashes when invoked from an async loop.
        return ""
    except RuntimeError:
        return asyncio.run(_recognize())


def _run_pytesseract(img: Any) -> str:
    import pytesseract  # type: ignore[import-not-found]

    return str(pytesseract.image_to_string(img) or "")


def _detect_available_backend() -> str:
    for mod, name in (
        ("rapidocr_onnxruntime", "rapidocr"),
        ("winrt.windows.media.ocr", "winrt"),
        ("pytesseract", "pytesseract"),
    ):
        try:
            __import__(mod)
            return name
        except Exception:
            continue
    return "none"


def ocr_backend_name() -> str:
    """Return the active local OCR backend name ('rapidocr'|'winrt'|'pytesseract'|'none')."""
    return _detect_available_backend()


def _default_ocr_extract(hwnd: int = 0) -> str:
    global _LOGGED_MISSING_BACKEND
    backend = _detect_available_backend()
    if backend == "none":
        if not _LOGGED_MISSING_BACKEND:
            _LOGGED_MISSING_BACKEND = True
            logger.debug("[LocalOCR] No local OCR backend installed; OCR reader is a no-op.")
        return ""

    img = _capture_active_window_image(hwnd=hwnd)
    if img is None:
        return ""

    for name, fn in (
        ("rapidocr", _run_rapidocr),
        ("winrt", _run_winrt_ocr),
        ("pytesseract", _run_pytesseract),
    ):
        if name != backend and backend != "auto":
            continue
        try:
            txt = fn(img)
            if txt and txt.strip():
                return txt.strip()
        except Exception as exc:
            logger.debug("[LocalOCR] Backend '%s' failed: %s", name, exc)
    return ""


class LocalOcrReader:
    """Cooldown-gated, in-memory active-window local OCR reader."""

    def __init__(
        self,
        *,
        cooldown_s: float = 60.0,
        max_chars: int = 600,
        backend_fn: Callable[[int], str] | None = None,
    ) -> None:
        self.cooldown_s = float(cooldown_s)
        self.max_chars = max(80, int(max_chars))
        self._backend_fn = backend_fn or _default_ocr_extract
        self._last_ts: float = 0.0

    def extract(self, *, hwnd: int = 0, now: float | None = None) -> str:
        curr = float(time.time() if now is None else now)
        if self._last_ts > 0.0 and (curr - self._last_ts) < self.cooldown_s:
            return ""
        self._last_ts = curr
        try:
            raw = str(self._backend_fn(int(hwnd)) or "").strip()
        except Exception:
            raw = ""
        if not raw:
            return ""
        return " ".join(raw.split())[: self.max_chars]


def extract_active_window_text_ocr(hwnd: int = 0, *, max_chars: int = 600) -> str:
    """One-shot helper for extracting normalized active-window OCR text."""
    raw = _default_ocr_extract(hwnd=hwnd)
    return " ".join(raw.split())[:max_chars] if raw else ""


__all__ = [
    "LocalOcrReader",
    "extract_active_window_text_ocr",
    "ocr_backend_name",
]

