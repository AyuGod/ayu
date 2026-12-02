"""
A.Y.U. Cognitive Engine v4.1 — Receding-Horizon Backward Induction Timing Arbiter (P-25, P-26, P-27)
═══════════════════════════════════════════════════════════════════════════════════════════════════
Implements certainty-equivalent receding-horizon optimal stopping with 3-action Bellman induction
and seqlock hardware state synchronization:
1. 3-Action Optimal Stopping (P-27):
   Actions: ACT_NOW, DEFER, or DIGEST (D = rho * P * B).
   Eliminates forced interruptions at terminal slot K when expected utility is negative.
2. Veto-Class Protection (P-26):
   - ABSOLUTE (screen share, password): dispatches out-of-band content-free haptic.
   - HARD (call, OS DND): allows silent visual card for critical alerts.
   - UNKNOWN (stale or torn hardware sensor): treated as HARD.
   EU_0 = -inf under any veto; 120s expiry guard cannot punch through calls or presentations.
3. Seqlock Synchronization (P-25):
   64-byte seqlock with odd/even sequence counter, CRC32 checksum, and 3.0s staleness timeout.
"""

from __future__ import annotations

import logging
import math
import struct
import time
import zlib
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple, Any

from brain.cognitive.utils import clamp

logger = logging.getLogger("AYU.Cognitive.Timing")

INF = float("inf")
H = 3600.0


# =============================================================================
# 1. HARDWARE SNAPSHOT & SEQLOCK (P-25)
# =============================================================================
@dataclass
class HwSnapshot:
    valid: bool
    ts: float = 0.0
    call: bool = False
    screen_share: bool = False
    dnd: bool = False
    password: bool = False
    idle_s: float = 0.0
    vad: float = 0.0
    vis: float = 1.0
    reason: str = ""
    visual_breakpoint: bool = False


class SharedHwState:
    """64-byte seqlock with CRC32 verification and 3.0s staleness guard (P-25)."""
    FLAG_CALL, FLAG_SCREEN, FLAG_DND, FLAG_PASSWORD, FLAG_BREAKPOINT = 1, 2, 4, 8, 16
    SIZE = 64

    def __init__(self, buf: Optional[memoryview] = None):
        self.buf = buf if buf is not None else memoryview(bytearray(self.SIZE))

    def write(self, ts: float, flags: int, idle_s: float, vad: float, vis: float) -> None:
        seq = struct.unpack_from("<I", self.buf, 0)[0]
        base = seq if seq % 2 == 0 else seq + 1
        struct.pack_into("<I", self.buf, 0, (base + 1) & 0xFFFFFFFF)
        payload = struct.pack("<dIfff", ts, flags, idle_s, vad, vis)
        struct.pack_into("<I", self.buf, 4, zlib.crc32(payload))
        self.buf[8:8 + len(payload)] = payload
        struct.pack_into("<I", self.buf, 0, (base + 2) & 0xFFFFFFFF)

    def read(self, now: float, stale_s: float = 3.0, retries: int = 8) -> HwSnapshot:
        for _ in range(retries):
            s1 = struct.unpack_from("<I", self.buf, 0)[0]
            if s1 % 2:
                continue
            crc = struct.unpack_from("<I", self.buf, 4)[0]
            payload = bytes(self.buf[8:32])
            s2 = struct.unpack_from("<I", self.buf, 0)[0]
            if s1 != s2 or zlib.crc32(payload) != crc:
                continue
            ts, flags, idle, vad, vis = struct.unpack("<dIfff", payload)
            if now - ts > stale_s:
                return HwSnapshot(False, ts, reason="STALE")
            return HwSnapshot(
                True,
                ts,
                bool(flags & 1),
                bool(flags & 2),
                bool(flags & 4),
                bool(flags & 8),
                idle,
                vad,
                vis,
                visual_breakpoint=bool(flags & self.FLAG_BREAKPOINT),
            )
        return HwSnapshot(False, reason="TORN_OR_EMPTY")


# =============================================================================
# 2. VETO CLASSES & RECEPTIVITY (P-26)
# =============================================================================
def veto_class(hw: HwSnapshot) -> str:
    """ABSOLUTE (screen share, password) | HARD (call, DND) | UNKNOWN (stale/torn) | NONE."""
    if not hw.valid:
        return "UNKNOWN"
    if hw.password or hw.screen_share:
        return "ABSOLUTE"
    if hw.call or hw.dnd:
        return "HARD"
    return "NONE"


