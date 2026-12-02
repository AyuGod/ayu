r"""
Model Lip-Synchronization Engine for 3D Face Avatar.
Ported directly from Z:\Experiments\Mark-LVI (core/avatar.py, core/viseme.py, main.py, ui.py).

Maps audio spectral metrics and phonetic visemes to the 8 morph targets of model.glb:
  - jawOpen: jaw rotation/opening (0.0..1.0)
  - viseme_aa: open vowel /a/ (0.0..1.0)
  - viseme_I: spread vowel /i/, /e/ (0.0..1.0)
  - viseme_O: rounded vowel /o/, /u/ (0.0..1.0)
  - browLift: brow raise driven by expression and syllable emphasis (0.0..1.0)
  - eyeBlink / eyeBlinkLeft / eyeBlinkRight: autonomous and expressive blinking (0.0..1.0)

Includes asymmetric exponential time constants, dynamic speech peak tracking,
mid-word stop consonant closure detection, and frame-rate independent sub-stepping.
"""

from __future__ import annotations

import math
import random
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from face.lypsyn.viseme import (
    VISEMES,
    VisemeStream,
    calculate_pcm_loudness,
    convert_text_to_visemes,
    extract_spectral_formant_visemes,
)

# ── Asymmetric Exponential Time Constants (from Mark-LVI avatar.py) ───────────
_TAU_OPEN = 0.040     # Smooth conversational jaw depression (~40 ms)
_TAU_SHUT = 0.025     # Crisp closure on consonants (~25 ms) without flutter flapping
_TAU_REST = 0.070     # Natural relaxation back to rest (~70 ms)
_TAU_SHAPE = 0.035    # Smooth viseme openness (~35 ms)
_TAU_WIDE = 0.050     # Smooth lip corner spread/rounding (~50 ms)

# Energy and closure ratio thresholds
_MIC_FLOOR = 0.14
_CLOSE_FRAC = 0.10    # -20 dB threshold: drop in level for stop consonants


def _rate(dt: float, tau: float) -> float:
    """Frame-rate independent lerp factor for an exponential approach."""
    if tau <= 0.0:
        return 1.0
    return 1.0 - math.exp(-dt / tau)


