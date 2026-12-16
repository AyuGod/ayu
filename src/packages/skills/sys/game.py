"""
Swarm Line-Art & Cinematic Portrait Renderer
============================================
A production-grade computer vision and generative animation engine built with
OpenCV, NumPy, and Pygame.

Pipeline Overview:
1. Image Preprocessing & Edge Extraction:
   Loads any target image, applies bilateral filtering to preserve sharp edges
   while smoothing noise, runs auto-threshold Canny edge detection, and extracts
   continuous vector contours.
2. Autonomous Swarm Seek & Trace:
   Spawns hundreds of glowing swarm particles at random points that steer toward
   contour segments and trace the outlines of the portrait in real time.
3. Palette & True-Color Reveal:
   Smoothly transitions from the glowing multi-stop neon line art into the
   full-color shaded portrait using radial easing waves.
4. Atmospheric Post-Processing:
   Adds real-time Gaussian bloom, a sweeping shimmer wave, 4-point starry
   twinkles, and word-by-word cinematic typography.

Interactive Controls:
- Drag & Drop any image file directly onto the window to render it live!
- [O] or Click "Load Image" : Open file browser to pick image.png or any photo
- [B] : Toggle Background Removal (Main Character Only vs. Full Image)
- [R] : Restart animation
- [C] : Toggle between Neon Palette Mode and True Image Color Mode
- [S] : Save current frame as a high-res PNG
- [SPACE] : Pause / Resume animation
- [ESC] : Quit

Dependencies:
    pip install pygame opencv-python numpy
"""

import glob
import math
import os
import random
import sys
import time
from dataclasses import dataclass
from typing import List, Optional, Tuple

import cv2
import numpy as np
import pygame

try:
    import tkinter as tk
    from tkinter import filedialog
    HAS_TK = True
except ImportError:
    HAS_TK = False


# =====================================================================
# 1. CONFIGURATION & TIMING CONSTANTS (MATCHING REFERENCE ARCHITECTURE)
# =====================================================================

@dataclass(frozen=True)
class Config:
    """Centralized configuration and timeline parameters."""
    W: int = 750
    H: int = 850
    FPS: int = 60
    CAPTION: str = "Swarm Line-Art & True-Color Image Renderer"

    # Background & Seed
    BG: Tuple[int, int, int] = (8, 5, 15)
    SEED: int = 7

    # Input Image & Typography (Automatically detects image.png or any image in folder)
    IMAGE_PATH: str = "image.png"
    ISOLATE_SUBJECT: bool = True   # Completely ignore background & focus only on main character
    QUOTE: str = ""
    FOCUS_REL: Tuple[float, float] = (0.50, 0.42)  # Normalized (X, Y) focal center

    # Phase 1: Swarm Origination & Complete Line Outlining (0.0s -> 7.0s)
    TRACE_START: float = 0.1       # When line outlining begins
    TRACE_SPREAD: float = 4.5      # Random origination window across predicted points
    SEG_LEN: int = 65              # Points per contour segment (smaller = more swarm dots!)
    SEG_MIN_DUR: float = 1.0       # Minimum duration to trace a single segment
    SEG_MAX_DUR: float = 2.1       # Maximum duration to trace a single segment
    DOT_GLOW_INTENSITY: float = 0.28  # <--- ADJUST SWARM DOT GLOW HERE (0.0 = off, 0.25 = subtle, 1.0 = max)
    DOT_GLOW_RADIUS: int = 9          # <--- ADJUST SWARM DOT HALO RADIUS IN PIXELS (e.g. 6 to 16)

    # Phase 2: Full True-Color Image Reveal (Starts strictly AFTER all outlines finish!)
    FILL_START: float = 7.0        # All outlines are 100% done; start rendering true photo color
    FILL_END: float = 12.0         # 100% exact original color image fully rendered
    SHIMMER_START: float = 12.2    # Final polish shimmer wave across completed image
    SHIMMER_DUR: float = 2.0       # Duration of shimmer wave

    # Text & Particle Parameters
    TEXT_START: float = 13.0
    WORD_GAP: float = 0.35
    WORD_DUR: float = 1.6
    TWINKLES: int = 35
    FADE_START: float = 22.0
    DURATION: float = 24.0


def find_initial_image(preferred_path: str) -> str:
    """
    Finds the user's image automatically:
    1. Checks the exact `preferred_path` (e.g., 'image.png' or CLI argument)
    2. Checks common names ('image.png', 'image.jpg', 'image.jpeg', 'photo.png', 'medusa.jpg')
    3. Scans the current directory for ANY .png, .jpg, .jpeg, .webp, or .bmp file
    """
    if os.path.isfile(preferred_path):
        return preferred_path

    common_names = ["image.png", "image.jpg", "image.jpeg", "photo.png", "photo.jpg", "medusa.jpg"]
    for name in common_names:
        if os.path.isfile(name):
            print(f"[INFO] Auto-detected image file: '{name}'")
            return name

    for ext in ("*.png", "*.jpg", "*.jpeg", "*.webp", "*.bmp"):
        matches = [f for f in glob.glob(ext) if not f.startswith("swarm_render_")]
        if matches:
            print(f"[INFO] Auto-detected image file in folder: '{matches[0]}'")
            return matches[0]

    return preferred_path


def prompt_image_file_dialog() -> Optional[str]:
    """Opens a native OS file picker so the user can choose any image file."""
    if not HAS_TK:
        return None
    try:
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        file_path = filedialog.askopenfilename(
            title="Select Any Image File (image.png, .jpg, etc.)",
            filetypes=[
                ("Image Files", "*.png *.jpg *.jpeg *.webp *.bmp"),
                ("All Files", "*.*"),
            ],
        )
        root.destroy()
        return file_path if file_path else None
    except Exception as exc:
        print(f"[WARN] Could not open file dialog: {exc}")
        return None


# Multi-stop glowing palette from the reference code:
# Gold -> Cyan-Mint -> Azure Blue -> Soft Violet -> Rose Pink
STOPS = np.array([
    [255, 215, 140],
    [120, 230, 200],
    [90, 175, 255],
    [190, 140, 255],
    [255, 180, 220],
], dtype=np.float32)


# =====================================================================
# 2. MATHEMATICAL EASING & COLOR INTERPOLATION FUNCTIONS
# =====================================================================

