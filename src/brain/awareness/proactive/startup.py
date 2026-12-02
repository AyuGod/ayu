"""
src/brain/awareness/proactive/startup.py
═══════════════════════════════════════════════════════════════════════════════
Human-Like, Context-Aware Startup Greeting Engine for A.Y.U.

Replaces static "Good morning Boss, how can I help you today?" boot prompts with
warm, grounded companion greetings that adapt to:
  1. Current local date, day of week, and time-of-day bucket.
  2. Boot continuity (first boot of the day vs. quick restart vs. later session).
  3. Today's earlier session memory (episodic `voice_session` archive & recent turns).
  4. Live user activity/status (coding, researching, chatting, in-call, idle) with
     strict privacy masking on sensitive windows.
  5. Pending updates (overdue/due commitments, today's routine items, staged alerts).
"""

from __future__ import annotations

import datetime
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.config import PROACTIVE_STATE_FILE, save_json_config

from brain.awareness.proactive.contracts import SituationSnapshot, UserFlowState
from brain.awareness.proactive.hooks.hardware_hooks import (
    read_active_window_profile,
    read_live_hw_snapshot,
)
from brain.awareness.proactive.hooks.user_and_focus_hooks import safe_get_user_name
from brain.memory.routine import DailyRoutineStore, get_daily_routine_store

logger = logging.getLogger("AYU.Awareness.Startup")

DEFAULT_STARTUP_STATE_FILE: Path = PROACTIVE_STATE_FILE.parent / "proactive_startup.json"


@dataclass
class StartupContext:
    """Structured snapshot of everything A.Y.U. knows at boot time."""

    now_dt: datetime.datetime
    user_name: str
    time_bucket: str                    # morning | afternoon | evening | late_night
    salutation: str
    is_first_boot_today: bool
    boot_count_today: int
    seconds_since_last_boot: Optional[float]
    activity_summary: str               # Privacy-safe description of what user is doing
    in_call_or_sensitive: bool
    mood_label: str = "calm"
    frustration_score: float = 0.0
    today_session_notes: List[str] = field(default_factory=list)
    pending_updates: List[str] = field(default_factory=list)


def _time_bucket_and_salutation(dt: datetime.datetime, user_name: str) -> tuple[str, str]:
    hour = dt.hour
    if 5 <= hour < 12:
        return "morning", f"Good morning {user_name}"
    if 12 <= hour < 17:
        return "afternoon", f"Good afternoon {user_name}"
    if 17 <= hour < 21:
        return "evening", f"Good evening {user_name}"
    return "late_night", f"Hey {user_name}"


def _name_from_user_md() -> str:
    """Check `USER.md` via `actions.user.get_user_profile()` for operator name/alias."""
    try:
        from actions.user import get_user_profile

        profile = get_user_profile() or {}
        for sec_val in profile.values():
            if not isinstance(sec_val, dict):
                continue
            for key in ("Name / Alias", "Preferred Name", "Name", "Alias"):
                val = sec_val.get(key)
                if isinstance(val, str) and val.strip():
                    cleaned = val.strip()
                    if not cleaned.startswith("<") and cleaned.lower() not in ("unknown", "none", "n/a"):
                        return cleaned
    except Exception:
        pass
    return ""


def _name_from_memories_md() -> str:
    """Check `MEMORIES.md` via `VaultManager` for explicit 'call me X' / 'preferred name: X' notes."""
    try:
        from brain.memory.manager.vault_manager import VaultManager

        raw = VaultManager().read_memories() or ""
        for pattern in (
            r"(?im)(?:preferred\s+name|name\s*/\s*alias|call\s+user)\s*[:\-]\s*([A-Za-z0-9_.\- ]{1,40})",
            r"(?im)\bcall\s+me\s+[\"']?([A-Za-z0-9_.\-]{1,32})[\"']?",
        ):
            matches = re.findall(pattern, raw)
            if matches:
                cand = str(matches[-1]).strip()
                if cand and cand.lower() not in ("unknown", "none", "n/a"):
                    return cand
    except Exception:
        pass
    return ""