class ModelLipSync:
    """Complete 3D Model Lip-Synchronization controller based on Mark-LVI.

    Translates real-time audio PCM streams, viseme schedules, or live transcript text
    into morph target weights for model.glb and head kinematic offsets.
    """

    TARGET_NAMES = [
        "eyeBlinkLeft",
        "eyeBlinkRight",
        "eyeBlink",
        "jawOpen",
        "viseme_aa",
        "viseme_O",
        "viseme_I",
        "browLift",
    ]

    # Full canonical 57 MediaPipe FACS & phonetic blendshapes
    BLENDSHAPE_57_NAMES = [
        "jawOpen", "jawForward", "jawLeft", "jawRight", "mouthClose", "mouthFunnel",
        "mouthPucker", "mouthLeft", "mouthRight", "mouthSmileLeft", "mouthSmileRight",
        "mouthFrownLeft", "mouthFrownRight", "mouthDimpleLeft", "mouthDimpleRight",
        "mouthStretchLeft", "mouthStretchRight", "mouthRollLower", "mouthRollUpper",
        "mouthShrugLower", "mouthShrugUpper", "mouthPressLeft", "mouthPressRight",
        "mouthLowerDownLeft", "mouthLowerDownRight", "mouthUpperUpLeft", "mouthUpperUpRight",
        "cheekPuff", "cheekSquintLeft", "cheekSquintRight", "noseSneerLeft", "noseSneerRight",
        "viseme_sil", "viseme_PP", "viseme_FF", "viseme_TH", "viseme_DD", "viseme_kk",
        "viseme_CH", "viseme_SS", "viseme_nn", "viseme_RR", "viseme_aa", "viseme_I",
        "viseme_O", "viseme_E", "viseme_U", "viseme_ae", "viseme_ah", "viseme_ao",
        "viseme_er", "viseme_ey", "viseme_aw", "viseme_ay", "viseme_oy", "viseme_ih",
        "viseme_uh"
    ]

    def __init__(self) -> None:
        # Multimodal viseme queue
        self._viseme_stream = VisemeStream()

        # Dynamic schedule tracking (from Mark-LVI ui.py)
        self._visemes: Optional[Tuple[List[Tuple[float, float, float]], float, float]] = None
        self._vis_i: Optional[int] = None

        # Jaw & viseme state variables
        self._mouth: float = 0.0          # Smoothed jaw opening (0.0..1.0)
        self._v_open: float = 1.0         # Smoothed viseme openness target (0.0..1.0)
        self._v_wide: float = 0.0         # Raw viseme width (-1.0 round .. +1.0 spread)
        self._wide: float = 0.0           # Smoothed lip width
        self._drive: float = 0.0          # Current closure drive power
        self._v_peak: float = 0.18        # Dynamic running loud level estimate
        self._cur_phoneme: str = "REST"   # Active phonetic viseme code
        self._closure: float = 0.0        # Bilabial / stop consonant closure weight

        # Audio level smoothing
        self._live_amp: float = 0.0
        self._amp_disp: float = 0.0
        self._amp_slow: float = 0.0

        # Blinking kinematics
        self._blink: float = 0.0          # 0 = open, 1 = shut
        self._blink_at: float = 2.5

        # Brow & expression kinematics
        self._brow: float = 0.0           # Smoothed brow lift
        self._brow_bias: float = 0.0
        self._expr: float = 0.0
        self._expr_tgt: float = 0.0
        self._expr_at: float = 0.0
        self._emph: float = 0.0           # Syllable nod emphasis

        # Head sway & gaze kinematics
        self._t: float = 0.0
        self._step_t: float = time.time()
        self._sway: float = 0.0
        self._yaw: float = 0.0
        self._pitch: float = 0.0
        self._gaze: List[float] = [0.0, 0.0]

        # Speech state
        self._speaking: bool = False
        self._speech_blend: float = 0.0   # 0.0 = green eye, 1.0 = red eye

    def reset(self) -> None:
        """Resets all mouth, schedule and viseme states to rest."""
        self._viseme_stream.reset_viseme_queue()
        self._visemes = None
        self._vis_i = None
        self._mouth = 0.0
        self._v_open = 1.0
        self._v_wide = 0.0
        self._wide = 0.0
        self._drive = 0.0
        self._v_peak = 0.18
        self._live_amp = 0.0
        self._amp_disp = 0.0
        self._blink = 0.0
        self._emph = 0.0
        self._cur_phoneme = "REST"
        self._closure = 0.0
        self._speaking = False
        self._speech_blend = 0.0

    def feed_text(self, text: str) -> None:
        """Feeds upcoming assistant transcript words into the viseme queue."""
        self._viseme_stream.enqueue_text_visemes(text)

    def push_visemes(self, frames: Sequence[Tuple[float, float, float]], hop: float, at: float) -> None:
        """Thread-safe: Hand over a schedule of (level, openness, width) frames.
        Appends consecutive batches into one continuous timeline to avoid chunk boundary gaps.
        """
        try:
            if not frames:
                return
            hop = max(1e-3, float(hop))
            at = float(at)
            new_frames = list(frames)
            cur = self._visemes
            if cur is not None:
                old, t0, ohop = cur
                if abs(ohop - hop) < 1e-6:
                    i = int(round((at - t0) / hop))
                    if 0 <= i <= len(old) + 1:
                        merged = old[:i] + new_frames
                        played = int((time.time() - t0) / hop) - 2
                        if played > 60:
                            merged = merged[played:]
                            t0 += played * hop
                            if self._vis_i is not None:
                                self._vis_i = max(0, self._vis_i - played)
                        self._visemes = (merged, t0, hop)
                        return
            self._visemes = (new_frames, at, hop)
            self._vis_i = None
        except Exception:
            pass

    def set_audio_level(self, level: float) -> None:
        """Updates live peak display audio level."""
        lv = max(0.0, min(1.0, float(level)))
        if lv > self._live_amp:
            self._live_amp = lv

    def process_pcm_chunk(self, pcm_data: Any, sample_rate: int = 24000,
                          at: Optional[float] = None) -> List[Tuple[float, float, float]]:
        """Processes a raw PCM audio chunk: extracts spectral formants, blends with text queue,
        and posts to the continuous playback timeline.
        """
        spectral_frames = extract_spectral_formant_visemes(pcm_data, sample_rate)
        if not spectral_frames:
            return []
        hop = 480.0 / float(sample_rate)
        blended_frames = self._viseme_stream.generate_blended_frames(spectral_frames, hop)
        target_at = at if at is not None else time.time()
        self.push_visemes(blended_frames, hop, target_at)
        return blended_frames

    def _mouth_step(self, dt: float, amp: float, live: bool,
                    v_open: Optional[float], v_level: Optional[float]) -> None:
        """One increment of the jaw and closure calculation (Mark-LVI core/avatar.py)."""
        if v_open is None:
            shape = 1.0
        else:
            self._v_open += (v_open - self._v_open) * _rate(dt, _TAU_SHAPE)
            shape = self._v_open

        # If live vocal energy is active, ensure jaw shape doesn't falsely clamp to zero
        eff_lvl = v_level if v_level is not None else amp
        if live and eff_lvl > 0.10:
            shape = max(shape, 0.20 * min(1.0, eff_lvl * 1.5))

        if v_level is None:
            gated = max(0.0, (amp - _MIC_FLOOR) / (1.0 - _MIC_FLOOR))
            drive = (gated ** 0.6) * (shape ** 0.75)
        else:
            self._v_peak = max(v_level, self._v_peak - dt * 0.55)
            ref = max(0.18, self._v_peak)
            q = (v_level - _CLOSE_FRAC * ref) / (ref * (1.0 - _CLOSE_FRAC))
            drive = (max(0.0, min(1.0, q)) ** 0.85) * (shape ** 0.75)

        self._drive = drive
        target = min(1.0, drive) if live else 0.0

        if target > self._mouth:
            tau = _TAU_OPEN
        elif live:
            tau = _TAU_SHUT      # Mid-word stop consonant closure
        else:
            tau = _TAU_REST      # Returning to rest
        self._mouth += (target - self._mouth) * _rate(dt, tau)
        if self._mouth < 0.002:
            self._mouth = 0.0

    def step(self, dt: Optional[float] = None, amp: Optional[float] = None,
             speaking: Optional[bool] = None, muted: bool = False,
             state: str = "", v_open: Optional[float] = None,
             v_wide: float = 0.0, v_level: Optional[float] = None,
             now: Optional[float] = None) -> Dict[str, float]:
        """Advances the model lipsync animation by dt seconds and returns the 8 morph target weights."""
        current_time = float(now) if now is not None else time.time()
        if dt is None:
            dt = max(0.001, min(0.10, current_time - self._step_t))
        else:
            dt = max(0.001, min(0.10, float(dt)))
        self._step_t = current_time
        self._t += dt
        t = self._t

        sched = self._visemes
        # Check if schedule is currently active with frames left to play
        has_active_schedule = False
        if sched is not None:
            frames, t0, hop = sched
            i = int((current_time - t0) / hop)
            if 0 <= i < len(frames):
                has_active_schedule = True

        if speaking is not None:
            self._speaking = bool(speaking) or has_active_schedule
        elif has_active_schedule:
            self._speaking = True

        live = self._speaking and not muted

        # Speech blend for cyber eye transitions (Green -> Red when speaking)
        blend_rate = _rate(dt, 0.15)
        self._speech_blend += ((1.0 if live else 0.0) - self._speech_blend) * blend_rate

        # ── Schedule Playback & Sub-Stepping (Mark-LVI ui.py) ─────────────────
        v_seq: Optional[List[Any]] = None
        if sched is not None:
            frames, t0, hop = sched
            i = int((current_time - t0) / hop)
            if 0 <= i < len(frames):
                j = self._vis_i if self._vis_i is not None else i
                v_seq = frames[max(0, j):i + 1]
                self._vis_i = max(j, i + 1)
                cur_f = frames[i]
                v_level = float(cur_f[0])
                v_open = float(cur_f[1])
                v_wide = float(cur_f[2])
                if len(cur_f) > 3:
                    self._cur_phoneme = str(cur_f[3])
                elif self._viseme_stream and hasattr(self._viseme_stream, "_cur"):
                    self._cur_phoneme = str(self._viseme_stream._cur[0])
                if v_seq:
                    peak = max(float(f[0]) for f in v_seq)
                    if peak > self._live_amp:
                        self._live_amp = peak
            elif i >= len(frames):
                self._visemes = None
                self._vis_i = None

        if amp is not None:
            self.set_audio_level(amp)

        if self._cur_phoneme in ("REST", "", "AA", "I", "O"):
            if v_open is not None:
                eff_level = v_level if v_level is not None else self._live_amp
                if eff_level >= 0.15:
                    v_open_eff = max(v_open, 0.22 * min(1.0, eff_level * 1.5))
                else:
                    v_open_eff = v_open

                if v_wide > 0.45 and v_open_eff > 0.15:
                    self._cur_phoneme = "I"
                elif v_wide < -0.40 and v_open_eff > 0.15:
                    self._cur_phoneme = "O"
                elif v_open_eff > 0.5:
                    self._cur_phoneme = "AA"

        # Dynamic stop consonant / bilabial closure tracking
        if live:
            eff_level = v_level if v_level is not None else self._live_amp
            is_closed = (self._cur_phoneme == "MBP" and eff_level < 0.18) or (
                eff_level < _CLOSE_FRAC * max(0.18, self._v_peak)
            ) or (v_open is not None and v_open < 0.05 and eff_level < 0.12)
            c_target = 1.0 if is_closed else 0.0
            self._closure += (c_target - self._closure) * _rate(
                dt, _TAU_SHUT if c_target > self._closure else _TAU_OPEN
            )
        else:
            self._closure = 0.0

        self._live_amp *= 0.86
        self._amp_disp += (self._live_amp - self._amp_disp) * 0.45
        effective_amp = self._amp_disp

        # Sub-stepping jaw over all schedule frames that passed
        if v_seq is not None and sched is not None:
            v_hop = sched[2]
            for f_item in v_seq:
                lv, op = float(f_item[0]), float(f_item[1])
                self._mouth_step(v_hop, effective_amp, live, op, lv)
        else:
            self._mouth_step(dt, effective_amp, live, v_open, v_level)

        # Lip spread / rounding
        wide_t = v_wide if (live and v_open is not None) else 0.0
        self._wide += (max(-1.0, min(1.0, wide_t)) - self._wide) * _rate(dt, _TAU_WIDE)

        # Syllable emphasis & nod
        self._emph += (self._mouth - self._emph) * _rate(
            dt, 0.055 if self._mouth > self._emph else 0.32
        )

        # Head sway (integrated phase)
        speed = (1.0 if not muted else 0.55) * (1.25 if live else 1.0)
        self._sway += dt * speed
        s = self._sway
        self._yaw = 0.26 * math.sin(s * 0.31) + 0.09 * math.sin(s * 0.73 + 1.3)
        self._pitch = 0.060 * math.sin(s * 0.23 + 0.7) + 0.024 * math.sin(s * 0.61)
        self._pitch -= self._emph * 0.028
        self._yaw += 0.018 * math.sin(t * 1.7) * self._emph

        # Autonomous blinking
        st = (state or "").upper()
        asleep = st in ("SLEEPING", "STANDBY", "OFFLINE")
        thinking = st in ("THINKING", "PROCESSING")

        if self._blink > 0.0:
            self._blink = max(0.0, self._blink - dt * 8.5)
        elif t >= self._blink_at:
            if asleep:
                self._blink_at = t + 6.0
            else:
                self._blink = 1.0
                gap = 5.5 if thinking else 3.4
                self._blink_at = t + gap + 3.1 * random.random()

        # Brow movement (independent of speech audio volume to protect eye socket geometry)
        if live:
            if t >= self._expr_at:
                self._expr_tgt = random.uniform(-0.10, 0.20)
                self._expr_at = t + 2.0 + 3.0 * random.random()
        else:
            self._expr_tgt = 0.0
            self._expr_at = t + 1.0
        self._expr += (self._expr_tgt - self._expr) * 0.05

        brow_t = 0.04 * self._emph + 0.03 * max(0.0, self._expr) + self._brow_bias
        self._brow += (max(-0.1, min(0.08, brow_t)) - self._brow) * 0.15

        return self.get_morph_weights()

    def update_mouth(self, openness: float, width: float) -> None:
        """Direct interface compatible with speech engine UIProtocol."""
        openness = max(0.0, min(1.0, float(openness)))
        width = max(-1.0, min(1.0, float(width)))
        self._v_open = openness
        self._v_wide = width
        if openness > 0.0:
            self.set_audio_level(openness)
        # Advance jaw directly only when no viseme schedule is active
        if self._visemes is None:
            live = self._speaking or (openness > 0.02)
            self._mouth_step(dt=0.02, amp=openness, live=live, v_open=openness, v_level=openness)

    def get_morph_weights(self) -> Dict[str, float]:
        """Calculates and returns the exact 8 base targets and 57 MediaPipe blendshapes."""
        m = min(1.0, max(0.0, self._mouth))
        w = self._wide
        op = self._v_open
        ph = self._cur_phoneme

        # ── Vowel Base Targets ──
        abs_wide = abs(w)
        aa_factor = max(0.0, 1.0 - 0.75 * abs_wide)
        aa_val = min(1.0, max(0.0, op * aa_factor * m))
        i_val = min(1.0, max(0.0, (w * 1.6) * m)) if w > 0.0 else 0.0
        o_val = min(1.0, max(0.0, (-w * 1.5) * m)) if w < 0.0 else 0.0
        jaw_val = m

        blink_val = min(1.0, max(0.0, self._blink))
        brow_val = min(0.08, max(0.0, self._brow))

        # ── Extended 57 MediaPipe Blendshapes ──
        e_val = min(1.0, max(0.0, (w * 1.3) * m)) if w > 0.0 else 0.0
        u_val = min(1.0, max(0.0, (-w * 1.8) * m)) if w < -0.15 else 0.0
        ae_val = min(1.0, max(0.0, aa_val * 0.85 * (1.0 + w))) if w > 0.0 else 0.0
        ah_val = min(1.0, max(0.0, aa_val * 0.80))
        ao_val = min(1.0, max(0.0, o_val * 0.85 + aa_val * 0.35))
        ih_val = min(1.0, max(0.0, i_val * 0.85))
        uh_val = min(1.0, max(0.0, u_val * 0.85))
        ey_val = min(1.0, max(0.0, 0.6 * e_val + 0.4 * i_val))
        aw_val = min(1.0, max(0.0, 0.6 * aa_val + 0.4 * o_val))
        ay_val = min(1.0, max(0.0, 0.6 * aa_val + 0.4 * i_val))
        oy_val = min(1.0, max(0.0, 0.6 * o_val + 0.4 * i_val))
        er_val = min(1.0, max(0.0, 0.5 * aa_val + 0.5 * o_val)) if ph in ("R", "ER") else 0.0

        # Consonants & Closures
        is_mbp = (ph == "MBP") or (self._closure > 0.25)
        is_fv = (ph == "FV")
        is_s = (ph == "S")
        is_td = (ph in ("TD", "L"))
        is_k = (ph == "K")
        is_r = (ph == "R")

        pp_val = min(1.0, max(0.0, self._closure * 0.95)) if is_mbp else (0.15 * self._closure if m > 0.002 else 0.0)
        close_val = min(1.0, max(0.0, self._closure * 0.90)) if (m < 0.15 and (self._speaking or m > 0.002)) else 0.0
        ff_val = min(1.0, max(0.0, 0.85 * (0.3 + 0.7 * m))) if is_fv and (m > 0.002 or self._speaking) else 0.0
        th_val = min(1.0, max(0.0, 0.75 * (0.3 + 0.7 * m))) if ph == "TH" and (m > 0.002 or self._speaking) else 0.0
        dd_val = min(1.0, max(0.0, 0.80 * (0.2 + 0.8 * m))) if is_td and (m > 0.002 or self._speaking) else 0.0
        nn_val = min(1.0, max(0.0, 0.70 * (0.2 + 0.8 * m))) if ph in ("TD", "N") and (m > 0.002 or self._speaking) else 0.0
        kk_val = min(1.0, max(0.0, 0.75 * (0.3 + 0.7 * m))) if is_k and (m > 0.002 or self._speaking) else 0.0
        ch_val = min(1.0, max(0.0, 0.80 * (0.2 + 0.8 * m))) if ph in ("CH", "SH", "J") and (m > 0.002 or self._speaking) else 0.0
        ss_val = min(1.0, max(0.0, 0.85 * (0.2 + 0.8 * (1.0 - m)))) if is_s and (m > 0.002 or self._speaking) else (min(1.0, max(0.0, w * 0.4 * (1.0 - m))) if (w > 0.2 and m > 0.002) else 0.0)
        rr_val = min(1.0, max(0.0, 0.75 * (0.3 + 0.7 * m))) if is_r and (m > 0.002 or self._speaking) else 0.0

        pucker_val = min(1.0, max(0.0, (-w - 0.10) * 1.8 * (0.35 + 0.65 * m))) if (w < -0.10 and (m > 0.002 or self._speaking)) else 0.0
        funnel_val = min(1.0, max(0.0, (-w) * 1.5 * (0.30 + 0.70 * m))) if (w < -0.05 and (m > 0.002 or self._speaking)) else 0.0
        smile_base = min(1.0, max(0.0, w * 0.70 * m)) if (w > 0.05 and m > 0.002) else 0.0
        expr_boost = max(0.0, self._expr) * 0.35 if (m > 0.002 and self._speaking) else 0.0
        smile_l = min(1.0, max(0.0, smile_base + expr_boost))
        smile_r = min(1.0, max(0.0, smile_base + expr_boost))
        dimple_l = min(1.0, max(0.0, w * 0.45 * m)) if (w > 0.1 and m > 0.002) else 0.0
        dimple_r = dimple_l
        stretch_l = min(1.0, max(0.0, w * 0.65 * (0.35 + 0.65 * m))) if (w > 0.08 and (m > 0.002 or self._speaking)) else 0.0
        stretch_r = stretch_l
        roll_lower = min(1.0, max(0.0, 0.75 * (0.2 + 0.8 * m))) if is_fv and (m > 0.002 or self._speaking) else 0.0
        shrug_lower = min(1.0, max(0.0, 0.60 * self._closure)) if self._closure > 0.2 else 0.0
        press_l = min(1.0, max(0.0, 0.50 * self._closure)) if is_mbp else 0.0
        press_r = press_l
        lower_down = min(1.0, max(0.0, (m - 0.25) * 0.80)) if m > 0.25 else 0.0
        upper_up = min(1.0, max(0.0, (m - 0.35) * 0.60)) if m > 0.35 else 0.0
        cheek_squint = min(0.04, max(0.0, self._emph * 0.04 + smile_l * 0.03)) if m > 0.002 else 0.0
        jaw_fwd = min(1.0, max(0.0, m * 0.15)) if m > 0.002 else 0.0

        return {
            # 8 Base Morph Targets
            "jawOpen": jaw_val,
            "viseme_aa": aa_val,
            "viseme_I": i_val,
            "viseme_O": o_val,
            "browLift": brow_val,
            "eyeBlink": blink_val,
            "eyeBlinkLeft": blink_val,
            "eyeBlinkRight": blink_val,

            # 57 MediaPipe blendshapes
            "jawForward": jaw_fwd,
            "jawLeft": 0.0,
            "jawRight": 0.0,
            "mouthClose": close_val,
            "mouthFunnel": funnel_val,
            "mouthPucker": pucker_val,
            "mouthLeft": 0.0,
            "mouthRight": 0.0,
            "mouthSmileLeft": smile_l,
            "mouthSmileRight": smile_r,
            "mouthFrownLeft": 0.0,
            "mouthFrownRight": 0.0,
            "mouthDimpleLeft": dimple_l,
            "mouthDimpleRight": dimple_r,
            "mouthStretchLeft": stretch_l,
            "mouthStretchRight": stretch_r,
            "mouthRollLower": roll_lower,
            "mouthRollUpper": 0.0,
            "mouthShrugLower": shrug_lower,
            "mouthShrugUpper": 0.0,
            "mouthPressLeft": press_l,
            "mouthPressRight": press_r,
            "mouthLowerDownLeft": lower_down,
            "mouthLowerDownRight": lower_down,
            "mouthUpperUpLeft": upper_up,
            "mouthUpperUpRight": upper_up,
            "cheekPuff": 0.0,
            "cheekSquintLeft": cheek_squint,
            "cheekSquintRight": cheek_squint,
            "noseSneerLeft": 0.0,
            "noseSneerRight": 0.0,
            "viseme_sil": 0.0,
            "viseme_PP": pp_val,
            "viseme_FF": ff_val,
            "viseme_TH": th_val,
            "viseme_DD": dd_val,
            "viseme_kk": kk_val,
            "viseme_CH": ch_val,
            "viseme_SS": ss_val,
            "viseme_nn": nn_val,
            "viseme_RR": rr_val,
            "viseme_E": e_val,
            "viseme_U": u_val,
            "viseme_ae": ae_val,
            "viseme_ah": ah_val,
            "viseme_ao": ao_val,
            "viseme_er": er_val,
            "viseme_ey": ey_val,
            "viseme_aw": aw_val,
            "viseme_ay": ay_val,
            "viseme_oy": oy_val,
            "viseme_ih": ih_val,
            "viseme_uh": uh_val,
        }

    def get_head_pose(self) -> Tuple[float, float, float]:
        """Returns head rotation (yaw, pitch, roll) in radians."""
        return (float(self._yaw), float(self._pitch), 0.0)

    @property
    def speech_blend(self) -> float:
        """Returns 0.0..1.0 value for cyber eye transition (Green -> Red)."""
        return float(self._speech_blend)

    @property
    def is_speaking(self) -> bool:
        """Returns whether speech is currently active (via state or schedule)."""
        return bool(self._speaking)