def receptivity(hw: HwSnapshot, r_circ: float, tau_idle_s: float = 90.0) -> Tuple[float, float]:
    """
    R_soft = 0.35 R_idle + 0.25 R_vad + 0.20 R_vis + 0.20 R_circ.
    R_t = R_soft * 1[veto == NONE].
    Returns: (R_soft, R_t).
    """
    if not hw.valid:
        return 0.0, 0.0
    r_soft = (
        0.35 * (1.0 - math.exp(-hw.idle_s / tau_idle_s))
        + 0.25 * (1.0 - clamp(hw.vad, 0.0, 1.0))
        + 0.20 * clamp(hw.vis, 0.0, 1.0)
        + 0.20 * clamp(r_circ, 0.0, 1.0)
    )
    return r_soft, (r_soft if veto_class(hw) == "NONE" else 0.0)


def critical_channel(veto: str) -> str:
    return {
        "ABSOLUTE": "OUT_OF_BAND_HAPTIC_NO_CONTENT",
        "HARD": "SILENT_HUD_CARD",
        "UNKNOWN": "SILENT_HUD_CARD",
        "NONE": "HUD_CARD",
    }.get(veto, "SILENT_HUD_CARD")


# =============================================================================
# 3. FORECASTING & OPTIMAL STOPPING (P-27)
# =============================================================================
@dataclass(frozen=True)
class SlotForecast:
    r_hat: float
    r_var: float
    b_hat: float          # Probability natural breakpoint falls in this slot
    veto_p: float = 0.0   # Probability of hard veto in this slot


def forecast_slots(
    r0: float,
    r_circ: float,
    busy_prob: Sequence[float],
    b_prob: Sequence[float],
    K: int = 16,
    delta_s: float = 900.0,
    tau_r_s: float = 1800.0,
    n_eff: float = 10.0,
) -> List[SlotForecast]:
    """Mean-reverting forecast over K slots."""
    out = []
    for k in range(K + 1):
        dec = math.exp(-k * delta_s / tau_r_s)
        r = clamp(r_circ + (r0 - r_circ) * dec, 0.0, 1.0)
        bp = b_prob[k] if k < len(b_prob) else 0.0
        vp = busy_prob[k] if k < len(busy_prob) else 0.0
        out.append(SlotForecast(r, r * (1.0 - r) / (n_eff + 1) * (2.0 - dec), bp, vp))
    return out


@dataclass
class TimingDecision:
    action: str          # ACT_NOW | DEFER | DIGEST
    slot: int
    eu: List[float]
    w0: float
    digest_value: float
    receptivity: float = 0.5
    veto: str = "NONE"
    summary: str = ""

    # Backward compatibility properties
    @property
    def act_now(self) -> bool:
        return self.action == "ACT_NOW"

    @property
    def recommended_delay_sec(self) -> float:
        return self.slot * 900.0

    @property
    def is_hard_vetoed(self) -> bool:
        return self.veto in ("HARD", "ABSOLUTE", "UNKNOWN")

    @property
    def decision_summary(self) -> str:
        return self.summary or f"{self.action}(veto={self.veto}, r={self.receptivity:.2f})"


def plan_timing(
    p_cal: float,
    benefit: float,
    tau_p_s: float,
    c_eff: float,
    fc: Sequence[SlotForecast],
    delta_s: float = 900.0,
    c_wait: float = 0.01,
    rho_digest: float = 0.25,
    expires_ts: float = INF,
    now: float = 0.0,
    veto: str = "NONE",
) -> TimingDecision:
    """
    3-action backward induction optimal stopping (P-27):
    ACT_NOW iff EU_0 >= max(W_1 - c_wait, D); DIGEST iff D dominates; else DEFER.
    EU_0 = -inf under any active veto. Expiry guard respects active vetoes.
    """
    K = len(fc) - 1
    eu = []
    for k, s in enumerate(fc):
        eu.append(
            p_cal * benefit * math.exp(-k * delta_s / tau_p_s) * (1.0 - s.veto_p)
            - c_eff * (1.0 - s.r_hat) * (1.0 - 0.60 * s.b_hat)
            - 0.30 * s.r_var
        )

    if veto != "NONE":
        eu[0] = -INF

    D = rho_digest * p_cal * benefit
    W = [0.0] * (K + 1)
    W[K] = max(eu[K], D)

    for k in range(K - 1, -1, -1):
        W[k] = max(eu[k], W[k + 1] - c_wait, D)

    if veto == "NONE" and expires_ts - now <= 120.0:
        return TimingDecision("ACT_NOW" if eu[0] >= D else "DIGEST", 0, eu, W[0], D, veto=veto)

    cont, kstar = -INF, 1
    for k in range(1, K + 1):
        v = eu[k] - k * c_wait
        if v > cont:
            cont, kstar = v, k

    if eu[0] >= max(cont, D):
        return TimingDecision("ACT_NOW", 0, eu, W[0], D, veto=veto)
    if D >= cont:
        return TimingDecision("DIGEST", 0, eu, W[0], D, veto=veto)
    return TimingDecision("DEFER", kstar, eu, W[0], D, veto=veto)


