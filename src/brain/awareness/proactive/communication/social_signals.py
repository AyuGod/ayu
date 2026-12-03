"""
src/brain/awareness/proactive/communication/social_signals.py
═══════════════════════════════════════════════════════════════════════════════
Communication & Social POV Signal Producer.
Bridges MgcAdapter / CognitiveAdapter high-salience deliveries and detects natural
post-call transitions strictly via OS hardware probes (never broken call_assistant.py).
"""

from __future__ import annotations

import time
from typing import Any

from brain.awareness.proactive.contracts import (
    ModalityTier,
    ProactiveEvent,
    ProactivePOV,
    SituationSnapshot,
)


class CommunicationSocialSignals:
    """Converts call transitions and incoming social deliveries into `ProactiveEvent`s."""

    def __init__(self) -> None:
        self._was_in_call: bool = False
        self._call_started_ts: float = 0.0
        self._last_call_app: str = "call"
        self._pending_wrapup: tuple[float, float, str] | None = None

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

    def poll(self, sit: SituationSnapshot, now: float | None = None) -> list[ProactiveEvent]:
        """Detect OS-probe call start/end transitions for human-like post-call wrap-ups."""
        curr = time.time() if now is None else now
        events: list[ProactiveEvent] = []

        if sit.in_call and not self._was_in_call:
            self._call_started_ts = curr
            self._last_call_app = sit.screen.process_name or "meeting"
            self._pending_wrapup = None
        elif self._was_in_call and not sit.in_call:
            dur_s = max(0.0, curr - self._call_started_ts)
            if dur_s >= 60.0:
                # Hold wrap-up for 10s decompression so rough/stressed calls can be sensed before offering notes
                self._pending_wrapup = (curr, dur_s, self._last_call_app)

        if self._pending_wrapup is not None and not sit.in_call:
            ended_at, dur_s, call_app = self._pending_wrapup
            elapsed = max(0.0, curr - ended_at)
            if sit.frustration_score >= 0.45 or elapsed > 55.0:
                self._pending_wrapup = None
            elif elapsed >= 10.0:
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
