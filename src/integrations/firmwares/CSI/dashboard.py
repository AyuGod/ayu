import argparse
import asyncio
from contextlib import asynccontextmanager
import csv
import datetime
import json
import math
import os
import socket
import struct
import threading
import time
from collections import deque

import numpy as np
# pyrefly: ignore[untyped-import]
from scipy.ndimage import median_filter
# pyrefly: ignore[untyped-import]
from scipy.signal import butter, detrend, find_peaks, sosfiltfilt
import serial
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
import uvicorn

# ================= OPTIONAL GPU ACCELERATION (CUDA) =================
try:
    import torch  # type: ignore[import-not-found]

    TORCH_AVAILABLE = True
    CUDA_AVAILABLE = torch.cuda.is_available()
    DEVICE = torch.device("cuda" if CUDA_AVAILABLE else "cpu")
    ENGINE_NAME = (
        f"CUDA GPU ({torch.cuda.get_device_name(0)})"
        if CUDA_AVAILABLE
        else "PyTorch CPU-SIMD"
    )
except Exception:
    torch = None
    TORCH_AVAILABLE = False
    CUDA_AVAILABLE = False
    DEVICE = None
    ENGINE_NAME = "NumPy / SciPy C-SIMD"

# ================= PROTOCOL & DSP CONSTANTS =================
BIN_MAGIC = b"\xAA\x55\xC5\x11"
BIN_FRAME_SIZE = 145
BIN_UNPACK_FMT = "<qbbBB128bB"  # ts_us, rssi, nf, ch, sig, 128 int8 IQ, xor_chk
UDP_POKE_PORT = 5555

FS_FAST = 100.0              # Uniform fast rate for Doppler motion (Hz)
DECIM = 4                    # 100 Hz -> 25 Hz anti-aliased decimation for vitals
FS_VITAL = FS_FAST / DECIM   # 25.0 Hz (numerically crisp at 0.12 Hz)
WINDOW_SEC = 20.0            # 20s window -> 0.05 Hz Rayleigh res + MUSIC super-res
MAX_RAW_PKTS = 2600          # ~26 seconds at 100 Hz

SC_SHIFTED = np.r_[6:32, 33:59]     # 40 MHz / shifted (-32..+31), DC at 32
SC_UNSHIFTED = np.r_[38:64, 1:27]   # 20 MHz / FFT-order (0..31, -32..-1), DC at 0
NUM_SC = 52

BR_LOW, BR_HIGH = 0.12, 0.55        # 7.2 - 33.0 RPM
HR_LOW, HR_HIGH = 0.85, 2.10        # 51.0 - 126.0 BPM
MIN_VITAL_SEC = 10.0                # motion-free seconds required before vitals are trusted
EMPTY_HOLD_SEC = 15.0               # keep 'present' this long after the last sign of a person
HR_QUIET_SEC = 5.0                  # no micro-motion for this long before heart-rate is attempted
DOP_LOW, DOP_HIGH = 2.50, 24.0      # Broadband human Doppler band (above vitals)

# Precomputed numerically stable SOS filters
SOS_DOP_100 = butter(4, [DOP_LOW / (0.5 * FS_FAST), DOP_HIGH / (0.5 * FS_FAST)], btype="band", output="sos")
SOS_AA_100 = butter(4, 10.0 / (0.5 * FS_FAST), btype="low", output="sos")
SOS_BR_25 = butter(4, [BR_LOW / (0.5 * FS_VITAL), BR_HIGH / (0.5 * FS_VITAL)], btype="band", output="sos")
SOS_HP_HR_25 = butter(4, 0.70 / (0.5 * FS_VITAL), btype="high", output="sos")
SOS_HR_25 = butter(4, [HR_LOW / (0.5 * FS_VITAL), HR_HIGH / (0.5 * FS_VITAL)], btype="band", output="sos")

# Precomputed MUSIC frequency grid (0.85 -> 2.10 Hz, 0.3 BPM resolution = 251 pts)
HR_MUSIC_FREQS = np.linspace(HR_LOW, HR_HIGH, 251, dtype=np.float32)
MUSIC_L = 64  # Hankel lag order (64 / 25 Hz = 2.56s -> spans 2-5 heartbeats)

if TORCH_AVAILABLE and torch is not None:
    _k = torch.arange(MUSIC_L, device=DEVICE, dtype=torch.float32).unsqueeze(1)
    _f = torch.tensor(HR_MUSIC_FREQS, device=DEVICE, dtype=torch.float32).unsqueeze(0)
    MUSIC_STEER_T = torch.exp(1j * 2.0 * math.pi * _k * (_f / FS_VITAL))  # (L, 251) complex64
    MUSIC_STEER_NP = None
else:
    _k = np.arange(MUSIC_L, dtype=np.float32)[:, None]
    _f = HR_MUSIC_FREQS[None, :]
    MUSIC_STEER_NP = np.exp(1j * 2.0 * math.pi * _k * (_f / FS_VITAL)).astype(np.complex64)
    MUSIC_STEER_T = None
# ============================================================


def safe_json_default(obj):
    """Safely converts NumPy scalar/array types to native Python types for JSON."""
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating,)):
        return float(obj)
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


def vectorized_hampel(X: np.ndarray, size: int = 7, n_sigmas: float = 3.5) -> np.ndarray:
    """Pure-C sliding median + MAD outlier clamp along axis=0 (time)."""
    if X.shape[0] < size:
        return X.copy()
    med = median_filter(X, size=(size, 1), mode="nearest")
    diff = np.abs(X - med)
    mad = 1.4826 * median_filter(diff, size=(size, 1), mode="nearest") + 1e-6
    return np.where(diff > (n_sigmas * mad), med, X)


def batched_acf_wiener(X: np.ndarray) -> np.ndarray:
    """Exact unbiased normalized autocorrelation along axis=0 via Wiener-Khinchin FFT."""
    n = X.shape[0]
    Xm = X - np.mean(X, axis=0, keepdims=True)
    nfft = 1 << (2 * n - 1).bit_length()
    F = np.fft.rfft(Xm, n=nfft, axis=0)
    ac = np.fft.irfft(F.real ** 2 + F.imag ** 2, n=nfft, axis=0)[:n]
    denom = np.arange(n, 0, -1, dtype=np.float64)[:, None]
    ac = ac / denom
    ac0 = ac[0:1, :] + 1e-12
    return ac / ac0


def gpu_svd_pc(M: np.ndarray, k: int = 2) -> np.ndarray:
    """Returns top-k temporal principal components (N, k) using CUDA GPU if available."""
    Mc = M - np.mean(M, axis=0, keepdims=True)
    if float(np.linalg.norm(Mc)) < 1e-8:
        return np.zeros((M.shape[0], k), dtype=np.float64)
    if TORCH_AVAILABLE and torch is not None:
        with torch.no_grad():
            tM = torch.as_tensor(np.ascontiguousarray(Mc, dtype=np.float32), device=DEVICE)
            U, S, _ = torch.linalg.svd(tM, full_matrices=False)
            k_eff = min(k, U.shape[1])
            pcs = (U[:, :k_eff] * S[:k_eff]).cpu().numpy().astype(np.float64)
    else:
        U, S, _ = np.linalg.svd(Mc, full_matrices=False)
        k_eff = min(k, U.shape[1])
        pcs = U[:, :k_eff] * S[:k_eff]
    if pcs.shape[1] < k:
        pad = np.zeros((M.shape[0], k - pcs.shape[1]), dtype=np.float64)
        pcs = np.hstack([pcs, pad])
    return pcs


def gpu_covariance_eigs(Y: np.ndarray):
    """Computes ascending eigenvalues & eigenvectors of (Y^T Y)/N on CUDA GPU or CPU."""
    n = max(Y.shape[0], 1)
    Yc = Y - np.mean(Y, axis=0, keepdims=True)
    if TORCH_AVAILABLE and torch is not None:
        with torch.no_grad():
            tY = torch.as_tensor(np.ascontiguousarray(Yc, dtype=np.float32), device=DEVICE)
            C = (tY.T @ tY) / float(n)
            C = 0.5 * (C + C.T) + 1e-8 * torch.eye(C.shape[0], device=DEVICE)
            evals, evecs = torch.linalg.eigh(C)
            return (
                evals.cpu().numpy().astype(np.float64),
                evecs.cpu().numpy().astype(np.float64),
            )
    C = (Yc.T @ Yc) / float(n)
    C = 0.5 * (C + C.T) + 1e-8 * np.eye(C.shape[0])
    return np.linalg.eigh(C)


_SURR_RNG = np.random.default_rng(20240611)


