"""
src/brain/awareness/proactive/communication/social_signals.py
═══════════════════════════════════════════════════════════════════════════════
Communication & Social POV Signal Producer.
Bridges MgcAdapter / CognitiveAdapter high-salience deliveries and detects natural
post-call transitions strictly via OS hardware probes (never broken call_assistant.py).
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from brain.awareness.proactive.contracts import (
    ModalityTier,
    ProactiveEvent,
    ProactivePOV,
    SituationSnapshot,
    UserFlowState,
    resolve_max_tier,
)


def _default_informative_log_path() -> Path:
    try:
        from core.config import INFORMATIVE_DETECTOR_LOG
        return Path(INFORMATIVE_DETECTOR_LOG)
    except Exception:
        return Path(__file__).resolve().parents[5] / ".logs" / ".ayu" / "logs" / "informative_detector.jsonl"


def _format_spoken_sender(raw_sender: str) -> str:
    """Return a speakable name/handle across platforms, or 'someone' for raw numeric IDs."""
    s = str(raw_sender or "").strip()
    if s.startswith("unverified:"):
        s = s[len("unverified:") :].strip()
    if "<" in s:
        s = s.split("<", 1)[0].strip()
    if "@" in s:
        local, domain = s.split("@", 1)
        if domain.endswith(("lid", "whatsapp.net", "g.us")) or not any(ch.isalpha() for ch in local):
            s = local.strip()
    s = s.strip("\"' ")
    if any(ch.isalpha() for ch in s):
        return s
    return "someone"


class CommunicationSocialSignals:
    """
    Converts call transitions, incoming social deliveries, and `informative_detector.jsonl`
    events into `ProactiveEvent`s. Holds informative voice alerts while the user is away
    from the PC and speaks them once keyboard/mouse activity is detected (`sit.idle_s < 15s`).
    """

    def __init__(
        self,
        *,
        informative_log_path: Path | None = None,
        active_pc_idle_threshold_s: float | None = None,
        start_from_end: bool = True,
        phone_bridge: Any | None = None,
    ) -> None:
        self._was_in_call: bool = False
        self._call_started_ts: float = 0.0
        self._last_call_app: str = "call"
        self._pending_wrapup: tuple[float, float, str] | None = None
        self._phone_bridge: Any | None = phone_bridge

        self.informative_log_path = (
            Path(informative_log_path) if informative_log_path is not None else _default_informative_log_path()
        )
        if active_pc_idle_threshold_s is None:
            try:
                from core.thresholds import get_threshold

                active_pc_idle_threshold_s = float(get_threshold("proactive_social", "active_pc_idle_threshold_s", 15.0))
            except Exception:
                active_pc_idle_threshold_s = 15.0
        self.active_pc_idle_threshold_s = float(active_pc_idle_threshold_s)
        self._log_offset: int = 0
        if start_from_end and self.informative_log_path.is_file():
            try:
                self._log_offset = self.informative_log_path.stat().st_size
            except Exception:
                self._log_offset = 0
        self._pending_informative: list[dict[str, Any]] = []
        self._seen_informative_keys: set[str] = set()

    def from_cognitive_delivery(self, payload: dict[str, Any]) -> ProactiveEvent | None:
        """Convert an outbound CognitiveAdapter delivery dict into a ProactiveEvent."""
        preview = str(payload.get("summary") or payload.get("preview") or "").strip()
        if not preview:
            return None
        sender = str(payload.get("sender") or "Contact").strip()
        ch = str(payload.get("channel") or "HUD_NOTICE")
        lane = str(payload.get("lane") or "ROUTINE")
        platform = str(payload.get("platform") or "chat")
        category = str(payload.get("category") or "").strip().upper()
        is_crit = ch == "CRITICAL_ALERT" or lane == "CRITICAL"

        title = f"[{category}] Message from {sender} ({platform})" if category else f"Message from {sender} ({platform})"
        return ProactiveEvent(
            pov=ProactivePOV.COMMUNICATION,
            event_type="URGENT_SOCIAL_INGRESS" if is_crit else "SOCIAL_MESSAGE_DELIVERY",
            title=title,
            message=preview[:260],
            severity=0.92 if is_crit else (0.72 if ch == "VOICE_INTERRUPT" else 0.48),
            urgency=0.90 if is_crit else 0.68,
            confidence=0.90,
            dedup_key=f"comm:{platform}:{sender}:{payload.get('pid') or preview[:32]}".lower(),
            topic=f"msg:{sender}".lower(),
            ttl_s=1800.0,
            requires_breakpoint=not is_crit,
            min_tier=ModalityTier.HUD_WHISPER,
            max_tier=ModalityTier.URGENT_VOICE_INTERRUPT if is_crit else ModalityTier.SOFT_VOICE_NUDGE,
            metadata=dict(payload),
        )

    def _ingest_new_informative_logs(self, curr: float) -> None:
        """Incrementally tail `.logs/.ayu/logs/informative_detector.jsonl` for `is_informative=True`."""
        if not self.informative_log_path.is_file():
            return
        try:
            size = self.informative_log_path.stat().st_size
            if size < self._log_offset:
                self._log_offset = 0  # log rotated
            if size == self._log_offset:
                return
            with open(self.informative_log_path, encoding="utf-8") as fh:
                fh.seek(self._log_offset)
                chunk = fh.read()
                self._log_offset = fh.tell()
        except Exception:
            return

        for line in chunk.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except Exception:
                continue
            if not isinstance(rec, dict) or not rec.get("is_informative"):
                continue
            ts_val = float(rec.get("ts") or curr)
            if (curr - ts_val) > 1800.0:
                continue  # skip stale entries > 30 min old
            summary = str(rec.get("summary") or rec.get("preview") or "").strip()
            if not summary:
                continue
            chash = str(rec.get("content_hash") or "").strip()
            dedup = f"{rec.get('category', 'INFO')}:{chash or summary[:80]}".lower()
            if dedup in self._seen_informative_keys:
                continue
            self._seen_informative_keys.add(dedup)
            if len(self._seen_informative_keys) > 200:
                self._seen_informative_keys.clear()
            self._pending_informative.append(rec)
            if len(self._pending_informative) > 20:
                self._pending_informative = self._pending_informative[-20:]

    def bind_phone_bridge(self, phone_bridge: Any) -> None:
        self._phone_bridge = phone_bridge

    def _is_user_active_on_pc(self, sit: SituationSnapshot) -> bool:
        """True when keyboard/mouse input was recently detected and user is not away/deep-flow/in-call/DND."""
        if sit.flow_state in (UserFlowState.AWAY, UserFlowState.DEEP_FLOW) or sit.veto_class == "ABSOLUTE":
            return False
        if sit.in_call or sit.screen_share or sit.dnd or sit.password_focus or sit.ai_speaking:
            return False
        return float(sit.idle_s) < self.active_pc_idle_threshold_s

    def poll(self, sit: SituationSnapshot, now: float | None = None) -> list[ProactiveEvent]:
        """Detect OS-probe call transitions and speak held informative messages when user is active on PC."""
        curr = time.time() if now is None else now
        events: list[ProactiveEvent] = []

        self._ingest_new_informative_logs(curr)
        # Expire stale pending alerts (> 30 min)
        self._pending_informative = [
            rec for rec in self._pending_informative if (curr - float(rec.get("ts") or curr)) <= 1800.0
        ]
        if self._pending_informative and self._is_user_active_on_pc(sit):
            ready = self._pending_informative[:]
            self._pending_informative.clear()
            for rec in ready:
                cat = str(rec.get("category") or "INFO").upper()
                summary = str(rec.get("summary") or rec.get("preview") or "").strip()
                companion_note = str(rec.get("companion_note") or "").strip()
                spoken_sender = _format_spoken_sender(str(rec.get("sender") or ""))
                urgency = float(rec["urgency"]) if rec.get("urgency") is not None else 0.7
                try:
                    from core.thresholds import get_threshold

                    bypass_tom_th = float(get_threshold("proactive_social", "urgent_bypass_tom_threshold", 0.90))
                    crit_th = float(get_threshold("proactive_social", "critical_urgency_threshold", 0.85))
                except Exception:
                    bypass_tom_th, crit_th = 0.90, 0.85
                if urgency < bypass_tom_th:
                    try:
                        from brain.cognitive.memory.tom import is_user_viewing_platform

                        scr = getattr(sit, "screen", None)
                        if is_user_viewing_platform(
                            str(rec.get("platform") or ""),
                            pc_window_title=str(getattr(scr, "window_title", "") or ""),
                            pc_process_name=str(getattr(scr, "process_name", "") or ""),
                            phone_bridge=self._phone_bridge,
                            sender=spoken_sender,
                            since_ts=float(rec.get("ts") or 0.0),
                            now=curr,
                        ):
                            continue
                    except Exception:
                        pass
                is_crit = urgency >= crit_th
                is_group = bool(rec.get("is_group", False))
                is_directed = bool(rec.get("mentioned", False) or rec.get("directed", not is_group))
                is_generic_group = is_group and not is_directed
                low_info = cat == "INFO" and urgency < 0.55
                clamped_urg = max(0.10, min(0.95, urgency))

                if low_info:
                    min_tier = ModalityTier.ORB_AURA_PULSE
                    max_tier = resolve_max_tier("speak_routine_notifications", ModalityTier.HUD_WHISPER)
                    sev = min(0.50, clamped_urg)
                elif is_generic_group and not is_crit:
                    min_tier = ModalityTier.HUD_WHISPER
                    max_tier = resolve_max_tier("speak_routine_notifications", ModalityTier.HUD_WHISPER)
                    sev = min(0.55, clamped_urg)
                else:
                    min_tier = ModalityTier.HUD_WHISPER if urgency < 0.80 else ModalityTier.SOFT_VOICE_NUDGE
                    max_tier = ModalityTier.URGENT_VOICE_INTERRUPT if is_crit else ModalityTier.SOFT_VOICE_NUDGE
                    sev = clamped_urg

                msg_body = f"{summary} — {companion_note}" if companion_note else summary
                chash = str(rec.get("content_hash") or "").strip()
                events.append(
                    ProactiveEvent(
                        pov=ProactivePOV.COMMUNICATION,
                        event_type="INFORMATIVE_MESSAGE_VOICE",
                        title=f"Message from {spoken_sender}",
                        message=msg_body[:260],
                        severity=sev,
                        urgency=clamped_urg,
                        confidence=float(rec.get("confidence") or 0.85),
                        dedup_key=f"comm:inf:{cat}:{chash or summary[:40]}".lower(),
                        topic=f"informative:{cat}".lower(),
                        ttl_s=900.0,
                        requires_breakpoint=urgency < 0.80,
                        min_tier=min_tier,
                        max_tier=max_tier,
                        metadata={**rec, "spoken_sender": spoken_sender, "companion_note": companion_note},
                        created_at=curr,
                    )
                )

        try:
            from core.thresholds import get_threshold

            wrapup_min_dur = float(get_threshold("proactive_social", "post_call_wrapup_min_duration_s", 60.0))
            wrapup_delay = float(get_threshold("proactive_social", "post_call_wrapup_delay_s", 10.0))
            wrapup_frust_abort = float(get_threshold("proactive_social", "post_call_wrapup_frustration_abort", 0.45))
        except Exception:
            wrapup_min_dur, wrapup_delay, wrapup_frust_abort = 60.0, 10.0, 0.45

        if sit.in_call and not self._was_in_call:
            self._call_started_ts = curr
            self._last_call_app = sit.screen.process_name or "meeting"
            self._pending_wrapup = None
        elif self._was_in_call and not sit.in_call:
            dur_s = max(0.0, curr - self._call_started_ts)
            if dur_s >= wrapup_min_dur:
                # Hold wrap-up for decompression so rough/stressed calls can be sensed before offering notes
                self._pending_wrapup = (curr, dur_s, self._last_call_app)

        if self._pending_wrapup is not None and not sit.in_call:
            ended_at, dur_s, call_app = self._pending_wrapup
            elapsed = max(0.0, curr - ended_at)
            if sit.frustration_score >= wrapup_frust_abort or elapsed > 55.0:
                self._pending_wrapup = None
            elif elapsed >= wrapup_delay:
                mins = max(1, int(round(dur_s / 60.0)))
                events.append(
                    ProactiveEvent(
                        pov=ProactivePOV.COMMUNICATION,
                        event_type="POST_CALL_WRAPUP",
                        title=f"Finished {mins}-minute call",
                        message=(
                            f"Notice your {mins}-minute call on {call_app} just wrapped up — "
                            "let me know if you want to save any notes or follow-ups."
                        ),
                        severity=0.55,
                        urgency=0.60,
                        confidence=0.88,
                        dedup_key=f"comm:post_call:{int(self._call_started_ts)}",
                        ttl_s=180.0,
                        requires_breakpoint=True,
                        min_tier=ModalityTier.HUD_WHISPER,
                        max_tier=ModalityTier.SOFT_VOICE_NUDGE,
                        metadata={"duration_s": round(dur_s, 1), "app": call_app},
                        created_at=curr,
                    )
                )
                self._pending_wrapup = None

        self._was_in_call = bool(sit.in_call)
        return events


__all__ = ["CommunicationSocialSignals"]
