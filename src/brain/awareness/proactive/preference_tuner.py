"""
src/brain/awareness/proactive/preference_tuner.py
═══════════════════════════════════════════════════════════════════════════════
Non-UI-First Dynamic Preference & Threshold Auto-Tuner.

Learns user preferences hands-free from:
  1. Zero-keyword multilingual NLI analysis of spoken reactions (`multilingual-MiniLMv2-L6-mnli-xnli`)
  2. Cross-device behavioral follow-through (opening alerted app on PC/Phone or replying)
  3. AFK-guarded silent-ignore detection (only counts if user is active; AFK -> AFK_NO_PENALTY)
  4. Optional voice barge-in detection (disabled by default via `settings.json`)
  5. Optional explicit UI feedback (`record_feedback`)

Persists streak state in `.logs/.state/preference_tuner_state.json` and safely nudges
`.config/config/ai/thresholds.json` via `core.thresholds.update_thresholds()` (clamped by `guardrails.py`).
"""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger("AYU.Proactive.PreferenceTuner")

# Tunable rule table: event_type -> (section, key, dismiss_delta, engage_delta)
# Critical hardware/environmental limits (ram_crit_pct, battery_crit_pct, earthquake_critical_mag)
# are intentionally excluded and never auto-tuned.
_TUNABLE_RULES: dict[str, list[tuple[str, str, float, float]]] = {
    "INFORMATIVE_MESSAGE_VOICE": [
        ("cognitive_attention", "informative_high_threshold", 0.025, -0.02),
        ("proactive_social", "min_voice_gap_s", 5.0, -5.0),
    ],
    "SOCIAL_MESSAGE_DELIVERY": [
        ("proactive_social", "min_voice_gap_s", 5.0, -5.0),
        ("proactive_social", "active_task_voice_min_score", 0.03, -0.02),
    ],
    "CONTEXT_THRASH_EMPATHY": [
        ("proactive_mood", "frustration_empathy_threshold", 0.03, -0.02),
        ("proactive_mood", "frustration_empathy_cooldown_s", 180.0, -120.0),
    ],
    "DEEP_WORK_BREAK_NUDGE": [
        ("proactive_mood", "deep_work_break_after_s", 600.0, -300.0),
    ],
    "HOST_RESOURCE_CRITICAL": [
        ("proactive_system", "ram_warn_pct", 1.0, 0.0),
        ("proactive_system", "ram_warn_cooldown_s", 60.0, 0.0),
    ],
    "MORNING_ORIENTATION": [
        ("proactive_social", "base_cooldown_s", 30.0, 0.0),
    ],
    "LATE_NIGHT_CARE": [
        ("proactive_social", "base_cooldown_s", 30.0, 0.0),
    ],
    "END_OF_DAY_WRAPUP": [
        ("proactive_social", "base_cooldown_s", 30.0, 0.0),
    ],
}


def _default_state_path() -> Path:
    try:
        from core.config import STATE_DIR

        return Path(STATE_DIR) / "preference_tuner_state.json"
    except Exception:
        return Path(".logs/.state/preference_tuner_state.json")


def _get_setting(section: str, key: str, default: Any) -> Any:
    try:
        from core.settings import get_setting

        return get_setting(section, key, default)
    except Exception:
        return default


def _get_threshold(section: str, key: str, default: Any, *, path: Path | None = None) -> Any:
    try:
        from core.thresholds import get_threshold

        return get_threshold(section, key, default, path=path)
    except Exception:
        return default


def _normalize_platform(raw: str) -> str:
    txt = (raw or "").strip().lower()
    if not txt:
        return ""
    try:
        from connections.social_map import normalize_platform_family

        fam = normalize_platform_family(txt)
        return fam if fam != txt or fam in ("whatsapp", "instagram", "telegram", "discord", "slack", "email") else ""
    except Exception:
        return ""


@dataclass
class _PendingDelivery:
    dedup_key: str
    event_type: str
    platform: str
    summary: str
    delivered_at: float
    baseline_app: str = ""
    had_activity: bool = False


