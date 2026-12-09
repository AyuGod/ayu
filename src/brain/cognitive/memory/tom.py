"""
A.Y.U. Cognitive Engine v4.1 — Subsystem M6: Theory-of-Mind User Knowledge & Exposure (P-22)
════════════════════════════════════════════════════════════════════════════════════════════
Estimates K_f(t) in [0, 1] with per-message exposure tracking and seen_through watermark:
1. Per-Message Exposure Watermark (P-22):
   seen_through(thread) records the timestamp of the newest message on screen during dwell.
   New messages (msg_ts > seen_through) are NEVER suppressed even if thread K >= 0.80.
2. Mobile Semantics (P-22):
   - MOBILE_OPENED: K >= 0.9 and advances seen_through to message timestamp.
   - MOBILE_REPLIED: K = 1.0 and advances seen_through.
   - MOBILE_DISMISSED: Notification swipe gives p = 0.10 and NEVER advances seen_through.
3. Exemption Gates:
   Critical alerts, open commitments, deadlines <= 6h, and non-informational messages
   are strictly exempt from redundancy suppression.
"""

from __future__ import annotations

import logging
import math
import re
import sqlite3
import time
from dataclasses import dataclass, field
from typing import Any

import numpy as np

logger = logging.getLogger("AYU.Cognitive.Memory.ToM")

H = 3600.0
INF = float("inf")


# =============================================================================
# 1. STANDALONE EXPOSURE TRACKER (P-22, test_ayu_v41 compatible)
# =============================================================================
class ExposureTracker:
    """
    Per-message exposure tracker (P-22).
    p_exp = 1 - exp(-max(0, d_eff - d0) / tau_d), d_eff = d * (1.5 if typed/interacted else 1.0)
    seen_through = timestamp of newest message on screen during dwell.
    """
    D0 = 5.0
    TAU_D = 15.0

    def __init__(self) -> None:
        # thread -> (K, S_seconds, t_last, seen_through)
        self.k: dict[str, tuple[float, float, float, float]] = {}

    def _decayed(self, thread: str, now: float) -> tuple[float, float, float]:
        K, S, t, seen = self.k.get(thread, (0.0, 48 * H, now, 0.0))
        return K * math.exp(-max(0.0, now - t) / S), S, seen

    def observe_dwell(
        self,
        thread: str,
        now: float,
        dwell_s: float,
        interacted: bool,
        newest_visible_ts: float,
    ) -> float:
        Kd, S, seen = self._decayed(thread, now)
        d_eff = dwell_s * (1.5 if interacted else 1.0)
        p = 1.0 - math.exp(-max(0.0, d_eff - self.D0) / self.TAU_D)
        K = 1.0 - (1.0 - Kd) * (1.0 - p)
        if p >= 0.30:
            seen = max(seen, newest_visible_ts)
        self.k[thread] = (K, min(720 * H, S * (1 + 0.25 * p)), now, seen)
        return K

    def on_mobile_action(self, thread: str, action: str, now: float, msg_ts: float) -> None:
        Kd, S, seen = self._decayed(thread, now)
        if action == "MOBILE_REPLIED":
            self.k[thread] = (1.0, S, now, max(seen, msg_ts))
        elif action == "MOBILE_OPENED":
            self.k[thread] = (max(Kd, 0.9), S, now, max(seen, msg_ts))
        elif action == "MOBILE_DISMISSED":
            # Swipe dismiss is only p=0.10 and NEVER advances seen_through (P-22)
            self.k[thread] = (1.0 - (1.0 - Kd) * 0.90, S, now, seen)

    def is_redundant(
        self,
        thread: str,
        msg_ts: float,
        now: float,
        informational: bool,
        critical: bool,
        open_commitment: bool,
        hours_to_deadline: float,
    ) -> bool:
        if not informational or critical or open_commitment or hours_to_deadline <= 6.0:
            return False
        Kd, _, seen = self._decayed(thread, now)
        return Kd >= 0.80 and msg_ts <= seen