def _resolve_user_name(cognitive_adapter: Optional[Any] = None) -> str:
    """
    Auto-detect the user's preferred name in priority order:
      1. `USER.md` (`Name / Alias`, `Preferred Name`, `Name`, `Alias`)
      2. `MEMORIES.md` (explicit preferred-name / "call me ..." entries)
      3. `app_settings.json` (`name`, `user_name`, `operator`)
      4. `facts` table in CognitiveArchive (`preferred_name`, `name`, `alias`, `nickname`, `call_me`)
      5. OS username / `"Boss"` fallback
    """
    from_user_md = _name_from_user_md()
    if from_user_md:
        return from_user_md

    from_memories_md = _name_from_memories_md()
    if from_memories_md:
        return from_memories_md

    try:
        from actions.user import get_user_settings

        settings = get_user_settings() or {}
        override = settings.get("name") or settings.get("user_name") or settings.get("operator")
        if isinstance(override, str) and override.strip():
            return override.strip()
    except Exception:
        pass

    archive = getattr(cognitive_adapter, "archive", None)
    con = getattr(archive, "con", None)
    if con is not None:
        try:
            row = con.execute(
                "SELECT object FROM facts "
                "WHERE status = 'ACTIVE' "
                "AND lower(subject) IN ('user', 'owner', 'self', 'me') "
                "AND lower(predicate) IN ('preferred_name', 'name', 'alias', 'nickname', 'call_me') "
                "ORDER BY user_verified DESC, last_confirmed_ts DESC LIMIT 1"
            ).fetchone()
            if row and str(row[0] or "").strip():
                return str(row[0]).strip()
        except Exception:
            pass

    return safe_get_user_name()


def _clean_snippet(text: str, max_len: int = 140) -> str:
    collapsed = " ".join(str(text or "").split()).strip()
    if len(collapsed) <= max_len:
        return collapsed
    return collapsed[: max_len - 1].rstrip() + "…"