def robust_scr(Y: np.ndarray, evals: np.ndarray, n_surr: int = 3):
    """
    Spatial-coherence test -> (lam1, lam_ref, scr).

    Used for the BROADBAND Doppler motion detector. A moving body drives all subcarriers together
    (one dominant eigenvector); noise does not. The old code (median over fixed eigenvalue indices)
    got a noise estimate of ~0 and SCR ~ 1e5, so 'noise-subtracted' motion was really just noise.
    Instead we build the noise reference from the data itself (surrogate test): circularly shift
    every channel by an independent random lag. That keeps each channel's spectrum/variance but
    destroys cross-channel coherence, so lam_ref is exactly 'what the top eigenvalue looks like
    with no common body motion'.   scr = lam1 / lam_ref   (~1 for noise, >> 1 for a body)
    """
    lam1 = float(evals[-1]) if len(evals) else 0.0
    n, p = Y.shape
    if n < 16 or p < 3 or not np.isfinite(lam1) or lam1 <= 0.0:
        return 0.0, 1e-10, 1.0
    Yc = Y - np.mean(Y, axis=0, keepdims=True)
    cols = np.arange(p)
    base_idx = np.arange(n)[:, None]
    refs = []
    for _ in range(n_surr):
        shifts = _SURR_RNG.integers(n // 6, n - n // 6, size=p)
        S = Yc[(base_idx - shifts[None, :]) % n, cols[None, :]]
        C = (S.T @ S) / float(n)
        refs.append(float(np.linalg.eigvalsh(0.5 * (C + C.T))[-1]))
    lam_ref = max(float(np.mean(refs)), 1e-12)
    return lam1, lam_ref, float(lam1 / lam_ref)


def gpu_fb_music_cardiac(sig: np.ndarray, sig_dim: int = 4) -> np.ndarray:
    """
    Forward-Backward Hankel MUSIC pseudospectrum on CUDA GPU across HR_MUSIC_FREQS.
    Breaks the Rayleigh limit and isolates narrowband cardiac sinusoids from noise.
    """
    x = sig - np.mean(sig)
    std = float(np.std(x))
    if len(x) <= MUSIC_L + 16 or std < 1e-7:
        return np.ones(len(HR_MUSIC_FREQS), dtype=np.float64)
    x = (x / std).astype(np.float32)

    M = len(x) - MUSIC_L + 1
    idx = np.arange(MUSIC_L)[:, None] + np.arange(M)[None, :]
    H = x[idx]  # (L, M)

    if TORCH_AVAILABLE and torch is not None and MUSIC_STEER_T is not None:
        with torch.no_grad():
            tH = torch.as_tensor(np.ascontiguousarray(H, dtype=np.float32), device=DEVICE)
            R = (tH @ tH.T) / float(M)
            R_fb = 0.5 * (R + torch.flip(R, dims=(0, 1)))
            R_fb = R_fb + 1e-5 * torch.eye(MUSIC_L, device=DEVICE)
            _, evecs = torch.linalg.eigh(R_fb)
            En = evecs[:, :-sig_dim].to(torch.complex64)
            proj = En.conj().T @ MUSIC_STEER_T
            denom = torch.sum(proj.real ** 2 + proj.imag ** 2, dim=0)
            p_music = 1.0 / (denom + 1e-6)
            return p_music.cpu().numpy().astype(np.float64)
    else:
        if MUSIC_STEER_NP is None:
            return np.ones(len(HR_MUSIC_FREQS), dtype=np.float64)
        R = (H @ H.T) / float(M)
        R_fb = 0.5 * (R + R[::-1, ::-1]) + 1e-5 * np.eye(MUSIC_L)
        _, evecs = np.linalg.eigh(R_fb)
        En = evecs[:, :-sig_dim].astype(np.complex64)
        proj = En.conj().T @ MUSIC_STEER_NP
        denom = np.sum(proj.real ** 2 + proj.imag ** 2, axis=0)
        return (1.0 / (denom + 1e-6)).astype(np.float64)


def gpu_strip_breathing_harmonics(X: np.ndarray, t_grid: np.ndarray, f_br: float, max_harm: int = 7):
    """
    Coherent Time-Domain Ridge Harmonic Subspace Cancellation:
    Projects out exact amplitude & phase of m*f_br (m=1..7) across all channels
    with zero filter ringing.
    """
    t0 = t_grid - t_grid[0]
    cols = []
    notched_hz = []
    for m in range(1, max_harm + 1):
        fh = m * f_br
        if fh > 2.35:
            break
        ang = 2.0 * math.pi * fh * t0
        cols.append(np.cos(ang))
        cols.append(np.sin(ang))
        if HR_LOW - 0.10 <= fh <= HR_HIGH + 0.10:
            notched_hz.append(round(float(fh), 2))

    if not cols:
        return X, notched_hz

    B = np.column_stack(cols).astype(np.float32)
    if TORCH_AVAILABLE and torch is not None:
        with torch.no_grad():
            tB = torch.as_tensor(B, device=DEVICE)
            tX = torch.as_tensor(np.ascontiguousarray(X, dtype=np.float32), device=DEVICE)
            BtB = tB.T @ tB + 1e-3 * torch.eye(tB.shape[1], device=DEVICE)
            W = torch.linalg.solve(BtB, tB.T @ tX)
            X_clean = (tX - tB @ W).cpu().numpy().astype(np.float64)
            return X_clean, notched_hz
    else:
        B64 = B.astype(np.float64)
        BtB = B64.T @ B64 + 1e-3 * np.eye(B64.shape[1])
        W = np.linalg.solve(BtB, B64.T @ X)
        return X - B64 @ W, notched_hz


class VitalKalmanTracker:
    """
    1D Constant-Velocity Kalman Filter with Mahalanobis Innovation Gating
    and automatic multi-frame re-acquisition for real rate shifts.
    """

    def __init__(
        self,
        min_rate: float,
        max_rate: float,
        base_R: float,
        q_rate: float,
        gate_floor: float,
        init_conf: float,
        min_conf: float,
    ):
        self.min_rate = min_rate
        self.max_rate = max_rate
        self.base_R = base_R
        self.q_rate = q_rate
        self.gate_floor = gate_floor
        self.init_conf = init_conf
        self.min_conf = min_conf

        self.x = np.array([0.0, 0.0], dtype=np.float64)
        self.P = np.eye(2, dtype=np.float64) * 25.0
        self.initialized = False
        self.last_t = None
        self.last_good_t = 0.0
        self.outliers = deque(maxlen=4)
        self.status = "SEARCHING"

    def reset(self, status: str = "NO TARGET"):
        self.initialized = False
        self.outliers.clear()
        self.status = status

    def step(self, now: float, z: float, conf: float, gated: bool, empty: bool):
        if empty:
            self.reset("EMPTY ROOM")
            return 0.0, self.status

        dt = 0.15 if self.last_t is None else float(np.clip(now - self.last_t, 0.05, 1.0))
        self.last_t = now

        if self.initialized:
            F = np.array([[1.0, dt], [0.0, 0.80]], dtype=np.float64)
            Q = np.array([[self.q_rate * dt, 0.0], [0.0, self.q_rate * 0.25 * dt]], dtype=np.float64)
            self.x = F @ self.x
            self.x[0] = float(np.clip(self.x[0], self.min_rate, self.max_rate))
            self.P = F @ self.P @ F.T + Q

        if gated:
            self.status = "GATED: MOTION" if self.initialized else "WAIT: MOTION"
            return (float(self.x[0]) if self.initialized else 0.0), self.status

        valid_z = (self.min_rate <= z <= self.max_rate) and (conf >= self.min_conf)
        if not valid_z:
            if not self.initialized:
                self.status = "SEARCHING"
                return 0.0, self.status
            if (now - self.last_good_t) > 22.0:
                self.reset("SEARCHING")
                return 0.0, self.status
            self.status = "COASTING"
            return float(self.x[0]), self.status

        if not self.initialized:
            if conf >= self.init_conf:
                self.x = np.array([z, 0.0], dtype=np.float64)
                self.P = np.diag([16.0, 1.0])
                self.initialized = True
                self.last_good_t = now
                self.outliers.clear()
                self.status = "LOCKED"
                return float(self.x[0]), self.status
            self.status = "ACQUIRING"
            return 0.0, self.status

        # Mahalanobis Innovation Gating
        R = self.base_R / (max(conf, 0.15) ** 2)
        S = self.P[0, 0] + R
        innov = z - self.x[0]
        gate = max(self.gate_floor, 2.8 * math.sqrt(S))

        if abs(innov) <= gate:
            K = np.array([self.P[0, 0] / S, self.P[1, 0] / S], dtype=np.float64)
            self.x = self.x + K * innov
            self.x[0] = float(np.clip(self.x[0], self.min_rate, self.max_rate))
            I_KH = np.eye(2) - np.outer(K, np.array([1.0, 0.0]))
            self.P = I_KH @ self.P
            self.last_good_t = now
            self.outliers.clear()
            self.status = "LOCKED" if conf >= 0.45 else "TRACKING"
        else:
            if conf >= self.init_conf:
                self.outliers.append(z)
                if len(self.outliers) == 4 and (max(self.outliers) - min(self.outliers)) <= self.gate_floor:
                    self.x = np.array([float(np.median(self.outliers)), 0.0], dtype=np.float64)
                    self.P = np.diag([16.0, 1.0])
                    self.last_good_t = now
                    self.outliers.clear()
                    self.status = "RE-LOCKED"
                else:
                    self.status = "TRACKING"
            else:
                self.status = "COASTING"

        return float(self.x[0]), self.status


class AdvancedCSIEngine:
    """
    Dual-Speed Physics-Based CSI Radar Engine:
      - Fast Path (per-packet @ 100 Hz): Locked-reference Complex CSI Ratio, MTI clutter
        subtraction, zero-lag Doppler perturbation & complex phasor ring buffers.
      - Spectral Path (background thread @ ~8-9 Hz on CUDA GPU / SIMD):
        1. Marchenko-Pastur Eigenvalue Separation (Doppler 2.5-24 Hz) + 4-State Hysteresis
        2. Anti-Aliased Decimation (100 -> 25 Hz) + Detrend + Hampel
        3. Breathing: SVD + Wiener-Khinchin ACF + CFAR SNR
        4. Heartbeat: Coherent GPU Harmonic Subspace Stripping + Forward-Backward Hankel MUSIC + ACF
        5. 1D Constant-Velocity Kalman Filters with Mahalanobis Gating
    """

    def __init__(self):
        self.lock = threading.Lock()
        self.timestamps = deque(maxlen=MAX_RAW_PKTS)
        self.amps = deque(maxlen=MAX_RAW_PKTS)
        self.ratio_re = deque(maxlen=MAX_RAW_PKTS)
        self.ratio_im = deque(maxlen=MAX_RAW_PKTS)

        # Fast-path 60 FPS oscilloscope rings
        self.fast_dop_ring = deque(maxlen=260)
        self.fast_phasor_ring = deque(maxlen=150)
        self.clutter_amp = None
        self.doppler_dir = np.ones(NUM_SC, dtype=np.float64) / math.sqrt(NUM_SC)

        # Subcarrier layout & locked phase reference
        self.active_sc = SC_SHIFTED
        self.layout_name = "Auto-Detecting..."
        self.layout_locked = False
        self.layout_probe = []
        self.ref_idx = None
        self.ref_probe = []

        # RF Telemetry
        self.rssi = -50
        self.noise_floor = -94
        self.rf_snr = 44
        self.channel = 0
        self.esp_ip = "waiting..."
        self.proto_mode = "Waiting"
        self.pkt_count = 0

        # Calibration & Motion Hysteresis
        self.sensitivity = 1.0
        self.calibrating_until = 0.0
        self.cal_motion_samples = []
        self.cal_vital_samples = []
        self.base_motion = 0.012
        self.base_vital = 0.008
        self.user_calibrated = False
        self.motion_hist = deque(maxlen=1100)   # ~2 min of DSP cycles -> adaptive noise floor
        self.last_active_t = time.time()
        self.last_micro_t = time.time()
        self.vital_leak = 0.0
        self.last_present_t = 0.0
        self.hr_hist = deque(maxlen=10)         # 1 Hz history of raw BPM estimates (consistency gate)
        self.hr_hist_t = 0.0
        self.motion_ema = 0.0
        self.motion_state = "WAIT BUFFER"
        self.motion_state_since = time.time()
        self.last_event_state = None
        self.events = deque(maxlen=24)

        # Kalman Trackers
        self.br_tracker = VitalKalmanTracker(
            min_rate=7.5, max_rate=32.0, base_R=2.2, q_rate=0.08,
            gate_floor=3.5, init_conf=0.30, min_conf=0.22
        )
        self.hr_tracker = VitalKalmanTracker(
            min_rate=51.0, max_rate=126.0, base_R=14.0, q_rate=0.35,
            gate_floor=8.5, init_conf=0.55, min_conf=0.35
        )

        # CSV Recording
        self.recording = False
        self.csv_file = None
        self.csv_writer = None
        self.csv_path = ""
        self.csv_rows = 0

        self.dsp_ms = 0.0
        self.metrics_seq = 0
        self.latest_metrics = self._empty_metrics()
        self.add_event(f"Advanced DSP Engine online: {ENGINE_NAME}")

    def _empty_metrics(self):
        return {
            "engine": ENGINE_NAME,
            "proto": self.proto_mode,
            "layout": self.layout_name,
            "fps": 0.0,
            "dsp_ms": 0.0,
            "rssi": -50,
            "noise_floor": -94,
            "rf_snr": 44,
            "channel": 0,
            "pkt_count": 0,
            "esp_ip": "waiting...",
            "sensitivity": self.sensitivity,
            "motion_state": "WAIT BUFFER",
            "motion_vel": 0.0,
            "motion_thresh": 0.028,
            "motion_scr": 1.0,
            "vital_scr": 1.0,
            "calibrating": False,
            "br_rpm": 0.0,
            "br_conf": 0.0,
            "br_acf": 0.0,
            "br_snr_db": 0.0,
            "br_status": "SEARCHING",
            "hr_bpm": 0.0,
            "hr_conf": 0.0,
            "hr_acf": 0.0,
            "hr_music_snr": 0.0,
            "hr_status": "SEARCHING",
            "hr_notched": [],
            "buffer_sec": 0.0,
            "br_wave": [],
            "hr_wave": [],
            "hr_peaks": [],
            "spec_freqs": [],
            "spec_psd": [],
            "spec_music_freqs": [],
            "spec_music": [],
            "sc_profile": [0.0] * NUM_SC,
            "recording": False,
            "csv_path": "",
            "csv_rows": 0,
            "events": list(self.events),
        }

    def add_event(self, msg: str):
        ts_str = datetime.datetime.now().strftime("%H:%M:%S")
        self.events.appendleft(f"[{ts_str}] {msg}")

    def start_calibration(self, seconds: float = 5.0):
        with self.lock:
            self.cal_motion_samples = []
            self.cal_vital_samples = []
            self.calibrating_until = time.time() + seconds
            self.ref_idx = None
            self.ref_probe = []
            self.br_tracker.reset("CALIBRATING")
            self.hr_tracker.reset("CALIBRATING")
        self.add_event(f"Empty-room calibration started ({seconds:.0f}s) — step out of RF path.")

    def _eff_base_motion(self) -> float:
        """Calibrated baseline if the user ran 'Calibrate Empty Room'; otherwise the quietest
        15th-percentile level seen over the last ~2 min (self-adapting noise floor)."""
        if self.user_calibrated or len(self.motion_hist) < 200:
            return self.base_motion
        floor = float(np.percentile(np.asarray(self.motion_hist, dtype=np.float64), 15))
        return float(np.clip(floor, 0.004, 0.25))

    def set_sensitivity(self, val: float):
        self.sensitivity = float(np.clip(val, 0.3, 2.5))
        self.add_event(f"Motion sensitivity set to {self.sensitivity:.1f}x")

    def toggle_recording(self):
        with self.lock:
            if not self.recording:
                fname = f"csi_capture_{time.strftime('%Y%m%d_%H%M%S')}.csv"
                self.csv_path = os.path.abspath(fname)
                self.csv_file = open(self.csv_path, "w", newline="")
                self.csv_writer = csv.writer(self.csv_file)
                header = ["ts_sec", "rssi", "noise_floor"] + [f"iq_{i}" for i in range(128)]
                self.csv_writer.writerow(header)
                self.csv_rows = 0
                self.recording = True
                self.add_event(f"Recording raw CSI -> {fname}")
            else:
                self.recording = False
                if self.csv_file:
                    self.csv_file.close()
                    self.csv_file = None
                    self.csv_writer = None
                self.add_event(f"Recording saved ({self.csv_rows} frames).")
            return {"recording": self.recording, "csv_path": self.csv_path, "rows": self.csv_rows}

    def push_iq(
        self,
        ts_sec: float,
        rssi: int,
        nf: int,
        iq_128: np.ndarray,
        proto: str,
        channel: int = 0,
    ):
        imag = iq_128[0::2].astype(np.float64)
        real = iq_128[1::2].astype(np.float64)
        H_all = real + 1j * imag
        mag_all = np.abs(H_all)

        # Auto-detect 52 active OFDM subcarriers once
        if not self.layout_locked:
            self.layout_probe.append(mag_all)
            if len(self.layout_probe) >= 20:
                med = np.median(np.vstack(self.layout_probe), axis=0)
                edge_p = float(np.mean(med[np.r_[1:6, 59:64]]))
                mid_p = float(np.mean(med[27:38])) + 1e-6
                if edge_p > mid_p * 1.5:
                    self.active_sc = SC_UNSHIFTED
                    self.layout_name = "20 MHz FFT-Order (52 SC)"
                else:
                    self.active_sc = SC_SHIFTED
                    self.layout_name = "HT Shifted (52 SC)"
                self.layout_locked = True
                self.add_event(f"Subcarrier map locked: {self.layout_name}")

        H = H_all[self.active_sc]
        mag = np.abs(H)
        l2 = float(np.linalg.norm(mag)) + 1e-6
        amp_norm = mag / l2

        # Lock onto strongest stable reference subcarrier (eliminates frame-to-frame phase jumps)
        if self.ref_idx is None:
            self.ref_probe.append(mag)
            if len(self.ref_probe) >= 25:
                med_sc = np.median(np.vstack(self.ref_probe), axis=0)
                self.ref_idx = int(np.argmax(med_sc))
                self.add_event(f"Phase reference locked to Subcarrier #{self.ref_idx}")
            ref_i = int(np.argmax(mag)) if self.ref_idx is None else self.ref_idx
        else:
            ref_i = self.ref_idx

        Href = H[ref_i]
        # AGC-free, CFO-free Complex CSI Ratio
        ratio = (H * np.conj(Href)) / (l2 * (abs(Href) + 1e-6))

        # Fast-path zero-lag Doppler perturbation & MTI complex phasor
        if self.clutter_amp is None:
            self.clutter_amp = amp_norm.copy()
        else:
            self.clutter_amp = 0.96 * self.clutter_amp + 0.04 * amp_norm
        dyn = amp_norm - self.clutter_amp
        fast_dop = float(np.dot(dyn, self.doppler_dir))

        phasor_pt = (
            float(np.mean(ratio.real[10:42])),
            float(np.mean(ratio.imag[10:42])),
        )

        with self.lock:
            # Handle ESP32 reboot timestamp jump cleanly
            if self.timestamps and (ts_sec < self.timestamps[-1] - 1.0 or ts_sec > self.timestamps[-1] + 5.0):
                self.timestamps.clear()
                self.amps.clear()
                self.ratio_re.clear()
                self.ratio_im.clear()
                self.add_event("Timestamp jump detected — buffers reset")

            self.timestamps.append(ts_sec)
            self.amps.append(amp_norm)
            self.ratio_re.append(ratio.real)
            self.ratio_im.append(ratio.imag)
            self.fast_dop_ring.append(fast_dop)
            self.fast_phasor_ring.append(phasor_pt)
            self.rssi = rssi
            self.noise_floor = nf
            self.rf_snr = rssi - nf
            self.channel = channel
            self.proto_mode = proto
            self.pkt_count += 1

            if self.recording and self.csv_writer is not None:
                self.csv_writer.writerow([f"{ts_sec:.6f}", rssi, nf] + iq_128.tolist())
                self.csv_rows += 1

    def pop_fast_stream(self):
        """Returns latest fast-path oscilloscope samples for 60 FPS HUD rendering."""
        with self.lock:
            dop = list(self.fast_dop_ring)[-200:]
            ph = list(self.fast_phasor_ring)[-130:]
        if len(ph) >= 5:
            arr = np.array(ph, dtype=np.float64)
            arr -= np.mean(arr, axis=0, keepdims=True)
            scale = float(np.max(np.abs(arr))) + 1e-6
            ph_norm = [[round(float(r[0] / scale), 3), round(float(r[1] / scale), 3)] for r in arr]
        else:
            ph_norm = []
        return {
            "dop_wave": [round(float(v), 5) for v in dop],
            "phasor": ph_norm,
        }

    def compute_dsp_cycle(self):
        """Runs full GPU/SIMD advanced DSP cycle (~8-9 Hz on background thread)."""
        t_start = time.perf_counter()
        with self.lock:
            n_raw = len(self.timestamps)
            if n_raw < 50:
                m = self._empty_metrics()
                m["esp_ip"] = self.esp_ip
                m["proto"] = self.proto_mode
                m["rssi"] = self.rssi
                m["noise_floor"] = self.noise_floor
                m["rf_snr"] = self.rf_snr
                m["channel"] = self.channel
                m["pkt_count"] = self.pkt_count
                m["recording"] = self.recording
                m["csv_path"] = self.csv_path
                m["csv_rows"] = self.csv_rows
                m["events"] = list(self.events)
                self.latest_metrics = m
                self.metrics_seq += 1
                return
            ts = np.array(self.timestamps, dtype=np.float64)
            amps = np.array(self.amps, dtype=np.float64)
            r_re = np.array(self.ratio_re, dtype=np.float64)
            r_im = np.array(self.ratio_im, dtype=np.float64)
            rssi = self.rssi
            nf = self.noise_floor
            rf_snr = self.rf_snr
            ch = self.channel
            pkt_count = self.pkt_count
            esp_ip = self.esp_ip
            proto = self.proto_mode
            cal_until = self.calibrating_until
            rec = self.recording
            csv_p = self.csv_path
            csv_r = self.csv_rows

        # Strictly increasing timestamps
        valid = np.r_[True, np.diff(ts) > 1e-5]
        ts, amps, r_re, r_im = ts[valid], amps[valid], r_re[valid], r_im[valid]
        duration = float(ts[-1] - ts[0])
        if duration < 1.2:
            return

        fps = float(np.sum(ts >= ts[-1] - 2.0) / min(2.0, duration))
        now = time.time()

        # =====================================================================
        # STAGE 1: DOPPLER (2.5-24 Hz) + MARCHENKO-PASTUR EIGENVALUE MOTION
        # =====================================================================
        dop_win = min(duration, 1.3)
        t_fast = np.arange(ts[-1] - dop_win, ts[-1], 1.0 / FS_FAST)
        amp_fast = np.column_stack([np.interp(t_fast, ts, amps[:, c]) for c in range(NUM_SC)])
        amp_fast_dt = detrend(amp_fast, axis=0, type="linear")
        amp_fast_clean = vectorized_hampel(amp_fast_dt, size=5, n_sigmas=3.5)

        if amp_fast_clean.shape[0] >= 60:
            dop_sig = sosfiltfilt(SOS_DOP_100, amp_fast_clean, axis=0)
            dop_eval = dop_sig[-min(100, dop_sig.shape[0]):]
            evals, evecs = gpu_covariance_eigs(dop_eval)
            lam1, lam_edge, motion_scr = robust_scr(dop_eval, evals)

            # Smoothly track leading spatial Doppler eigenvector for fast scope
            v1 = evecs[:, -1]
            if float(np.dot(v1, self.doppler_dir)) < 0:
                v1 = -v1
            self.doppler_dir = 0.85 * self.doppler_dir + 0.15 * v1
            self.doppler_dir /= (float(np.linalg.norm(self.doppler_dir)) + 1e-9)

            # Noise-subtracted coherent Doppler velocity
            coherent_dop = math.sqrt(max(lam1 - 1.8 * lam_edge, 0.0))
            coherence_weight = float(np.clip((motion_scr - 1.6) / 1.5, 0.10, 2.5))

            # Macro posture-shift speed (catches slow lean/arm moves < 2.5 Hz)
            if amp_fast.shape[0] >= 100:
                shift = float(np.linalg.norm(np.mean(amp_fast[-40:], axis=0) - np.mean(amp_fast[-100:-60], axis=0)))
            else:
                shift = 0.0

            # Breathing itself moves the slow amplitude mean; only count shift beyond that allowance
            shift_x = max(shift - 2.8 * self.vital_leak, 0.0)
            raw_motion_vel = coherent_dop * coherence_weight + 0.30 * shift_x
        else:
            raw_motion_vel = 0.0
            motion_scr = 1.0

        self.motion_ema = 0.60 * self.motion_ema + 0.40 * raw_motion_vel
        self.motion_hist.append(self.motion_ema)

        # Time since the last ACTIVE-level / MICRO-level motion (thresholds from adaptive floor)
        _t_micro = (self._eff_base_motion() * 2.3) / self.sensitivity
        _t_act = _t_micro * 2.6
        if self.motion_ema > _t_act * 0.72:
            self.last_active_t = now
        if self.motion_ema > _t_micro * 0.75:
            self.last_micro_t = now
        quiet_active = now - self.last_active_t
        quiet_micro = now - self.last_micro_t

        # =====================================================================
        # STAGE 2: ANTI-ALIASED 100 -> 25 Hz DECIMATION + BREATHING ENGINE
        # =====================================================================
        vital_scr = 1.0
        vital_energy = 0.0
        br_rpm_raw, br_conf, br_acf, br_snr_db = 0.0, 0.0, 0.0, 0.0
        hr_bpm_raw, hr_conf, hr_acf, hr_music_snr = 0.0, 0.0, 0.0, 0.0
        hr_notched = []
        br_wave_out, hr_wave_out, hr_peaks_out = [], [], []
        spec_freqs_out, spec_psd_out, spec_music_out = [], [], []
        f_br_est = 0.0

        has_vital_window = duration >= 6.0 and fps >= 15.0
        # Vitals use only the motion-free tail of the buffer (never data from a motion burst)
        quiet_ok = (quiet_active - 0.6) >= MIN_VITAL_SEC
        win_sec = min(duration, WINDOW_SEC, max(quiet_active - 0.6, 6.0))
        n25 = 0
        X_clean = None
        t_25 = None
        freqs_v = None
        win_h = None
        nfft = 4096
        sp_br_full = None
        br_mask = None

        if has_vital_window:
            t_100 = np.arange(ts[-1] - win_sec, ts[-1], 1.0 / FS_FAST)
            X_100 = np.empty((len(t_100), NUM_SC * 3), dtype=np.float64)
            for c in range(NUM_SC):
                X_100[:, c] = np.interp(t_100, ts, amps[:, c])
                X_100[:, NUM_SC + c] = np.interp(t_100, ts, r_re[:, c])
                X_100[:, 2 * NUM_SC + c] = np.interp(t_100, ts, r_im[:, c])

            # Anti-alias lowpass @ 10 Hz then decimate 4x -> 25 Hz
            X_25 = sosfiltfilt(SOS_AA_100, X_100, axis=0)[::DECIM]
            t_25 = t_100[::DECIM]
            n25 = X_25.shape[0]

            if n25 >= 140:
                X_dt = detrend(X_25, axis=0, type="linear")
                X_clean = vectorized_hampel(X_dt, size=7, n_sigmas=3.5)

                # --- BREATHING (0.12 - 0.55 Hz) ---
                X_br = sosfiltfilt(SOS_BR_25, X_clean, axis=0)

                # Spatial Coherence across 52 amplitudes in breathing band (Empty vs Present)
                ev_v, _ = gpu_covariance_eigs(X_br[:, :NUM_SC])
                # Narrow-band breathing energy cannot be told from narrow-band noise by shape alone,
                # so presence is judged against the calibrated empty-room baseline (x-times baseline).
                vital_energy = math.sqrt(max(float(ev_v[-1]), 0.0))
                vital_scr = vital_energy / max(self.base_vital, 1e-4)
                if self.motion_state != "ACTIVE MOTION":
                    self.vital_leak = 0.9 * self.vital_leak + 0.1 * min(vital_energy, 0.03)

                win_h = np.hanning(n25)[:, None]
                nfft = 4096
                freqs_v = np.fft.rfftfreq(nfft, d=1.0 / FS_VITAL)
                br_mask = (freqs_v >= BR_LOW) & (freqs_v <= BR_HIGH)
                f_br_band = freqs_v[br_mask]

                spec_all = np.abs(np.fft.rfft((X_br - np.mean(X_br, axis=0)) * win_h, n=nfft, axis=0)) ** 2
                spec_br = spec_all[br_mask, :]
                acf_br_all = batched_acf_wiener(X_br)
                lag_br_min = max(1, round(FS_VITAL / BR_HIGH))
                lag_br_max = min(n25 // 2, round(FS_VITAL / BR_LOW))

                ch_scores_br = np.zeros(X_br.shape[1], dtype=np.float64)
                if lag_br_max > lag_br_min:
                    acf_peak_br = np.clip(np.max(acf_br_all[lag_br_min:lag_br_max + 1, :], axis=0), 0.0, 1.0)
                    spec_peak_br = np.max(spec_br, axis=0)
                    spec_med_br = np.median(spec_br, axis=0) + 1e-12
                    cfar_br_ch = np.clip(np.log10((spec_peak_br + 1e-12) / spec_med_br) / 2.2, 0.0, 1.0)
                    ch_scores_br = 0.55 * acf_peak_br + 0.45 * cfar_br_ch

                top_br = np.argsort(ch_scores_br)[-16:]
                br_pcs = gpu_svd_pc(X_br[:, top_br], k=2)

                # Evaluate PC1 and PC2 so slow residual drift never hides true breathing
                best_br_sig = br_pcs[:, 0]
                best_br_metric = -1.0
                for j in range(2):
                    s = br_pcs[:, j]
                    ac = batched_acf_wiener(s[:, None])[:, 0]
                    ac_p = float(np.clip(np.max(ac[lag_br_min:lag_br_max + 1]), 0.0, 1.0)) if lag_br_max > lag_br_min else 0.0
                    sp = np.abs(np.fft.rfft((s - np.mean(s)) * win_h[:, 0], n=nfft)) ** 2
                    sp_b = sp[br_mask]
                    snr_lin = float(np.max(sp_b) / (np.median(sp_b) + 1e-12))
                    score = ac_p * math.log1p(snr_lin)
                    if score > best_br_metric:
                        best_br_metric = score
                        best_br_sig = s

                sp_br_full = np.abs(np.fft.rfft((best_br_sig - np.mean(best_br_sig)) * win_h[:, 0], n=nfft)) ** 2
                sp_br_b = sp_br_full[br_mask]
                acf_br_sig = batched_acf_wiener(best_br_sig[:, None])[:, 0]

                lags_for_f = np.clip(np.round(FS_VITAL / f_br_band).astype(int), 1, n25 - 1)
                acf_at_f = np.clip(acf_br_sig[lags_for_f], 0.0, 1.0)
                weighted_br = sp_br_b * (0.20 + 0.80 * acf_at_f)

                pk_i = int(np.argmax(weighted_br))
                f_br_est = float(f_br_band[pk_i])
                br_rpm_raw = f_br_est * 60.0
                br_acf = float(acf_at_f[pk_i])

                bg_mask = np.abs(f_br_band - f_br_est) > 0.05
                bg_med = float(np.median(sp_br_b[bg_mask])) if np.any(bg_mask) else float(np.median(sp_br_b))
                br_snr_db = float(10.0 * math.log10((sp_br_b[pk_i] + 1e-12) / (bg_med + 1e-12)))

                snr_term = float(np.clip((br_snr_db - 6.0) / 14.0, 0.0, 1.0))
                acf_term = float(np.clip((br_acf - 0.18) / 0.55, 0.0, 1.0))
                scr_term = float(np.clip((vital_scr - 1.0) / 2.5, 0.0, 1.0))
                br_conf = float(np.clip(snr_term * 0.40 + acf_term * 0.45 + scr_term * 0.15, 0.0, 1.0))
                if br_acf < 0.20:
                    br_conf *= 0.35
                br_conf *= float(np.clip((vital_scr - 0.9) / 0.8, 0.15, 1.0))

                br_tail = best_br_sig[-int(12 * FS_VITAL):]
                br_tail = br_tail - np.mean(br_tail)
                br_tail = br_tail / (float(np.max(np.abs(br_tail))) + 1e-8)
                br_wave_out = [round(float(v), 3) for v in br_tail[::2]]

        # =====================================================================
        # CALIBRATION & 4-STATE HYSTERESIS CLASSIFICATION
        # =====================================================================
        is_calibrating = now < cal_until
        if is_calibrating:
            self.cal_motion_samples.append(self.motion_ema)
            if vital_energy > 0:
                self.cal_vital_samples.append(vital_energy)
            self.motion_state = "CALIBRATING"
            thresh_micro = (self.base_motion * 2.3) / self.sensitivity
        else:
            if self.cal_motion_samples:
                self.base_motion = max(float(np.percentile(self.cal_motion_samples, 95)), 0.004)
                self.user_calibrated = True
                self.cal_motion_samples = []
                if self.cal_vital_samples:
                    self.base_vital = max(float(np.percentile(self.cal_vital_samples, 95)), 0.003)
                    self.cal_vital_samples = []
                self.add_event(
                    f"Baseline locked: motion={self.base_motion:.4f}, vital={self.base_vital:.4f}"
                )

            thresh_micro = (self._eff_base_motion() * 2.3) / self.sensitivity
            thresh_active = thresh_micro * 2.6

            prev = self.motion_state
            hold_elapsed = (now - self.motion_state_since) >= 0.35

            if self.motion_ema > thresh_active:
                new_state = "ACTIVE MOTION"
            elif prev == "ACTIVE MOTION" and self.motion_ema > thresh_active * 0.72:
                new_state = "ACTIVE MOTION"
            elif self.motion_ema > thresh_micro:
                new_state = "MICRO-MOTION"
            elif prev == "MICRO-MOTION" and self.motion_ema > thresh_micro * 0.75:
                new_state = "MICRO-MOTION"
            else:
                human_present = (
                    (vital_scr >= 1.5)
                    or (br_conf >= 0.35 and br_acf >= 0.28 and vital_scr >= 1.15)
                )
                if human_present:
                    self.last_present_t = now
                elif (now - self.last_present_t) < EMPTY_HOLD_SEC:
                    human_present = True   # just moved / settling: don't flicker to EMPTY and reset trackers
                new_state = "STILL (PRESENT)" if human_present else "EMPTY / NO TARGET"

            if new_state in ("ACTIVE MOTION", "MICRO-MOTION"):
                self.last_present_t = now

            if new_state != prev and (hold_elapsed or new_state == "ACTIVE MOTION"):
                self.motion_state = new_state
                self.motion_state_since = now
                if new_state != self.last_event_state:
                    self.last_event_state = new_state
                    self.add_event(f"State -> {new_state} (Vel={self.motion_ema:.4f}, SCR={motion_scr:.1f})")

        is_empty = self.motion_state == "EMPTY / NO TARGET"
        vitals_gated = is_calibrating or (not has_vital_window) or (not quiet_ok)
        hr_clean = quiet_micro >= HR_QUIET_SEC
        hr_gated = vitals_gated or (not hr_clean)

        # =====================================================================
        # STAGE 3: HEARTBEAT ENGINE (HARMONIC SUBSPACE STRIP + GPU MUSIC + ACF)
        # =====================================================================
        if (
            has_vital_window
            and n25 >= 140
            and (not hr_gated)
            and (not is_empty)
            and X_clean is not None
            and t_25 is not None
            and freqs_v is not None
            and win_h is not None
            and sp_br_full is not None
            and br_mask is not None
        ):
            # 1. High-pass @ 0.70 Hz to strip breathing fundamental
            X_hp = sosfiltfilt(SOS_HP_HR_25, X_clean, axis=0)

            # 2. Coherent Time-Domain Breathing Harmonic Subspace Cancellation (GPU)
            if f_br_est >= BR_LOW and br_conf >= 0.22:
                X_noharm, hr_notched = gpu_strip_breathing_harmonics(X_hp, t_25, f_br_est, max_harm=7)
            else:
                X_noharm, hr_notched = X_hp, []

            # 3. Zero-phase Cardiac Bandpass (0.85 - 2.10 Hz)
            X_hr = sosfiltfilt(SOS_HR_25, X_noharm, axis=0)

            # 4. Batched Spectral CFAR + ACF Periodicity Channel Selection
            hr_mask = (freqs_v >= HR_LOW) & (freqs_v <= HR_HIGH)
            spec_hr_all = np.abs(np.fft.rfft((X_hr - np.mean(X_hr, axis=0)) * win_h, n=nfft, axis=0)) ** 2
            spec_hr_b = spec_hr_all[hr_mask, :]
            acf_hr_all = batched_acf_wiener(X_hr)
            lag_hr_min = max(1, round(FS_VITAL / HR_HIGH))
            lag_hr_max = min(n25 // 2, round(FS_VITAL / HR_LOW))

            acf_peak_hr = np.clip(np.max(acf_hr_all[lag_hr_min:lag_hr_max + 1, :], axis=0), 0.0, 1.0)
            spec_pk_hr = np.max(spec_hr_b, axis=0)
            spec_md_hr = np.median(spec_hr_b, axis=0) + 1e-12
            cfar_hr_ch = np.clip(np.log10((spec_pk_hr + 1e-12) / spec_md_hr) / 1.8, 0.0, 1.0)
            ch_scores_hr = 0.60 * acf_peak_hr + 0.40 * cfar_hr_ch

            top_hr = np.argsort(ch_scores_hr)[-18:]
            hr_pcs = gpu_svd_pc(X_hr[:, top_hr], k=2)

            # Evaluate PC1 & PC2 with CUDA Forward-Backward Hankel MUSIC + Welch + ACF
            best_hr_sig = hr_pcs[:, 0]
            best_hr_tuple = None
            best_hr_obj = -1.0

            for j in range(2):
                s = hr_pcs[:, j]
                s_mus = s[-int(14 * FS_VITAL):]
                p_music = gpu_fb_music_cardiac(s_mus, sig_dim=4)

                sp_s = np.abs(np.fft.rfft((s - np.mean(s)) * win_h[:, 0], n=nfft)) ** 2
                psd_grid = np.interp(HR_MUSIC_FREQS, freqs_v, sp_s)

                ac_s = batched_acf_wiener(s[:, None])[:, 0]
                lags_hr = np.clip(np.round(FS_VITAL / HR_MUSIC_FREQS).astype(int), 1, n25 - 1)
                acf_grid = np.clip(ac_s[lags_hr], 0.0, 1.0)

                p_mus_log = np.log1p(p_music / (float(np.median(p_music)) + 1e-9))
                psd_norm = psd_grid / (float(np.max(psd_grid)) + 1e-12)
                mus_norm = p_mus_log / (float(np.max(p_mus_log)) + 1e-12)
                fused = psd_norm * (0.35 + 0.65 * mus_norm) * (0.20 + 0.80 * acf_grid)

                idx_pk = int(np.argmax(fused))
                f_cand = float(HR_MUSIC_FREQS[idx_pk])
                acf_val = float(acf_grid[idx_pk])
                mus_snr = float(p_music[idx_pk] / (float(np.median(p_music)) + 1e-9))
                psd_snr_db = float(10.0 * math.log10((psd_grid[idx_pk] + 1e-12) / (float(np.median(psd_grid)) + 1e-12)))

                obj = acf_val * math.log1p(mus_snr) * max(psd_snr_db, 0.0)
                if obj > best_hr_obj:
                    best_hr_obj = obj
                    best_hr_sig = s
                    best_hr_tuple = (f_cand, acf_val, mus_snr, psd_snr_db, p_music, sp_s)

            if best_hr_tuple is not None:
                f_hr_est, hr_acf, hr_music_snr, hr_psd_db, p_music_best, sp_hr_best = best_hr_tuple
                hr_bpm_raw = f_hr_est * 60.0

                acf_c = float(np.clip((hr_acf - 0.16) / 0.45, 0.0, 1.0))
                mus_c = float(np.clip((math.log10(max(hr_music_snr, 1.0)) - 0.45) / 1.35, 0.0, 1.0))
                psd_c = float(np.clip((hr_psd_db - 5.0) / 11.0, 0.0, 1.0))
                hr_conf = float(np.clip(0.45 * acf_c + 0.35 * mus_c + 0.20 * psd_c, 0.0, 1.0))

                if self.motion_state == "MICRO-MOTION":
                    hr_conf *= 0.65
                if any(abs(f_hr_est - fh) < 0.025 for fh in hr_notched):
                    hr_conf *= 0.70
                if hr_acf < 0.18:
                    hr_conf *= 0.30

                # Temporal-consistency gate: a real pulse gives the same BPM second after second;
                # noise peaks wander. Sample the estimate at 1 Hz and require agreement within +/-5 BPM.
                if (now - self.hr_hist_t) >= 1.0:
                    self.hr_hist.append(hr_bpm_raw)
                    self.hr_hist_t = now
                if len(self.hr_hist) >= 6:
                    _h = np.asarray(self.hr_hist, dtype=np.float64)
                    _frac = float(np.mean(np.abs(_h - np.median(_h)) <= 5.0))
                    hr_conf *= float(np.clip((_frac - 0.5) / 0.4, 0.0, 1.0))
                else:
                    hr_conf = 0.0

                # 5-second cardiac waveform + detected beat markers
                hr_tail = best_hr_sig[-int(5 * FS_VITAL):]
                hr_tail = hr_tail - np.mean(hr_tail)
                hr_tail = hr_tail / (float(np.max(np.abs(hr_tail))) + 1e-8)
                peaks, _ = find_peaks(hr_tail, distance=int(0.42 * FS_VITAL), prominence=0.25)
                hr_wave_out = [round(float(v), 3) for v in hr_tail]
                hr_peaks_out = [int(p) for p in peaks]

                # Combined 0.10 - 2.20 Hz spectrum + GPU MUSIC overlay
                disp_mask = (freqs_v >= 0.10) & (freqs_v <= 2.20)
                f_disp = freqs_v[disp_mask]
                br_norm = sp_br_full[disp_mask] / (float(np.max(sp_br_full[br_mask])) + 1e-12)
                hr_norm = sp_hr_best[disp_mask] / (float(np.max(sp_hr_best[hr_mask])) + 1e-12)
                comb_psd = np.where(f_disp < 0.68, br_norm, hr_norm)
                spec_freqs_out = [round(float(v), 3) for v in f_disp[::2]]
                spec_psd_out = [round(float(v), 3) for v in comb_psd[::2]]

                pm_log = np.log1p(p_music_best / (float(np.median(p_music_best)) + 1e-9))
                pm_norm = pm_log / (float(np.max(pm_log)) + 1e-12)
                spec_music_out = [round(float(v), 3) for v in pm_norm[::2]]

        # =====================================================================
        # STAGE 4: 1D CONSTANT-VELOCITY KALMAN TRACKING
        # =====================================================================
        br_rpm_kf, br_status = self.br_tracker.step(now, br_rpm_raw, br_conf, vitals_gated, is_empty)
        if hr_gated or is_empty:
            self.hr_hist.clear()
        hr_bpm_kf, hr_status = self.hr_tracker.step(now, hr_bpm_raw, hr_conf, hr_gated, is_empty)
        settle_s = max(0.0, MIN_VITAL_SEC + 0.6 - quiet_active)
        if (not is_calibrating) and has_vital_window and (not is_empty):
            if not quiet_ok:
                br_status = f"SETTLING {settle_s:.0f}s"
                hr_status = f"SETTLING {settle_s:.0f}s"
            elif not hr_clean:
                hr_status = f"HOLD STILL {max(HR_QUIET_SEC - quiet_micro, 0.0):.0f}s"

        self.dsp_ms = (time.perf_counter() - t_start) * 1000.0

        self.latest_metrics = {
            "engine": ENGINE_NAME,
            "proto": proto,
            "layout": self.layout_name,
            "fps": round(fps, 1),
            "dsp_ms": round(self.dsp_ms, 1),
            "rssi": rssi,
            "noise_floor": nf,
            "rf_snr": rf_snr,
            "channel": ch,
            "pkt_count": pkt_count,
            "esp_ip": esp_ip,
            "sensitivity": round(self.sensitivity, 2),
            "motion_state": self.motion_state,
            "motion_vel": round(float(self.motion_ema), 4),
            "motion_thresh": round(float(thresh_micro), 4),
            "motion_scr": round(float(motion_scr), 1),
            "vital_scr": round(float(vital_scr), 1),
            "calibrating": is_calibrating,
            "br_rpm": round(float(br_rpm_kf), 1),
            "br_conf": round(float(br_conf * 100.0), 0),
            "br_acf": round(float(br_acf * 100.0), 0),
            "br_snr_db": round(float(max(br_snr_db, 0.0)), 1),
            "br_status": br_status,
            "hr_bpm": round(float(hr_bpm_kf), 0),
            "hr_conf": round(float(hr_conf * 100.0), 0),
            "hr_acf": round(float(hr_acf * 100.0), 0),
            "hr_music_snr": round(float(hr_music_snr), 1),
            "hr_status": hr_status,
            "hr_notched": hr_notched,
            "buffer_sec": round(float(min(duration, WINDOW_SEC)), 1),
            "vital_win_sec": round(float(win_sec), 1),
            "quiet_sec": round(float(quiet_active), 1),
            "br_wave": br_wave_out,
            "hr_wave": hr_wave_out,
            "hr_peaks": hr_peaks_out,
            "spec_freqs": spec_freqs_out,
            "spec_psd": spec_psd_out,
            "spec_music_freqs": [round(float(v), 3) for v in HR_MUSIC_FREQS[::2]],
            "spec_music": spec_music_out,
            "sc_profile": [round(float(v), 4) for v in amps[-1]],
            "recording": rec,
            "csv_path": csv_p,
            "csv_rows": csv_r,
            "events": list(self.events),
        }
        self.metrics_seq += 1


engine = AdvancedCSIEngine()


def dsp_background_worker():
    """Runs heavy GPU/SIMD spectral & Kalman cycle every ~110 ms without stalling fast path."""
    while True:
        t0 = time.perf_counter()
        try:
            engine.compute_dsp_cycle()
        except Exception as e:
            print(f"[DSP Error] {e}")
        elapsed = time.perf_counter() - t0
        time.sleep(max(0.02, 0.11 - elapsed))


def udp_pumper_worker(fixed_ip: str | None):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    payload = b"CSI_POKE_HT20_PAYLOAD_0123456789"
    while True:
        target = fixed_ip or (
            engine.esp_ip if engine.esp_ip not in ("waiting...", "SIMULATOR (100 Hz)") else None
        )
        if target:
            try:
                sock.sendto(payload, (target, UDP_POKE_PORT))
            except OSError:
                pass
        time.sleep(0.02)


def handle_ascii_line(line: str):
    if not line:
        return
    if line.startswith("[LOG]"):
        print(line)
    elif line.startswith("ESP_IP,"):
        ip = line.split(",", 1)[1].strip()
        if ip and ip != "0.0.0.0":
            engine.esp_ip = ip
    elif line.startswith("CSI,"):
        parts = line.split(",")
        if len(parts) == 131:
            try:
                ts_sec = int(parts[1]) * 1e-6
                rssi = int(parts[2])
                iq = np.array([int(x) for x in parts[3:]], dtype=np.int8)
                engine.push_iq(ts_sec, rssi, -94, iq, proto="ASCII-50Hz")
            except ValueError:
                pass


def serial_reader_worker(port: str, baud: int):
    """
    Exact dual-protocol serial reader matched to esp32_s3_csi.ino:
      - 145-byte 100 Hz binary frames (0xAA 0x55 0xC5 0x11) with XOR checksum
      - Interleaved [LOG], ESP_IP, and legacy ASCII CSI lines
    """
    while True:
        ser = None
        try:
            ser = serial.Serial()
            ser.port = port
            ser.baudrate = baud
            ser.timeout = 0.02
            ser.dtr = False
            ser.rts = False
            ser.open()
            print(f"[Serial] Connected to {port} @ {baud} (Binary 100Hz + ASCII auto-detect)")
            engine.add_event(f"Serial connected on {port} @ {baud}")
            buf = bytearray()

            while True:
                waiting = ser.in_waiting
                chunk = ser.read(waiting if waiting > 0 else 1)
                if not chunk:
                    continue
                buf.extend(chunk)

                while len(buf) >= 4:
                    if buf[:4] == BIN_MAGIC:
                        if len(buf) < BIN_FRAME_SIZE:
                            break
                        frame = bytes(buf[:BIN_FRAME_SIZE])
                        chk = int(np.bitwise_xor.reduce(np.frombuffer(frame, dtype=np.uint8, offset=4, count=140)))
                        if chk == frame[144]:
                            del buf[:BIN_FRAME_SIZE]
                            unpacked = struct.unpack(BIN_UNPACK_FMT, frame[4:])
                            ts_sec = unpacked[0] * 1e-6
                            rssi = unpacked[1]
                            nf = unpacked[2]
                            ch = unpacked[3]
                            iq = np.array(unpacked[5:133], dtype=np.int8)
                            engine.push_iq(ts_sec, rssi, nf, iq, proto="BIN-100Hz", channel=ch)
                        else:
                            del buf[:1]
                    else:
                        idx_magic = buf.find(BIN_MAGIC)
                        idx_nl = buf.find(b"\n")
                        if idx_nl != -1 and (idx_magic == -1 or idx_nl < idx_magic):
                            line = bytes(buf[:idx_nl]).decode("ascii", errors="ignore").strip()
                            del buf[: idx_nl + 1]
                            handle_ascii_line(line)
                        elif idx_magic != -1:
                            del buf[:idx_magic]
                        else:
                            if len(buf) > 4096:
                                del buf[:-3]
                            break
        except Exception as e:
            print(f"[Serial] Reconnecting after error: {e}")
            time.sleep(2.0)
        finally:
            if ser and ser.is_open:
                ser.close()


def simulator_worker():
    """Realistic 100 Hz CSI simulator: Empty -> Still (15 RPM + 74 BPM + harmonics) -> Motion."""
    engine.esp_ip = "SIMULATOR (100 Hz)"
    engine.add_event("Running 100 Hz simulator (Empty -> 15 RPM + 74 BPM -> Motion)")
    t0 = time.perf_counter()
    rng = np.random.default_rng(7)
    base_amp = 18.0 + 5.0 * np.sin(np.linspace(0, 3.14, 64))
    base_phase = np.linspace(-1.4, 1.4, 64)
    sc_sens = np.sin(np.linspace(0.3, 4.8, 64))
    sc_sens[:6] = 0.0
    sc_sens[32] = 0.0
    sc_sens[59:] = 0.0

    next_tick = time.perf_counter()
    while True:
        t = time.perf_counter() - t0
        cycle = t % 48.0
        empty = cycle < 6.0
        moving = 39.0 <= cycle < 43.0

        if empty:
            br, hr, mot = 0.0, 0.0, 0.0
        else:
            ph_b = 2 * math.pi * (15.0 / 60.0) * t
            br = 0.70 * math.sin(ph_b) + 0.22 * math.sin(2 * ph_b + 0.4) + 0.09 * math.sin(3 * ph_b)
            hr = 0.065 * math.sin(2 * math.pi * (74.0 / 60.0) * t)
            mot = (3.8 * math.sin(2 * math.pi * 6.5 * t) * sc_sens) if moving else 0.0

        amp = base_amp + (br + 0.4 * hr) * sc_sens + mot + rng.normal(0, 0.14, 64)
        phase = base_phase + (0.08 * br + 0.035 * hr) * sc_sens + 0.45 * rng.normal(0, 1)
        real = np.clip(amp * np.cos(phase), -127, 127).astype(np.int8)
        imag = np.clip(amp * np.sin(phase), -127, 127).astype(np.int8)
        real[:6] = imag[:6] = real[32] = imag[32] = real[59:] = imag[59:] = 0

        iq = np.empty(128, dtype=np.int8)
        iq[0::2] = imag
        iq[1::2] = real
        engine.push_iq(t, -44, -94, iq, proto="SIM-100Hz", channel=6)

        next_tick += 1.0 / FS_FAST
        dt = next_tick - time.perf_counter()
        if dt > 0:
            time.sleep(dt)


# ================= FASTAPI + SILENT WINDOWS SOCKET HANDLER =================
@asynccontextmanager
async def lifespan(app_instance: FastAPI):
    loop = asyncio.get_running_loop()
    orig_handler = loop.get_exception_handler()

    def quiet_win_reset_handler(loop_obj, context):
        exc = context.get("exception")
        if isinstance(exc, ConnectionResetError):
            return
        if orig_handler:
            orig_handler(loop_obj, context)
        else:
            loop_obj.default_exception_handler(context)

    loop.set_exception_handler(quiet_win_reset_handler)
    yield


app = FastAPI(lifespan=lifespan)

DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>ESP32-S3 Advanced DSP &amp; GPU CSI Radar</title>
<style>
  :root {
    --bg: #070b12; --card: #0e1522; --border: #1d2a3f;
    --text: #e6edf3; --muted: #7f92b0;
    --cyan: #00e5ff; --green: #00e676; --amber: #ffab00; --red: #ff3d57; --magenta: #d500f9;
  }
  * { box-sizing: border-box; font-family: 'Segoe UI', system-ui, monospace; }
  body { margin: 0; background: var(--bg); color: var(--text); padding: 14px; }
  .top { display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; flex-wrap: wrap; gap: 10px; }
  .brand { display: flex; align-items: center; gap: 9px; }
  .live-dot { width: 10px; height: 10px; border-radius: 50%; background: var(--amber); box-shadow: 0 0 10px var(--amber); }
  .title { font-size: 18px; font-weight: 800; letter-spacing: 0.8px; color: var(--cyan); }
  .meta { display: flex; gap: 8px; align-items: center; font-size: 12px; color: var(--muted); flex-wrap: wrap; }
  .pill { background: var(--card); border: 1px solid var(--border); padding: 5px 10px; border-radius: 999px; }
  .pill b { color: var(--text); }
  button { background: #162338; color: var(--cyan); border: 1px solid var(--cyan); padding: 6px 12px; border-radius: 6px; cursor: pointer; font-weight: 600; font-size: 12px; }
  button:hover { background: #203454; }
  button.rec { border-color: var(--red); color: var(--red); }
  button.rec.active { background: var(--red); color: #fff; }
  .grid3 { display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; margin-bottom: 12px; }
  .grid2 { display: grid; grid-template-columns: 1.55fr 1fr; gap: 12px; margin-bottom: 12px; }
  .gridBot { display: grid; grid-template-columns: 2fr 1fr; gap: 12px; }
  @media (max-width: 1050px) { .grid3, .grid2, .gridBot { grid-template-columns: 1fr; } }
  .card { background: linear-gradient(180deg, var(--card) 0%, #0a101b 100%); border: 1px solid var(--border); border-radius: 10px; padding: 13px; }
  .head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; gap: 8px; flex-wrap: wrap; }
  .label { font-size: 11px; text-transform: uppercase; color: var(--muted); letter-spacing: 1px; font-weight: 700; }
  .badge { font-size: 11px; padding: 2px 8px; border-radius: 999px; background: #162235; border: 1px solid var(--border); color: #9bb1cf; }
  .big { font-size: 30px; font-weight: 800; line-height: 1.1; margin: 4px 0; }
  .sub { font-size: 11.5px; color: var(--muted); }
  .sub b { color: var(--text); }
  .bar-bg { width: 100%; height: 6px; background: #192436; border-radius: 4px; overflow: hidden; margin: 7px 0; }
  .bar-fill { height: 100%; transition: width 0.15s; }
  .slider-row { display: flex; align-items: center; gap: 8px; font-size: 11.5px; color: var(--muted); margin-top: 4px; }
  input[type=range] { flex: 1; accent-color: var(--cyan); cursor: pointer; }
  canvas { width: 100%; display: block; background: #06090f; border-radius: 6px; margin-top: 6px; border: 1px solid #141e2e; }
  .wave { height: 92px; }
  #specCanvas { height: 190px; }
  #phasorCanvas { height: 190px; }
  #wfCanvas { height: 180px; }
  .logbox { height: 180px; overflow-y: auto; background: #06090f; border: 1px solid #141e2e; border-radius: 6px; padding: 8px; font-size: 11px; color: #9db0ce; margin-top: 6px; line-height: 1.5; font-family: monospace; }
  .legend { display: flex; gap: 11px; font-size: 11px; color: var(--muted); flex-wrap: wrap; }
  .dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%; margin-right: 4px; }
</style>
</head>
<body>
  <div class="top">
    <div class="brand">
      <div id="liveDot" class="live-dot"></div>
      <div class="title">ESP32-S3 ADVANCED DSP + GPU WI-FI CSI RADAR</div>
    </div>
    <div class="meta">
      <span class="pill">Engine: <b id="eng">--</b></span>
      <span class="pill">CSI: <b id="fps">0.0</b> Hz (<span id="proto">--</span>)</span>
      <span class="pill">DSP: <b id="dspMs">0.0</b> ms</span>
      <span class="pill">RF SNR: <b id="snr">--</b> dB (<span id="rssi">--</span> dBm)</span>
      <button onclick="calibrate()">Calibrate Empty Room (5s)</button>
      <button id="recBtn" class="rec" onclick="toggleRec()">Record CSV</button>
    </div>
  </div>

  <div class="grid3">
    <!-- MOTION & PRESENCE -->
    <div class="card">
      <div class="head">
        <span class="label">Doppler + Spatial Coherence Motion</span>
        <span class="badge" id="scrBadge">Doppler SCR: 1.0</span>
      </div>
      <div class="big" id="mState">WAIT BUFFER</div>
      <div class="sub">Vel: <b id="mVel">0.0000</b> / Thresh: <b id="mThresh">0.0280</b> | Vital SCR: <b id="vScr">1.0</b></div>
      <div class="bar-bg"><div id="mBar" class="bar-fill" style="width:0%; background:var(--green);"></div></div>
      <div class="slider-row">
        <span>Sensitivity</span>
        <input id="sensSlider" type="range" min="0.3" max="2.5" step="0.1" value="1.0" oninput="setSens(this.value)">
        <b id="sensVal">1.0x</b>
      </div>
      <canvas id="dopCanvas" class="wave" width="520" height="92"></canvas>
    </div>

    <!-- BREATHING -->
    <div class="card">
      <div class="head">
        <span class="label">Breathing (Detrended SVD + ACF + Kalman)</span>
        <span class="badge" id="brStatus">SEARCHING</span>
      </div>
      <div class="big" style="color:var(--cyan)"><span id="brVal">--</span> <span style="font-size:15px">RPM</span></div>
      <div class="sub">Conf: <b id="brConf">0</b>% | ACF: <b id="brAcf">0</b>% | CFAR: <b id="brSnr">0.0</b> dB | Buf: <b id="bufSec">0.0</b>/20s</div>
      <div class="bar-bg"><div id="brBar" class="bar-fill" style="width:0%; background:var(--cyan);"></div></div>
      <canvas id="brCanvas" class="wave" width="520" height="92"></canvas>
    </div>

    <!-- HEARTBEAT -->
    <div class="card">
      <div class="head">
        <span class="label">Heartbeat (Harmonic-Stripped GPU MUSIC)</span>
        <span class="badge" id="hrStatus">SEARCHING</span>
      </div>
      <div class="big" style="color:var(--red)"><span id="hrVal">--</span> <span style="font-size:15px">BPM</span></div>
      <div class="sub">Conf: <b id="hrConf">0</b>% | ACF: <b id="hrAcf">0</b>% | MUSIC: <b id="hrMus">0.0</b>x | Stripped: <span id="hrNotch">none</span></div>
      <div class="bar-bg"><div id="hrBar" class="bar-fill" style="width:0%; background:var(--red);"></div></div>
      <canvas id="hrCanvas" class="wave" width="520" height="92"></canvas>
    </div>
  </div>

  <div class="grid2">
    <!-- DUAL SPECTRUM -->
    <div class="card">
      <div class="head">
        <span class="label">Live Spectrum (0.10 – 2.20 Hz) — Welch PSD + GPU MUSIC Super-Resolution</span>
        <div class="legend">
          <span><i class="dot" style="background:var(--cyan)"></i>Breathing PSD</span>
          <span><i class="dot" style="background:var(--red)"></i>Cardiac PSD</span>
          <span><i class="dot" style="background:var(--magenta)"></i>GPU MUSIC</span>
          <span><i class="dot" style="background:var(--amber)"></i>Stripped Harmonics</span>
        </div>
      </div>
      <canvas id="specCanvas" width="840" height="190"></canvas>
    </div>

    <!-- COMPLEX FRESNEL PHASOR -->
    <div class="card">
      <div class="head">
        <span class="label">2D Complex Fresnel MTI Phasor (I/Q Arc)</span>
        <span class="badge" id="layoutBadge">--</span>
      </div>
      <canvas id="phasorCanvas" width="420" height="190"></canvas>
    </div>
  </div>

  <div class="gridBot">
    <!-- WEBGL WATERFALL -->
    <div class="card">
      <div class="head">
        <span class="label">52 Active OFDM Subcarriers — Real-Time WebGL GPU Waterfall</span>
        <span class="badge" id="hudFps">HUD: 60 FPS</span>
      </div>
      <canvas id="wfCanvas" width="900" height="180"></canvas>
    </div>

    <!-- DIAGNOSTIC FEED -->
    <div class="card">
      <div class="head">
        <span class="label">Live Radar Event &amp; Calibration Log</span>
        <span class="badge" id="pktBadge">0 frames</span>
      </div>
      <div id="logBox" class="logbox"></div>
    </div>
  </div>

<script>
let latestFast = { dop_wave: [], phasor: [] };
let latestMet = null;
let hudFrames = 0;
let lastHudTs = performance.now();

function calibrate() { fetch('/calibrate', { method: 'POST' }); }
function setSens(v) {
  document.getElementById('sensVal').textContent = parseFloat(v).toFixed(1) + 'x';
  fetch('/sensitivity?val=' + encodeURIComponent(v), { method: 'POST' });
}
async function toggleRec() {
  const r = await fetch('/record', { method: 'POST' });
  const d = await r.json();
  const btn = document.getElementById('recBtn');
  btn.classList.toggle('active', d.recording);
  btn.textContent = d.recording ? 'Stop Recording' : 'Record CSV';
}

// --- WebGL GPU Waterfall ---
const wfCanvas = document.getElementById('wfCanvas');
const gl = wfCanvas.getContext('webgl');
const WF_W = 240, WF_H = 52;
const wfData = new Uint8Array(WF_W * WF_H);
let glTex = null;

if (gl) {
  const vs = `attribute vec2 p; varying vec2 uv; void main(){ uv = p*0.5+0.5; gl_Position=vec4(p,0.,1.); }`;
  const fs = `precision mediump float; uniform sampler2D t; varying vec2 uv;
    vec3 cmap(float v){
      vec3 c0=vec3(0.02,0.05,0.14), c1=vec3(0.0,0.65,0.92), c2=vec3(0.98,0.82,0.12), c3=vec3(1.0,0.18,0.28);
      if(v<0.35) return mix(c0,c1,v/0.35);
      if(v<0.72) return mix(c1,c2,(v-0.35)/0.37);
      return mix(c2,c3,(v-0.72)/0.28);
    }
    void main(){ float v = texture2D(t, uv).a; gl_FragColor = vec4(cmap(clamp(v*3.8,0.0,1.0)),1.0); }`;
  const compile = (type, src) => { const s=gl.createShader(type); gl.shaderSource(s,src); gl.compileShader(s); return s; };
  const prog = gl.createProgram();
  gl.attachShader(prog, compile(gl.VERTEX_SHADER, vs));
  gl.attachShader(prog, compile(gl.FRAGMENT_SHADER, fs));
  gl.linkProgram(prog); gl.useProgram(prog);
  const buf = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, buf);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1,-1, 1,-1, -1,1, 1,1]), gl.STATIC_DRAW);
  const loc = gl.getAttribLocation(prog, 'p'); gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc,2,gl.FLOAT,false,0,0);
  glTex = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, glTex);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
}

function pushWaterfall(profile) {
  if (!gl || !profile || profile.length !== WF_H) return;
  for (let y = 0; y < WF_H; y++) {
    const rowStart = y * WF_W;
    wfData.copyWithin(rowStart, rowStart + 1, rowStart + WF_W);
    wfData[rowStart + WF_W - 1] = Math.min(255, Math.max(0, Math.floor(profile[y] * 255)));
  }
  gl.bindTexture(gl.TEXTURE_2D, glTex);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.ALPHA, WF_W, WF_H, 0, gl.ALPHA, gl.UNSIGNED_BYTE, wfData);
  gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
}

function drawWave(id, data, color, autoScale=false, peaks=[]) {
  const c = document.getElementById(id), ctx = c.getContext('2d');
  ctx.clearRect(0, 0, c.width, c.height);
  ctx.strokeStyle = '#142033'; ctx.lineWidth = 1;
  ctx.beginPath(); ctx.moveTo(0, c.height/2); ctx.lineTo(c.width, c.height/2); ctx.stroke();
  if (!data || data.length < 2) return;
  let maxAbs = 1.0;
  if (autoScale) {
    maxAbs = Math.max(0.015, ...data.map(Math.abs));
  }
  ctx.strokeStyle = color; ctx.lineWidth = 2; ctx.beginPath();
  for (let i = 0; i < data.length; i++) {
    const x = (i / (data.length - 1)) * c.width;
    const y = c.height/2 - (data[i] / maxAbs) * (c.height * 0.42);
    if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
  }
  ctx.stroke();
  if (peaks && peaks.length) {
    ctx.fillStyle = '#ffffff';
    for (const p of peaks) {
      if (p < data.length) {
        const x = (p / (data.length - 1)) * c.width;
        const y = c.height/2 - (data[p] / maxAbs) * (c.height * 0.42);
        ctx.beginPath(); ctx.arc(x, y, 3.2, 0, Math.PI*2); ctx.fill();
      }
    }
  }
}

function drawSpectrum(m) {
  const c = document.getElementById('specCanvas'), ctx = c.getContext('2d');
  const w = c.width, h = c.height;
  ctx.clearRect(0, 0, w, h);
  const fMin = 0.10, fMax = 2.20;
  const fx = (f) => ((f - fMin) / (fMax - fMin)) * w;

  ctx.fillStyle = 'rgba(0, 229, 255, 0.07)';
  ctx.fillRect(fx(0.12), 0, fx(0.55) - fx(0.12), h);
  ctx.fillStyle = 'rgba(255, 61, 87, 0.07)';
  ctx.fillRect(fx(0.85), 0, fx(2.10) - fx(0.85), h);

  ctx.fillStyle = '#6d82a3'; ctx.font = '10px monospace';
  for (let f = 0.2; f <= 2.2; f += 0.2) {
    const x = fx(f);
    ctx.strokeStyle = '#111b2b'; ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, h); ctx.stroke();
    ctx.fillText(f.toFixed(1) + 'Hz', x + 2, h - 5);
  }

  if (m.hr_notched && m.hr_notched.length) {
    ctx.strokeStyle = 'rgba(255, 171, 0, 0.80)';
    ctx.setLineDash([4, 4]);
    for (const fh of m.hr_notched) {
      const x = fx(fh);
      ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, h - 16); ctx.stroke();
    }
    ctx.setLineDash([]);
  }

  if (m.spec_freqs && m.spec_freqs.length > 2) {
    for (let i = 1; i < m.spec_freqs.length; i++) {
      const f0 = m.spec_freqs[i-1], f1 = m.spec_freqs[i];
      ctx.strokeStyle = f1 < 0.68 ? '#00e5ff' : '#ff3d57';
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(fx(f0), h - 18 - m.spec_psd[i-1] * (h - 32));
      ctx.lineTo(fx(f1), h - 18 - m.spec_psd[i] * (h - 32));
      ctx.stroke();
    }
  }

  if (m.spec_music && m.spec_music.length > 2) {
    ctx.strokeStyle = '#d500f9'; ctx.lineWidth = 2.2; ctx.beginPath();
    for (let i = 0; i < m.spec_music.length; i++) {
      const x = fx(m.spec_music_freqs[i]);
      const y = h - 18 - m.spec_music[i] * (h - 32);
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    }
    ctx.stroke();
  }

  // Locked Kalman frequency cursors
  if (m.br_rpm > 0) {
    const x = fx(m.br_rpm / 60.0);
    ctx.fillStyle = '#00e5ff';
    ctx.fillRect(x - 1, 6, 2, h - 24);
    ctx.fillText(m.br_rpm.toFixed(1) + ' RPM', Math.min(w - 60, x + 4), 16);
  }
  if (m.hr_bpm > 0) {
    const x = fx(m.hr_bpm / 60.0);
    ctx.fillStyle = '#ff3d57';
    ctx.fillRect(x - 1, 6, 2, h - 24);
    ctx.fillText(m.hr_bpm.toFixed(0) + ' BPM', Math.min(w - 60, x + 4), 30);
  }
}

function drawPhasor(pts) {
  const c = document.getElementById('phasorCanvas'), ctx = c.getContext('2d');
  const w = c.width, h = c.height, cx = w/2, cy = h/2, r = Math.min(w, h) * 0.42;
  ctx.clearRect(0, 0, w, h);
  ctx.strokeStyle = '#152236'; ctx.lineWidth = 1;
  [0.33, 0.66, 1.0].forEach(f => {
    ctx.beginPath(); ctx.arc(cx, cy, r * f, 0, Math.PI*2); ctx.stroke();
  });
  ctx.beginPath(); ctx.moveTo(cx - r, cy); ctx.lineTo(cx + r, cy); ctx.moveTo(cx, cy - r); ctx.lineTo(cx, cy + r); ctx.stroke();
  if (!pts || pts.length < 2) return;
  for (let i = 1; i < pts.length; i++) {
    const a = i / pts.length;
    ctx.strokeStyle = `rgba(0, 229, 255, ${(0.15 + 0.85 * a).toFixed(2)})`;
    ctx.lineWidth = 1.6;
    ctx.beginPath();
    ctx.moveTo(cx + pts[i-1][0] * r, cy - pts[i-1][1] * r);
    ctx.lineTo(cx + pts[i][0] * r, cy - pts[i][1] * r);
    ctx.stroke();
  }
  const last = pts[pts.length - 1];
  ctx.fillStyle = '#ff3d57';
  ctx.beginPath(); ctx.arc(cx + last[0] * r, cy - last[1] * r, 4, 0, Math.PI*2); ctx.fill();
}

function updateMetricsDOM(m) {
  document.getElementById('eng').textContent = m.engine;
  const fpsEl = document.getElementById('fps');
  fpsEl.textContent = m.fps.toFixed(1);
  fpsEl.style.color = m.fps >= 40 ? 'var(--green)' : m.fps >= 15 ? 'var(--amber)' : 'var(--red)';
  document.getElementById('proto').textContent = m.proto;
  document.getElementById('dspMs').textContent = m.dsp_ms.toFixed(1);
  document.getElementById('snr').textContent = m.rf_snr;
  document.getElementById('rssi').textContent = m.rssi;
  document.getElementById('layoutBadge').textContent = m.layout;
  document.getElementById('pktBadge').textContent = `${m.pkt_count} frames | CH ${m.channel}`;

  const mEl = document.getElementById('mState');
  mEl.textContent = m.motion_state;
  const mColor = m.motion_state === 'ACTIVE MOTION' ? 'var(--red)' :
                 m.motion_state === 'MICRO-MOTION' ? 'var(--amber)' :
                 m.motion_state === 'STILL (PRESENT)' ? 'var(--green)' : 'var(--muted)';
  mEl.style.color = mColor;
  document.getElementById('scrBadge').textContent = 'Doppler SCR: ' + m.motion_scr.toFixed(1);
  document.getElementById('mVel').textContent = m.motion_vel.toFixed(4);
  document.getElementById('mThresh').textContent = m.motion_thresh.toFixed(4);
  document.getElementById('vScr').textContent = m.vital_scr.toFixed(1);
  const mPct = Math.min(100, (m.motion_vel / (m.motion_thresh * 2.6 + 1e-6)) * 100);
  const mBar = document.getElementById('mBar');
  mBar.style.width = mPct + '%';
  mBar.style.background = mColor;

  document.getElementById('brVal').textContent = m.br_rpm > 0 ? m.br_rpm.toFixed(1) : '--';
  document.getElementById('brConf').textContent = m.br_conf.toFixed(0);
  document.getElementById('brAcf').textContent = m.br_acf.toFixed(0);
  document.getElementById('brSnr').textContent = m.br_snr_db.toFixed(1);
  document.getElementById('bufSec').textContent = m.buffer_sec.toFixed(1);
  document.getElementById('brStatus').textContent = m.br_status;
  document.getElementById('brBar').style.width = m.br_conf + '%';

  document.getElementById('hrVal').textContent = m.hr_bpm > 0 ? m.hr_bpm.toFixed(0) : '--';
  document.getElementById('hrConf').textContent = m.hr_conf.toFixed(0);
  document.getElementById('hrAcf').textContent = m.hr_acf.toFixed(0);
  document.getElementById('hrMus').textContent = m.hr_music_snr.toFixed(1);
  document.getElementById('hrStatus').textContent = m.hr_status;
  document.getElementById('hrNotch').textContent = m.hr_notched.length ? m.hr_notched.map(v => v + 'Hz').join(', ') : 'none';
  document.getElementById('hrBar').style.width = m.hr_conf + '%';

  const recBtn = document.getElementById('recBtn');
  recBtn.classList.toggle('active', m.recording);
  recBtn.textContent = m.recording ? `Stop Rec (${m.csv_rows})` : 'Record CSV';

  drawWave('brCanvas', m.br_wave, '#00e5ff');
  drawWave('hrCanvas', m.hr_wave, '#ff3d57', false, m.hr_peaks);
  drawSpectrum(m);
  pushWaterfall(m.sc_profile);

  document.getElementById('logBox').innerHTML = (m.events || []).map(e => `<div>${e}</div>`).join('');
}

function connectWS() {
  const ws = new WebSocket(`ws://${location.host}/ws`);
  ws.onopen = () => {
    const dot = document.getElementById('liveDot');
    dot.style.background = 'var(--green)';
    dot.style.boxShadow = '0 0 12px var(--green)';
  };
  ws.onclose = () => {
    const dot = document.getElementById('liveDot');
    dot.style.background = 'var(--red)';
    dot.style.boxShadow = '0 0 12px var(--red)';
    setTimeout(connectWS, 1200);
  };
  ws.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.fast) latestFast = msg.fast;
    if (msg.metrics) {
      latestMet = msg.metrics;
      updateMetricsDOM(latestMet);
    }
  };
}
connectWS();