# =============================================================================
# 2. PERSISTENT EPISTEMIC STATE & THEORY-OF-MIND MODEL
# =============================================================================
@dataclass
class EpistemicState:
    item_id: str
    k_prob: float = 0.0
    stability_hours: float = 48.0
    updated_ts: float = field(default_factory=time.time)
    created_ts: float = field(default_factory=time.time)
    relevance_rho: float = 0.50
    seen_through: float = 0.0

    def get_decayed_k(self, now: float | None = None) -> float:
        curr_time = now if now is not None else time.time()
        dt_hours = max(0.0, (curr_time - self.updated_ts) / 3600.0)
        decay = math.exp(-dt_hours / max(0.1, self.stability_hours))
        return float(np.clip(self.k_prob * decay, 0.0, 1.0))


class TheoryOfMindModel:
    """
    Subsystem M6: Manages user's internal epistemic awareness and ToM redundancy checks.
    """
    def __init__(
        self,
        conn: sqlite3.Connection | None = None,
        d0_dwell_sec: float = 5.0,
        tau_debt_hours: float = 24.0,
    ):
        self.conn = conn
        self.d0 = d0_dwell_sec
        self.tau_debt_sec = tau_debt_hours * 3600.0
        self.tracker = ExposureTracker()
        self.exposure = self.tracker
        self._states: dict[str, EpistemicState] = {}
        if self.conn:
            self._load_states()

    def _load_states(self) -> None:
        if not self.conn:
            return
        cursor = self.conn.cursor()
        try:
            cursor.execute("SELECT * FROM user_knowledge")
            cols = [d[0] for d in (cursor.description or ())]
            for raw_row in cursor.fetchall():
                row = raw_row if hasattr(raw_row, "keys") else dict(zip(cols, raw_row))
                st = EpistemicState(
                    item_id=row["item_id"],
                    k_prob=row["k_prob"],
                    stability_hours=row["stability_hours"],
                    updated_ts=row["updated_ts"],
                    seen_through=row["seen_through_ts"] if "seen_through_ts" in row.keys() else 0.0,
                )
                self._states[st.item_id] = st
                self.tracker.k[st.item_id] = (
                    st.k_prob,
                    st.stability_hours * H,
                    st.updated_ts,
                    st.seen_through,
                )
        except Exception as e:
            logger.debug("[ToM] Load from DB note: %s", e)

    def get_knowledge(self, item_id: str, now: float | None = None) -> float:
        st = self._states.get(item_id)
        if not st:
            return 0.0
        return st.get_decayed_k(now=now)

    def evaluate_proposal_delivery_mode(self, item_key: str, now: float | None = None) -> str:
        k = self.get_knowledge(item_key, now=now)
        if k >= 0.80:
            return "SUPPRESS_REDUNDANT"
        if k >= 0.40:
            return "DELTA_ONLY"
        return "FULL_BRIEFING"

    def observe_user_action(self, entity_or_item: str, now: float | None = None) -> None:
        curr = now if now is not None else time.time()
        st = self._states.setdefault(entity_or_item, EpistemicState(item_id=entity_or_item))
        st.k_prob = 1.0
        st.updated_ts = curr
        self._persist_state(st)

    def observe_dwell(
        self,
        thread: str,
        now: float,
        dwell_s: float,
        interacted: bool = False,
        newest_visible_ts: float = 0.0,
    ) -> float:
        k = self.tracker.observe_dwell(thread, now, dwell_s, interacted, newest_visible_ts)
        st = self._states.setdefault(thread, EpistemicState(item_id=thread))
        st.k_prob = k
        st.stability_hours = self.tracker.k[thread][1] / H
        st.updated_ts = now
        st.seen_through = self.tracker.k[thread][3]
        self._persist_state(st)
        return k

    def on_mobile_action(self, thread: str, action: str, now: float, msg_ts: float) -> None:
        self.tracker.on_mobile_action(thread, action, now, msg_ts)
        if thread in self.tracker.k:
            st = self._states.setdefault(thread, EpistemicState(item_id=thread))
            st.k_prob = self.tracker.k[thread][0]
            st.stability_hours = self.tracker.k[thread][1] / H
            st.updated_ts = now
            st.seen_through = self.tracker.k[thread][3]
            self._persist_state(st)

    def is_redundant(
        self,
        thread: str,
        msg_ts: float,
        now: float,
        informational: bool = True,
        critical: bool = False,
        open_commitment: bool = False,
        hours_to_deadline: float = INF,
    ) -> bool:
        return self.tracker.is_redundant(
            thread=thread,
            msg_ts=msg_ts,
            now=now,
            informational=informational,
            critical=critical,
            open_commitment=open_commitment,
            hours_to_deadline=hours_to_deadline,
        )

    def should_suppress(
        self,
        item_id: str,
        is_critical: bool = False,
        has_open_commitment: bool = False,
        hours_to_deadline: float | None = None,
        now: float | None = None,
        msg_ts: float | None = None,
    ) -> bool:
        curr = now if now is not None else time.time()
        mts = msg_ts if msg_ts is not None else curr
        h_dead = hours_to_deadline if hours_to_deadline is not None else INF
        return self.is_redundant(
            thread=item_id,
            msg_ts=mts,
            now=curr,
            informational=True,
            critical=is_critical,
            open_commitment=has_open_commitment,
            hours_to_deadline=h_dead,
        )

    def _record_state(self, thread: str, k_prob: float, stability_hours: float, now: float, seen_through: float) -> float:
        st = self._states.setdefault(thread, EpistemicState(item_id=thread))
        st.k_prob = float(np.clip(k_prob, 0.0, 1.0))
        st.stability_hours = max(0.1, float(stability_hours))
        st.updated_ts = now
        st.seen_through = max(st.seen_through, float(seen_through))
        self.tracker.k[thread] = (st.k_prob, st.stability_hours * H, now, st.seen_through)
        self._persist_state(st)
        return st.k_prob

    def observe_visual_exposure(
        self,
        item_id: str,
        dwell_seconds: float,
        semantic_match_q: float = 1.0,
        now: float | None = None,
    ) -> float:
        curr = now if now is not None else time.time()
        st = self._states.get(item_id)
        kd = st.get_decayed_k(now=curr) if st else 0.0
        stab_h = st.stability_hours if st else 48.0
        seen = st.seen_through if st else 0.0

        interacted = semantic_match_q > 0.8
        d_eff = max(0.0, dwell_seconds) * (1.5 if interacted else max(0.2, semantic_match_q))
        p_exp = 1.0 - math.exp(-d_eff / max(0.1, self.d0))
        k_new = 1.0 - (1.0 - kd) * (1.0 - p_exp)
        new_stab_h = min(720.0, stab_h * (1.0 + 0.25 * p_exp))
        seen_new = curr if p_exp >= 0.30 else seen
        return self._record_state(item_id, k_new, new_stab_h, curr, seen_new)

    def observe_thread_dwell(
        self,
        thread_id: str,
        dwell_seconds: float,
        had_interaction: bool = False,
        now: float | None = None,
    ) -> float:
        curr = now if now is not None else time.time()
        return self.observe_dwell(
            thread=thread_id,
            now=curr,
            dwell_s=dwell_seconds,
            interacted=had_interaction,
            newest_visible_ts=curr,
        )

    def _persist_state(self, st: EpistemicState) -> None:
        if not self.conn:
            return
        with self.conn:
            self.conn.execute(
                """
                INSERT OR REPLACE INTO user_knowledge (item_id, k_prob, stability_hours, updated_ts, seen_through_ts)
                VALUES (?, ?, ?, ?, ?)
                """,
                (st.item_id, st.k_prob, st.stability_hours, st.updated_ts, st.seen_through),
            )


