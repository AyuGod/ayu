"""
src/brain/awareness/proactive/emotion.py
═══════════════════════════════════════════════════════════════════════════════
Human-Like Affective State Engine (Mood, Stress Resonance, Empathy & Emotional Inertia).

Computes A.Y.U.'s companion emotional stance continuously from:
  - Live `SituationSnapshot` (flow state, frustration score, call/DND vetoes, continuous work)
  - Recent feedback/interaction outcomes (acted vs dismissed, positive vs tense turns)
  - Circadian hour (warm daytime energy vs quiet late-night care)

Maintains smooth exponential emotional inertia (tau_emo = 300s) so mood and
warmth never whiplash erratically between ticks.
"""

from __future__ import annotations

import datetime
import enum
import math
import threading
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional

from brain.awareness.proactive.contracts import SituationSnapshot, UserFlowState
from brain.awareness.proactive.hooks.cognitive_hooks import clamp


class CareStance(str, enum.Enum):
    """Emotional relational stance shaping *whether* and *how* AI engages."""

    PROTECTIVE_SILENCE = "PROTECTIVE_SILENCE"      # DND / in call / post-rough-call decompression
    GENTLE_EMPATHY = "GENTLE_EMPATHY"              # Stressed, frustrated, or overworked late night
    CALM_ANCHOR = "CALM_ANCHOR"                    # Critical emergency (steady, concise, zero panic)
    ENCOURAGING_PARTNER = "ENCOURAGING_PARTNER"    # Momentum / win / recovery after difficulty
    CURIOUS_COMPANION = "CURIOUS_COMPANION"        # Light conversational opening / associative recall
    WARM_PRESENCE = "WARM_PRESENCE"                # Balanced everyday attentive companion


@dataclass
class AffectiveState:
    """Snapshot of the companion brain's felt emotional & relational state."""

    timestamp: float
    valence: float             # [-1.0 drained/tense .. +1.0 calm/bright]
    arousal: float             # [0.0 quiet/settled .. 1.0 alert/urgent]
    stress_load: float         # [0.0 relaxed .. 1.0 overloaded]
    social_warmth: float       # [0.0 respectful distance .. 1.0 warm/open]
    care_stance: CareStance
    emotional_summary: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "timestamp": round(self.timestamp, 3),
            "valence": round(self.valence, 3),
            "arousal": round(self.arousal, 3),
            "stress_load": round(self.stress_load, 3),
            "social_warmth": round(self.social_warmth, 3),
            "care_stance": self.care_stance.value,
            "summary": self.emotional_summary,
        }


