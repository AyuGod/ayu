"""
A.Y.U. Cognitive Engine — Dwell-Gated Visual Workbench Glimpse
══════════════════════════════════════════════════════════════
Reads active-window visible text ONLY when:
  1. The window is NOT sensitive (`is_sensitive=False`)
  2. The user has dwelled >= 60s OR frustration_score >= 0.60
  3. At least `cooldown_s` (45s) has elapsed since the last glimpse

Extracts concrete error signatures (e.g. `TimeoutError`, `AssertionError`, `FAILED`)
without ever saving raw screenshots to disk.
"""

from __future__ import annotations

import hashlib
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

_SPECIFIC_ERROR_RE = re.compile(
    r"\b([A-Za-z_][A-Za-z0-9_]*(?:Error|Exception)|FAILED|ERR_[A-Z0-9_]+|panic:|fatal:)\b[^\r\n]{0,80}"
)
_GENERIC_ERROR_RE = re.compile(r"\bTraceback\b[^\r\n]{0,80}")


def _default_uia_reader(process_name: str) -> str:
    """Best-effort Win32 UIAutomation visible-text snippet (never captures passwords)."""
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


@dataclass
class GlimpseResult:
    text_preview: str
    error_signature: str
    error_hash: str
    repeat_count: int
    timestamp: float


class ScreenGlimpseReader:
    """Privacy-first, dwell-gated active workbench error & context reader."""

    def __init__(
        self,
        *,
        reader_fn: Callable[[str], str] | None = None,
        min_dwell_s: float = 60.0,
        min_frustration: float = 0.60,
        cooldown_s: float = 45.0,
    ) -> None:
        self._reader_fn = reader_fn or _default_uia_reader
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
        now: float | None = None,
    ) -> GlimpseResult | None:
        curr = float(time.time() if now is None else now)
        if is_sensitive:
            return None
        if dwell_s < self.min_dwell_s and frustration_score < self.min_frustration:
            return None
        if (curr - self._last_glimpse_ts) < self.cooldown_s:
            return self._last_result

        self._last_glimpse_ts = curr
        try:
            raw = str(self._reader_fn(process_name) or "").strip()
        except Exception:
            raw = ""
        if not raw:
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

        res = GlimpseResult(
            text_preview=raw[:240],
            error_signature=err_sig,
            error_hash=err_hash,
            repeat_count=rep,
            timestamp=curr,
        )
        self._last_result = res
        return res