def ease_in_out(x: float) -> float:
    """Cubic ease-in-out curve in [0, 1]."""
    x = max(0.0, min(1.0, x))
    return 4.0 * x ** 3 if x < 0.5 else 1.0 - ((-2.0 * x + 2.0) ** 3) / 2.0


def ease_sine(x: float) -> float:
    """Sinusoidal ease-in-out curve in [0, 1]."""
    x = max(0.0, min(1.0, x))
    return -(math.cos(math.pi * x) - 1.0) / 2.0


def ease_out(x: float) -> float:
    """Cubic ease-out curve in [0, 1]."""
    x = max(0.0, min(1.0, x))
    return 1.0 - (1.0 - x) ** 3


def palette(g: np.ndarray) -> np.ndarray:
    """
    Vectorized multi-stop color interpolation.
    Accepts a scalar or NumPy array `g` in [0.0, 1.0] and returns RGB colors.
    """
    g_clipped = np.clip(g, 0.0, 1.0) * (len(STOPS) - 1)
    idx = np.minimum(g_clipped.astype(int), len(STOPS) - 2)
    frac = (g_clipped - idx)[..., np.newaxis]
    c0 = STOPS[idx]
    c1 = STOPS[idx + 1]
    return (c0 + (c1 - c0) * frac).astype(np.uint8)


# =====================================================================
# 3. DATA STRUCTURES FOR SWARM SEGMENTS & TWINKLE PARTICLES
# =====================================================================

@dataclass
class TraceSegment:
    """Represents a single contour path traced by an autonomous swarm particle."""
    points: np.ndarray          # Shape (N, 2) array of (x, y) coordinates along the line
    colors_neon: np.ndarray     # Shape (N, 3) RGB colors from the neon palette
    colors_true: np.ndarray     # Shape (N, 3) RGB colors sampled from the original photo
    start_time: float           # Time (sec) when this particle originates on the line
    trace_duration: float       # Time spent outlining the contour segment


@dataclass
class TwinkleParticle:
    """Represents a starry sparkle near the bottom/edges of the portrait."""
    x: float
    y: float
    color: Tuple[int, int, int]
    base_radius: float
    phase: float
    speed: float


# =====================================================================
# 4. COMPUTER VISION & PROCEDURAL FALLBACK ENGINE
# =====================================================================

