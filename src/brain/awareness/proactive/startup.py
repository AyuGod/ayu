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
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from brain.awareness.proactive.contracts import SituationSnapshot, UserFlowState
from brain.awareness.proactive.hooks.hardware_hooks import (
    read_active_window_profile,
    read_live_hw_snapshot,
)
from brain.awareness.proactive.hooks.user_and_focus_hooks import safe_get_user_name
from brain.memory.routine import DailyRoutineStore, get_daily_routine_store
from core.config import (
    COGNITIVE_LOG_FILE,
    PROACTIVE_EVENTS_LOG,
    PROACTIVE_STATE_FILE,
    get_bot_callsign,
    get_user_callsign,
    save_json_config,
)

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
    seconds_since_last_boot: float | None
    activity_summary: str               # Privacy-safe description of what user is doing
    in_call_or_sensitive: bool
    previous_boot_ts: float | None = None
    mood_label: str = "calm"
    frustration_score: float = 0.0
    today_session_notes: list[str] = field(default_factory=list)
    pending_updates: list[str] = field(default_factory=list)


def _format_elapsed_gap(gap_s: float) -> str:
    """Format a duration in seconds into a concise human phrase (e.g. '3 days', '5 hours')."""
    total_mins = max(1, int(round(max(0.0, gap_s) / 60.0)))
    if total_mins < 60:
        return f"{total_mins} minute" + ("s" if total_mins != 1 else "")
    total_hours = int(round(gap_s / 3600.0))
    if total_hours < 24:
        return f"{total_hours} hour" + ("s" if total_hours != 1 else "")
    days = int(gap_s // 86400)
    rem_hours = int((gap_s % 86400) // 3600)
    if days == 1 and rem_hours == 0:
        return "1 day"
    if days < 7 and rem_hours >= 2:
        d_lbl = "day" if days == 1 else "days"
        h_lbl = "hour" if rem_hours == 1 else "hours"
        return f"{days} {d_lbl}, {rem_hours} {h_lbl}"
    d_lbl = "day" if days == 1 else "days"
    return f"{days} {d_lbl}"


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


def _resolve_user_name(cognitive_adapter: Any | None = None) -> str:
    """
    Auto-detect the user's preferred name in priority order:
      1. `USER.md` (`Name / Alias`, `Preferred Name`, `Name`, `Alias`)
      2. `MEMORIES.md` (explicit preferred-name / "call me ..." entries)
      3. `app_settings.json` (`user_callsign`, `name`, `user_name`, `operator`) / `AYU_USER_CALLSIGN`
      4. `facts` table in CognitiveArchive (`preferred_name`, `name`, `alias`, `nickname`, `call_me`)
      5. OS username / global `USER_CALLSIGN` fallback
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
        override = (
            settings.get("user_callsign")
            or settings.get("name")
            or settings.get("user_name")
            or settings.get("operator")
        )
        if isinstance(override, str) and override.strip():
            return override.strip()
    except Exception:
        pass

    env_callsign = os.environ.get("AYU_USER_CALLSIGN", "").strip()
    if env_callsign:
        return env_callsign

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

    return safe_get_user_name() or get_user_callsign()


def _clean_snippet(text: str, max_len: int = 140) -> str:
    collapsed = " ".join(str(text or "").split()).strip()
    if len(collapsed) <= max_len:
        return collapsed
    return collapsed[: max_len - 1].rstrip() + "…"


def _topic_key(prefix: str, text: str) -> str:
    cleaned = " ".join(str(text or "").lower().split()).strip()
    return f"{prefix}:{cleaned[:80]}"


def _read_tail_jsonl(path: Path, max_bytes: int = 65536) -> list[dict[str, Any]]:
    """Read recent JSONL records from the tail of a log file without loading huge logs."""
    if not path.is_file():
        return []
    try:
        size = path.stat().st_size
        with open(path, encoding="utf-8", errors="ignore") as fh:
            if size > max_bytes:
                fh.seek(size - max_bytes)
                fh.readline()  # discard partial first line
            lines = fh.read().splitlines()
    except Exception:
        return []

    records: list[dict[str, Any]] = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
            if isinstance(obj, dict):
                records.append(obj)
        except Exception:
            continue
    return records


class StartupGreeter:
    """Builds natural, human-like startup prompts from live awareness & memory."""

    def __init__(
        self,
        *,
        state_file: Path | None = None,
        routine_store: DailyRoutineStore | None = None,
        proactive_events_log: Path | None = None,
        cognitive_log_file: Path | None = None,
    ) -> None:
        self.state_file = Path(state_file) if state_file is not None else DEFAULT_STARTUP_STATE_FILE
        self.routine_store = routine_store or get_daily_routine_store()
        self.proactive_events_log = Path(proactive_events_log) if proactive_events_log is not None else PROACTIVE_EVENTS_LOG
        self.cognitive_log_file = Path(cognitive_log_file) if cognitive_log_file is not None else COGNITIVE_LOG_FILE

    def _load_state(self) -> dict[str, Any]:
        if not self.state_file.is_file():
            return {}
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception as exc:
            logger.debug("[StartupGreeter] Could not read startup state: %s", exc)
            return {}

    def _save_state(self, payload: dict[str, Any]) -> None:
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            save_json_config(self.state_file, payload)
        except Exception as exc:
            logger.debug("[StartupGreeter] Could not persist startup state: %s", exc)

    def _describe_live_activity(
        self,
        proactive_adapter: Any | None,
        announced_topics: set[str] | None = None,
    ) -> tuple[str, bool, str, float, str | None]:
        """Return (activity_summary, in_call_or_sensitive, mood_label, frustration_score, doc_topic_key)."""
        seen = announced_topics or set()
        sit: SituationSnapshot | None = None
        if proactive_adapter is not None:
            coord = getattr(proactive_adapter, "coordinator", None)
            sit_eng = getattr(coord, "situation", None)
            if sit_eng is not None and hasattr(sit_eng, "get_latest_snapshot"):
                try:
                    sit = sit_eng.get_latest_snapshot()
                except Exception:
                    sit = None

        if sit is not None:
            if sit.in_call:
                return "currently in a call", True, sit.mood_label, sit.frustration_score, None
            if sit.screen_share:
                return "sharing screen or presenting", True, sit.mood_label, sit.frustration_score, None
            if sit.password_focus or sit.screen.is_sensitive:
                return "at the computer", True, sit.mood_label, sit.frustration_score, None
            if sit.flow_state == UserFlowState.RETURNED_FROM_AWAY:
                return "just back at the desk", False, sit.mood_label, sit.frustration_score, None
            if sit.screen.is_dev or sit.screen.category == "DEVELOPMENT":
                doc = os.path.basename((sit.screen.active_document or "").strip())
                if doc:
                    dkey = _topic_key("doc", doc)
                    if dkey not in seen:
                        return f"busy coding (working around {doc})", False, sit.mood_label, sit.frustration_score, dkey
                    return "back in your dev workspace", False, sit.mood_label, sit.frustration_score, None
                return "busy coding", False, sit.mood_label, sit.frustration_score, None
            if sit.screen.is_comm or sit.screen.category == "COMMUNICATION":
                return "catching up on messages", False, sit.mood_label, sit.frustration_score, None
            if sit.screen.is_browser or sit.screen.category in ("RESEARCH", "BROWSER"):
                return "browsing or researching", False, sit.mood_label, sit.frustration_score, None
            if sit.flow_state == UserFlowState.IDLE_PRESENT:
                return "taking a quiet moment at the desk", False, sit.mood_label, sit.frustration_score, None
            return "working at the computer", False, sit.mood_label, sit.frustration_score, None

        # Fallback: lightweight direct hardware/window probe when SituationEngine hasn't ticked yet
        try:
            hw = read_live_hw_snapshot(prefer_seqlock=True)
            win = read_active_window_profile()
        except Exception:
            return "at the computer", False, "calm", 0.0, None

        if hw.call:
            return "currently in a call", True, "calm", 0.0, None
        if hw.screen_share:
            return "sharing screen or presenting", True, "calm", 0.0, None
        if hw.password or win.get("is_sensitive") or win.get("category") == "SENSITIVE":
            return "at the computer", True, "calm", 0.0, None
        if win.get("is_dev") or win.get("category") == "DEVELOPMENT":
            doc = os.path.basename(str(win.get("active_document") or "").strip())
            if doc:
                dkey = _topic_key("doc", doc)
                if dkey not in seen:
                    return f"busy coding (working around {doc})", False, "calm", 0.0, dkey
                return "back in your dev workspace", False, "calm", 0.0, None
            return "busy coding", False, "calm", 0.0, None
        if win.get("is_comm") or win.get("category") == "COMMUNICATION":
            return "catching up on messages", False, "calm", 0.0, None
        if win.get("is_browser") or win.get("category") in ("RESEARCH", "BROWSER"):
            return "browsing or researching", False, "calm", 0.0, None
        if hw.idle_s >= 30.0:
            return "taking a quiet moment at the desk", False, "calm", 0.0, None
        return "working at the computer", False, "calm", 0.0, None

    def _collect_today_session_notes(
        self,
        now_dt: datetime.datetime,
        cognitive_adapter: Any | None,
        proactive_adapter: Any | None,
        prev_state: dict[str, Any],
    ) -> list[str]:
        """Collect concise snippets from earlier sessions today."""
        notes: list[str] = []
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

        # Persisted proactive turns from earlier today (survives restarts; skip transient notifications/alerts)
        _skip_ev_types = {"INFORMATIVE_MESSAGE_VOICE", "PHONE_CONNECTED", "HOST_RESOURCE_CRITICAL", "LOW_BATTERY_WARNING"}
        if len(notes) < 2:
            for item in reversed(_read_tail_jsonl(self.proactive_events_log)):
                if float(item.get("ts") or 0.0) < midnight_ts:
                    continue
                ev_types = set(item.get("events") or [])
                title_str = str(item.get("title") or "")
                if ev_types and ev_types.issubset(_skip_ev_types):
                    continue
                if title_str.startswith(("Message from ", "Phone bridge")) or "companion updates" in title_str:
                    continue
                summary = _clean_snippet(str(item.get("body") or title_str), max_len=110)
                if summary and summary not in notes:
                    notes.append(summary)
                    if len(notes) >= 2:
                        break

        # Earlier today's distinct work contexts from cognitive.jsonl (PC_WINDOW_SWITCH)
        if len(notes) < 2:
            seen_docs: list[str] = []
            for rec in reversed(_read_tail_jsonl(self.cognitive_log_file)):
                if float(rec.get("ts") or 0.0) < midnight_ts:
                    continue
                if rec.get("event") != "PC_WINDOW_SWITCH":
                    continue
                data = rec.get("data") or {}
                if not isinstance(data, dict):
                    continue
                doc = os.path.basename(str(data.get("active_document") or "").strip())
                desc = str(data.get("description") or data.get("active_app") or "").strip()
                label = doc or desc
                if label and label not in seen_docs:
                    seen_docs.append(label)
                if len(seen_docs) >= 3:
                    break
            if seen_docs:
                notes.append(f"Earlier today you worked around: {', '.join(seen_docs[:3])}")

        if not notes and prev_state.get("last_boot_date") == now_dt.strftime("%Y-%m-%d"):
            cached = _clean_snippet(str(prev_state.get("last_session_note") or ""), max_len=140)
            if cached:
                notes.append(cached)

        return notes[:2]

    def _collect_pending_updates(
        self,
        now_dt: datetime.datetime,
        cognitive_adapter: Any | None,
        proactive_adapter: Any | None,
        announced_topics: set[str] | None = None,
    ) -> tuple[list[str], list[str]]:
        """Gather unannounced commitments, today's routine items, and staged proactive events."""
        updates: list[str] = []
        new_keys: list[str] = []
        seen = announced_topics or set()
        curr_ts = now_dt.timestamp()
        today_str = now_dt.strftime("%Y-%m-%d")

        # 1. Overdue / due-soon commitments (skip those already announced in earlier boots today)
        exp_mon = getattr(cognitive_adapter, "expectation_monitor", None)
        if exp_mon is not None and hasattr(exp_mon, "check_overdue_expectations"):
            try:
                alerts = exp_mon.check_overdue_expectations(now=curr_ts) or []
                for alert in alerts[:3]:
                    title = _clean_snippet(getattr(alert, "title", "") or "Open commitment", max_len=80)
                    ckey = _topic_key("commit", title)
                    if ckey in seen:
                        continue
                    tag = "overdue" if getattr(alert, "is_overdue", False) else "due soon"
                    cid = getattr(alert, "commitment_id", "") or ""
                    id_part = f", id={cid}" if cid else ""
                    updates.append(f"Commitment ({tag}{id_part}): {title}")
                    new_keys.append(ckey)
                    if len(updates) >= 2:
                        break
            except Exception as exc:
                logger.debug("[StartupGreeter] Commitment check skipped: %s", exc)

        # 2. Today's upcoming routine items (skip those already announced today)
        try:
            items = self.routine_store.get_items_for_date(today_str) or []
            now_hm = now_dt.strftime("%H:%M")
            upcoming = [it for it in items if getattr(it, "time_str", "") >= now_hm]
            chosen = upcoming[:3] if upcoming else items[:2]
            for it in chosen:
                title = _clean_snippet(getattr(it, "title", "") or "Routine item", max_len=70)
                rkey = _topic_key("routine", title)
                if rkey in seen:
                    continue
                t_str = getattr(it, "time_str", "")
                updates.append(f"Routine at {t_str}: {title}" if t_str else f"Routine: {title}")
                new_keys.append(rkey)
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

        # 4. Boot-time recovery check for unfinished durable DevAgent goals
        try:
            from helpers.agent.memory.goal_tracker import AgentGoalStore

            active_goals = AgentGoalStore().list_goals(status="active", limit=3)
            for rec in active_goals:
                gkey = _topic_key("devgoal", rec.goal_id)
                if gkey in seen:
                    continue
                g_title = _clean_snippet(rec.title or rec.objective, max_len=70)
                updates.append(
                    f"Unfinished DevAgent goal (id={rec.goal_id}, round {rec.rounds_completed}/{rec.max_rounds}): {g_title}"
                )
                new_keys.append(gkey)
                if len(updates) >= 4:
                    break
        except Exception as exc:
            logger.debug("[StartupGreeter] Durable goal recovery check skipped: %s", exc)

        return updates[:4], new_keys

    def build_context(
        self,
        *,
        now: datetime.datetime | None = None,
        cognitive_adapter: Any | None = None,
        proactive_adapter: Any | None = None,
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
        announced_today: set[str] = set(prev.get("announced_topics_today") or []) if same_day else set()

        prev_ts = prev.get("last_boot_ts")
        if not isinstance(prev_ts, (int, float)):
            # Fallback to the latest prior voice_session event in CognitiveArchive
            archive = getattr(cognitive_adapter, "archive", None)
            con = getattr(archive, "con", None)
            if con is not None:
                try:
                    row = con.execute(
                        "SELECT MAX(ts) FROM events WHERE source = 'voice_session' AND ts < ?",
                        (now_ts - 60.0,),
                    ).fetchone()
                    if row and row[0] is not None:
                        prev_ts = float(row[0])
                except Exception as exc:
                    logger.debug("[StartupGreeter] Archive last-online fallback skipped: %s", exc)
        gap_s: float | None = None
        if isinstance(prev_ts, (int, float)) and now_ts >= float(prev_ts):
            gap_s = now_ts - float(prev_ts)

        activity, in_call_or_sensitive, mood_label, frustration, doc_key = self._describe_live_activity(
            proactive_adapter, announced_topics=announced_today
        )
        session_notes = self._collect_today_session_notes(
            dt, cognitive_adapter, proactive_adapter, prev
        )
        pending, new_pending_keys = self._collect_pending_updates(
            dt, cognitive_adapter, proactive_adapter, announced_topics=announced_today
        )

        if doc_key:
            announced_today.add(doc_key)
        announced_today.update(new_pending_keys)

        if record_boot:
            self._save_state(
                {
                    "last_boot_date": today_str,
                    "last_boot_ts": now_ts,
                    "previous_boot_ts": float(prev_ts) if isinstance(prev_ts, (int, float)) else None,
                    "boot_count_today": boot_count,
                    "last_session_note": session_notes[0] if session_notes else prev.get("last_session_note", ""),
                    "announced_topics_today": sorted(announced_today)[-40:],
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
            previous_boot_ts=float(prev_ts) if isinstance(prev_ts, (int, float)) else None,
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

        last_online_clause = ""
        if ctx.previous_boot_ts is not None and ctx.seconds_since_last_boot is not None:
            prev_dt = datetime.datetime.fromtimestamp(ctx.previous_boot_ts)
            prev_str = f"{prev_dt:%A, %B %d, %Y at %I:%M %p}".replace(" 0", " ")
            gap_str = _format_elapsed_gap(ctx.seconds_since_last_boot)
            last_online_clause = f" Last online: {prev_str} ({gap_str} ago)."

        if ctx.is_first_boot_today:
            continuity = f"First boot today ({dt:%A}).{last_online_clause} Open naturally with '{ctx.salutation}'."
        elif ctx.seconds_since_last_boot is not None and ctx.seconds_since_last_boot < 1800:
            mins = max(1, int(round(ctx.seconds_since_last_boot / 60.0)))
            continuity = (
                f"Quick restart — you were up {mins} minute(s) ago today (boot #{ctx.boot_count_today}). "
                f"Sound like you're picking right back up (e.g. 'Ok {ctx.user_name}, I'm back online' or 'Back up again, {ctx.user_name}')."
            )
        else:
            continuity = (
                f"Returning for another session today (boot #{ctx.boot_count_today}, {ctx.time_bucket}).{last_online_clause} "
                f"Greet warmly (e.g. '{ctx.salutation}' or 'Back with you, {ctx.user_name}')."
            )

        bot_name = get_bot_callsign()
        parts: list[str] = [
            f"[Human Companion Boot Greeting ({bot_name}) | {date_line}]",
            f"Your name is {bot_name}. Address the user strictly as '{ctx.user_name}' (never adopt names from phone notifications or third-party messages as the user's name).",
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
        elif ctx.seconds_since_last_boot is not None and ctx.seconds_since_last_boot < 1800 and not ctx.pending_updates:
            parts.append(
                "This is a quick restart with no new pending reminders: keep it to 1 crisp, natural sentence "
                "picking up from today's session context without repeating old reminders."
            )
        else:
            parts.append(
                "Speak like a real human partner in 1-2 short, natural sentences: "
                "follow naturally from today's earlier session tasks or current status, mention any new pending updates, "
                "and NEVER say robotic lines like 'How can I help you today?' or 'How may I assist you?'."
            )

        return " ".join(parts)

    def build_prompt(
        self,
        *,
        now: datetime.datetime | None = None,
        cognitive_adapter: Any | None = None,
        proactive_adapter: Any | None = None,
        record_boot: bool = True,
    ) -> str:
        ctx = self.build_context(
            now=now,
            cognitive_adapter=cognitive_adapter,
            proactive_adapter=proactive_adapter,
            record_boot=record_boot,
        )
        return self.render_prompt(ctx)


_DEFAULT_GREETER: StartupGreeter | None = None


def build_startup_greeting_prompt(
    *,
    engine: Any | None = None,
    cognitive_adapter: Any | None = None,
    proactive_adapter: Any | None = None,
    now: datetime.datetime | None = None,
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

