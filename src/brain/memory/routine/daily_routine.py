"""
src/brain/memory/routine/daily_routine.py
═══════════════════════════════════════════════════════════════════════════════
Multi-source Daily Routine Store backed by `src/brain/memory/routine/daily_routine.json`.
Supports manual JSON edits (hot-reloaded by mtime), voice/chat natural-language
updates, cognitive commitments sync, and lightweight local `.ics` calendar import.
"""

from __future__ import annotations

import datetime
import json
import logging
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.config import DAILY_ROUTINE_FILE, save_json_config

logger = logging.getLogger("AYU.Memory.DailyRoutine")

_WEEKDAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

_DEFAULT_ROUTINE_DATA: Dict[str, Any] = {
    "version": 1,
    "defaults": {
        "wake_time": "07:30",
        "sleep_target": "23:30",
        "min_sleep_hours": 7.0,
        "early_morning_cutoff": "09:00",
    },
    "weekly_template": {day: [] for day in _WEEKDAY_KEYS},
    "dated_items": {},
}


@dataclass(frozen=True)
class RoutineItem:
    """Single scheduled routine block for a day."""

    time_str: str
    title: str
    category: str = "general"
    priority: float = 0.75
    source: str = "manual"
    updated_at: float = 0.0

    @property
    def minutes_of_day(self) -> int:
        hh, mm = _parse_hhmm(self.time_str)
        return hh * 60 + mm


@dataclass(frozen=True)
class TomorrowAnchor:
    """Earliest morning routine anchor for tomorrow."""

    date_str: str
    time_str: str
    title: str
    category: str
    priority: float
    source: str
    hours_until: float
    sleep_hours_if_now: float
    min_sleep_hours: float


def _parse_hhmm(time_str: str, default: tuple[int, int] = (9, 0)) -> tuple[int, int]:
    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*$", str(time_str or ""))
    if not m:
        return default
    hh = max(0, min(23, int(m.group(1))))
    mm = max(0, min(59, int(m.group(2))))
    return hh, mm


def _format_hhmm(hh: int, mm: int) -> str:
    return f"{max(0, min(23, hh)):02d}:{max(0, min(59, mm)):02d}"


def _normalize_item(raw: Any) -> Optional[RoutineItem]:
    if not isinstance(raw, dict):
        return None
    title = str(raw.get("title") or "").strip()
    time_str = str(raw.get("time") or raw.get("time_str") or "").strip()
    if not title or not time_str:
        return None
    hh, mm = _parse_hhmm(time_str, default=(-1, -1))
    if hh < 0:
        return None
    try:
        priority = float(raw.get("priority", 0.75))
    except (TypeError, ValueError):
        priority = 0.75
    try:
        updated_at = float(raw.get("updated_at", 0.0))
    except (TypeError, ValueError):
        updated_at = 0.0
    return RoutineItem(
        time_str=_format_hhmm(hh, mm),
        title=title,
        category=str(raw.get("category") or "general"),
        priority=max(0.0, min(1.0, priority)),
        source=str(raw.get("source") or "manual"),
        updated_at=updated_at,
    )