class ImageProcessor:
    """Handles loading, resizing, main-character segmentation, and edge detection."""

    @staticmethod
    def segment_main_character(
        bgr: np.ndarray, alpha_channel: Optional[np.ndarray] = None
    ) -> np.ndarray:
        """
        Precisely isolates the main foreground character/subject and completely removes
        the background, returning a smooth float32 alpha mask in [0.0, 1.0].

        Pipeline:
        1. Native Alpha Channel: Uses transparency directly if a 4-channel PNG is provided.
        2. Multi-Cue Lab Color + Edge Saliency Prior: Models border background clusters in
           perceptual CIE-Lab space combined with central subject saliency.
        3. Iterative GrabCut Segmentation: Refines exact character boundaries on a fast
           working resolution.
        4. Connected-Component Filtering & Hole Filling: Keeps only the primary central
           character, fills internal holes, and feathers the silhouette edge.
        """
        h, w = bgr.shape[:2]

        # 1. If the image already has a transparent background (e.g. cutout PNG), use it directly
        if alpha_channel is not None and np.min(alpha_channel) < 245:
            fg_mask = (alpha_channel.astype(np.float32) / 255.0)
            fg_mask = cv2.GaussianBlur(fg_mask, (5, 5), 0)
            return np.clip(fg_mask, 0.0, 1.0)

        # 2. Downscale for fast, high-precision GrabCut + CIE-Lab background modeling
        max_dim = 300
        scale = min(1.0, max_dim / float(max(h, w)))
        sh, sw = max(32, int(h * scale)), max(32, int(w * scale))
        small_bgr = cv2.resize(bgr, (sw, sh), interpolation=cv2.INTER_AREA)
        small_lab = cv2.cvtColor(small_bgr, cv2.COLOR_BGR2LAB).astype(np.float32)

        # Sample outer border strip (top, left, right) to model background colors
        pad = max(3, int(min(sh, sw) * 0.06))
        border_pixels = np.concatenate([
            small_lab[:pad, :, :].reshape(-1, 3),
            small_lab[:, :pad, :].reshape(-1, 3),
            small_lab[:, sw - pad:, :].reshape(-1, 3),
        ], axis=0)

        bg_median = np.median(border_pixels, axis=0)
        bg_std = np.std(border_pixels, axis=0) + 12.0

        # Perceptual color distance from the background distribution
        color_dist = np.linalg.norm((small_lab - bg_median) / bg_std, axis=2)
        color_norm = np.clip(color_dist / (np.percentile(color_dist, 92) + 1e-5), 0.0, 1.0)

        # Local gradient energy (textures/edges inside subject vs flat background)
        gray_s = cv2.cvtColor(small_bgr, cv2.COLOR_BGR2GRAY)
        gx = cv2.Sobel(gray_s, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(gray_s, cv2.CV_32F, 0, 1, ksize=3)
        grad_mag = cv2.GaussianBlur(np.hypot(gx, gy), (15, 15), 0)
        grad_norm = np.clip(grad_mag / (np.percentile(grad_mag, 95) + 1e-5), 0.0, 1.0)

        # Spatial center bias favoring the main character (including lower bust/torso)
        yy, xx = np.ogrid[:sh, :sw]
        cx, cy = sw * 0.50, sh * 0.52
        spatial_prior = np.exp(-(((xx - cx) / (sw * 0.42)) ** 2 + ((yy - cy) / (sh * 0.48)) ** 2))

        saliency = (0.55 * color_norm + 0.25 * grad_norm) * (0.35 + 0.65 * spatial_prior)

        # Build GrabCut trimap mask
        gc_mask = np.full((sh, sw), cv2.GC_PR_BGD, dtype=np.uint8)
        gc_mask[saliency > 0.36] = cv2.GC_PR_FGD
        gc_mask[saliency > 0.62] = cv2.GC_FGD

        # Enforce definite background on outer frame perimeter (except bottom center torso)
        gc_mask[:pad, :] = cv2.GC_BGD
        gc_mask[:, :pad] = cv2.GC_BGD
        gc_mask[:, sw - pad:] = cv2.GC_BGD

        # Ensure GrabCut always has valid foreground and background seed pixels
        if np.count_nonzero((gc_mask == cv2.GC_FGD) | (gc_mask == cv2.GC_PR_FGD)) < 50:
            rx0, ry0 = int(sw * 0.22), int(sh * 0.14)
            rx1, ry1 = int(sw * 0.78), int(sh * 0.92)
            gc_mask[ry0:ry1, rx0:rx1] = cv2.GC_PR_FGD
            gc_mask[int(sh * 0.30):int(sh * 0.70), int(sw * 0.35):int(sw * 0.65)] = cv2.GC_FGD

        bgd_model = np.zeros((1, 65), np.float64)
        fgd_model = np.zeros((1, 65), np.float64)
        try:
            cv2.grabCut(
                small_bgr, gc_mask, None, bgd_model, fgd_model, 4, cv2.GC_INIT_WITH_MASK
            )
        except cv2.error:
            rect = (int(sw * 0.12), int(sh * 0.08), int(sw * 0.76), int(sh * 0.88))
            cv2.grabCut(
                small_bgr, gc_mask, rect, bgd_model, fgd_model, 4, cv2.GC_INIT_WITH_RECT
            )

        binary_fg = np.where(
            (gc_mask == cv2.GC_FGD) | (gc_mask == cv2.GC_PR_FGD), 255, 0
        ).astype(np.uint8)

        # Keep only the main character connected component(s) near the center
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
        binary_fg = cv2.morphologyEx(binary_fg, cv2.MORPH_CLOSE, kernel, iterations=2)

        num_labels, labels, stats, centroids = cv2.connectedComponentsWithStats(binary_fg)
        if num_labels > 1:
            best_mask = np.zeros_like(binary_fg)
            scores = []
            for lbl in range(1, num_labels):
                area = stats[lbl, cv2.CC_STAT_AREA]
                if area < (sh * sw * 0.01):
                    continue
                lx, ly = centroids[lbl]
                dist_c = math.hypot((lx - cx) / sw, (ly - cy) / sh)
                scores.append((area / (1.0 + 2.5 * dist_c), lbl))

            if scores:
                scores.sort(reverse=True)
                max_score = scores[0][0]
                for score, lbl in scores:
                    # Keep the primary character and any major attached parts
                    if score >= max_score * 0.22:
                        best_mask[labels == lbl] = 255
                binary_fg = best_mask

        # Fill all interior holes inside the main character silhouette
        cnts, _ = cv2.findContours(binary_fg, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        filled_fg = np.zeros_like(binary_fg)
        if cnts:
            cv2.drawContours(filled_fg, cnts, -1, 255, thickness=cv2.FILLED)
        else:
            filled_fg = binary_fg

        # Upscale back to full canvas resolution and apply soft edge feathering
        full_mask = cv2.resize(filled_fg, (w, h), interpolation=cv2.INTER_LINEAR)
        full_mask = cv2.GaussianBlur(full_mask, (7, 7), 0)
        return np.clip(full_mask.astype(np.float32) / 255.0, 0.0, 1.0)

    @staticmethod
    def generate_fallback_statue(w: int, h: int) -> np.ndarray:
        """
        Generates a rich, synthetic weeping classical statue portrait (in BGR)
        if 'medusa.jpg' is not found in the directory, ensuring the code runs
        out-of-the-box without crashing.
        """
        img = np.zeros((h, w, 3), dtype=np.uint8)
        cx, cy = w // 2, int(h * 0.42)

        # Draw soft shaded bust & face illumination
        y_grid, x_grid = np.ogrid[:h, :w]
        dist_face = np.sqrt(((x_grid - cx) / 145.0) ** 2 + ((y_grid - cy) / 185.0) ** 2)
        face_mask = np.clip(1.0 - dist_face, 0.0, 1.0)
        img[:, :, 0] = (face_mask * 190).astype(np.uint8)  # Blue channel
        img[:, :, 1] = (face_mask * 175).astype(np.uint8)  # Green channel
        img[:, :, 2] = (face_mask * 155).astype(np.uint8)  # Red channel

        # Classical portrait outlines & sculptural contours
        # Head oval & jawline
        cv2.ellipse(img, (cx, cy), (125, 165), 0, 0, 360, (235, 220, 200), 3, cv2.LINE_AA)
        cv2.ellipse(img, (cx, cy + 12), (118, 152), 0, 20, 160, (180, 160, 140), 2, cv2.LINE_AA)

        # Hollow classical eyes
        left_eye, right_eye = (cx - 48, cy - 22), (cx + 48, cy - 22)
        cv2.ellipse(img, left_eye, (28, 16), -8, 0, 360, (250, 240, 220), 3, cv2.LINE_AA)
        cv2.ellipse(img, right_eye, (28, 16), 8, 0, 360, (250, 240, 220), 3, cv2.LINE_AA)
        cv2.ellipse(img, left_eye, (22, 11), -8, 0, 360, (40, 35, 45), -1, cv2.LINE_AA)
        cv2.ellipse(img, right_eye, (22, 11), 8, 0, 360, (40, 35, 45), -1, cv2.LINE_AA)

        # Brow ridges & nose bridge
        cv2.ellipse(img, (cx - 48, cy - 32), (38, 14), -10, 190, 350, (240, 210, 180), 3, cv2.LINE_AA)
        cv2.ellipse(img, (cx + 48, cy - 32), (38, 14), 10, 190, 350, (240, 210, 180), 3, cv2.LINE_AA)
        cv2.line(img, (cx - 8, cy - 35), (cx - 12, cy + 32), (230, 215, 190), 2, cv2.LINE_AA)
        cv2.line(img, (cx + 8, cy - 35), (cx + 12, cy + 32), (210, 190, 170), 2, cv2.LINE_AA)
        cv2.ellipse(img, (cx, cy + 34), (20, 10), 0, 0, 180, (245, 225, 200), 3, cv2.LINE_AA)

        # Weeping tear streams (matching the Medusa screenshot)
        for offset in (-56, -40, 40, 56):
            pts = []
            for t in range(0, 115, 5):
                tx = cx + offset + int(math.sin(t * 0.08 + offset) * 5)
                ty = cy - 4 + t
                pts.append([tx, ty])
            pts_arr = np.array(pts, dtype=np.int32)
            cv2.polylines(img, [pts_arr], False, (240, 235, 255), 2, cv2.LINE_AA)

        # Sculpted lips
        cv2.ellipse(img, (cx, cy + 78), (34, 12), 0, 180, 360, (235, 195, 190), 3, cv2.LINE_AA)
        cv2.ellipse(img, (cx, cy + 78), (32, 14), 0, 0, 180, (220, 180, 175), 2, cv2.LINE_AA)
        cv2.line(img, (cx - 34, cy + 78), (cx + 34, cy + 78), (90, 70, 80), 2, cv2.LINE_AA)

        # Crown of laurels, curls, & serpents around the head
        rng = np.random.default_rng(7)
        for angle_deg in range(-210, 35, 8):
            rad = math.radians(angle_deg)
            rx = int(cx + math.cos(rad) * 145)
            ry = int(cy + math.sin(rad) * 175)
            curl_w = int(rng.integers(18, 42))
            curl_h = int(rng.integers(14, 34))
            rot = int(angle_deg + rng.integers(-30, 30))
            col = (
                int(rng.integers(160, 255)),
                int(rng.integers(180, 245)),
                int(rng.integers(190, 255)),
            )
            cv2.ellipse(img, (rx, ry), (curl_w, curl_h), rot, 0, 300, col, 2, cv2.LINE_AA)

        # Neck & drapery folds at the bottom
        cv2.line(img, (cx - 65, cy + 140), (cx - 95, cy + 270), (200, 190, 175), 3, cv2.LINE_AA)
        cv2.line(img, (cx + 65, cy + 140), (cx + 95, cy + 270), (200, 190, 175), 3, cv2.LINE_AA)
        for d in range(5):
            cv2.ellipse(
                img,
                (cx, cy + 190 + d * 22),
                (110 + d * 24, 38 + d * 6),
                0,
                15,
                165,
                (190 - d * 15, 180 - d * 10, 210 - d * 12),
                2,
                cv2.LINE_AA,
            )

        return img

    @classmethod
    def load_and_process(
        cls,
        path: str,
        target_w: int,
        target_h: int,
        isolate_subject: bool = True,
    ) -> Tuple[np.ndarray, np.ndarray, np.ndarray, List[np.ndarray]]:
        """
        Loads `image.png` (or any image path) from disk, isolates the main character
        from the background when `isolate_subject=True`, and performs multi-scale
        edge detection strictly on the main character.
        """
        raw = cv2.imread(path, cv2.IMREAD_UNCHANGED) if os.path.isfile(path) else None

        # If still not found, prompt the user with a file dialog once so they can pick their image
        if raw is None and HAS_TK:
            print(f"[INFO] '{path}' not found in current folder. Opening file selector...")
            selected = prompt_image_file_dialog()
            if selected and os.path.isfile(selected):
                raw = cv2.imread(selected, cv2.IMREAD_UNCHANGED)

        alpha_ch: Optional[np.ndarray] = None
        if raw is None:
            print(
                f"[WARN] No image file loaded. Place 'image.png' in this folder, "
                f"press [O] to browse, or Drag & Drop any image onto the window!"
            )
            bgr = cls.generate_fallback_statue(target_w, target_h)
        elif raw.ndim == 2:
            bgr = cv2.cvtColor(raw, cv2.COLOR_GRAY2BGR)
        elif raw.shape[2] == 4:
            bgr = raw[:, :, :3]
            alpha_ch = raw[:, :, 3]
        else:
            bgr = raw[:, :, :3]

        # Aspect-aware resize to fill the canvas cleanly
        ih, iw = bgr.shape[:2]
        margin_w, margin_h = int(target_w * 0.90), int(target_h * 0.84)
        scale = min(margin_w / iw, margin_h / ih)
        nw, nh = max(1, int(iw * scale)), max(1, int(ih * scale))
        resized_bgr = cv2.resize(bgr, (nw, nh), interpolation=cv2.INTER_LANCZOS4)
        resized_alpha = (
            cv2.resize(alpha_ch, (nw, nh), interpolation=cv2.INTER_LINEAR)
            if alpha_ch is not None
            else None
        )

        # Segment the main character on the resized photo if background removal is enabled
        if isolate_subject:
            sub_mask = cls.segment_main_character(resized_bgr, resized_alpha)
        else:
            sub_mask = np.ones((nh, nw), dtype=np.float32)

        # Place centered on a full-window canvas matching background color
        bg_bgr = np.array([15, 5, 8], dtype=np.float32)  # BGR of Config.BG
        canvas_bgr = np.zeros((target_h, target_w, 3), dtype=np.uint8)
        canvas_bgr[:, :] = (15, 5, 8)
        fg_mask_full = np.zeros((target_h, target_w), dtype=np.float32)

        ox = (target_w - nw) // 2
        oy = (target_h - nh) // 2 + 12

        # Composite ONLY the isolated main character onto the dark canvas
        sub_mask_3d = sub_mask[..., np.newaxis]
        composited_patch = (
            resized_bgr.astype(np.float32) * sub_mask_3d
            + bg_bgr * (1.0 - sub_mask_3d)
        ).astype(np.uint8)

        canvas_bgr[oy:oy + nh, ox:ox + nw] = composited_patch
        fg_mask_full[oy:oy + nh, ox:ox + nw] = sub_mask

        # Convert to exact RGB for Pygame rendering
        rgb_image = cv2.cvtColor(canvas_bgr, cv2.COLOR_BGR2RGB)

        # Multi-Scale High-Detail Edge Extraction Pipeline (Strictly on Main Character):
        gray = cv2.cvtColor(canvas_bgr, cv2.COLOR_BGR2GRAY)

        # 1. Contrast Limited Adaptive Histogram Equalization (CLAHE) brings out subtle facial/object lines
        clahe = cv2.createCLAHE(clipLimit=2.2, tileGridSize=(8, 8))
        enhanced = clahe.apply(gray)

        # 2. Edge-preserving bilateral filter (smooths sensor noise, keeps crisp boundaries)
        filtered = cv2.bilateralFilter(enhanced, d=7, sigmaColor=45, sigmaSpace=45)

        # 3. Compute adaptive Canny thresholds strictly from the foreground subject pixels
        fg_pixels = filtered[fg_mask_full > 0.25]
        v = float(np.median(fg_pixels)) if len(fg_pixels) > 0 else 110.0

        lower_struct = int(max(25, 0.55 * v))
        upper_struct = int(min(235, 1.35 * v))
        edges_struct = cv2.Canny(filtered, lower_struct, upper_struct)

        lower_fine = int(max(18, 0.38 * v))
        upper_fine = int(min(185, 0.95 * v))
        edges_fine = cv2.Canny(enhanced, lower_fine, upper_fine)

        # Combine structural and fine edges, masking out 100% of the background
        edges = cv2.bitwise_or(edges_struct, edges_fine)
        subject_edge_mask = np.where(fg_mask_full > 0.15, 255, 0).astype(np.uint8)
        border_mask = np.zeros_like(edges)
        border_mask[oy + 2:oy + nh - 2, ox + 2:ox + nw - 2] = 255
        valid_zone = cv2.bitwise_and(subject_edge_mask, border_mask)
        edges = cv2.bitwise_and(edges, valid_zone)

        # Extract continuous contours from the isolated main character edge map
        contours_raw, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)

        # Keep all meaningful detail contours (4+ pixels)
        contours: List[np.ndarray] = []
        for cnt in contours_raw:
            pts = cnt.reshape(-1, 2)
            if len(pts) >= 4:
                contours.append(pts)

        return rgb_image, fg_mask_full, edges, contours


# =====================================================================
# 5. SWARM & ANIMATION SCENE CONTROLLER
# =====================================================================

class SwarmPortraitScene:
    """Manages the swarm particles, contour tracing, and full-color image reveal."""

    def __init__(self, cfg: Config, image_path: Optional[str] = None):
        self.cfg = cfg
        self.image_path = find_initial_image(image_path or cfg.IMAGE_PATH)
        self.use_true_color_lines = False  # Toggled with [C]
        self.isolate_subject = cfg.ISOLATE_SUBJECT  # Toggled with [B]

        # Seed deterministic random generators
        random.seed(cfg.SEED)
        np.random.seed(cfg.SEED)

        # Process image & build animation data
        self._build_scene()

    def toggle_background_isolation(self) -> None:
        """Toggles between isolating the main character and rendering the full image."""
        self.isolate_subject = not self.isolate_subject
        random.seed(self.cfg.SEED)
        np.random.seed(self.cfg.SEED)
        self._build_scene()

    def _detect_face_center(self) -> Tuple[float, float]:
        """
        Detects the exact face center (eyes/nose bridge) using OpenCV Haar Cascades,
        falling back to the upper-head centroid of the isolated main character mask.
        """
        w, h = self.cfg.W, self.cfg.H
        gray = cv2.cvtColor(self.rgb_img, cv2.COLOR_RGB2GRAY)

        try:
            cascade_path = os.path.join(
                cv2.data.haarcascades, "haarcascade_frontalface_default.xml"
            )
            if os.path.isfile(cascade_path):
                detector = cv2.CascadeClassifier(cascade_path)
                faces = detector.detectMultiScale(
                    gray, scaleFactor=1.1, minNeighbors=4, minSize=(60, 60)
                )
                if len(faces) > 0:
                    # Pick the largest detected face
                    fx_rect, fy_rect, fw, fh = max(faces, key=lambda r: r[2] * r[3])
                    return float(fx_rect + fw * 0.5), float(fy_rect + fh * 0.48)
        except Exception:
            pass

        # Fallback: compute upper-central head focal point from the foreground subject mask
        ys, xs = np.where(self.fg_mask > 0.35)
        if len(xs) > 0:
            min_y, max_y = float(np.min(ys)), float(np.max(ys))
            # Focus on the upper 38% of the character silhouette (face region)
            face_y = min_y + (max_y - min_y) * 0.36
            face_band = np.abs(ys - face_y) < max(15.0, (max_y - min_y) * 0.12)
            face_x = float(np.median(xs[face_band])) if np.any(face_band) else float(np.median(xs))
            return face_x, face_y

        return self.cfg.FOCUS_REL[0] * w, self.cfg.FOCUS_REL[1] * h

    @staticmethod
    def _make_neon_glow_sprite(
        color: Tuple[int, int, int], radius: int = 9, intensity: float = 0.28
    ) -> pygame.Surface:
        """Creates a soft radial neon halo surface for a swarm dot with controllable intensity."""
        radius = max(2, radius)
        size = radius * 2 + 1
        y, x = np.ogrid[-radius:radius + 1, -radius:radius + 1]
        dist_norm = np.sqrt(x * x + y * y) / float(radius)

        # Dual-exponential falloff scaled by `intensity` so overlapping dots don't blow out to white
        falloff = (
            np.exp(-dist_norm * 3.2) * 0.65 + np.exp(-dist_norm * 7.0) * 0.35
        ) * np.clip(intensity, 0.0, 1.5)
        falloff = np.clip(falloff, 0.0, 1.0)
        falloff[dist_norm > 1.0] = 0.0

        rgb_arr = np.zeros((size, size, 3), dtype=np.uint8)
        rgb_arr[:, :, 0] = np.clip(color[0] * falloff, 0, 255).astype(np.uint8)
        rgb_arr[:, :, 1] = np.clip(color[1] * falloff, 0, 255).astype(np.uint8)
        rgb_arr[:, :, 2] = np.clip(color[2] * falloff, 0, 255).astype(np.uint8)

        # Transpose (H, W, 3) -> (W, H, 3) for Pygame
        return pygame.surfarray.make_surface(np.transpose(rgb_arr, (1, 0, 2)))

    def _build_scene(self) -> None:
        """Extracts contours, builds face-centered swarm segments, and precomputes neon sprites."""
        w, h = self.cfg.W, self.cfg.H
        self.rgb_img, self.fg_mask, self.edge_mask, contours = ImageProcessor.load_and_process(
            self.image_path, w, h, isolate_subject=self.isolate_subject
        )
        self.fg_alpha = self.fg_mask[..., np.newaxis]

        # Precompute 32 quantized neon glow sprites across the palette for 60 FPS additive blitting
        self.glow_palette_bins = 32
        self.neon_glow_sprites: List[pygame.Surface] = []
        for i in range(self.glow_palette_bins):
            col = palette(np.array([i / float(self.glow_palette_bins - 1)]))[0]
            self.neon_glow_sprites.append(
                self._make_neon_glow_sprite(
                    (int(col[0]), int(col[1]), int(col[2])),
                    radius=self.cfg.DOT_GLOW_RADIUS,
                    intensity=self.cfg.DOT_GLOW_INTENSITY,
                )
            )

        # Compute normalized gradient map `g` across the canvas for the multi-stop palette
        y_idx, x_idx = np.indices((h, w), dtype=np.float32)
        g_map = 0.55 * (y_idx / h) + 0.45 * (x_idx / w)
        self.neon_color_map = palette(g_map)

        # Detect the exact face center so swarm dots originate from the center of the face
        fx, fy = self._detect_face_center()
        self.face_center = (fx, fy)

        # Precompute radial distance map from face center for both swarm origination & color reveal
        self.radial_norm = np.sqrt(((x_idx - fx) / (w * 0.65)) ** 2 + ((y_idx - fy) / (h * 0.65)) ** 2)
        self.radial_norm = np.clip(self.radial_norm, 0.0, 1.0)

        # Split contours into segments of max length `SEG_LEN` and assign swarm agents
        self.segments: List[TraceSegment] = []
        all_edge_points: List[np.ndarray] = []

        for cnt in contours:
            all_edge_points.append(cnt)
        flat_edge_pts = (
            np.vstack(all_edge_points)
            if all_edge_points
            else np.array([[int(fx), int(fy)]], dtype=np.int32)
        )

        # Compute maximum contour distance from face center for normalized outward timing
        max_face_dist = float(
            np.percentile(
                np.hypot(flat_edge_pts[:, 0] - fx, flat_edge_pts[:, 1] - fy), 98
            )
        )
        max_face_dist = max(1.0, max_face_dist)

        # Maximum allowed end time for outlining so 100% of lines finish BEFORE FILL_START
        max_outline_budget = self.cfg.FILL_START - 0.15

        for cnt in contours:
            for i in range(0, len(cnt), self.cfg.SEG_LEN):
                seg_pts = cnt[i:i + self.cfg.SEG_LEN]
                if len(seg_pts) < 3:
                    continue

                # Orient segment so the swarm dot always starts at the end CLOSER to the face center
                # and traces outward away from the face center
                d_start = math.hypot(seg_pts[0, 0] - fx, seg_pts[0, 1] - fy)
                d_end = math.hypot(seg_pts[-1, 0] - fx, seg_pts[-1, 1] - fy)
                if d_end < d_start:
                    seg_pts = seg_pts[::-1].copy()
                    d_start = d_end

                # Schedule origination time strictly by distance from face center (inner face -> outer edges)
                dist_ratio = min(1.0, d_start / max_face_dist)
                radial_delay = (dist_ratio ** 1.15) * (self.cfg.TRACE_SPREAD * 0.88)
                jitter = random.uniform(0.0, self.cfg.TRACE_SPREAD * 0.12)
                start_t = self.cfg.TRACE_START + radial_delay + jitter
                trace_dur = random.uniform(self.cfg.SEG_MIN_DUR, self.cfg.SEG_MAX_DUR)

                # Guarantee this segment finishes outlining before FILL_START
                total_end = start_t + trace_dur
                if total_end > max_outline_budget:
                    scale_factor = max_outline_budget / total_end
                    start_t *= scale_factor
                    trace_dur *= scale_factor

                # Sample both neon palette colors and true photo colors along the segment
                px = np.clip(seg_pts[:, 0], 0, w - 1)
                py = np.clip(seg_pts[:, 1], 0, h - 1)
                c_neon = self.neon_color_map[py, px]

                # True image colors boosted slightly during line phase for visibility on dark BG
                c_true_raw = self.rgb_img[py, px].astype(np.float32)
                c_true = np.clip(c_true_raw * 1.2 + 30.0, 55, 255).astype(np.uint8)

                self.segments.append(
                    TraceSegment(
                        points=seg_pts.astype(np.float32),
                        colors_neon=c_neon,
                        colors_true=c_true,
                        start_time=start_t,
                        trace_duration=trace_dur,
                    )
                )

        # Initialize starry Twinkle particles along the lower edges
        self.twinkles: List[TwinkleParticle] = []
        lower_pts = flat_edge_pts[flat_edge_pts[:, 1] > int(h * 0.50)]
        if len(lower_pts) == 0:
            lower_pts = flat_edge_pts

        for _ in range(self.cfg.TWINKLES):
            pt = lower_pts[random.randint(0, len(lower_pts) - 1)]
            tx = float(pt[0] + random.uniform(-10, 10))
            ty = float(pt[1] + random.uniform(-10, 15))
            col_arr = palette(np.array([random.random()]))[0]
            self.twinkles.append(
                TwinkleParticle(
                    x=max(10.0, min(w - 10.0, tx)),
                    y=max(10.0, min(h - 10.0, ty)),
                    color=(int(col_arr[0]), int(col_arr[1]), int(col_arr[2])),
                    base_radius=random.uniform(2.0, 4.2),
                    phase=random.uniform(0.0, math.tau),
                    speed=random.uniform(2.2, 4.5),
                )
            )

    def render_frame(self, elapsed: float) -> pygame.Surface:
        """
        Synthesizes the complete visual frame at timestamp `elapsed` (in seconds):
        - Phase 1 (0 -> FILL_START): Swarm dots originate from random points on the lines
          and trace 100% of the image's outlines.
        - Phase 2 (FILL_START -> FILL_END): Once all outlines are finished, renders the
          exact full-color image (`self.rgb_img`) smoothly over the completed outlines.
        """
        w, h = self.cfg.W, self.cfg.H
        canvas = np.empty((h, w, 3), dtype=np.uint8)
        canvas[:] = self.cfg.BG

        # Calculate Phase 2 color reveal progress (0.0 during outlining, 0.0 -> 1.0 after FILL_START)
        if elapsed <= self.cfg.FILL_START:
            fill_progress = 0.0
        else:
            fill_progress = ease_in_out(
                (elapsed - self.cfg.FILL_START) / (self.cfg.FILL_END - self.cfg.FILL_START)
            )

        # Layer 1: Autonomous Swarm Tracing & Outlining
        # As fill_progress approaches 1.0, the neon lines smoothly morph into the true photo colors
        line_fade = 1.0 - 0.82 * fill_progress
        active_heads: List[Tuple[int, int, Tuple[int, int, int], int]] = []

        for seg in self.segments:
            if elapsed < seg.start_time:
                continue

            local_t = elapsed - seg.start_time
            colors = seg.colors_true if self.use_true_color_lines else seg.colors_neon

            # Swarm dot originates near face center and traces outward along the contour segment
            trace_t = local_t / seg.trace_duration
            progress = ease_out(trace_t)
            num_pts = len(seg.points)
            end_idx = max(1, int(progress * num_pts))

            traced_pts = seg.points[:end_idx].astype(np.int32)
            traced_cols = (colors[:end_idx].astype(np.float32) * line_fade).astype(np.uint8)
            px = np.clip(traced_pts[:, 0], 0, w - 1)
            py = np.clip(traced_pts[:, 1], 0, h - 1)

            # Stamp crisp line pixels onto the canvas
            canvas[py, px] = np.maximum(canvas[py, px], traced_cols)

            # If still actively outlining, boost the leading neon tip and record the glowing swarm dot head
            if trace_t < 1.0:
                # Subtle tip highlight scaled by DOT_GLOW_INTENSITY
                tail_start = max(0, end_idx - 4)
                tip_px = px[tail_start:end_idx]
                tip_py = py[tail_start:end_idx]
                boost_val = int(45 * self.cfg.DOT_GLOW_INTENSITY)
                tip_boost = np.clip(colors[tail_start:end_idx].astype(np.int16) + boost_val, 0, 255).astype(np.uint8)
                canvas[tip_py, tip_px] = np.maximum(canvas[tip_py, tip_px], tip_boost)

                head_pt = traced_pts[-1]
                hx, hy = int(head_pt[0]), int(head_pt[1])
                c = colors[end_idx - 1]
                g_val = 0.55 * (hy / float(h)) + 0.45 * (hx / float(w))
                sprite_idx = int(np.clip(g_val, 0.0, 1.0) * (self.glow_palette_bins - 1))
                active_heads.append(
                    (hx, hy, (int(c[0]), int(c[1]), int(c[2])), sprite_idx)
                )
        # Layer 2: After ALL Outlines Finish -> Radial Reveal of the Exact Full-Color Main Character!
        if fill_progress > 0.0:
            # Expanding radial wave from the center so the true image colors sweep over the lines
            wave_front = fill_progress * 1.45
            local_alpha = np.clip((wave_front - self.radial_norm * 0.45) / 0.55, 0.0, 1.0)
            # Multiply by fg_alpha so ONLY the main character is filled and background stays pitch dark
            local_alpha = (local_alpha ** 1.5)[..., np.newaxis] * self.fg_alpha

            # Blend between the traced line-art canvas and 100% true original photo RGB
            canvas = (
                canvas.astype(np.float32) * (1.0 - local_alpha * 0.92)
                + self.rgb_img.astype(np.float32) * local_alpha
            ).astype(np.uint8)

        # Layer 3: Sweeping Shimmer Wave over the rendered image
        if self.cfg.SHIMMER_START <= elapsed <= self.cfg.SHIMMER_START + self.cfg.SHIMMER_DUR:
            shim_u = (elapsed - self.cfg.SHIMMER_START) / self.cfg.SHIMMER_DUR
            wave_y = int(ease_in_out(shim_u) * h)
            band_half = 60
            y0, y1 = max(0, wave_y - band_half), min(h, wave_y + band_half)
            if y1 > y0:
                band_profile = np.cos(
                    np.linspace(-math.pi / 2, math.pi / 2, y1 - y0)
                )[:, np.newaxis, np.newaxis]
                edge_slice = (self.edge_mask[y0:y1, :] > 0)[..., np.newaxis]
                highlight = (band_profile * edge_slice * 95.0).astype(np.uint8)
                canvas[y0:y1, :] = np.clip(
                    canvas[y0:y1, :].astype(np.int16) + highlight, 0, 255
                ).astype(np.uint8)

        # Layer 4: Atmospheric Bloom (stronger during glowing line phase, subtle during true photo phase)
        bloom_strength = int(42 * (1.0 - 0.65 * fill_progress))
        if bloom_strength > 5:
            small = cv2.resize(canvas, (w // 4, h // 4), interpolation=cv2.INTER_LINEAR)
            blurred = cv2.GaussianBlur(small, (9, 9), 0)
            bloom = cv2.resize(blurred, (w, h), interpolation=cv2.INTER_LINEAR)
            canvas = np.clip(
                canvas.astype(np.int16) + (bloom.astype(np.int16) * bloom_strength) // 100, 0, 255
            ).astype(np.uint8)

        # Convert NumPy RGB canvas (H, W, 3) -> Pygame Surface (W, H, 3)
        surf = pygame.surfarray.make_surface(np.transpose(canvas, (1, 0, 2)))

        # Draw subtle additive neon glow on every active swarm point
        for hx, hy, col, sprite_idx in active_heads:
            if self.cfg.DOT_GLOW_INTENSITY > 0.01:
                glow_sprite = self.neon_glow_sprites[sprite_idx]
                gw, gh = glow_sprite.get_size()
                surf.blit(glow_sprite, (hx - gw // 2, hy - gh // 2), special_flags=pygame.BLEND_RGB_ADD)
            # Crisp colored dot head
            pygame.draw.circle(surf, col, (hx, hy), 2)
            pygame.draw.circle(surf, (255, 255, 255), (hx, hy), 1)

        # Layer 5: Starry Twinkle Particles
        if elapsed > self.cfg.FILL_START * 0.75:
            twinkle_fade = ease_sine(min(1.0, (elapsed - self.cfg.FILL_START * 0.75) / 2.5))
            self._draw_twinkles(surf, elapsed, twinkle_fade * (1.0 - 0.5 * fill_progress))

        # Layer 6: Optional Quote Typography
        if self.cfg.QUOTE and elapsed >= self.cfg.TEXT_START:
            self._draw_quote(surf, elapsed)

        # Layer 7: Master Fade-Out at end of timeline
        if elapsed >= self.cfg.FADE_START:
            fade_u = ease_in_out((elapsed - self.cfg.FADE_START) / (self.cfg.DURATION - self.cfg.FADE_START))
            fade_overlay = pygame.Surface((w, h))
            fade_overlay.fill(self.cfg.BG)
            fade_overlay.set_alpha(int(fade_u * 255))
            surf.blit(fade_overlay, (0, 0))

        return surf

    def _draw_twinkles(self, surf: pygame.Surface, elapsed: float, global_alpha: float) -> None:
        """Renders glowing 4-point star sparkles around the portrait."""
        for tw in self.twinkles:
            pulse = 0.5 + 0.5 * math.sin(elapsed * tw.speed + tw.phase)
            radius = tw.base_radius * (0.4 + 0.9 * pulse) * global_alpha
            if radius < 0.8:
                continue

            cx, cy = int(tw.x), int(tw.y)
            r_int = int(radius)
            # Soft outer glow
            glow_col = tuple(min(255, int(c * 0.7)) for c in tw.color)
            pygame.draw.circle(surf, glow_col, (cx, cy), max(1, int(radius * 1.3)))

            # 4-point star spikes
            spike_len = int(radius * 2.4)
            pygame.draw.line(surf, tw.color, (cx - spike_len, cy), (cx + spike_len, cy), 1)
            pygame.draw.line(surf, tw.color, (cx, cy - spike_len), (cx, cy + spike_len), 1)
            pygame.draw.circle(surf, (255, 255, 245), (cx, cy), max(1, r_int // 2))

    def _draw_quote(self, surf: pygame.Surface, elapsed: float) -> None:
        """Renders the multi-line quote with smooth word-by-word fade-in."""
        font = pygame.font.SysFont("georgia", 22, italic=True)
        lines = self.cfg.QUOTE.split("\n")
        base_y = int(self.cfg.H * 0.86)
        word_index = 0

        for line_idx, line in enumerate(lines):
            words = line.split(" ")
            # Measure full line width for horizontal centering
            space_w = font.size(" ")[0]
            word_surfaces = [font.render(w_str, True, (240, 230, 215)) for w_str in words]
            total_w = sum(ws.get_width() for ws in word_surfaces) + space_w * max(0, len(words) - 1)

            curr_x = (self.cfg.W - total_w) // 2
            curr_y = base_y + line_idx * 34

            for ws in word_surfaces:
                w_start = self.cfg.TEXT_START + word_index * self.cfg.WORD_GAP
                if elapsed >= w_start:
                    alpha = ease_out((elapsed - w_start) / self.cfg.WORD_DUR)
                    ws.set_alpha(int(alpha * 255))
                    # Subtle upward float as each word appears
                    y_offset = int((1.0 - alpha) * 8)
                    surf.blit(ws, (curr_x, curr_y + y_offset))
                curr_x += ws.get_width() + space_w
                word_index += 1


# =====================================================================
# 6. APPLICATION ENTRY POINT & EVENT LOOP
# =====================================================================

def draw_hud(
    screen: pygame.Surface,
    font: pygame.font.Font,
    scene: SwarmPortraitScene,
    paused: bool,
    elapsed: float,
) -> pygame.Rect:
    """Draws the status bar and a clickable 'Open Image (O)' button at the top of the window."""
    phase_name = (
        "1: SWARM OUTLINING"
        if elapsed < scene.cfg.FILL_START
        else "2: TRUE COLOR RENDER"
    )
    status = "PAUSED" if paused else f"{elapsed:04.1f}s"
    bg_mode = "SUBJECT ONLY" if scene.isolate_subject else "FULL BG"
    hud_text = (
        f"[{status} | {phase_name}]  [B] Mode: {bg_mode}  "
        f"[R] Restart  [C] Color  [S] Save"
    )
    txt_surf = font.render(hud_text, True, (175, 180, 200))
    screen.blit(txt_surf, (14, 14))

    # Draw clickable "Open Image (O)" button in top-right corner
    btn_rect = pygame.Rect(scene.cfg.W - 145, 9, 132, 24)
    pygame.draw.rect(screen, (38, 42, 68), btn_rect, border_radius=5)
    pygame.draw.rect(screen, (110, 175, 255), btn_rect, width=1, border_radius=5)
    btn_txt = font.render("Open Image [O]", True, (220, 235, 255))
    screen.blit(
        btn_txt,
        (
            btn_rect.centerx - btn_txt.get_width() // 2,
            btn_rect.centery - btn_txt.get_height() // 2,
        ),
    )
    return btn_rect


def main() -> None:
    """Initializes Pygame and runs the 60 FPS interactive swarm animation loop."""
    pygame.init()
    cfg = Config()
    screen = pygame.display.set_mode((cfg.W, cfg.H))
    pygame.display.set_caption(cfg.CAPTION)
    clock = pygame.time.Clock()
    hud_font = pygame.font.SysFont("consolas", 12)

    # Allow command-line image path override: `python swarm_portrait_renderer.py image.png`
    initial_image = sys.argv[1] if len(sys.argv) > 1 else cfg.IMAGE_PATH
    scene = SwarmPortraitScene(cfg, image_path=initial_image)

    elapsed = 0.0
    paused = False
    show_hud = True
    open_btn_rect = pygame.Rect(0, 0, 0, 0)
    running = True

    while running:
        dt = clock.tick(cfg.FPS) / 1000.0

        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                running = False

            # 1. Drag-and-Drop any image file directly onto the window
            elif event.type == pygame.DROPFILE:
                dropped_path = event.file
                print(f"[INFO] Loading dropped image: {dropped_path}")
                scene = SwarmPortraitScene(cfg, image_path=dropped_path)
                elapsed = 0.0
                paused = False

            # 2. Click "Open Image [O]" button in top-right corner
            elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                if show_hud and open_btn_rect.collidepoint(event.pos):
                    chosen = prompt_image_file_dialog()
                    if chosen:
                        scene = SwarmPortraitScene(cfg, image_path=chosen)
                        elapsed = 0.0
                        paused = False

            elif event.type == pygame.KEYDOWN:
                if event.key == pygame.K_ESCAPE:
                    running = False
                elif event.key == pygame.K_SPACE:
                    paused = not paused
                elif event.key == pygame.K_r:
                    elapsed = 0.0
                elif event.key == pygame.K_b:
                    scene.toggle_background_isolation()
                    elapsed = 0.0
                elif event.key == pygame.K_c:
                    scene.use_true_color_lines = not scene.use_true_color_lines
                elif event.key == pygame.K_h:
                    show_hud = not show_hud
                elif event.key == pygame.K_o:
                    chosen = prompt_image_file_dialog()
                    if chosen:
                        scene = SwarmPortraitScene(cfg, image_path=chosen)
                        elapsed = 0.0
                        paused = False
                elif event.key == pygame.K_s:
                    out_name = f"swarm_render_{int(time.time())}.png"
                    pygame.image.save(screen, out_name)
                    print(f"[INFO] Saved high-res frame to '{out_name}'")

        if not paused:
            elapsed += dt
            if elapsed > cfg.DURATION:
                elapsed = 0.0  # Loop seamlessly

        # Render current animation frame
        frame_surface = scene.render_frame(elapsed)
        screen.blit(frame_surface, (0, 0))

        if show_hud:
            open_btn_rect = draw_hud(screen, hud_font, scene, paused, elapsed)

        pygame.display.flip()

    pygame.quit()


if __name__ == "__main__":
    main()