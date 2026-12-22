"""
A.Y.U. Cognitive Engine — 3-Way Verified Visual Workbench Glimpse
══════════════════════════════════════════════════════════════════
Simultaneous verification ladder reading active-window context ONLY when:
  1. Gate #3 (`privacy_gate`) clears the window (not sensitive, incognito, bank, or DM)
  2. The user has dwelled >= 60s OR frustration_score >= 0.60
  3. At least `cooldown_s` (45s) has elapsed since the last glimpse

Verification layers:
  - Gate #3: `evaluate_privacy_gate()` / `check_extracted_text_privacy()` (hard veto)
  - Reader #2: Bounded `pywinauto` shallow UIA tree walk + lightweight app-context hints
               (falls back to `uiautomation` only if `pywinauto` is unavailable)
  - Reader #1: Cooldown-gated `LocalOcrReader` (runs only when UIA is sparse or visual
               change cross-check is requested)

Merges signals into a confidence-scored `GlimpseResult` (`speech_tier`:
`silent` | `fallback` | `soft` | `specific`) without ever saving screenshots to disk.
"""

from __future__ import annotations

import hashlib
import re
import time
from collections.abc import Callable
from dataclasses import dataclass

from brain.cognitive.sensory.local_ocr import LocalOcrReader
from brain.cognitive.sensory.privacy_gate import (
    PrivacyVerdict,
    check_extracted_text_privacy,
    evaluate_privacy_gate,
)

_SPECIFIC_ERROR_RE = re.compile(
    r"\b([A-Za-z_][A-Za-z0-9_]*(?:Error|Exception)|FAILED|ERR_[A-Z0-9_]+|panic:|fatal:)\b[^\r\n]{0,80}"
)
_GENERIC_ERROR_RE = re.compile(r"\bTraceback\b[^\r\n]{0,80}")
_TOKEN_RE = re.compile(r"[a-z0-9_]{3,}")

_UI_INTERESTING_TYPES = frozenset({
    "Text",
    "Document",
    "TabItem",
    "Header",
    "HeaderItem",
    "TitleBar",
    "ListItem",
    "Edit",
    "StatusBar",
})


def _extract_tokens(text: str) -> set[str]:
    return set(_TOKEN_RE.findall((text or "").lower()))


def _pywinauto_shallow_uia_reader(
    process_name: str,
    *,
    max_depth: int = 3,
    max_nodes: int = 60,
    max_ms: float = 150.0,
    max_chars: int = 800,
) -> str:
    """Bounded shallow active-window UIA tree reader using pywinauto (skips passwords)."""
    try:
        import win32gui
        from pywinauto import Desktop

        hwnd = int(win32gui.GetForegroundWindow() or 0)
        if not hwnd:
            return ""

        deadline = time.monotonic() + (max_ms / 1000.0)
        root = Desktop(backend="uia").window(handle=hwnd)
        snippets: list[str] = []
        seen: set[str] = set()
        total_chars = 0
        visited = 0

        stack: list[tuple[object, int]] = [(root, 0)]
        while stack and visited < max_nodes and total_chars < max_chars:
            if time.monotonic() > deadline:
                break
            ctrl, depth = stack.pop(0)
            visited += 1
            try:
                info = getattr(ctrl, "element_info", None)
                if info is not None and getattr(info, "is_password", False):
                    continue
                ctype = str(getattr(info, "control_type", "") or "") if info is not None else ""
                name = str(getattr(info, "name", "") or "").strip() if info is not None else ""
                if name and (ctype in _UI_INTERESTING_TYPES or depth <= 1):
                    compact = " ".join(name.split())[:140]
                    low = compact.lower()
                    if compact and low not in seen and len(compact) >= 3:
                        seen.add(low)
                        snippets.append(compact)
                        total_chars += len(compact) + 1
                if depth < max_depth and time.monotonic() <= deadline:
                    try:
                        children = ctrl.children()
                        for ch in children[:16]:
                            stack.append((ch, depth + 1))
                    except Exception:
                        pass
            except Exception:
                continue

        return "\n".join(snippets)[:max_chars].strip()
    except Exception:
        return ""