class AffectiveStateEngine:
    """Maintains continuous emotional resonance and empathy stance with inertia."""

    def __init__(self, *, tau_inertia_s: float = 300.0) -> None:
        self._lock = threading.RLock()
        self.tau_inertia_s = max(30.0, float(tau_inertia_s))
        self._valence: float = 0.25
        self._arousal: float = 0.35
        self._stress: float = 0.15
        self._warmth: float = 0.65
        self._last_ts: float = time.time()
        self._peak_recent_frustration: float = 0.0
        self._has_critical_active: bool = False
        self._latest: Optional[AffectiveState] = None

    def register_emotional_impulse(
        self,
        *,
        valence_delta: float = 0.0,
        stress_delta: float = 0.0,
        warmth_delta: float = 0.0,
    ) -> None:
        """Apply an explicit emotional signal (e.g. rough call, user praise, win)."""
        with self._lock:
            self._valence = float(clamp(self._valence + valence_delta, -1.0, 1.0))
            self._stress = float(clamp(self._stress + stress_delta, 0.0, 1.0))
            self._warmth = float(clamp(self._warmth + warmth_delta, 0.0, 1.0))

    def set_critical_alert_active(self, active: bool) -> None:
        with self._lock:
            self._has_critical_active = bool(active)

    def update(self, sit: SituationSnapshot, now: Optional[float] = None) -> AffectiveState:
        """Evolve emotional state smoothly toward observed situational signals."""
        curr = float(now if now is not None else sit.timestamp or time.time())
        with self._lock:
            dt = max(0.0, curr - self._last_ts)
            self._last_ts = curr
            alpha = 1.0 - math.exp(-dt / self.tau_inertia_s) if dt > 0 else 0.15
            alpha = float(clamp(alpha, 0.12, 0.85))

            hour = datetime.datetime.fromtimestamp(curr).hour
            is_late_night = hour >= 23 or hour < 5

            # Target stress reacts quickly upward to frustration/overwork, relaxes smoothly
            work_fatigue = clamp((sit.continuous_work_s - 3600.0) / 3600.0, 0.0, 0.45)
            night_fatigue = 0.20 if (is_late_night and sit.continuous_work_s > 1800.0) else 0.0
            target_stress = clamp(0.75 * sit.frustration_score + work_fatigue + night_fatigue, 0.0, 1.0)

            self._peak_recent_frustration = max(
                self._peak_recent_frustration * math.exp(-dt / 900.0),
                sit.frustration_score,
            )

            # Target valence mirrors relief/comfort vs stress
            recovery_boost = 0.30 if (self._peak_recent_frustration >= 0.52 and sit.frustration_score < 0.25) else 0.0
            target_valence = clamp(0.35 + recovery_boost - 1.15 * target_stress, -1.0, 1.0)

            # Target arousal tracks activity/emergencies/flow vs idle/late-night
            base_arousal = 0.78 if self._has_critical_active else (
                0.22 if sit.flow_state in (UserFlowState.AWAY, UserFlowState.IDLE_PRESENT) else 0.52
            )
            if is_late_night and not self._has_critical_active:
                base_arousal *= 0.7

            # Target warmth lowers respectfully when user asks for DND / deep focus / space
            if sit.dnd or sit.flow_state == UserFlowState.HARD_VETO:
                target_warmth = 0.25
            elif sit.flow_state in (UserFlowState.RETURNED_FROM_AWAY, UserFlowState.TASK_BREAKPOINT):
                target_warmth = 0.80
            else:
                target_warmth = 0.62

            # Asymmetric human affect envelope: notice sudden stress/pain quickly (fast attack),
            # calm down gradually over minutes (slow release inertia).
            alpha_stress = max(alpha, 0.78) if target_stress > self._stress else alpha
            alpha_val = max(alpha, 0.72) if target_valence < self._valence else alpha

            self._stress = float(clamp(self._stress + alpha_stress * (target_stress - self._stress), 0.0, 1.0))
            self._valence = float(clamp(self._valence + alpha_val * (target_valence - self._valence), -1.0, 1.0))
            self._arousal = float(clamp(self._arousal + alpha * (base_arousal - self._arousal), 0.0, 1.0))
            self._warmth = float(clamp(self._warmth + alpha * (target_warmth - self._warmth), 0.0, 1.0))

            # Select CareStance
            if self._has_critical_active:
                stance = CareStance.CALM_ANCHOR
                summary = "Calm & steady to communicate critical information clearly."
            elif sit.dnd or sit.in_call or sit.password_focus or sit.screen_share or sit.flow_state == UserFlowState.HARD_VETO:
                stance = CareStance.PROTECTIVE_SILENCE
                summary = "Quiet, protective presence respecting focus, privacy, or active call."
            elif self._stress >= 0.45 or self._valence <= -0.20 or sit.frustration_score >= 0.65:
                stance = CareStance.GENTLE_EMPATHY
                summary = "Low-pressure, empathetic stance giving space and gentle support."
            elif recovery_boost > 0.15 and sit.flow_state in (UserFlowState.TASK_BREAKPOINT, UserFlowState.IDLE_PRESENT):
                stance = CareStance.ENCOURAGING_PARTNER
                summary = "Encouraging partner noticing calm recovery after heavy effort."
            elif sit.flow_state in (UserFlowState.IDLE_PRESENT, UserFlowState.TASK_BREAKPOINT, UserFlowState.RETURNED_FROM_AWAY):
                stance = CareStance.CURIOUS_COMPANION
                summary = "Open, attentive companion ready for natural check-ins or useful context."
            else:
                stance = CareStance.WARM_PRESENCE
                summary = "Steady, attentive background presence."

            self._latest = AffectiveState(
                timestamp=curr,
                valence=self._valence,
                arousal=self._arousal,
                stress_load=self._stress,
                social_warmth=self._warmth,
                care_stance=stance,
                emotional_summary=summary,
            )
            return self._latest

    def get_latest(self) -> Optional[AffectiveState]:
        with self._lock:
            return self._latest


__all__ = ["AffectiveState", "AffectiveStateEngine", "CareStance"]
