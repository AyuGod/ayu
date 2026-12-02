"""
A.Y.U. Cognitive Engine v4.1 — First-Class Commitment & Promise Engine (P-13, P-15, P-16, P-19)
══════════════════════════════════════════════════════════════════════════════════════════════════
Evolves A.Y.U. into a hardened Commitment-First Chief of Staff:
1. Clause-Level Outgoing Action Classifier (P-13):
   Regex evidence over normalized clauses with negation, future, done, and delegation flags.
   Supports English and Hinglish ("kal bhej dunga", "bhej diya", "abhi busy hu").
2. Typed Closure (P-15):
   DONE closes own commitments (SELF_PROMISE, INCOMING_REQUEST) but NEVER closes WAITING_ON_OTHER.
3. Bounded Dynamic Priority with Overdue Growth (P-16):
   Urgency mapped monotonically into [p0, 1.0) with overdue slope and deadline confidence discounting.
4. Immediate Durable Journal with fsync (P-19):
   Protects commitment creation and state updates against application or system crashes.
"""

from __future__ import annotations

import enum
import json
import logging
import math
import os
import re
import sqlite3
import secrets
import threading
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple
from zoneinfo import ZoneInfo

from brain.cognitive.memory.commitment_classifier import DualCommitmentClassifier
from brain.cognitive.security.provenance import Prov
from brain.cognitive.utils import clamp, norm

logger = logging.getLogger("AYU.Cognitive.Commitments")

H = 3600.0
DAY = 86400.0
IST = ZoneInfo("Asia/Kolkata")


# =============================================================================
# 1. DEADLINE PARSER (EN + Hinglish)
# =============================================================================
@dataclass
class Deadline:
    due_ts: float
    conf: float
    src: str  # RELATIVE | EXPLICIT | DAYPART | WEEKDAY | DEFAULT