def normalize_platform_family(raw: str) -> str:
    """Normalize transport/package/platform names into canonical platform families via socialmedia.map."""
    try:
        from connections.social_map import normalize_platform_family as _map_norm

        return _map_norm(raw)
    except Exception:
        p = (raw or "").lower().strip()
        for tok, fam in (("whatsapp", "whatsapp"), ("instagram", "instagram"), ("insta", "instagram"), ("telegram", "telegram"), ("discord", "discord"), ("slack", "slack"), ("gmail", "email"), ("mail", "email")):
            if tok in p:
                return fam
        return p


_AUTH_CACHE: dict[str, bool] = {}
_AUTH_PROTO_CACHE: tuple[Any, Any, Any] | None = None
_RE_STRIP_APP_BROWSER = re.compile(
    r"\b(?:web|www|app|mail|whatsapp|instagram|telegram|discord|slack|gmail|brave|"
    r"google chrome|chrome|mozilla firefox|firefox|microsoft edge|edge|opera|safari|"
    r"com|org|net|io)\b",
    re.IGNORECASE,
)


def _strip_platform_and_browser(text: str) -> str:
    try:
        from connections.social_map import get_strip_tokens_regex

        rx = get_strip_tokens_regex()
    except Exception:
        rx = _RE_STRIP_APP_BROWSER
    cleaned = rx.sub(" ", text or "")
    cleaned = re.sub(r"[\s\-–—|:()\[\]/\\]+", " ", cleaned).strip()
    return cleaned


