"""
src/brain/awareness/proactive/sensory/user_mood.py
═══════════════════════════════════════════════════════════════════════════════
Deep Multi-Signal User Mood & Frustration Engine (PAD 3D Model).

Replaces naive app-switching heuristics with real-world, explainable signals:
  1. Conversational text / voice transcript sentiment & fatigue cues
  2. Acoustic / vocal stress (RMS energy & agitated burst cadence when not in call)
  3. Sustained error-loop dwell time (ramps over 20s..180s on error/traceback/conflict)
  4. Tight A <-> B ping-pong oscillation (vs. normal multitasking)
  5. Privacy-safe rate-only input agitation (Backspace/Undo bursts; paused on sensitive)
  6. Late-night / prolonged continuous-work fatigue strain

Outputs live PAD (Pleasure, Arousal, Dominance), `frustration_score`, `mood_label`,
and `dominant_driver` with smooth exponential decay.
"""

from __future__ import annotations

import datetime
import re
import time
from collections import deque
from dataclasses import dataclass

from brain.awareness.proactive.contracts import ScreenContext
from brain.awareness.proactive.hooks.cognitive_hooks import clamp


@dataclass(frozen=True)
class UserMoodSnapshot:
    """Explainable real-time user mood & frustration snapshot."""

    pleasure: float          # [-1.0 .. +1.0]
    arousal: float           # [0.0 .. +1.0]
    dominance: float         # [-1.0 .. +1.0]
    frustration_score: float # [0.0 .. 1.0]
    mood_label: str          # calm | focused | upbeat | frustrated | stressed | exhausted
    dominant_driver: str     # none | error_loop | ping_pong | vocal_stress | input_agitation | negative_text | fatigue_strain
    breakdown: dict[str, float]


_NLI_H_WINDOW_ERROR = (
    "This application window title shows a software error, crash, exception, traceback, or build failure."
)
_NLI_H_WINDOW_NORMAL = (
    "This application window title is a normal document, code editor, browser tab, or workspace."
)

_FRUSTRATION_WORDS = {
    "wtf": 0.65,
    "broken": 0.45,
    "stuck": 0.45,
    "annoying": 0.45,
    "frustrated": 0.65,
    "hate": 0.50,
    "useless": 0.55,
    "stupid": 0.50,
    "ugh": 0.40,
    "damn": 0.40,
    "shit": 0.55,
    "fuck": 0.65,
    "not working": 0.50,
    "why isn't": 0.40,
    "keeps failing": 0.55,
    "angry": 0.60,
    "irritated": 0.55,
}

_EXHAUSTION_WORDS = {
    "tired": 0.50,
    "exhausted": 0.65,
    "sleepy": 0.55,
    "burnt out": 0.70,
    "burnout": 0.70,
    "drained": 0.60,
    "headache": 0.55,
    "no energy": 0.60,
    "so late": 0.40,
    "can't focus": 0.50,
}

_POSITIVE_WORDS = {
    "thanks": 0.30,
    "awesome": 0.45,
    "nice": 0.30,
    "fixed": 0.45,
    "worked": 0.45,
    "works": 0.35,
    "great": 0.40,
    "love": 0.45,
    "happy": 0.50,
    "relief": 0.45,
    "sorted": 0.40,
    "done": 0.30,
}