_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def parse_deadline(text: str, now_ts: float, tz: ZoneInfo = IST, default_h: float = 12.0) -> Deadline:
    """
    Deterministic EN + Hinglish deadline extraction with confidence scoring.
    """
    t = norm(text)
    now = datetime.fromtimestamp(now_ts, tz)

    def at(day_offset: int, hh: int, mm: int = 0) -> float:
        return (now + timedelta(days=day_offset)).replace(
            hour=hh, minute=mm, second=0, microsecond=0
        ).timestamp()

    def roll(ts: float) -> float:
        return ts if ts > now_ts else ts + DAY

    # Relative ("in 2 hours", "after 3 days", "within 30 mins", "in 1 week")
    m = re.search(r"\b(?:in|after|within)\s+(\d+(?:\.\d+)?)\s*(min(?:ute)?s?|hours?|hrs?|h|days?|d|weeks?|w)\b", t)
    if m:
        num = float(m.group(1))
        unit = m.group(2)
        if unit.startswith("min"):
            v = num * 60.0
        elif unit.startswith(("w",)):
            v = num * 7 * DAY
        elif unit.startswith(("d",)):
            v = num * DAY
        else:
            v = num * H
        return Deadline(now_ts + v, 0.85, "RELATIVE")

    tomorrow = 1 if re.search(r"\b(tomorrow|kal)\b", t) else 0

    # Explicit time ("by 6 pm", "by 18:30")
    m = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", t)
    hh = mm = None
    if m:
        hh = int(m.group(1)) % 12 + (12 if m.group(3) == "pm" else 0)
        mm = int(m.group(2) or 0)
    else:
        m = re.search(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", t)
        if m:
            hh, mm = int(m.group(1)), int(m.group(2))

    if hh is not None:
        ts = at(tomorrow, hh, mm if mm is not None else 0)
        return Deadline(ts if tomorrow else roll(ts), 0.95, "EXPLICIT")

    # Dayparts (EN + Hinglish)
    part = None
    if re.search(r"\b(morning|subah)\b", t):
        part = 9
    elif re.search(r"\b(afternoon|dopahar)\b", t):
        part = 15
    elif re.search(r"\b(evening|shaam|eod|end of day|cob)\b", t):
        part = 18
    elif re.search(r"\b(tonight|night|raat)\b", t):
        part = 21

    if part is not None:
        ts = at(tomorrow, part)
        return Deadline(ts if tomorrow else roll(ts), 0.65, "DAYPART")

    if tomorrow:
        return Deadline(at(1, 10), 0.60, "DAYPART")

    for i, d in enumerate(_WEEKDAYS):
        if re.search(rf"\b{d}\b", t):
            delta = (i - now.weekday()) % 7 or 7
            return Deadline(at(delta, 10), 0.55, "WEEKDAY")

    if re.search(r"\bnext week\b", t):
        return Deadline(at(7, 10), 0.40, "WEEKDAY")

    return Deadline(now_ts + default_h * H, 0.30, "DEFAULT")


# =============================================================================
# 2. CLAUSE-LEVEL EVIDENCE CLASSIFIER (P-13)
# =============================================================================
_NEG = re.compile(r"(?:\bnot\b|n't\b|\bnever\b|\bnahi+n?\b|\bnhi\b|\byet to\b|\bbaa?ki\b)")
_DONE = re.compile(
    r"\b(?:done|sent|completed|merged|fixed|attached|uploaded|shared|submitted|finished|paid|"
    r"bhej\s+di(?:ya|a)?|kar\s+di(?:ya)?|ho\s+gay[ai]|dal\s+diya|here\s+is\s+the|here's\s+the|please\s+find)\b"
)
_FUT = re.compile(
    r"(?:\bwill\b|\bi'll\b|\bgonna\b|\bgoing to\b|\btomorrow\b|\btonight\b|\blater\b|\bshortly\b|\bsoon\b|"
    r"\bafter (?:this|the|my|i)\b|\bonce i\b|\blet me (?!know\b)\w+|\bget back to you\b|\brevert\b|\bkal\b|"
    r"\bbaad\s+m(?:ein|e)\b|\bshaam\b|\braat\b|\bsubah\b|\b(?:dunga|dungi|karunga|karungi|bhejunga|bhejungi|"
    r"dekhunga|dekhungi)\b|\b(?:karta|karti|dekhta|dekhti|bhejta|bhejti)\s+h(?:u|oon|un)\b|\babhi\s+busy\b|\bthodi\s+der\b)"
)
_DELEG = re.compile(
    r"(?:\b(?:can|could|would|will)\s+you\b|\b(?:please|plz|pls|kindly)\b|\blet me know\b|"
    r"\bwaiting\s+(?:on|for)\s+you\b|\bneed\s+(?:it|this|you to)\b|\bbhej\s+(?:do|dena|dijiye)\b|"
    r"\bbata\s+(?:do|dena|dijiye)\b|\bkab\s+tak\b)"
)
_THEIR_PROMISE = re.compile(
    r"(?:\b(?:i\s+will|i'll|i\s+am\s+going\s+to|i'm\s+gonna|we\s+will|we'll)\b|"
    r"\b(?:bhej\s+dung[ai]|de\s+dung[ai]|kar\s+dung[ai])\b)"
)
_SPLIT = re.compile(r"[.!?;,\n]|\bbut\b|\blekin\b|\bmagar\b|\bphir\b|\bthen\b")


class Label:
    DONE = "RESOLVED_DONE"
    DEFERRED = "ACKNOWLEDGED_DEFERRED"
    DELEGATED = "DELEGATED_WAITING"
    PARTIAL = "ACKNOWLEDGED_PARTIAL"


@dataclass
class OutgoingAnalysis:
    primary: str
    spawn_self: bool
    spawn_waiting: bool
    defer_text: str
    deleg_text: str


def analyze_outgoing(text: str, has_attachment: bool = False) -> OutgoingAnalysis:
    """
    Clause-level evidence extraction across English and Hinglish (P-13).
    Ties break towards 'still open' to prevent accidental task deletion.
    """
    done_any = neg_done = defer_any = deleg_any = False
    dt, lt = [], []

    for c in _SPLIT.split(norm(text)):
        c = c.strip()
        if not c:
            continue
        neg = bool(_NEG.search(c))
        done = bool(_DONE.search(c))
        fut = bool(_FUT.search(c))
        dele = bool(_DELEG.search(c))

        if done and not neg and not fut:
            done_any = True
        if done and neg:
            neg_done = True
        if fut and not dele and (not neg or done):
            defer_any = True
            dt.append(c)
        if dele:
            deleg_any = True
            lt.append(c)

    if defer_any:
        primary = Label.DEFERRED
    elif (done_any or has_attachment) and not neg_done:
        primary = Label.DONE
    elif deleg_any:
        primary = Label.DELEGATED
    else:
        primary = Label.PARTIAL

    return OutgoingAnalysis(primary, defer_any, deleg_any, " ".join(dt), " ".join(lt))


# =============================================================================
# 3. COMMITMENT RECORD & DURABLE JOURNAL
# =============================================================================
class CommitmentType(str, enum.Enum):
    SELF_PROMISE = "SELF_PROMISE"
    INCOMING_REQUEST = "INCOMING_REQUEST"
    WAITING_ON_OTHER = "WAITING_ON_OTHER"


@dataclass
class Commitment:
    cid: str
    title: str
    ctype: str                  # SELF_PROMISE | INCOMING_REQUEST | WAITING_ON_OTHER
    counterparty: str
    thread_id: str
    source_sit_id: str
    prov: int
    user_verified: bool
    created_ts: float
    due_ts: float
    due_conf: float = 0.3
    effort_s: float = 1800.0
    base_priority: float = 0.65
    status: str = "OPEN"        # OPEN | SNOOZED | COMPLETED | EXPIRED
    snooze_count: int = 0
    next_eval_ts: float = 0.0
    replied_ts: Optional[float] = None
    needs_renegotiation: bool = False

    # Backward compatibility properties
    @property
    def id(self) -> str:
        return self.cid

    @property
    def commitment_type(self) -> CommitmentType:
        return CommitmentType(self.ctype)

    @property
    def effort_hours(self) -> float:
        return self.effort_s / 3600.0

    def current_priority(self, now: Optional[float] = None) -> float:
        curr = now if now is not None else time.time()
        s = self.due_ts - curr - self.effort_s
        w = 0.5 + 0.5 * self.due_conf
        tau_s = 18.0 * 3600.0
        rho = w * math.exp(-max(s, 0.0) / tau_s) + min(1.0, max(-s, 0.0) / (12.0 * 3600.0))
        pi = 1.0 - (1.0 - self.base_priority) * math.exp(-1.5 * rho)
        return clamp(pi * (0.35 if self.replied_ts else 1.0), 0.0, 1.0)

    @property
    def due_timestamp(self) -> float:
        return self.due_ts


# Backward compatibility alias
CommitmentRecord = Commitment


class DurableJournal:
    """Append-only JSONL with fsync for crash-resilient commitments (P-19)."""
    def __init__(self, path: str):
        self.path = path
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)

    def append(self, kind: str, payload: Dict[str, Any]) -> None:
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"k": kind, "p": payload}, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())

    def replay(self) -> Iterable[Tuple[str, Dict[str, Any]]]:
        if not os.path.exists(self.path):
            return
        with open(self.path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                    yield r["k"], r["p"]
                except (ValueError, KeyError):
                    continue  # Safely ignore torn last lines after crash


# =============================================================================
# 4. COMMITMENT LEDGER (P-15, P-16, P-19)
# =============================================================================
class CommitmentLedger:
    TAU_S = 4 * H

    def __init__(
        self,
        journal: Optional[DurableJournal] = None,
        tz: ZoneInfo = IST,
        conn: Optional[sqlite3.Connection] = None,
        *,
        embedder: Optional[Any] = None,
        classifier: Optional[DualCommitmentClassifier] = None,
        sync_verify: bool = False,
        use_default_llm: bool = True,
    ):
        self._lock = threading.RLock()
        self.items: Dict[str, Commitment] = {}
        self.journal, self.tz, self.conn = journal, tz, conn
        cache_path = (Path(journal.path).parent / "commitment_verdicts.json") if journal is not None else None
        self.classifier = classifier or DualCommitmentClassifier(
            embedder=embedder,
            cache_path=cache_path,
            use_default_llm=use_default_llm,
        )
        self.sync_verify = sync_verify
        if self.conn:
            self._load_db()

    def _load_db(self) -> None:
        if not self.conn:
            return
        try:
            cur = self.conn.cursor()
            cur.execute(
                """
                SELECT id, title, ctype, counterparty, thread_id, source_sit_id,
                       provenance, user_verified, created_ts, due_ts, due_conf,
                       effort_s, base_priority, status, snooze_count, next_eval_ts,
                       replied_ts, needs_renegotiation
                FROM commitments
                """
            )
            for row in cur.fetchall():
                c = Commitment(
                    cid=row[0],
                    title=row[1],
                    ctype=row[2],
                    counterparty=row[3] or "",
                    thread_id=row[4] or "",
                    source_sit_id=row[5] or "",
                    prov=int(row[6]),
                    user_verified=bool(row[7]),
                    created_ts=float(row[8]),
                    due_ts=float(row[9]),
                    due_conf=float(row[10]),
                    effort_s=float(row[11]),
                    base_priority=float(row[12]),
                    status=row[13],
                    snooze_count=int(row[14]),
                    next_eval_ts=float(row[15]),
                    replied_ts=row[16],
                    needs_renegotiation=bool(row[17]),
                )
                self.items[c.cid] = c
        except sqlite3.OperationalError:
            pass

    def _persist_db(self, c: Commitment) -> None:
        if not self.conn:
            return
        try:
            with self.conn:
                self.conn.execute(
                    """
                    INSERT OR REPLACE INTO commitments
                    (id, title, ctype, counterparty, thread_id, source_sit_id,
                     provenance, user_verified, created_ts, due_ts, due_conf,
                     effort_s, base_priority, status, snooze_count, next_eval_ts,
                     replied_ts, needs_renegotiation)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        c.cid, c.title, c.ctype, c.counterparty, c.thread_id, c.source_sit_id,
                        int(c.prov), 1 if c.user_verified else 0, c.created_ts, c.due_ts,
                        c.due_conf, c.effort_s, c.base_priority, c.status, c.snooze_count,
                        c.next_eval_ts, c.replied_ts, 1 if c.needs_renegotiation else 0,
                    ),
                )
        except sqlite3.OperationalError:
            pass

    def _log(self, kind: str, c: Commitment) -> None:
        self._persist_db(c)
        if self.journal:
            self.journal.append(kind, asdict(c))

    @classmethod
    def recover(cls, journal: DurableJournal, tz: ZoneInfo = IST) -> "CommitmentLedger":
        led = cls(None, tz)
        for _, p in journal.replay():
            led.items[p["cid"]] = Commitment(**p)
        led.journal = journal
        return led

    def _new(self, **kw: Any) -> Commitment:
        cid = kw.pop("cid", "c_" + secrets.token_hex(5))
        c = Commitment(cid=cid, **kw)
        with self._lock:
            self.items[c.cid] = c
            self._log("open", c)
        return c

    def _screen_candidate(
        self,
        text: str,
        *,
        direction: str,
        lexical_hits: Optional[Dict[str, bool]],
        deadline_src: str,
        vec: Optional[Any],
        on_confirm: Any,
    ) -> Optional[Commitment]:
        """Run Stage-1 gate + Stage-2 LLM cross-check (sync in tests, async when live)."""
        v1 = self.classifier.stage1_screen(
            text,
            direction=direction,
            lexical_hits=lexical_hits,
            deadline_src=deadline_src,
            vec=vec,
        )
        if v1.decision == "REJECT":
            logger.debug("[Commitments] Rejected %s candidate (%s): %s", direction, v1.reason, text[:60])
            return None
        if v1.decision == "FAST_ACCEPT":
            return on_confirm(v1.suggested_ctype)

        # Grey-zone candidate -> Stage 2 LLM verification
        if self.sync_verify or not self.classifier.llm_verifier:
            v2 = self.classifier.verify_with_llm(text, direction=direction)
            if v2.is_commitment:
                return on_confirm(v2.suggested_ctype)
            return None

        def _verify_and_commit() -> None:
            try:
                v2 = self.classifier.verify_with_llm(text, direction=direction)
                if v2.is_commitment:
                    on_confirm(v2.suggested_ctype)
            except Exception as exc:
                logger.debug("[Commitments] Async verify notice: %s", exc)

        self.classifier.submit_async(_verify_and_commit)
        return None

    def is_incoming_request_candidate(self, text: str, vec: Optional[Any] = None) -> bool:
        """Fast Stage-1 check for whether an inbound chat message is an actionable request."""
        dl = parse_deadline(text, time.time(), self.tz, default_h=24.0)
        v = self.classifier.stage1_screen(
            text,
            direction="incoming",
            lexical_hits={"fut": bool(_FUT.search(norm(text))), "deleg": bool(_DELEG.search(norm(text)))},
            deadline_src=dl.src,
            vec=vec,
        )
        return v.decision != "REJECT"

    def open_from_incoming(
        self,
        text: str,
        counterparty: str,
        thread_id: str,
        sit_id: str,
        now: float,
        prov: Prov,
        vec: Optional[Any] = None,
    ) -> Optional[Commitment]:
        """Creates INCOMING_REQUEST or WAITING_ON_OTHER from a bound contact after Dual Stage-1/2 screening."""
        if prov < Prov.EXTERNAL_CONTACT:
            return None
        low = norm(text)
        dl = parse_deadline(text, now, self.tz, default_h=24.0)
        lex = {"fut": bool(_FUT.search(low)), "deleg": bool(_DELEG.search(low))}
        is_their_promise = bool(_THEIR_PROMISE.search(low)) and not lex["deleg"] and not _NEG.search(low)
        target_ctype = "WAITING_ON_OTHER" if is_their_promise else "INCOMING_REQUEST"
        prefix = "promised" if is_their_promise else "asked"

        def _create(_ctype: str) -> Commitment:
            return self._new(
                title=f"{counterparty} {prefix}: {text[:60]}",
                ctype=target_ctype,
                counterparty=counterparty,
                thread_id=thread_id,
                source_sit_id=sit_id,
                prov=int(prov),
                user_verified=False,
                created_ts=now,
                due_ts=dl.due_ts,
                due_conf=dl.conf,
                next_eval_ts=now,
            )

        return self._screen_candidate(
            text,
            direction="incoming",
            lexical_hits=lex,
            deadline_src=dl.src,
            vec=vec,
            on_confirm=_create,
        )

    def apply_outgoing(
        self,
        sit: Any,  # Situation instance
        text: str,
        counterparty: str,
        now: float,
        has_attachment: bool = False,
        vec: Optional[Any] = None,
    ) -> Tuple[str, List[Commitment]]:
        """
        Processes outgoing communication with typed closure (P-15),
        thread-scoped semantic/LLM reply resolution/rescheduling, and Dual commitment screening.
        """
        a = analyze_outgoing(text, has_attachment)
        made: List[Commitment] = []
        sit_id = getattr(sit, "sid", getattr(sit, "id", ""))
        th_id = getattr(sit, "thread_id", "")

        if a.primary == Label.DONE:
            sit.resolve(now)
            for c in list(self.items.values()):
                if (
                    (c.source_sit_id == sit_id or (th_id and c.thread_id == th_id))
                    and c.status in ("OPEN", "SNOOZED")
                    and c.ctype != "WAITING_ON_OTHER"  # Typed closure (P-15)
                ):
                    c.status = "COMPLETED"
                    self._log("status", c)
        elif a.primary == Label.DEFERRED:
            sit.acc, sit.state, sit.refractory_until = 0.0, "OPEN", now + 4 * H
        elif a.primary == Label.DELEGATED:
            sit.acc *= 0.25
            sit.refractory_until = now + 4 * H
        else:
            sit.acc *= 0.30
            sit.refractory_until = now + 2 * H

        # Check existing open commitments in the SAME thread for meaningful resolution/reschedule
        rescheduled_self_promise = False
        if th_id and a.primary != Label.DONE:
            for c in list(self.items.values()):
                if c.thread_id == th_id and c.status in ("OPEN", "SNOOZED") and c.ctype != "WAITING_ON_OTHER":
                    rel = self.classifier.classify_reply_relation(
                        c.title,
                        text,
                        is_done_lexical=False,
                        is_defer_lexical=(a.primary == Label.DEFERRED),
                    )
                    if rel.get("relation") == "COMPLETED":
                        c.status = "COMPLETED"
                        self._log("status", c)
                    elif rel.get("relation") == "DEFERRED_RESCHEDULE":
                        dl_upd = parse_deadline(str(rel.get("due_hint") or text), now, self.tz)
                        c.due_ts = dl_upd.due_ts
                        c.due_conf = max(c.due_conf, dl_upd.conf)
                        c.status = "OPEN"
                        c.next_eval_ts = max(now + H, dl_upd.due_ts - 2 * H)
                        self._log("status", c)
                        if c.ctype == "SELF_PROMISE":
                            rescheduled_self_promise = True

        if a.spawn_self and not rescheduled_self_promise:
            cand_self = a.defer_text or text
            dl = parse_deadline(cand_self, now, self.tz)
            lex_s = {"fut": True, "deleg": bool(_DELEG.search(norm(cand_self)))}

            def _create_self(_ctype: str) -> Commitment:
                c_obj = self._new(
                    title=f"To {counterparty}: {text[:60]}",
                    ctype="SELF_PROMISE",
                    counterparty=counterparty,
                    thread_id=th_id,
                    source_sit_id=sit_id,
                    prov=int(Prov.USER_IMPLICIT),
                    user_verified=True,
                    created_ts=now,
                    due_ts=dl.due_ts,
                    due_conf=dl.conf,
                    next_eval_ts=now,
                )
                return c_obj

            created = self._screen_candidate(
                cand_self,
                direction="outgoing",
                lexical_hits=lex_s,
                deadline_src=dl.src,
                vec=vec,
                on_confirm=_create_self,
            )
            if created is not None:
                made.append(created)

        if a.spawn_waiting:
            cand_wait = a.deleg_text or text
            dl = parse_deadline(cand_wait, now, self.tz)
            lex_w = {"fut": bool(_FUT.search(norm(cand_wait))), "deleg": True}

            def _create_wait(_ctype: str) -> Commitment:
                c_obj = self._new(
                    title=f"Waiting on {counterparty}: {text[:60]}",
                    ctype="WAITING_ON_OTHER",
                    counterparty=counterparty,
                    thread_id=th_id,
                    source_sit_id=sit_id,
                    prov=int(Prov.USER_IMPLICIT),
                    user_verified=True,
                    created_ts=now,
                    due_ts=dl.due_ts + 2 * H,
                    due_conf=dl.conf,
                    next_eval_ts=now,
                )
                return c_obj

            created_w = self._screen_candidate(
                cand_wait,
                direction="outgoing",
                lexical_hits=lex_w,
                deadline_src=dl.src,
                vec=vec,
                on_confirm=_create_wait,
            )
            if created_w is not None:
                made.append(created_w)

        return a.primary, made

    def on_incoming_reply(
        self,
        thread_id: str,
        counterparty: str,
        now: float,
        has_attachment: bool = False,
    ) -> List[str]:
        """Counterparty answered a WAITING timer: attachment -> COMPLETED, else discounted to 35%."""
        touched = []
        for c in self.items.values():
            if (
                c.ctype == "WAITING_ON_OTHER"
                and c.status == "OPEN"
                and c.thread_id == thread_id
                and c.counterparty == counterparty
            ):
                c.replied_ts = now
                if has_attachment:
                    c.status = "COMPLETED"
                touched.append(c.cid)
                self._log("status", c)
        return touched

    def snooze(self, cid: str, now: float, delta_s: float) -> None:
        c = self.items[cid]
        c.snooze_count += 1
        c.status, c.next_eval_ts = "SNOOZED", now + delta_s
        c.needs_renegotiation = c.snooze_count >= 3
        self._log("status", c)

    def proactive_snooze(self, cid: str, now: Optional[float] = None, delta_s: float = H) -> Optional[Commitment]:
        """Auto-snooze an alerted commitment for `delta_s` (1h default) without escalating manual snooze_count."""
        curr = now if now is not None else time.time()
        with self._lock:
            c = self.items.get(cid)
            if c is None or c.status not in ("OPEN", "SNOOZED"):
                return None
            c.next_eval_ts = max(c.next_eval_ts, curr + float(delta_s))
            self._log("status", c)
            return c

    def manage_commitment(
        self,
        *,
        action: str,
        commitment_id: str = "",
        new_due: str = "",
        offset_hours: Optional[float] = None,
        now: Optional[float] = None,
        reason: str = "",
    ) -> Dict[str, Any]:
        """Authoritative handler for live voice/user `manage_commitment` tool calls."""
        curr = now if now is not None else time.time()
        act = (action or "").strip().lower()
        with self._lock:
            if act == "list":
                rows = [
                    {
                        "cid": c.cid,
                        "title": c.title,
                        "ctype": c.ctype,
                        "counterparty": c.counterparty,
                        "status": c.status,
                        "due_ts": c.due_ts,
                        "next_eval_ts": c.next_eval_ts,
                    }
                    for c in self.get_open_commitments()
                ]
                return {"success": True, "action": "list", "commitments": rows}

            cid = (commitment_id or "").strip()
            c = self.items.get(cid)
            if c is None and cid:
                matches = [x for k, x in self.items.items() if k.startswith(cid)]
                if len(matches) == 1:
                    c = matches[0]
            if c is None:
                return {"success": False, "error": f"Commitment '{commitment_id}' not found."}

            if act in ("complete", "done", "resolve"):
                c.status = "COMPLETED"
                self._log("status", c)
                return {"success": True, "action": "complete", "cid": c.cid, "title": c.title, "status": c.status}

            if act in ("dismiss", "expire", "cancel", "ignore"):
                c.status = "EXPIRED"
                self._log("status", c)
                return {"success": True, "action": "dismiss", "cid": c.cid, "title": c.title, "status": c.status}

            if act in ("reschedule", "defer", "snooze"):
                if offset_hours is not None:
                    new_due_ts = curr + float(offset_hours) * H
                    due_conf = 0.90
                elif new_due.strip():
                    parsed_iso = None
                    try:
                        parsed_iso = datetime.fromisoformat(new_due.strip()).timestamp()
                    except ValueError:
                        parsed_iso = None
                    if parsed_iso is not None:
                        new_due_ts, due_conf = parsed_iso, 0.95
                    else:
                        dl = parse_deadline(new_due, curr, self.tz, default_h=12.0)
                        new_due_ts, due_conf = dl.due_ts, max(dl.conf, 0.70)
                else:
                    new_due_ts, due_conf = curr + H, c.due_conf
                c.due_ts = new_due_ts
                c.due_conf = due_conf
                c.status = "OPEN"
                c.next_eval_ts = max(curr + H, new_due_ts - 2 * H) if act == "reschedule" else (curr + max(60.0, new_due_ts - curr))
                self._log("status", c)
                return {
                    "success": True,
                    "action": act,
                    "cid": c.cid,
                    "title": c.title,
                    "due_ts": c.due_ts,
                    "next_eval_ts": c.next_eval_ts,
                    "reason": reason,
                }

            return {"success": False, "error": f"Unknown commitment action '{action}'."}

    def priority(self, c: Commitment, now: float) -> float:
        """
        Bounded monotone priority with overdue escalation (P-16):
        pi in [p0, 1.0). Overdue items monotonically increase urgency.
        """
        s = c.due_ts - now - c.effort_s
        w = 0.5 + 0.5 * c.due_conf
        rho = w * math.exp(-max(s, 0.0) / self.TAU_S) + min(1.0, max(-s, 0.0) / (12 * H))
        pi = 1.0 - (1.0 - c.base_priority) * math.exp(-1.5 * rho)
        return clamp(pi * (0.35 if c.replied_ts else 1.0), 0.0, 1.0)

    def due_for_attention(self, now: float) -> List[Commitment]:
        out = []
        for c in self.items.values():
            if c.status == "SNOOZED" and now >= c.next_eval_ts:
                c.status = "OPEN"
            if c.status != "OPEN" or now < c.next_eval_ts:
                continue
            if c.due_ts - now - c.effort_s <= 2 * H:
                out.append(c)
        return sorted(out, key=lambda c: -self.priority(c, now))

    def get_open_commitments(self) -> List[Commitment]:
        return [c for c in self.items.values() if c.status in ("OPEN", "SNOOZED")]

    def create_commitment(
        self,
        title: str,
        commitment_type: CommitmentType = CommitmentType.SELF_PROMISE,
        counterparty: str = "",
        thread_id: str = "",
        due_offset_hours: float = 12.0,
        now: Optional[float] = None,
    ) -> Commitment:
        curr = now if now is not None else time.time()
        c = self._new(
            title=title,
            ctype=commitment_type.value if hasattr(commitment_type, "value") else str(commitment_type),
            counterparty=counterparty,
            thread_id=thread_id,
            source_sit_id="",
            prov=1,
            user_verified=True,
            created_ts=curr,
            due_ts=curr + due_offset_hours * H,
        )
        return c

    def process_outgoing_action(
        self,
        sit: Any,
        reply_text: str = "",
        counterparty: str = "",
        now: Optional[float] = None,
        has_attachment: bool = False,
        **kwargs: Any,
    ) -> Tuple[str, Optional[Commitment]]:
        """Backward-compatible adapter mapping process_outgoing_action to apply_outgoing."""
        curr = now if now is not None else time.time()
        label, made = self.apply_outgoing(
            sit=sit,
            text=reply_text,
            counterparty=counterparty,
            now=curr,
            has_attachment=has_attachment,
        )
        raw_str = label.value if hasattr(label, "value") else str(label)
        legacy_map = {
            "DONE": "RESOLVED_DONE",
            "DEFERRED": "ACKNOWLEDGED_DEFERRED",
            "DELEGATED": "DELEGATED_WAITING",
            "PARTIAL": "ACKNOWLEDGED_PARTIAL",
        }
        return legacy_map.get(raw_str, raw_str), (made[0] if made else None)


# Backward compatibility class
SplitStateCommitmentEngine = CommitmentLedger