class PreferenceAutoTuner:
    """Tracks proactive alert outcomes and gently tunes `thresholds.json`."""

    def __init__(
        self,
        *,
        state_file: Path | None = None,
        thresholds_path: Path | None = None,
        weights_path: Path | None = None,
    ) -> None:
        self.state_file = Path(state_file) if state_file is not None else _default_state_path()
        self.thresholds_path = Path(thresholds_path) if thresholds_path is not None else None
        self.weights_path = Path(weights_path) if weights_path is not None else None
        self._lock = threading.RLock()
        self._pending: dict[str, _PendingDelivery] = {}
        self._dismiss_score: dict[str, float] = {}
        self._engage_score: dict[str, float] = {}
        self._last_write_ts: dict[str, float] = {}
        self._load_state()

    def _load_state(self) -> None:
        if not self.state_file.is_file():
            return
        try:
            raw = json.loads(self.state_file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._dismiss_score = {
                    str(k): float(v) for k, v in (raw.get("dismiss_score") or {}).items()
                }
                self._engage_score = {
                    str(k): float(v) for k, v in (raw.get("engage_score") or {}).items()
                }
                self._last_write_ts = {
                    str(k): float(v) for k, v in (raw.get("last_write_ts") or {}).items()
                }
        except Exception:
            pass

    def _save_state(self) -> None:
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "dismiss_score": self._dismiss_score,
                "engage_score": self._engage_score,
                "last_write_ts": self._last_write_ts,
            }
            self.state_file.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        except Exception:
            pass

    def register_delivery(
        self,
        dedup_key: str,
        event_type: str,
        *,
        platform: str = "",
        summary: str = "",
        active_app: str = "",
        now: float | None = None,
    ) -> None:
        if not _get_setting("preference_tuner", "enabled", True):
            return
        ts = float(now if now is not None else time.time())
        norm_plat = _normalize_platform(platform) or _normalize_platform(summary)
        with self._lock:
            self._pending[dedup_key] = _PendingDelivery(
                dedup_key=dedup_key,
                event_type=str(event_type or "").upper().strip(),
                platform=norm_plat,
                summary=str(summary or "")[:240],
                delivered_at=ts,
                baseline_app=(active_app or "").lower().strip(),
            )
            # Keep bounded
            if len(self._pending) > 24:
                oldest = sorted(self._pending.values(), key=lambda x: x.delivered_at)[0].dedup_key
                self._pending.pop(oldest, None)

    def record_barge_in(self, *, now: float | None = None) -> str | None:
        """Record a voice barge-in if `count_barge_in_as_dismiss` is enabled in settings.json."""
        if not _get_setting("preference_tuner", "enabled", True):
            return None
        if not _get_setting("preference_tuner", "count_barge_in_as_dismiss", False):
            return None
        ts = float(now if now is not None else time.time())
        reaction_win = float(_get_threshold("preference_tuner", "reaction_window_s", 20.0))
        with self._lock:
            latest = self._latest_pending(ts, max_age_s=reaction_win)
            if latest is None:
                return None
            self._pending.pop(latest.dedup_key, None)
        self.record_feedback(
            latest.dedup_key,
            "DISMISS_FAST",
            event_type=latest.event_type,
            weight=1.0,
            now=ts,
        )
        return latest.dedup_key

    def observe_user_reaction(self, utterance: str, *, now: float | None = None) -> str | None:
        """
        Analyze a user utterance right after a proactive spoken alert using
        `multilingual-MiniLMv2-L6-mnli-xnli` (zero keywords).
        Returns the resolved label or None.
        """
        if not _get_setting("preference_tuner", "enabled", True):
            return None
        if not _get_setting("preference_tuner", "nli_verbal_reaction_enabled", True):
            return None
        text = (utterance or "").strip()
        if not text:
            return None
        ts = float(now if now is not None else time.time())
        reaction_win = float(_get_threshold("preference_tuner", "reaction_window_s", 20.0))
        with self._lock:
            latest = self._latest_pending(ts, max_age_s=reaction_win)
        if latest is None:
            return None

        min_conf = float(_get_threshold("preference_tuner", "nli_min_confidence", 0.48))
        min_margin = float(_get_threshold("preference_tuner", "nli_min_margin", 0.12))
        try:
            from brain.cognitive.memory.nli_classifier import classify_proactive_reaction_nli

            label, conf = classify_proactive_reaction_nli(
                text,
                alert_context=latest.summary,
                min_confidence=min_conf,
                min_margin=min_margin,
            )
        except Exception:
            return None

        if label == "DISMISS_NEGATIVE":
            with self._lock:
                self._pending.pop(latest.dedup_key, None)
            self.record_feedback(
                latest.dedup_key,
                "MUTED",
                event_type=latest.event_type,
                weight=1.5,
                now=ts,
            )
            logger.info("[PreferenceTuner] NLI reaction=DISMISS_NEGATIVE (conf=%.2f) for %s", conf, latest.event_type)
            return label
        if label == "ENGAGED_POSITIVE":
            with self._lock:
                self._pending.pop(latest.dedup_key, None)
            self.record_feedback(
                latest.dedup_key,
                "ACTED",
                event_type=latest.event_type,
                weight=1.0,
                now=ts,
            )
            logger.info("[PreferenceTuner] NLI reaction=ENGAGED_POSITIVE (conf=%.2f) for %s", conf, latest.event_type)
            return label
        return "UNRELATED_NEUTRAL"

    def poll_implicit_outcomes(self, sit: Any, *, now: float | None = None) -> list[tuple[str, str]]:
        """
        Check pending deliveries for:
          - Cross-device app switch / reply -> `ACTED`
          - 90s timeout while user is AFK (`flow_state == "AWAY"` or `pc_idle_s >= afk_idle_threshold_s`) -> `AFK_NO_PENALTY`
          - 90s timeout while user is active -> `SILENT_IGNORE`
        Returns list of `(dedup_key, outcome)`.
        """
        if not _get_setting("preference_tuner", "enabled", True):
            return []
        ts = float(now if now is not None else time.time())
        follow_win = float(_get_threshold("preference_tuner", "follow_through_window_s", 90.0))
        afk_idle_s = float(_get_threshold("preference_tuner", "afk_idle_threshold_s", 45.0))
        ignore_weight = float(_get_threshold("preference_tuner", "ignore_weight", 0.67))
        cross_device_enabled = bool(_get_setting("preference_tuner", "cross_device_acted_enabled", True))
        silent_ignore_enabled = bool(_get_setting("preference_tuner", "silent_ignore_enabled", True))
        skip_afk = bool(_get_setting("preference_tuner", "skip_silent_ignore_when_afk", True))

        flow = str(getattr(getattr(sit, "flow_state", None), "value", getattr(sit, "flow_state", "")) or "")
        idle_val = getattr(sit, "idle_s", getattr(sit, "pc_idle_s", 0.0))
        pc_idle = float(idle_val or 0.0)
        is_afk = (flow == "AWAY") or (pc_idle >= afk_idle_s)
        scr = getattr(sit, "screen", None)
        pc_app = str(getattr(scr, "process_name", "") or getattr(sit, "active_app", "") or "")
        pc_title = str(getattr(scr, "window_title", "") or getattr(sit, "active_window_title", "") or "")
        phone_app = str(getattr(sit, "phone_active_app", "") or "")
        phone_pkg = str(getattr(sit, "phone_active_package", "") or "")
        mobile_replied = bool(getattr(sit, "mobile_replied", False))

        resolved: list[tuple[str, str]] = []
        with self._lock:
            items = list(self._pending.values())

        for item in items:
            if not is_afk:
                item.had_activity = True

            # 1. Cross-device follow-through -> ACTED
            if cross_device_enabled:
                acted = False
                if item.platform:
                    cur_pc_plat = _normalize_platform(f"{pc_app} {pc_title}")
                    cur_ph_plat = _normalize_platform(f"{phone_app} {phone_pkg}")
                    if item.platform in (cur_pc_plat, cur_ph_plat) and item.platform != _normalize_platform(item.baseline_app):
                        acted = True
                    else:
                        try:
                            from brain.cognitive.memory.tom import is_user_viewing_platform

                            if is_user_viewing_platform(item.platform, pc_process_name=pc_app, pc_window_title=pc_title) and item.platform != _normalize_platform(item.baseline_app):
                                acted = True
                        except Exception:
                            pass
                if mobile_replied and item.event_type in ("INFORMATIVE_MESSAGE_VOICE", "SOCIAL_MESSAGE_DELIVERY", "URGENT_SOCIAL_INGRESS"):
                    acted = True
                if acted:
                    with self._lock:
                        self._pending.pop(item.dedup_key, None)
                    self.record_feedback(
                        item.dedup_key,
                        "ACTED",
                        event_type=item.event_type,
                        weight=1.0,
                        now=ts,
                    )
                    resolved.append((item.dedup_key, "ACTED"))
                    continue

            # 2. Follow-through window expired
            if (ts - item.delivered_at) >= follow_win:
                with self._lock:
                    self._pending.pop(item.dedup_key, None)
                if skip_afk and (is_afk or not item.had_activity):
                    resolved.append((item.dedup_key, "AFK_NO_PENALTY"))
                    continue
                if silent_ignore_enabled:
                    self.record_feedback(
                        item.dedup_key,
                        "SILENT_IGNORE",
                        event_type=item.event_type,
                        weight=ignore_weight,
                        now=ts,
                    )
                    resolved.append((item.dedup_key, "SILENT_IGNORE"))
                else:
                    resolved.append((item.dedup_key, "EXPIRED"))
        return resolved

    def record_feedback(
        self,
        dedup_key: str,
        interaction: str,
        r_soft: float = 0.5,
        *,
        event_type: str = "",
        weight: float = 1.0,
        now: float | None = None,
    ) -> dict[str, Any] | None:
        """Apply explicit or implicit feedback toward `thresholds.json` tuning."""
        if not _get_setting("preference_tuner", "enabled", True):
            return None
        ts = float(now if now is not None else time.time())
        norm = (interaction or "").upper().strip()
        with self._lock:
            pending = self._pending.pop(dedup_key, None)
            ev_type = (event_type or (pending.event_type if pending else "") or "").upper().strip()
            if not ev_type or ev_type not in _TUNABLE_RULES:
                return None

            is_dismiss = norm in ("DISMISS_FAST", "DISMISS_DWELL", "DISMISSED", "MUTED", "SNOOZED", "REJECTED", "ANNOYED", "SILENT_IGNORE")
            is_engage = norm in ("ACTED", "ACCEPTED", "PRAISED", "ENGAGED", "HELPFUL", "DWELL_KEPT")
            if not (is_dismiss or is_engage):
                return None

            if is_dismiss:
                self._dismiss_score[ev_type] = round(self._dismiss_score.get(ev_type, 0.0) + float(weight), 4)
                self._engage_score[ev_type] = 0.0
            else:
                self._engage_score[ev_type] = round(self._engage_score.get(ev_type, 0.0) + float(weight), 4)
                self._dismiss_score[ev_type] = 0.0

            # Real-time in-RAM affinity update + 1.5s debounced flush to weights.json
            try:
                from core.weights import get_weight, schedule_weights_update

                cur_aff = get_weight("proactive_category_affinity", ev_type, 1.0, path=self.weights_path)
                aff_delta = (-0.05 * float(weight)) if is_dismiss else (0.04 * float(weight))
                schedule_weights_update(
                    {"proactive_category_affinity": {ev_type: round(cur_aff + aff_delta, 4)}},
                    path=self.weights_path,
                )
            except Exception:
                pass

            dismiss_trigger = float(_get_threshold("preference_tuner", "dismiss_streak_trigger", 2))
            engage_trigger = float(_get_threshold("preference_tuner", "engage_streak_trigger", 3))
            cooldown_s = float(_get_threshold("preference_tuner", "write_cooldown_s", 60.0))

            direction = 0
            if self._dismiss_score.get(ev_type, 0.0) >= dismiss_trigger:
                direction = 1
            elif self._engage_score.get(ev_type, 0.0) >= engage_trigger:
                direction = -1

            if direction == 0:
                self._save_state()
                return None

            last_ts = self._last_write_ts.get(ev_type, 0.0)
            if (ts - last_ts) < cooldown_s:
                self._save_state()
                return None

            updates: dict[str, dict[str, Any]] = {}
            for sec, key, d_step, e_step in _TUNABLE_RULES[ev_type]:
                delta = d_step if direction > 0 else e_step
                if delta == 0.0:
                    continue
                cur_val = float(_get_threshold(sec, key, 0.0, path=self.thresholds_path) if self.thresholds_path else _get_threshold(sec, key, 0.0))
                new_val = cur_val + delta
                updates.setdefault(sec, {})[key] = new_val

            if not updates:
                self._save_state()
                return None

            if direction > 0:
                self._dismiss_score[ev_type] = 0.0
            else:
                self._engage_score[ev_type] = 0.0
            self._last_write_ts[ev_type] = ts
            self._save_state()

        if _get_setting("preference_tuner", "auto_write_thresholds", True):
            try:
                from core.thresholds import update_thresholds

                res = update_thresholds(updates, path=self.thresholds_path)
                logger.info("[PreferenceTuner] Auto-tuned thresholds for %s: %s", ev_type, updates)
                return res
            except Exception as exc:
                logger.warning("[PreferenceTuner] Failed updating thresholds.json: %s", exc)
        return None

    def _latest_pending(self, now: float, *, max_age_s: float) -> _PendingDelivery | None:
        candidates = [p for p in self._pending.values() if 0.0 <= (now - p.delivered_at) <= max_age_s]
        if not candidates:
            return None
        return max(candidates, key=lambda p: p.delivered_at)


__all__ = ["PreferenceAutoTuner"]