class DailyRoutineStore:
    """Thread-safe, mtime-cached daily routine manager."""

    def __init__(self, routine_file: Optional[Path] = None) -> None:
        self._lock = threading.RLock()
        self.routine_file = Path(routine_file or DAILY_ROUTINE_FILE)
        self._data: Dict[str, Any] = json.loads(json.dumps(_DEFAULT_ROUTINE_DATA))
        self._loaded_mtime: float = -1.0
        self._ensure_loaded()

    def _ensure_loaded(self) -> None:
        with self._lock:
            if not self.routine_file.is_file():
                self._data = json.loads(json.dumps(_DEFAULT_ROUTINE_DATA))
                self.routine_file.parent.mkdir(parents=True, exist_ok=True)
                save_json_config(self.routine_file, self._data)
                try:
                    self._loaded_mtime = self.routine_file.stat().st_mtime
                except OSError:
                    self._loaded_mtime = 0.0
                return

            try:
                mtime = self.routine_file.stat().st_mtime
            except OSError:
                return
            if mtime == self._loaded_mtime:
                return

            try:
                parsed = json.loads(self.routine_file.read_text(encoding="utf-8"))
                if isinstance(parsed, dict):
                    merged = json.loads(json.dumps(_DEFAULT_ROUTINE_DATA))
                    if isinstance(parsed.get("defaults"), dict):
                        merged["defaults"].update(parsed["defaults"])
                    if isinstance(parsed.get("weekly_template"), dict):
                        for day in _WEEKDAY_KEYS:
                            if isinstance(parsed["weekly_template"].get(day), list):
                                merged["weekly_template"][day] = parsed["weekly_template"][day]
                    if isinstance(parsed.get("dated_items"), dict):
                        merged["dated_items"] = parsed["dated_items"]
                    self._data = merged
                    self._loaded_mtime = mtime
            except Exception as exc:
                logger.debug("[DailyRoutine] Failed to reload %s: %s", self.routine_file, exc)

    def _save(self) -> None:
        with self._lock:
            self.routine_file.parent.mkdir(parents=True, exist_ok=True)
            save_json_config(self.routine_file, self._data)
            try:
                self._loaded_mtime = self.routine_file.stat().st_mtime
            except OSError:
                pass

    def get_defaults(self) -> Dict[str, Any]:
        self._ensure_loaded()
        with self._lock:
            return dict(self._data.get("defaults") or {})

    def get_items_for_date(self, date_str: str) -> List[RoutineItem]:
        """Return merged weekly-template + dated items for `YYYY-MM-DD`, sorted by time."""
        self._ensure_loaded()
        try:
            dt = datetime.date.fromisoformat(date_str)
        except ValueError:
            return []
        day_key = _WEEKDAY_KEYS[dt.weekday()]

        with self._lock:
            weekly_raw = (self._data.get("weekly_template") or {}).get(day_key) or []
            dated_raw = (self._data.get("dated_items") or {}).get(date_str) or []

        items: List[RoutineItem] = []
        seen: set[tuple[str, str]] = set()
        # Dated items take precedence over weekly template on exact (time, title)
        for raw in list(dated_raw) + list(weekly_raw):
            item = _normalize_item(raw)
            if item is None:
                continue
            key = (item.time_str, item.title.lower())
            if key not in seen:
                seen.add(key)
                items.append(item)

        items.sort(key=lambda x: (x.minutes_of_day, -x.priority))
        return items

    def upsert_item(
        self,
        date_str: str,
        time_str: str,
        title: str,
        *,
        source: str = "manual",
        priority: float = 0.80,
        category: str = "general",
        now: Optional[float] = None,
    ) -> bool:
        """Insert or update a dated routine item without overwriting manual entries with auto-synced ones."""
        clean_title = str(title or "").strip()
        if not clean_title:
            return False
        hh, mm = _parse_hhmm(time_str, default=(-1, -1))
        if hh < 0:
            return False
        norm_time = _format_hhmm(hh, mm)
        ts = float(time.time() if now is None else now)

        self._ensure_loaded()
        with self._lock:
            dated = self._data.setdefault("dated_items", {})
            day_list = dated.setdefault(date_str, [])
            for existing in day_list:
                if not isinstance(existing, dict):
                    continue
                if (
                    str(existing.get("time") or "") == norm_time
                    and str(existing.get("title") or "").strip().lower() == clean_title.lower()
                ):
                    if existing.get("source") == "manual" and source != "manual":
                        return False
                    existing["priority"] = max(0.0, min(1.0, float(priority)))
                    existing["category"] = category
                    existing["source"] = source
                    existing["updated_at"] = round(ts, 2)
                    self._save()
                    return True

            day_list.append(
                {
                    "time": norm_time,
                    "title": clean_title,
                    "category": category,
                    "priority": max(0.0, min(1.0, float(priority))),
                    "source": source,
                    "updated_at": round(ts, 2),
                }
            )
            self._save()
            return True

    def upsert_from_text(self, text: str, *, now: Optional[float] = None) -> Optional[RoutineItem]:
        """
        Lightweight natural-language routine parser for voice/chat updates, e.g.:
        'I have an 8:30 AM DTU lab tomorrow' or 'tomorrow at 7am gym'.
        """
        raw = str(text or "").strip()
        if not raw:
            return None
        low = raw.lower()
        curr = float(time.time() if now is None else now)
        base_dt = datetime.datetime.fromtimestamp(curr)

        if "day after tomorrow" in low:
            target_date = (base_dt + datetime.timedelta(days=2)).date()
        elif "tomorrow" in low or "kal " in low or " kal" in low:
            target_date = (base_dt + datetime.timedelta(days=1)).date()
        elif "today" in low or "aaj" in low:
            target_date = base_dt.date()
        else:
            return None

        tm = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", low)
        if not tm:
            return None
        hh = int(tm.group(1))
        mm = int(tm.group(2) or 0)
        ampm = tm.group(3)
        if ampm == "pm" and hh < 12:
            hh += 12
        elif ampm == "am" and hh == 12:
            hh = 0
        if hh > 23 or mm > 59:
            return None

        # Strip filler words around the parsed time/date to form a concise title
        cleaned = re.sub(
            r"\b(i have|i've got|there is|tomorrow|today|day after tomorrow|at|on|an|a|the|early|morning)\b",
            " ",
            raw,
            flags=re.IGNORECASE,
        )
        cleaned = re.sub(r"\b\d{1,2}(?::\d{2})?\s*(?:am|pm)?\b", " ", cleaned, flags=re.IGNORECASE)
        title = re.sub(r"\s+", " ", cleaned).strip(" ,.-:") or "Scheduled routine"
        time_str = _format_hhmm(hh, mm)
        date_str = target_date.isoformat()
        self.upsert_item(date_str, time_str, title, source="voice", priority=0.85, now=curr)
        return RoutineItem(time_str=time_str, title=title, priority=0.85, source="voice", updated_at=curr)

    def sync_from_commitments(self, cognitive_adapter: Any, *, now: Optional[float] = None) -> int:
        """Pull tomorrow-morning OPEN commitments (`04:00..10:00`) from CognitiveAdapter."""
        ledger = getattr(getattr(cognitive_adapter, "engine", None), "ledger", None)
        if ledger is None or not hasattr(ledger, "list_open"):
            return 0
        curr = float(time.time() if now is None else now)
        tomorrow = (datetime.datetime.fromtimestamp(curr) + datetime.timedelta(days=1)).date()
        start_dt = datetime.datetime.combine(tomorrow, datetime.time(4, 0))
        end_dt = datetime.datetime.combine(tomorrow, datetime.time(10, 0))
        start_ts = start_dt.timestamp()
        end_ts = end_dt.timestamp()

        added = 0
        try:
            open_items = ledger.list_open(limit=50)
        except Exception:
            return 0
        for item in open_items:
            due_ts = getattr(item, "due_ts", None)
            if due_ts is None or not (start_ts <= float(due_ts) <= end_ts):
                continue
            due_dt = datetime.datetime.fromtimestamp(float(due_ts))
            title = str(getattr(item, "title", "") or "").strip()
            if not title:
                continue
            prio = float(getattr(item, "base_priority", 0.75) or 0.75)
            if self.upsert_item(
                tomorrow.isoformat(),
                due_dt.strftime("%H:%M"),
                title,
                source="commitment",
                priority=prio,
                category="commitment",
                now=curr,
            ):
                added += 1
        return added

    def import_ics(self, ics_path: Path, *, days_ahead: int = 14, now: Optional[float] = None) -> int:
        """Lightweight pure-Python `.ics` VEVENT importer for upcoming local calendar events."""
        path = Path(ics_path)
        if not path.is_file():
            return 0
        curr = float(time.time() if now is None else now)
        today = datetime.datetime.fromtimestamp(curr).date()
        max_date = today + datetime.timedelta(days=max(1, int(days_ahead)))

        try:
            raw_text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return 0

        # Unfold RFC 5545 folded lines
        unfolded = re.sub(r"\r?\n[ \t]", "", raw_text)
        events = re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", unfolded, flags=re.DOTALL)
        imported = 0
        for block in events:
            dt_match = re.search(r"DTSTART(?:;[^:\r\n]+)?:(\d{8})T(\d{4})\d{0,2}(Z?)", block)
            sum_match = re.search(r"SUMMARY(?:;[^:\r\n]+)?:([^\r\n]+)", block)
            if not dt_match or not sum_match:
                continue
            ymd, hm = dt_match.group(1), dt_match.group(2)
            try:
                ev_date = datetime.date(int(ymd[0:4]), int(ymd[4:6]), int(ymd[6:8]))
            except ValueError:
                continue
            if not (today <= ev_date <= max_date):
                continue
            time_str = f"{hm[0:2]}:{hm[2:4]}"
            title = sum_match.group(1).replace("\\,", ",").replace("\\;", ";").strip()
            if self.upsert_item(
                ev_date.isoformat(),
                time_str,
                title,
                source="calendar_ics",
                priority=0.85,
                category="calendar",
                now=curr,
            ):
                imported += 1
        return imported

    def get_tomorrow_early_anchor(self, now: Optional[float] = None) -> Optional[TomorrowAnchor]:
        """
        Return the earliest morning item for the upcoming morning if it falls on or
        before `early_morning_cutoff` (default 09:00).
        Note: if current hour is 00:00..03:59, "upcoming morning" is today's date;
        if current hour is >= 04:00, "upcoming morning" is tomorrow's date.
        """
        curr = float(time.time() if now is None else now)
        dt = datetime.datetime.fromtimestamp(curr)
        target_date = dt.date() if dt.hour < 4 else (dt + datetime.timedelta(days=1)).date()
        date_str = target_date.isoformat()

        defaults = self.get_defaults()
        cutoff_hh, cutoff_mm = _parse_hhmm(str(defaults.get("early_morning_cutoff") or "09:00"), (9, 0))
        cutoff_mins = cutoff_hh * 60 + cutoff_mm
        try:
            min_sleep_hours = float(defaults.get("min_sleep_hours", 7.0))
        except (TypeError, ValueError):
            min_sleep_hours = 7.0

        items = self.get_items_for_date(date_str)
        early_items = [it for it in items if 240 <= it.minutes_of_day <= cutoff_mins and it.priority >= 0.5]
        if not early_items:
            return None

        first = early_items[0]
        hh, mm = _parse_hhmm(first.time_str)
        anchor_dt = datetime.datetime.combine(target_date, datetime.time(hh, mm))
        hours_until = max(0.0, (anchor_dt.timestamp() - curr) / 3600.0)
        # Assume ~45 min morning prep buffer before the first commitment
        sleep_hours_if_now = max(0.0, hours_until - 0.75)

        return TomorrowAnchor(
            date_str=date_str,
            time_str=first.time_str,
            title=first.title,
            category=first.category,
            priority=first.priority,
            source=first.source,
            hours_until=round(hours_until, 2),
            sleep_hours_if_now=round(sleep_hours_if_now, 2),
            min_sleep_hours=min_sleep_hours,
        )


_DEFAULT_STORE: Optional[DailyRoutineStore] = None


def get_daily_routine_store() -> DailyRoutineStore:
    global _DEFAULT_STORE
    if _DEFAULT_STORE is None:
        _DEFAULT_STORE = DailyRoutineStore()
    return _DEFAULT_STORE


__all__ = [
    "DailyRoutineStore",
    "RoutineItem",
    "TomorrowAnchor",
    "get_daily_routine_store",
]