class StartupGreeter:
    """Builds natural, human-like startup prompts from live awareness & memory."""

    def __init__(
        self,
        *,
        state_file: Optional[Path] = None,
        routine_store: Optional[DailyRoutineStore] = None,
    ) -> None:
        self.state_file = Path(state_file) if state_file is not None else DEFAULT_STARTUP_STATE_FILE
        self.routine_store = routine_store or get_daily_routine_store()

    def _load_state(self) -> Dict[str, Any]:
        if not self.state_file.is_file():
            return {}
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception as exc:
            logger.debug("[StartupGreeter] Could not read startup state: %s", exc)
            return {}

    def _save_state(self, payload: Dict[str, Any]) -> None:
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            save_json_config(self.state_file, payload)
        except Exception as exc:
            logger.debug("[StartupGreeter] Could not persist startup state: %s", exc)

    def _describe_live_activity(
        self,
        proactive_adapter: Optional[Any],
    ) -> tuple[str, bool, str, float]:
        """Return (activity_summary, in_call_or_sensitive, mood_label, frustration_score)."""
        sit: Optional[SituationSnapshot] = None
        if proactive_adapter is not None:
            coord = getattr(proactive_adapter, "coordinator", None)
            sit_eng = getattr(coord, "situation", None)
            if sit_eng is not None and hasattr(sit_eng, "get_latest_snapshot"):
                try:
                    sit = sit_eng.get_latest_snapshot()
                except Exception:
                    sit = None

        if sit is not None:
            if sit.in_call or sit.screen_share:
                return "currently in a call or sharing screen", True, sit.mood_label, sit.frustration_score
            if sit.password_focus or sit.screen.is_sensitive:
                return "at the computer", True, sit.mood_label, sit.frustration_score
            if sit.flow_state == UserFlowState.RETURNED_FROM_AWAY:
                return "just back at the desk", False, sit.mood_label, sit.frustration_score
            if sit.screen.is_dev or sit.screen.category == "DEVELOPMENT":
                doc = os.path.basename((sit.screen.active_document or "").strip())
                if doc:
                    return f"busy coding (working around {doc})", False, sit.mood_label, sit.frustration_score
                return "busy coding", False, sit.mood_label, sit.frustration_score
            if sit.screen.is_comm or sit.screen.category == "COMMUNICATION":
                return "catching up on messages", False, sit.mood_label, sit.frustration_score
            if sit.screen.is_browser or sit.screen.category in ("RESEARCH", "BROWSER"):
                return "browsing or researching", False, sit.mood_label, sit.frustration_score
            if sit.flow_state == UserFlowState.IDLE_PRESENT:
                return "taking a quiet moment at the desk", False, sit.mood_label, sit.frustration_score
            return "working at the computer", False, sit.mood_label, sit.frustration_score

        # Fallback: lightweight direct hardware/window probe when SituationEngine hasn't ticked yet
        try:
            hw = read_live_hw_snapshot(prefer_seqlock=True)
            win = read_active_window_profile()
        except Exception:
            return "at the computer", False, "calm", 0.0

        if hw.call or hw.screen_share:
            return "currently in a call or sharing screen", True, "calm", 0.0
        if hw.password or win.get("is_sensitive") or win.get("category") == "SENSITIVE":
            return "at the computer", True, "calm", 0.0
        if win.get("is_dev") or win.get("category") == "DEVELOPMENT":
            doc = os.path.basename(str(win.get("active_document") or "").strip())
            return (
                f"busy coding (working around {doc})" if doc else "busy coding",
                False,
                "calm",
                0.0,
            )
        if win.get("is_comm") or win.get("category") == "COMMUNICATION":
            return "catching up on messages", False, "calm", 0.0
        if win.get("is_browser") or win.get("category") in ("RESEARCH", "BROWSER"):
            return "browsing or researching", False, "calm", 0.0
        if hw.idle_s >= 30.0:
            return "taking a quiet moment at the desk", False, "calm", 0.0
        return "working at the computer", False, "calm", 0.0

    def _collect_today_session_notes(
        self,
        now_dt: datetime.datetime,
        cognitive_adapter: Optional[Any],
        proactive_adapter: Optional[Any],
        prev_state: Dict[str, Any],
    ) -> List[str]:
        """Collect concise snippets from earlier sessions today."""
        notes: List[str] = []
        midnight_ts = now_dt.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()

        archive = getattr(cognitive_adapter, "archive", None)
        con = getattr(archive, "con", None)
        if con is not None:
            try:
                rows = con.execute(
                    "SELECT content FROM events "
                    "WHERE source = 'voice_session' AND ts >= ? "
                    "ORDER BY ts DESC LIMIT 3",
                    (midnight_ts,),
                ).fetchall()
                for row in rows:
                    raw = row[0] if isinstance(row, (tuple, list)) else getattr(row, "content", "")
                    snippet = _clean_snippet(str(raw or ""), max_len=140)
                    if snippet and snippet not in notes:
                        notes.append(snippet)
            except Exception as exc:
                logger.debug("[StartupGreeter] Archive session query skipped: %s", exc)

        if not notes and proactive_adapter is not None:
            coord = getattr(proactive_adapter, "coordinator", None)
            recent = getattr(coord, "_recent_turns", None) or []
            for item in reversed(recent[-3:]):
                if isinstance(item, dict):
                    ts = float(item.get("ts") or 0.0)
                    if ts >= midnight_ts:
                        title = str(item.get("title") or "").strip()
                        if title and title not in notes:
                            notes.append(title)

        if not notes and prev_state.get("last_boot_date") == now_dt.strftime("%Y-%m-%d"):
            cached = _clean_snippet(str(prev_state.get("last_session_note") or ""), max_len=140)
            if cached:
                notes.append(cached)

        return notes[:2]

    def _collect_pending_updates(
        self,
        now_dt: datetime.datetime,
        cognitive_adapter: Optional[Any],
        proactive_adapter: Optional[Any],
    ) -> List[str]:
        """Gather pending commitments, today's routine items, and staged proactive events."""
        updates: List[str] = []
        curr_ts = now_dt.timestamp()
        today_str = now_dt.strftime("%Y-%m-%d")

        # 1. Overdue / due-soon commitments
        exp_mon = getattr(cognitive_adapter, "expectation_monitor", None)
        if exp_mon is not None and hasattr(exp_mon, "check_overdue_expectations"):
            try:
                alerts = exp_mon.check_overdue_expectations(now=curr_ts) or []
                for alert in alerts[:2]:
                    title = _clean_snippet(getattr(alert, "title", "") or "Open commitment", max_len=80)
                    tag = "overdue" if getattr(alert, "is_overdue", False) else "due soon"
                    updates.append(f"Commitment ({tag}): {title}")
            except Exception as exc:
                logger.debug("[StartupGreeter] Commitment check skipped: %s", exc)

        # 2. Today's upcoming routine items
        try:
            items = self.routine_store.get_items_for_date(today_str) or []
            now_hm = now_dt.strftime("%H:%M")
            upcoming = [it for it in items if getattr(it, "time_str", "") >= now_hm]
            chosen = upcoming[:2] if upcoming else items[:1]
            for it in chosen:
                title = _clean_snippet(getattr(it, "title", "") or "Routine item", max_len=70)
                t_str = getattr(it, "time_str", "")
                updates.append(f"Routine at {t_str}: {title}" if t_str else f"Routine: {title}")
        except Exception as exc:
            logger.debug("[StartupGreeter] Routine lookup skipped: %s", exc)

        # 3. Staged proactive events waiting in SocialPolicyEngine
        if proactive_adapter is not None:
            coord = getattr(proactive_adapter, "coordinator", None)
            policy = getattr(coord, "policy", None)
            if policy is not None and hasattr(policy, "get_staging_count"):
                try:
                    staged = int(policy.get_staging_count() or 0)
                    if staged > 0:
                        updates.append(f"{staged} queued proactive update(s)")
                except Exception:
                    pass

        return updates[:4]

    def build_context(
        self,
        *,
        now: Optional[datetime.datetime] = None,
        cognitive_adapter: Optional[Any] = None,
        proactive_adapter: Optional[Any] = None,
        record_boot: bool = True,
    ) -> StartupContext:
        """Assemble `StartupContext` and optionally record this boot in state."""
        dt = now or datetime.datetime.now()
        today_str = dt.strftime("%Y-%m-%d")
        now_ts = dt.timestamp()

        user_name = _resolve_user_name(cognitive_adapter)
        time_bucket, salutation = _time_bucket_and_salutation(dt, user_name)

        prev = self._load_state()
        same_day = prev.get("last_boot_date") == today_str
        prev_count = int(prev.get("boot_count_today") or 0) if same_day else 0
        boot_count = prev_count + 1
        is_first = boot_count == 1

        prev_ts = prev.get("last_boot_ts")
        gap_s: Optional[float] = None
        if isinstance(prev_ts, (int, float)) and now_ts >= float(prev_ts):
            gap_s = now_ts - float(prev_ts)

        activity, in_call_or_sensitive, mood_label, frustration = self._describe_live_activity(
            proactive_adapter
        )
        session_notes = self._collect_today_session_notes(
            dt, cognitive_adapter, proactive_adapter, prev
        )
        pending = self._collect_pending_updates(dt, cognitive_adapter, proactive_adapter)

        if record_boot:
            self._save_state(
                {
                    "last_boot_date": today_str,
                    "last_boot_ts": now_ts,
                    "boot_count_today": boot_count,
                    "last_session_note": session_notes[0] if session_notes else prev.get("last_session_note", ""),
                }
            )

        return StartupContext(
            now_dt=dt,
            user_name=user_name,
            time_bucket=time_bucket,
            salutation=salutation,
            is_first_boot_today=is_first,
            boot_count_today=boot_count,
            seconds_since_last_boot=gap_s,
            activity_summary=activity,
            in_call_or_sensitive=in_call_or_sensitive,
            mood_label=mood_label,
            frustration_score=frustration,
            today_session_notes=session_notes,
            pending_updates=pending,
        )

    def render_prompt(self, ctx: StartupContext) -> str:
        """Render a natural-language instruction prompt for the live voice model."""
        dt = ctx.now_dt
        date_line = f"{dt:%A, %B %d, %Y, %I:%M %p}".replace(" 0", " ")

        if ctx.is_first_boot_today:
            continuity = f"First boot today ({dt:%A}). Open naturally with '{ctx.salutation}'."
        elif ctx.seconds_since_last_boot is not None and ctx.seconds_since_last_boot < 1800:
            mins = max(1, int(round(ctx.seconds_since_last_boot / 60.0)))
            continuity = (
                f"Quick restart — you were up {mins} minute(s) ago today (boot #{ctx.boot_count_today}). "
                f"Sound like you're picking right back up (e.g. 'Ok {ctx.user_name}, I'm back online' or 'Back up again, {ctx.user_name}')."
            )
        else:
            continuity = (
                f"Returning for another session today (boot #{ctx.boot_count_today}, {ctx.time_bucket}). "
                f"Greet warmly (e.g. '{ctx.salutation}' or 'Back with you, {ctx.user_name}')."
            )

        parts: List[str] = [
            f"[Human Companion Boot Greeting | {date_line}]",
            continuity,
            f"User status right now: {ctx.activity_summary}.",
        ]

        if ctx.today_session_notes:
            joined_notes = " | ".join(ctx.today_session_notes)
            parts.append(
                f"Today's earlier session context: {joined_notes}. "
                "Naturally reference or build on this if it fits, so it feels like you remember today."
            )

        if ctx.pending_updates:
            joined_pending = "; ".join(ctx.pending_updates)
            parts.append(f"Pending updates: {joined_pending}.")

        if ctx.time_bucket == "late_night" or ctx.frustration_score >= 0.45 or ctx.mood_label in ("frustrated", "stressed", "exhausted"):
            parts.append("Keep your tone extra calm, warm, and low-pressure.")

        if ctx.in_call_or_sensitive:
            parts.append(
                "The user may be in a call or on a sensitive screen — keep it to 1 very brief, discreet sentence."
            )
        else:
            parts.append(
                "Speak like a real human partner in 1-2 short, natural sentences: "
                "comment casually on their current status or today's session, mention pending updates if any, "
                "and NEVER say robotic lines like 'How can I help you today?' or 'How may I assist you?'."
            )

        return " ".join(parts)

    def build_prompt(
        self,
        *,
        now: Optional[datetime.datetime] = None,
        cognitive_adapter: Optional[Any] = None,
        proactive_adapter: Optional[Any] = None,
        record_boot: bool = True,
    ) -> str:
        ctx = self.build_context(
            now=now,
            cognitive_adapter=cognitive_adapter,
            proactive_adapter=proactive_adapter,
            record_boot=record_boot,
        )
        return self.render_prompt(ctx)


_DEFAULT_GREETER: Optional[StartupGreeter] = None


def build_startup_greeting_prompt(
    *,
    engine: Optional[Any] = None,
    cognitive_adapter: Optional[Any] = None,
    proactive_adapter: Optional[Any] = None,
    now: Optional[datetime.datetime] = None,
    record_boot: bool = True,
) -> str:
    """Convenience entrypoint used by `LiveSessionEngine` and `AyuCognitiveBridge`."""
    global _DEFAULT_GREETER
    if _DEFAULT_GREETER is None:
        _DEFAULT_GREETER = StartupGreeter()

    cog = cognitive_adapter
    pro = proactive_adapter
    if engine is not None:
        bridge = getattr(engine, "_cognitive_bridge", None)
        if bridge is not None:
            if cog is None:
                cog = getattr(bridge, "cognitive", None)
            if pro is None:
                pro = getattr(bridge, "proactive_adapter", None)

    return _DEFAULT_GREETER.build_prompt(
        now=now,
        cognitive_adapter=cog,
        proactive_adapter=pro,
        record_boot=record_boot,
    )


__all__ = [
    "StartupContext",
    "StartupGreeter",
    "build_startup_greeting_prompt",
]