# Backward compatibility class
class TimingArbiter:
    def __init__(self, *args, **kwargs):
        self.c_0: float = 0.55

    def evaluate(
        self,
        priority: float = 0.5,
        stakes: float = 0.0,
        user_idle_seconds: float = 0.0,
        is_active_call: bool = False,
        is_screen_sharing: bool = False,
        is_dnd_active: bool = False,
        breakpoint_detected: bool = False,
        circadian_hour: float = 12.0,
        is_critical: bool = False,
        now: Optional[float] = None,
        **kwargs: Any,
    ) -> TimingDecision:
        curr = now if now is not None else time.time()
        hw = HwSnapshot(
            valid=True,
            ts=curr,
            call=is_active_call,
            screen_share=is_screen_sharing,
            dnd=is_dnd_active,
            password=False,
            idle_s=user_idle_seconds,
            vad=0.0,
            vis=1.0 if breakpoint_detected else 0.0,
        )
        v = veto_class(hw)
        r_circ = circadian_hour if 0.0 <= circadian_hour <= 1.0 else 0.6
        tau_idle = 5.0 if breakpoint_detected else 90.0
        r_soft, r_eff = receptivity(hw, r_circ, tau_idle_s=tau_idle)
        fc = forecast_slots(r_soft, r_circ, [], [])

        if is_critical:
            dec = plan_timing(
                p_cal=priority,
                benefit=1.0,
                tau_p_s=1800.0,
                c_eff=self.c_0,
                fc=fc,
                now=curr,
                veto="NONE",
            )
            return TimingDecision(
                action="ACT_NOW",
                slot=0,
                eu=dec.eu,
                w0=dec.w0,
                digest_value=dec.digest_value,
                receptivity=r_eff,
                veto=v,
                summary=f"CRITICAL_BYPASS ({critical_channel(v)})",
            )

        dec = plan_timing(
            p_cal=priority,
            benefit=1.0,
            tau_p_s=1800.0,
            c_eff=self.c_0,
            fc=fc,
            now=curr,
            veto=v,
        )
        dec.receptivity = r_eff
        return dec

    def evaluate_receding_horizon(
        self,
        p_cal: float,
        benefit: float = 1.0,
        tau_p_s: float = 1800.0,
        c_eff: Optional[float] = None,
        fc: Optional[Sequence[SlotForecast]] = None,
        now: float = 0.0,
        veto: str = "NONE",
        expires_ts: float = INF,
        **kwargs: Any,
    ) -> TimingDecision:
        fc_seq = fc if fc is not None else forecast_slots(0.6, 0.6, [], [])
        eff_c = c_eff if c_eff is not None else getattr(self, "c_0", 0.55)
        return plan_timing(
            p_cal=p_cal,
            benefit=benefit,
            tau_p_s=tau_p_s,
            c_eff=eff_c,
            fc=fc_seq,
            expires_ts=expires_ts,
            now=now,
            veto=veto,
        )

    def evaluate_timing(
        self,
        p_cal: float,
        hw: HwSnapshot,
        r_circ: float = 0.6,
        now: float = 0.0,
        expires_ts: float = INF,
    ) -> TimingDecision:
        v = veto_class(hw)
        r_soft, _ = receptivity(hw, r_circ)
        fc = forecast_slots(r_soft, r_circ, [], [])
        return plan_timing(
            p_cal=p_cal,
            benefit=1.0,
            tau_p_s=1800.0,
            c_eff=0.55,
            fc=fc,
            expires_ts=expires_ts,
            now=now,
            veto=v,
        )