def _legacy_uiautomation_reader(process_name: str) -> str:
    """Secondary fallback if pywinauto is unavailable."""
    try:
        import uiautomation as auto  # type: ignore[import-not-found]

        ctrl = auto.GetFocusedControl()
        if ctrl is None:
            return ""
        name = str(getattr(ctrl, "Name", "") or "")
        val = ""
        try:
            vp = ctrl.GetValuePattern()
            if vp is not None:
                val = str(vp.Value or "")[:400]
        except Exception:
            pass
        return f"{name}\n{val}".strip()[:500]
    except Exception:
        return ""


def _default_uia_reader(process_name: str) -> str:
    """Default Reader #2: pywinauto shallow tree with legacy uiautomation fallback."""
    txt = _pywinauto_shallow_uia_reader(process_name)
    if txt:
        return txt
    return _legacy_uiautomation_reader(process_name)


def extract_app_hint(process_name: str, window_title: str, uia_text: str) -> str:
    """Lightweight read-only app-context hint for IDE/chat/browser windows."""
    proc = (process_name or "").lower()
    combined = f"{window_title}\n{uia_text}".lower()
    if any(k in proc for k in ("antigravity", "code", "cursor", "windsurf", "pycharm")):
        if any(k in combined for k in ("chat", "assistant", "agent", "conversation")):
            return "ide:chat"
        if any(k in combined for k in ("terminal", "powershell", "bash", "output", "debug console")):
            return "ide:terminal"
        return "ide:editor"
    if any(k in proc for k in ("chrome", "msedge", "firefox", "brave")):
        if "github" in combined or "pull request" in combined:
            return "browser:code_review"
        if "youtube" in combined or "video" in combined:
            return "browser:video"
        if "docs" in combined or "documentation" in combined or "stackoverflow" in combined:
            return "browser:docs"
        return "browser:tab"
    if any(k in proc for k in ("windowsterminal", "powershell", "pwsh", "cmd.exe")):
        return "terminal"
    return ""


def _merge_ladder_signals(
    *,
    uia_text: str,
    ocr_text: str,
    app_hint: str,
    used_custom_reader: bool = False,
) -> tuple[str, str, float, str]:
    """
    Merge Reader #2 (UIA + app hint) and Reader #1 (Local OCR).
    Returns: `(merged_text, source, confidence, speech_tier)`.
    """
    uia_clean = (uia_text or "").strip()
    ocr_clean = (ocr_text or "").strip()

    if uia_clean and ocr_clean:
        uia_toks = _extract_tokens(uia_clean)
        ocr_toks = _extract_tokens(ocr_clean)
        overlap = len(uia_toks & ocr_toks)
        denom = max(1, min(len(uia_toks), len(ocr_toks)))
        ratio = overlap / denom
        if ratio >= 0.25 or overlap >= 2:
            merged = f"{uia_clean}\n{ocr_clean}" if ocr_clean not in uia_clean else uia_clean
            return merged, "merged", 0.90, "specific"
        # Disagreement: trust structured UIA over noisy OCR
        return uia_clean, "uia", 0.60, "soft"

    if uia_clean:
        if used_custom_reader or len(uia_clean) >= 40 or app_hint:
            return uia_clean, "uia", 0.80, "specific"
        return uia_clean, "uia", 0.60, "soft"

    if ocr_clean:
        if len(ocr_clean) >= 20:
            return ocr_clean, "ocr", 0.70, "soft"
        return ocr_clean, "ocr", 0.45, "fallback"

    return "", "none", 0.30, "fallback"


@dataclass
class GlimpseResult:
    text_preview: str
    error_signature: str
    error_hash: str
    repeat_count: int
    timestamp: float
    source: str = "uia"
    confidence: float = 0.0
    speech_tier: str = "fallback"
    ui_headings: tuple[str, ...] = ()
    app_hint: str = ""
    privacy_reason: str = ""