function animateLoop() {
  hudFrames++;
  const now = performance.now();
  if (now - lastHudTs >= 500) {
    document.getElementById('hudFps').textContent = 'HUD: ' + Math.round((hudFrames * 1000) / (now - lastHudTs)) + ' FPS';
    hudFrames = 0;
    lastHudTs = now;
  }
  const dopColor = !latestMet ? '#00e676' :
                   latestMet.motion_state === 'ACTIVE MOTION' ? '#ff3d57' :
                   latestMet.motion_state === 'MICRO-MOTION' ? '#ffab00' : '#00e676';
  drawWave('dopCanvas', latestFast.dop_wave, dopColor, true);
  drawPhasor(latestFast.phasor);
  requestAnimationFrame(animateLoop);
}
requestAnimationFrame(animateLoop);
</script>
</body>
</html>
"""


@app.get("/")
async def index():
    return HTMLResponse(DASHBOARD_HTML)


@app.post("/calibrate")
async def calibrate():
    engine.start_calibration(5.0)
    return {"status": "calibrating"}


@app.post("/sensitivity")
async def set_sensitivity(val: float = 1.0):
    engine.set_sensitivity(val)
    return {"sensitivity": engine.sensitivity}


@app.post("/record")
async def toggle_record():
    return engine.toggle_recording()


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    await ws.accept()
    last_metrics_seq = -1
    try:
        while True:
            payload = {"fast": engine.pop_fast_stream()}
            if engine.metrics_seq != last_metrics_seq:
                payload["metrics"] = engine.latest_metrics
                last_metrics_seq = engine.metrics_seq
            await ws.send_text(json.dumps(payload, default=safe_json_default))
            await asyncio.sleep(0.016)  # ~60 FPS fast oscilloscope & phasor updates
    except WebSocketDisconnect:
        pass


def main():
    parser = argparse.ArgumentParser(description="ESP32-S3 Advanced DSP & GPU CSI Radar")
    parser.add_argument("--port", type=str, default="COM4", help="Serial port (e.g. COM4)")
    parser.add_argument("--baud", type=int, default=921600, help="Serial baud rate")
    parser.add_argument("--esp-ip", type=str, default=None, help="Optional ESP32 IP for secondary UDP poke")
    parser.add_argument("--simulate", action="store_true", help="Run 100 Hz synthetic CSI simulator")
    parser.add_argument("--web-port", type=int, default=8000, help="Dashboard HTTP port")
    args = parser.parse_args()

    threading.Thread(target=dsp_background_worker, daemon=True).start()

    if args.simulate:
        threading.Thread(target=simulator_worker, daemon=True).start()
    else:
        threading.Thread(target=serial_reader_worker, args=(args.port, args.baud), daemon=True).start()
        threading.Thread(target=udp_pumper_worker, args=(args.esp_ip,), daemon=True).start()

    print(f"Advanced DSP + GPU CSI Radar [{ENGINE_NAME}] -> http://localhost:{args.web_port}")
    uvicorn.run(app, host="0.0.0.0", port=args.web_port, log_level="warning")


if __name__ == "__main__":
    main()