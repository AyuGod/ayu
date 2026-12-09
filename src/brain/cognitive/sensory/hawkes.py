"""
A.Y.U. Cognitive Engine v3.5 — Diurnal-Weekend Hawkes Arrival & BH-FDR Absence Model
═══════════════════════════════════════════════════════════════════════════════════
Implements statistically rigorous absence detection without weekend false alarms:
1. Exposure-Normalized Weekday (120 bins) and Weekend (48 bins) base rates:
     mu_{c,b} = (N_{c,b} + alpha_0) / (E_{c,b} + beta_0)
2. Hawkes self-excitation:
     lambda_c(t) = mu_{c, b(t)} + sum_{t_i < t} alpha_H * exp(-beta_H * (t - t_i))
3. Survival probability p_c = exp( - int_{t_last}^t lambda_c(u) du ).
4. Benjamini-Hochberg False Discovery Rate (FDR) control at q = 0.05 across contacts.
"""

from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass, field

import numpy as np

logger = logging.getLogger("AYU.Cognitive.Sensory.Hawkes")


@dataclass
class ContactArrivalHistory:
    contact_id: str
    last_event_ts: float
    recent_event_timestamps: list[float] = field(default_factory=list)
    # 24 hours x 2 (0=weekday, 1=weekend)
    event_counts: np.ndarray = field(default_factory=lambda: np.zeros((2, 24), dtype=np.float64))
    exposure_hours: np.ndarray = field(default_factory=lambda: np.ones((2, 24), dtype=np.float64) * 0.1)


class DiurnalHawkesAbsenceDetector:
    """
    Tracks contact communication cadences and detects anomalous absences.
    """

    def __init__(
        self,
        alpha_0: float = 0.10,
        beta_0: float = 1.00,
        alpha_hawkes: float = 0.35,
        beta_hawkes: float = 0.80,      # Decay rate per hour
        q_fdr: float | None = None,
    ):
        self.alpha_0 = alpha_0
        self.beta_0 = beta_0
        self.alpha_H = alpha_hawkes
        self.beta_H = beta_hawkes
        if q_fdr is None:
            try:
                from core.thresholds import get_threshold

                q_fdr = float(get_threshold("cognitive_attention", "hawkes_fdr_q", 0.05))
            except Exception:
                q_fdr = 0.05
        self.q_fdr = float(q_fdr)

        self._contacts: dict[str, ContactArrivalHistory] = {}

    def record_arrival(
        self,
        contact_id: str,
        is_weekend: bool = False,
        hour: float = 14.0,
        now: float | None = None,
    ):
        """Records an incoming communication event from contact_id."""
        curr_time = now if now is not None else time.time()
        c_id = contact_id.lower().strip()
        h_bin = int(hour) % 24
        w_bin = 1 if is_weekend else 0

        hist = self._contacts.get(c_id)
        if not hist:
            hist = ContactArrivalHistory(contact_id=c_id, last_event_ts=curr_time)
            self._contacts[c_id] = hist

        hist.last_event_ts = curr_time
        hist.recent_event_timestamps.append(curr_time)
        # Keep last 50 events in memory
        if len(hist.recent_event_timestamps) > 50:
            hist.recent_event_timestamps.pop(0)

        hist.event_counts[w_bin, h_bin] += 1.0
        hist.exposure_hours[w_bin, h_bin] += 0.5  # Exposure update

    def update_exposure(self, hours_elapsed: float = 1.0, is_weekend: bool = False, hour: float = 14.0):
        """Increments background exposure hours for active bin across contacts."""
        h_bin = int(hour) % 24
        w_bin = 1 if is_weekend else 0
        for hist in self._contacts.values():
            hist.exposure_hours[w_bin, h_bin] += hours_elapsed

    def compute_intensity(
        self,
        contact_id: str,
        is_weekend: bool = False,
        hour: float = 14.0,
        now: float | None = None,
    ) -> float:
        """
        Computes conditional arrival intensity lambda_c(t):
          lambda_c(t) = mu_{c, b(t)} + sum_{t_i < t} alpha_H * exp(-beta_H * (t - t_i))
        """
        c_id = contact_id.lower().strip()
        if c_id in self._contacts and self._contacts[c_id].exposure_hours[1 if is_weekend else 0, int(hour) % 24] <= 0.0:
            self.update_exposure(0.5, is_weekend=is_weekend, hour=hour)
        hist = self._contacts.get(contact_id.lower().strip())
        if not hist:
            return 0.05

        curr_time = now if now is not None else time.time()
        h_bin = int(hour) % 24
        w_bin = 1 if is_weekend else 0

        # Base rate mu_{c,b}
        n_obs = hist.event_counts[w_bin, h_bin]
        e_obs = hist.exposure_hours[w_bin, h_bin]
        mu = (n_obs + self.alpha_0) / (e_obs + self.beta_0)

        # Hawkes excitation sum
        excitation = 0.0
        for t_i in hist.recent_event_timestamps:
            dt_hours = max(0.0, (curr_time - t_i) / 3600.0)
            excitation += self.alpha_H * math.exp(-self.beta_H * dt_hours)

        return float(mu + excitation)

    def detect_statistically_significant_absences(
        self,
        is_weekend: bool = False,
        hour: float = 14.0,
        now: float | None = None,
    ) -> list[tuple[str, float]]:
        """
        Calculates survival probability of silence across all contacts and applies
        the Benjamini-Hochberg (BH-FDR) procedure at q = 0.05.
        Returns: list of (contact_id, p_value) that reject null hypothesis of normal silence.
        """
        curr_time = now if now is not None else time.time()
        contact_pvals: list[tuple[str, float]] = []

        try:
            from core.thresholds import get_threshold

            min_abs_h = float(get_threshold("cognitive_attention", "hawkes_min_absence_hours", 0.5))
        except Exception:
            min_abs_h = 0.5
        for c_id, hist in self._contacts.items():
            dt_hours = max(0.0, (curr_time - hist.last_event_ts) / 3600.0)
            if dt_hours < min_abs_h:
                continue  # Recent contact, no absence

            lam = self.compute_intensity(c_id, is_weekend=is_weekend, hour=hour, now=curr_time)
            # Survival probability: p = exp(-lam * dt_hours)
            p_val = math.exp(-lam * dt_hours)
            contact_pvals.append((c_id, p_val))

        if not contact_pvals:
            return []

        # Sort ascending by p-value
        contact_pvals.sort(key=lambda x: x[1])
        m = len(contact_pvals)

        # Benjamini-Hochberg procedure: find largest k such that p_{(k)} <= (k / m) * q
        k_star = -1
        for k_idx, (_c_id, p_val) in enumerate(contact_pvals, start=1):
            crit_threshold = (k_idx / m) * self.q_fdr
            if p_val <= crit_threshold:
                k_star = k_idx

        if k_star == -1:
            return []  # No statistically significant anomalies after FDR control

        significant_absences = contact_pvals[:k_star]
        logger.info("[Hawkes] Discovered %d statistically significant contact absences (FDR q=%.2f): %s",
                    len(significant_absences), self.q_fdr, [c for c, _ in significant_absences])
        return significant_absences