def is_auth_wall_screen(text: str, platform: str = "") -> bool:
    """
    Dynamically detect whether a PC window title or Phone UI snippet represents a
    login / sign-in / QR-pairing / auth-gate screen using semantic embeddings
    (`OnnxTextEmbedder`), cached per unique text with a safe fallback if ONNX is absent.
    """
    raw = (text or "").strip()
    if not raw:
        return False
    if ":login_screen" in raw.lower():
        return True

    stripped = _strip_platform_and_browser(raw)
    if not stripped or stripped.isdigit():
        return False  # Just app/browser name or unread badge like "(11) WhatsApp - Brave"

    cache_key = stripped.lower()[:160]
    if cache_key in _AUTH_CACHE:
        return _AUTH_CACHE[cache_key]

    result = False
    try:
        global _AUTH_PROTO_CACHE
        if _AUTH_PROTO_CACHE is None:
            from brain.cognitive.memory.embedder import create_embedder

            emb = create_embedder()
            if getattr(emb, "model_version", "").startswith("hashing-stub"):
                _AUTH_PROTO_CACHE = (None, None, None)
            else:
                auth_vec = emb.embed(
                    "login sign in password authentication QR code link device create account verify OTP",
                    mode="passage",
                )
                active_vec = emb.embed(
                    "messages chat inbox conversation feed home profile notifications",
                    mode="passage",
                )
                _AUTH_PROTO_CACHE = (emb, auth_vec, active_vec)

        emb, auth_vec, active_vec = _AUTH_PROTO_CACHE
        if emb is not None and auth_vec is not None and active_vec is not None:
            import numpy as np

            q_vec = emb.embed(stripped, mode="query")
            p_auth = float(np.dot(q_vec, auth_vec))
            p_active = float(np.dot(q_vec, active_vec))
            result = p_auth > p_active and p_auth >= 0.80
        else:
            low = stripped.lower()
            result = any(tok in low for tok in ("log in", "login", "sign in", "link a device", "qr"))
    except Exception:
        low = stripped.lower()
        result = any(tok in low for tok in ("log in", "login", "sign in", "link a device", "qr"))

    if len(_AUTH_CACHE) >= 256:
        _AUTH_CACHE.clear()
    _AUTH_CACHE[cache_key] = result
    return result


def is_user_viewing_platform(
    platform: str,
    *,
    pc_window_title: str = "",
    pc_process_name: str = "",
    phone_bridge: Any | None = None,
    sender: str = "",
    since_ts: float = 0.0,
    now: float | None = None,
) -> bool:
    """
    Cross-device Theory-of-Mind check: returns True if the user is already viewing
    `platform` on PC (native app or browser tab title) or Phone (native app or browser tab),
    or recently dismissed/replied to that sender on Phone.
    Returns False if a login/QR-gate screen is detected dynamically (user isn't logged in yet).
    """
    try:
        from core.settings import get_setting

        if not bool(get_setting("proactive", "cross_device_tom_enabled", True)):
            return False
    except Exception:
        pass
    plat = normalize_platform_family(platform)
    if not plat or plat in ("chat", "unknown", "phone", "android"):
        return False

    win_t = (pc_window_title or "").lower()
    proc = (pc_process_name or "").lower()
    if (plat in win_t or plat in proc) and not is_auth_wall_screen(pc_window_title, plat):
        return True

    if phone_bridge is not None:
        if hasattr(phone_bridge, "get_phone_presence"):
            try:
                pres = phone_bridge.get_phone_presence(now=now)
                if (
                    isinstance(pres, dict)
                    and pres.get("screen_on")
                    and pres.get("platform") == plat
                    and not pres.get("logged_out")
                    and not is_auth_wall_screen(str(pres.get("page_hint") or ""), plat)
                ):
                    return True
            except Exception:
                pass
        if sender and hasattr(phone_bridge, "was_recently_handled_on_phone"):
            try:
                if phone_bridge.was_recently_handled_on_phone(plat, sender, since_ts=since_ts, now=now):
                    return True
            except Exception:
                pass

    return False