class ScreenGlimpseReader:
    """Privacy-first 3-way verified active workbench context reader."""

    def __init__(
        self,
        *,
        reader_fn: Callable[[str], str] | None = None,
        ocr_fn: Callable[[int], str] | None = None,
        privacy_fn: Callable[..., PrivacyVerdict] | None = None,
        min_dwell_s: float = 60.0,
        min_frustration: float = 0.60,
        cooldown_s: float = 45.0,
    ) -> None:
        self._has_custom_reader = reader_fn is not None
        self._reader_fn = reader_fn or _default_uia_reader
        self._ocr_reader = LocalOcrReader() if ocr_fn is None else None
        self._ocr_fn = ocr_fn
        self._privacy_fn = privacy_fn or evaluate_privacy_gate
        self.min_dwell_s = float(min_dwell_s)
        self.min_frustration = float(min_frustration)
        self.cooldown_s = float(cooldown_s)
        self._last_glimpse_ts: float = 0.0
        self._error_counts: dict[str, int] = {}
        self._last_result: GlimpseResult | None = None

    def maybe_glimpse(
        self,
        *,
        process_name: str,
        is_sensitive: bool,
        dwell_s: float,
        frustration_score: float,
        window_title: str = "",
        category: str = "",
        visual_changed: bool = False,
        hwnd: int = 0,
        now: float | None = None,
    ) -> GlimpseResult | None:
        curr = float(time.time() if now is None else now)

        # Gate #3: Hard privacy veto BEFORE reading UIA or OCR
        verdict = self._privacy_fn(
            process_name=process_name,
            window_title=window_title,
            category=category,
            is_sensitive=is_sensitive,
        )
        if verdict.blocked:
            return None

        if dwell_s < self.min_dwell_s and frustration_score < self.min_frustration:
            return None
        if self._last_glimpse_ts > 0.0 and (curr - self._last_glimpse_ts) < self.cooldown_s:
            return self._last_result

        self._last_glimpse_ts = curr

        # Reader #2: Structured UIA (pywinauto shallow tree) + lightweight app hint
        try:
            uia_raw = str(self._reader_fn(process_name) or "").strip()
        except Exception:
            uia_raw = ""

        # Reader #1: Optional Local OCR (only when UIA is sparse OR visual change cross-check)
        ocr_raw = ""
        need_ocr = (len(uia_raw) < 40 and not self._has_custom_reader) or (visual_changed and self._ocr_fn is not None)
        if self._ocr_fn is not None and (len(uia_raw) < 40 or visual_changed):
            need_ocr = True
        if need_ocr:
            try:
                if self._ocr_fn is not None:
                    ocr_raw = str(self._ocr_fn(int(hwnd)) or "").strip()
                elif self._ocr_reader is not None and visual_changed:
                    ocr_raw = self._ocr_reader.extract(hwnd=hwnd, now=curr)
            except Exception:
                ocr_raw = ""

        app_hint = extract_app_hint(process_name, window_title, uia_raw or ocr_raw)
        raw, source, confidence, speech_tier = _merge_ladder_signals(
            uia_text=uia_raw,
            ocr_text=ocr_raw,
            app_hint=app_hint,
            used_custom_reader=self._has_custom_reader,
        )
        if not raw:
            return None

        # Post-extraction Gate #3 leak check on merged text
        leak_verdict = check_extracted_text_privacy(raw)
        if leak_verdict.blocked:
            return None

        m = _SPECIFIC_ERROR_RE.search(raw) or _GENERIC_ERROR_RE.search(raw)
        err_sig = m.group(0).strip()[:100] if m else ""
        err_hash = hashlib.sha1(err_sig.lower().encode("utf-8", errors="ignore")).hexdigest()[:10] if err_sig else ""
        rep = 0
        if err_hash:
            rep = self._error_counts.get(err_hash, 0) + 1
            self._error_counts[err_hash] = rep
            if len(self._error_counts) > 128:
                self._error_counts.clear()

        headings = tuple(
            line.strip()[:80]
            for line in raw.splitlines()
            if line.strip()
        )[:4]

        res = GlimpseResult(
            text_preview=raw[:240],
            error_signature=err_sig,
            error_hash=err_hash,
            repeat_count=rep,
            timestamp=curr,
            source=source,
            confidence=confidence,
            speech_tier=speech_tier,
            ui_headings=headings,
            app_hint=app_hint,
            privacy_reason=verdict.reason,
        )
        self._last_result = res
        return res


__all__ = [
    "GlimpseResult",
    "ScreenGlimpseReader",
    "extract_app_hint",
]