class UserMoodEngine:
    """Multi-signal PAD user mood & frustration estimator with exponential decay."""

    def __init__(self, *, half_life_s: float = 600.0) -> None:
        self.half_life_s = max(60.0, float(half_life_s))
        self._last_ts: float = time.time()

        # Decaying impulse states
        self._text_valence: float = 0.0       # [-1, +1]
        self._text_fatigue: float = 0.0       # [0, 1]
        self._vocal_stress: float = 0.0       # [0, 1]
        self._input_agitation: float = 0.0    # [0, 1]
        self._explicit_valence: float = 0.0   # [-1, +1]

        # Window history for ping-pong & error dwell
        self._recent_procs: deque[tuple[float, str]] = deque(maxlen=24)
        self._error_started_ts: float | None = None
        self._latest: UserMoodSnapshot | None = None

    def _decay_impulses(self, now: float) -> None:
        dt = max(0.0, now - self._last_ts)
        self._last_ts = now
        if dt <= 0.0:
            return
        decay = 0.5 ** (dt / self.half_life_s)
        fast_decay = 0.5 ** (dt / 120.0)  # agitation/vocal bursts settle faster (2 min)
        self._text_valence *= decay
        self._text_fatigue *= decay
        self._explicit_valence *= decay
        self._vocal_stress *= fast_decay
        self._input_agitation *= fast_decay

    def ingest_user_text(self, text: str, *, now: float | None = None) -> None:
        """Analyze user chat or voice transcript text for frustration, fatigue, or relief."""
        curr = float(time.time() if now is None else now)
        self._decay_impulses(curr)
        low = str(text or "").lower().strip()
        if not low:
            return

        neg_score = 0.0
        for phrase, weight in _FRUSTRATION_WORDS.items():
            if re.search(rf"\b{re.escape(phrase)}\b", low):
                neg_score = max(neg_score, weight)

        fatigue_score = 0.0
        for phrase, weight in _EXHAUSTION_WORDS.items():
            if re.search(rf"\b{re.escape(phrase)}\b", low):
                fatigue_score = max(fatigue_score, weight)

        pos_score = 0.0
        for phrase, weight in _POSITIVE_WORDS.items():
            if re.search(rf"\b{re.escape(phrase)}\b", low):
                pos_score = max(pos_score, weight)

        # Punctuation / caps intensity boost (e.g. "WHY IS THIS BROKEN!!!")
        exclam = low.count("!") + low.count("?")
        if exclam >= 2 and neg_score > 0:
            neg_score = min(1.0, neg_score + 0.15)

        if neg_score > 0:
            self._text_valence = float(clamp(self._text_valence - neg_score, -1.0, 1.0))
        if pos_score > 0:
            self._text_valence = float(clamp(self._text_valence + pos_score, -1.0, 1.0))
        if fatigue_score > 0:
            self._text_fatigue = float(clamp(max(self._text_fatigue, fatigue_score), 0.0, 1.0))

    def ingest_voice_telemetry(
        self,
        *,
        vad_prob: float = 0.0,
        rms_energy: float | None = None,
        speech_burst_rate: float | None = None,
        in_call: bool = False,
        explicit_valence: float | None = None,
        now: float | None = None,
    ) -> None:
        """Update acoustic/vocal stress (ignored during active human calls)."""
        curr = float(time.time() if now is None else now)
        self._decay_impulses(curr)

        if explicit_valence is not None:
            self._explicit_valence = float(clamp(explicit_valence, -1.0, 1.0))

        if in_call:
            return

        stress = 0.0
        if vad_prob >= 0.35:
            if rms_energy is not None and rms_energy > 0.12:
                stress += clamp((rms_energy - 0.12) / 0.25, 0.0, 0.55)
            if speech_burst_rate is not None and speech_burst_rate > 0.55:
                stress += clamp((speech_burst_rate - 0.55) / 0.45, 0.0, 0.45)
        if stress > 0.0:
            self._vocal_stress = float(clamp(max(self._vocal_stress, stress), 0.0, 1.0))

    def ingest_input_agitation(
        self,
        intensity: float,
        *,
        is_sensitive: bool = False,
        now: float | None = None,
    ) -> None:
        """
        Privacy-safe, rate-only input agitation (Backspace/Ctrl+Z burst cadence).
        Never accepts key content and ignores sensitive/password contexts.
        """
        if is_sensitive:
            return
        curr = float(time.time() if now is None else now)
        self._decay_impulses(curr)
        val = float(clamp(intensity, 0.0, 1.0))
        self._input_agitation = float(clamp(max(self._input_agitation, val), 0.0, 1.0))

    def record_window(self, process_name: str, now: float | None = None) -> None:
        curr = float(time.time() if now is None else now)
        norm = (process_name or "").lower().strip()
        if not norm:
            return
        if not self._recent_procs or self._recent_procs[-1][1] != norm:
            self._recent_procs.append((curr, norm))

    def _compute_ping_pong(self, now: float) -> float:
        """Detect tight A <-> B oscillation in the last 45s (distinct from normal multitasking)."""
        recent = [proc for ts, proc in self._recent_procs if (now - ts) <= 45.0]
        if len(recent) < 4:
            return 0.0
        # Count A -> B -> A -> B alternations between exactly 2 dominant processes
        alternations = 0
        for i in range(2, len(recent)):
            if recent[i] == recent[i - 2] and recent[i] != recent[i - 1]:
                alternations += 1
        if alternations < 2:
            return 0.0
        return float(clamp((alternations - 1) / 4.0, 0.0, 1.0))

    def _compute_error_dwell(self, now: float, screen: ScreenContext) -> float:
        title = (screen.window_title or "").strip()
        has_error = False
        if title and not screen.is_sensitive:
            try:
                from brain.cognitive.memory.nli_classifier import get_nli_classifier

                nli = get_nli_classifier()
                if nli is not None:
                    p_err, p_ok = nli.score_hypotheses(title, [_NLI_H_WINDOW_ERROR, _NLI_H_WINDOW_NORMAL])
                    has_error = p_err >= 0.035 and p_err > p_ok * 1.5
            except Exception:
                has_error = False
        if has_error:
            if self._error_started_ts is None:
                self._error_started_ts = now
            dwell_s = max(0.0, now - self._error_started_ts)
            # Ramp smoothly from 0.15 at 0s -> 1.0 at 180s sustained error dwell
            return float(clamp(0.15 + (dwell_s / 180.0) * 0.85, 0.0, 1.0))
        self._error_started_ts = None
        return 0.0

    def evaluate(
        self,
        now: float,
        *,
        switches_60s: int,
        screen: ScreenContext,
        continuous_work_s: float,
        in_call: bool = False,
    ) -> UserMoodSnapshot:
        """Compute full PAD mood snapshot + explainable frustration score."""
        self._decay_impulses(now)
        if screen.process_name:
            self.record_window(screen.process_name, now=now)

        error_dwell = self._compute_error_dwell(now, screen)
        ping_pong = self._compute_ping_pong(now)
        # Rapid context-thrashing (7+ switches/min) — normal 4-5 switches/min stays 0
        raw_thrash = float(clamp((switches_60s - 5) / 8.0, 0.0, 0.55))

        neg_text = float(clamp(-min(0.0, self._text_valence + self._explicit_valence), 0.0, 1.0))
        pos_text = float(clamp(max(0.0, self._text_valence + self._explicit_valence), 0.0, 1.0))
        vocal = 0.0 if in_call else self._vocal_stress
        agitation = 0.0 if screen.is_sensitive else self._input_agitation

        hour = datetime.datetime.fromtimestamp(now).hour
        is_late = hour >= 23 or hour < 5
        work_strain = float(clamp((continuous_work_s - 3600.0) / 5400.0, 0.0, 0.50))
        night_strain = 0.25 if (is_late and continuous_work_s > 1800.0) else 0.0
        fatigue_strain = float(clamp(max(self._text_fatigue, work_strain + night_strain), 0.0, 1.0))

        # Synergy: active error + rapid app switching indicates an acute stuck loop
        error_boost = 0.35 if (error_dwell > 0.0 and switches_60s >= 6) else 0.0

        # Weighted contributions (backed by .config/config/ai/weights.json)
        def _fw(key: str, default: float) -> float:
            try:
                from core.weights import get_weight

                return get_weight("frustration_signals", key, default)
            except Exception:
                return default

        contrib: dict[str, float] = {
            "error_loop": round(min(0.55, _fw("error_loop", 0.35) * error_dwell + error_boost), 3),
            "ping_pong": round(max(_fw("ping_pong", 0.25) * ping_pong, 0.55 * raw_thrash), 3),
            "vocal_stress": round(_fw("vocal_stress", 0.30) * vocal, 3),
            "input_agitation": round(_fw("input_agitation", 0.25) * agitation, 3),
            "negative_text": round(_fw("negative_text", 0.45) * neg_text, 3),
            "fatigue_strain": round(_fw("fatigue_strain", 0.20) * fatigue_strain, 3),
        }

        raw_frustration = sum(contrib.values()) - 0.25 * pos_text
        frustration = float(clamp(raw_frustration, 0.0, 1.0))

        # Determine dominant driver
        top_driver, top_val = max(contrib.items(), key=lambda kv: kv[1])
        dominant_driver = top_driver if top_val >= 0.12 else "none"

        # Compute 3D PAD (Pleasure, Arousal, Dominance)
        pleasure = float(clamp(0.25 + 0.55 * pos_text - 0.85 * frustration - 0.35 * fatigue_strain, -1.0, 1.0))
        arousal = float(
            clamp(
                0.28 + 0.45 * vocal + 0.35 * agitation + 0.30 * error_dwell + 0.20 * neg_text - 0.25 * fatigue_strain,
                0.0,
                1.0,
            )
        )
        dominance = float(clamp(0.60 + 0.25 * pos_text - 0.65 * error_dwell - 0.45 * fatigue_strain - 0.35 * ping_pong, -1.0, 1.0))

        if fatigue_strain >= 0.55 and arousal < 0.45:
            mood_label = "exhausted"
        elif frustration >= 0.60:
            mood_label = "frustrated"
        elif frustration >= 0.38 or (pleasure < -0.15 and arousal >= 0.50):
            mood_label = "stressed"
        elif pleasure >= 0.40:
            mood_label = "upbeat"
        elif continuous_work_s >= 600.0 and frustration < 0.25:
            mood_label = "focused"
        else:
            mood_label = "calm"

        snap = UserMoodSnapshot(
            pleasure=round(pleasure, 3),
            arousal=round(arousal, 3),
            dominance=round(dominance, 3),
            frustration_score=round(frustration, 3),
            mood_label=mood_label,
            dominant_driver=dominant_driver,
            breakdown=contrib,
        )
        self._latest = snap
        return snap

    def get_latest(self) -> UserMoodSnapshot | None:
        return self._latest


__all__ = ["UserMoodEngine", "UserMoodSnapshot"]

