"""
A.Y.U. Cognitive Engine — Rolling In-Memory Activity Timeline
════════════════════════════════════════════════════════════
Tracks a compact, privacy-safe ring buffer (last ~10 minutes) of foreground
app switches, dwell time, and verified UI/OCR context hints so proactive
curiosity understands the *story* of what the user is doing without saving
screenshots or raw text to disk.
"""

from __future__ import annotations

import datetime
import threading
import time
from collections import deque
from dataclasses import dataclass


@dataclass
class TimelineEntry:
    ts: float
    process_name: str
    category: str = "GENERAL"
    active_document: str = ""
    dwell_s: float = 0.0
    ui_hint: str = ""
    speech_tier: str = "fallback"
    error_signature: str = ""


class ActivityTimeline:
    """Thread-safe, in-memory rolling summary of recent desktop activity."""

    def __init__(
        self,
        *,
        max_entries: int = 30,
        max_age_s: float = 600.0,
    ) -> None:
        self._lock = threading.RLock()
        self._max_entries = max(4, int(max_entries))
        self._max_age_s = max(60.0, float(max_age_s))
        self._entries: deque[TimelineEntry] = deque(maxlen=self._max_entries)

    def _prune(self, now: float) -> None:
        cutoff = now - self._max_age_s
        while self._entries and self._entries[0].ts < cutoff:
            self._entries.popleft()

    def record_window_switch(
        self,
        *,
        process_name: str,
        category: str = "GENERAL",
        active_document: str = "",
        dwell_s: float = 0.0,
        is_sensitive: bool = False,
        now: float | None = None,
    ) -> None:
        curr = float(time.time() if now is None else now)
        proc = (process_name or "").strip().lower()
        if not proc:
            return
        doc = "" if is_sensitive else (active_document or "").strip()[:80]
        cat = "SENSITIVE" if is_sensitive else (category or "GENERAL").strip().upper()
        with self._lock:
            self._prune(curr)
            if self._entries:
                last = self._entries[-1]
                if last.process_name == proc and last.active_document == doc:
                    last.dwell_s = max(last.dwell_s, float(dwell_s))
                    last.ts = curr
                    return
            self._entries.append(
                TimelineEntry(
                    ts=curr,
                    process_name=proc,
                    category=cat,
                    active_document=doc,
                    dwell_s=max(0.0, float(dwell_s)),
                )
            )

    def record_glimpse(
        self,
        *,
        process_name: str,
        ui_hint: str = "",
        error_signature: str = "",
        speech_tier: str = "fallback",
        is_sensitive: bool = False,
        dwell_s: float = 0.0,
        now: float | None = None,
    ) -> None:
        curr = float(time.time() if now is None else now)
        if is_sensitive or speech_tier == "silent":
            return
        proc = (process_name or "").strip().lower()
        if not proc:
            return
        clean_hint = " ".join((ui_hint or "").split())[:120]
        clean_err = " ".join((error_signature or "").split())[:80]
        with self._lock:
            self._prune(curr)
            if self._entries and self._entries[-1].process_name == proc:
                last = self._entries[-1]
                last.ts = curr
                last.dwell_s = max(last.dwell_s, float(dwell_s))
                if clean_hint:
                    last.ui_hint = clean_hint
                if clean_err:
                    last.error_signature = clean_err
                last.speech_tier = speech_tier
                return
            self._entries.append(
                TimelineEntry(
                    ts=curr,
                    process_name=proc,
                    dwell_s=max(0.0, float(dwell_s)),
                    ui_hint=clean_hint,
                    error_signature=clean_err,
                    speech_tier=speech_tier,
                )
            )

    def entries(self, now: float | None = None) -> list[TimelineEntry]:
        curr = float(time.time() if now is None else now)
        with self._lock:
            self._prune(curr)
            return list(self._entries)

    def format_summary(
        self,
        *,
        max_entries: int = 5,
        max_chars: int = 320,
        now: float | None = None,
    ) -> str:
        """Render a compact single-line timeline string for curiosity/phrasing."""
        curr = float(time.time() if now is None else now)
        with self._lock:
            self._prune(curr)
            tail = list(self._entries)[-max(1, int(max_entries)) :]
        if not tail:
            return ""
        parts: list[str] = []
        for e in tail:
            stamp = datetime.datetime.fromtimestamp(e.ts).strftime("%H:%M")
            label = e.process_name
            if e.category == "SENSITIVE":
                parts.append(f"{stamp} [private]")
                continue
            detail_bits: list[str] = []
            if e.active_document:
                detail_bits.append(e.active_document[:36])
            if e.dwell_s >= 60.0:
                detail_bits.append(f"{int(e.dwell_s // 60)}m")
            if e.error_signature:
                detail_bits.append(f"err:{e.error_signature[:40]}")
            elif e.ui_hint:
                detail_bits.append(e.ui_hint[:48])
            if detail_bits:
                parts.append(f"{stamp} {label} ({', '.join(detail_bits)})")
            else:
                parts.append(f"{stamp} {label}")
        summary = " -> ".join(parts)
        return summary[:max_chars]

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


__all__ = ["ActivityTimeline", "TimelineEntry"]

