"""
src/actions/study_guard.py
═══════════════════════════════════════════════════════════════════════════════
AYU StudyGuard & Focus Sentinel (Smart Study & Work Session Supervisor).

Real-time AI focus supervisor utilizing MediaPipe Face Mesh, Hand Tracking,
and OpenCV to supervise high-intensity study/deep-work sprints.

Capabilities:
  1. Drowsiness & Sleep Interventions (EAR - Eye Aspect Ratio tracking).
  2. Anti-Doomscroll / Phone Distraction Guard (hand and device near face).
  3. Desk Absence Detection & Auto-Pause (detects stepping away from desk).
  4. Pomodoro Focus Scoring & Live Analytics.
  5. Interactive Cyberpunk HUD Session Deliverables & Voice Alerts.
  6. Camera-free Fallback Mode (pure Pomodoro focus sprint).
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import json
import logging
import math
import os
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import cv2
import cv2.data  # type: ignore[import-untyped]
import numpy as np

try:
    import mediapipe as mp  # type: ignore[import-not-found,import-untyped]
    _MEDIAPIPE_AVAILABLE = True
except ImportError:
    mp = None  # type: ignore[assignment]
    _MEDIAPIPE_AVAILABLE = False

from core.config import (
    AYU_DIR,
    DOT_CONFIG_DIR,
    FACE_LANDMARKER_MODEL_PATH as FACE_MODEL_PATH,
    HAND_LANDMARKER_MODEL_PATH as HAND_MODEL_PATH,
    MEDIAPIPE_MODELS_DIR as MODELS_DIR,
    PROJECT_ROOT,
    PROJECT_ROOT as _PROJECT_ROOT,
    SRC_DIR as _SRC_DIR,
    STUDY_HISTORY_FILE as HISTORY_FILE,
    STUDY_SESSIONS_DIR as STUDY_DIR,
)

logger = logging.getLogger("AYU.Actions.StudyGuard")

STUDY_DIR.mkdir(parents=True, exist_ok=True)

FACE_MODEL_URL = "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/latest/face_landmarker.task"
HAND_MODEL_URL = "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/latest/hand_landmarker.task"


def _ensure_mediapipe_model(target_path: Path, url: str) -> bool:
    """Verifies or downloads MediaPipe task model assets."""
    if target_path.exists() and target_path.stat().st_size > 100000:
        return True
    try:
        import urllib.request
        target_path.parent.mkdir(parents=True, exist_ok=True)
        logger.info(f"Downloading MediaPipe model to {target_path.name}...")
        urllib.request.urlretrieve(url, target_path)
        return target_path.exists() and target_path.stat().st_size > 100000
    except Exception as exc:
        logger.warning(f"Failed to download MediaPipe model {target_path.name}: {exc}")
        return False


# MediaPipe FaceMesh Eye Landmark Indices
LEFT_EYE_LANDMARKS = [33, 160, 158, 133, 153, 144]
RIGHT_EYE_LANDMARKS = [362, 385, 387, 263, 373, 380]


@dataclass
class StudyGuardStats:
    session_id: str
    subject: str
    target_duration_min: int
    started_at_str: str
    ended_at_str: str = ""
    total_seconds: float = 0.0
    active_focus_seconds: float = 0.0
    distracted_seconds: float = 0.0
    absent_seconds: float = 0.0
    sleep_alerts: int = 0
    phone_alerts: int = 0
    absence_alerts: int = 0
    focus_score: float = 100.0
    is_completed: bool = False
    events: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class StudyGuardManager:
    """Singleton supervisor for real-time study & deep work sessions."""

    _instance: Optional[StudyGuardManager] = None

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.is_active = False
        self.is_paused = False
        self._stop_event = threading.Event()
        self._worker_thread: Optional[threading.Thread] = None

        self.current_stats: Optional[StudyGuardStats] = None
        self._speak_cb: Optional[Callable[[str], None]] = None
        self._hud_update_cb: Optional[Callable[[str, int], None]] = None

        # Thresholds
        self.EAR_SLEEP_THRESHOLD = 0.20  # EAR below this = eye closed
        self.SLEEP_TRIGGER_SECONDS = 2.5  # Eyes closed for >= 2.5s triggers alert
        self.PHONE_TRIGGER_SECONDS = 2.5  # Hand raised near face >= 2.5s triggers warning
        self.ABSENCE_TRIGGER_SECONDS = 10.0  # Empty desk >= 10s triggers absence warning
        self.ALERT_COOLDOWN_SECONDS = 7.0  # Default min cooldown between interventions
        self.SLEEP_COOLDOWN_SECONDS = 20.0
        self.PHONE_COOLDOWN_SECONDS = 15.0
        self.ABSENCE_COOLDOWN_SECONDS = 15.0

        self.consecutive_absence_alerts = 0
        self.auto_paused_due_to_absence = False
        self._last_hud_sec = -1
        self._last_alert_time = 0.0
        self._last_alert_times: Dict[str, float] = {}
        self._cap: Optional[cv2.VideoCapture] = None

    @classmethod
    def get_instance(cls) -> StudyGuardManager:
        if cls._instance is None:
            cls._instance = StudyGuardManager()
        return cls._instance

    @staticmethod
    def check_camera_available() -> Tuple[bool, int, str]:
        """Probes for a functional video capture device across indices 0 and 1 without hanging."""
        try:
            if hasattr(cv2, "utils") and hasattr(cv2.utils, "logging"):
                cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_SILENT)
        except Exception:
            pass

        for idx in (0, 1):
            try:
                backend = cv2.CAP_DSHOW if os.name == "nt" else cv2.CAP_ANY
                cap = cv2.VideoCapture(idx, backend)
                if not cap.isOpened():
                    cap.release()
                    cap = cv2.VideoCapture(idx)

                if cap.isOpened():
                    ret, frame = cap.read()
                    cap.release()
                    if ret and frame is not None and frame.size > 0 and frame.std() >= 0.5:
                        return True, idx, f"Camera verified on device index {idx}"
                else:
                    cap.release()
            except Exception:
                pass

        return False, -1, "No functional webcam detected"

    # =========================================================================
    # MATH & EYE ASPECT RATIO (EAR)
    # =========================================================================

    @staticmethod
    def _calculate_ear(landmarks: Any, eye_indices: List[int], w: int, h: int) -> float:
        """Computes Eye Aspect Ratio (EAR) for given facial landmarks."""
        try:
            pts = []
            for idx in eye_indices:
                lm = landmarks[idx]
                pts.append(np.array([lm.x * w, lm.y * h]))

            # Vertical distances: |p2 - p6|, |p3 - p5|
            v1 = np.linalg.norm(pts[1] - pts[5])
            v2 = np.linalg.norm(pts[2] - pts[4])

            # Horizontal distance: |p1 - p4|
            h_dist = np.linalg.norm(pts[0] - pts[3])

            if h_dist < 1e-6:
                return 0.3
            return float((v1 + v2) / (2.0 * h_dist))
        except Exception:
            return 0.3

    # =========================================================================
    # SESSION LIFECYCLE
    # =========================================================================

    def start_session(
        self,
        duration_minutes: int = 25,
        subject: str = "Deep Focus Sprint",
        play_lofi: bool = False,
        timer_only: bool = False,
        speak_cb: Optional[Callable[[str], None]] = None,
        hud_update_cb: Optional[Callable[[str, int], None]] = None,
    ) -> Dict[str, Any]:
        """Launches the study session monitor (Webcam Vision or Pure Pomodoro Timer)."""
        with self._lock:
            if self.is_active:
                return {
                    "success": False,
                    "message": "A study session is already active.",
                    "stats": self.current_stats.to_dict() if self.current_stats else {},
                }

        # Camera pre-flight check if not explicitly running timer-only
        cam_available, cam_idx, cam_msg = False, -1, ""
        if not timer_only:
            cam_available, cam_idx, cam_msg = self.check_camera_available()
            if not cam_available:
                return {
                    "success": False,
                    "no_camera": True,
                    "message": (
                        "No webcam detected on your system. StudyGuard requires an active camera "
                        "for vision-based focus, drowsiness, and phone tracking. "
                        "You can start in camera-free mode by specifying timer_only=True."
                    ),
                }

        with self._lock:
            self.is_active = True
            self.is_paused = False
            self.auto_paused_due_to_absence = False
            self.consecutive_absence_alerts = 0
            self._last_hud_sec = -1
            self._stop_event.clear()
            self._speak_cb = speak_cb
            self._hud_update_cb = hud_update_cb
            self._last_alert_time = 0.0
            self._last_alert_times = {}

            session_id = f"study_{int(time.time())}"
            self.current_stats = StudyGuardStats(
                session_id=session_id,
                subject=subject or "Deep Focus Sprint",
                target_duration_min=max(1, duration_minutes),
                started_at_str=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            )

            if timer_only:
                target_loop = self._run_timer_only_loop
                loop_args = (play_lofi,)
                mode_desc = "Pomodoro focus timer active (camera-free)"
            else:
                target_loop = self._run_vision_loop
                loop_args = (play_lofi, cam_idx)
                mode_desc = f"Webcam sentinel active (camera {cam_idx})"

            self._worker_thread = threading.Thread(
                target=target_loop,
                args=loop_args,
                daemon=True,
                name=f"AYU-StudyGuard-{session_id}"
            )
            self._worker_thread.start()

            start_msg = f"StudyGuard activated for {duration_minutes} minutes ({subject}). {mode_desc}."
            logger.info(start_msg)
            self._dispatch_voice_alert(f"Starting {duration_minutes} minute study session for {subject}. Stay focused, sir.")

            return {
                "success": True,
                "session_id": session_id,
                "subject": subject,
                "target_duration_min": duration_minutes,
                "timer_only": timer_only,
                "message": start_msg,
            }

    def pause_session(self) -> Dict[str, Any]:
        with self._lock:
            if not self.is_active:
                return {"success": False, "message": "No active study session to pause."}
            self.is_paused = True
            self._dispatch_voice_alert("Study session paused, sir.")
            return {"success": True, "message": "Study session paused."}

    def resume_session(self) -> Dict[str, Any]:
        with self._lock:
            if not self.is_active:
                return {"success": False, "message": "No active study session to resume."}
            self.is_paused = False
            self._dispatch_voice_alert("Resuming study session, sir. Let's stay focused.")
            return {"success": True, "message": "Study session resumed."}

    def stop_session(self) -> Dict[str, Any]:
        """Terminates session, computes final score, saves history and renders HTML report."""
        with self._lock:
            if not self.is_active or not self.current_stats:
                return {"success": False, "message": "No active study session running."}

            self._stop_event.set()
            self.is_active = False
            self.is_paused = False
            self.auto_paused_due_to_absence = False
            self.consecutive_absence_alerts = 0

        if self._worker_thread and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=2.0)

        with self._lock:
            stats = self.current_stats
            stats.ended_at_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            stats.is_completed = True

            total = max(1.0, stats.total_seconds)
            focus = stats.active_focus_seconds
            # Score formula: Focus percentage penalized by distraction events
            raw_score = (focus / total) * 100.0
            penalty = (stats.sleep_alerts * 4.0) + (stats.phone_alerts * 3.0) + (stats.absence_alerts * 2.0)
            stats.focus_score = max(0.0, min(100.0, round(raw_score - penalty, 1)))

            self._save_history(stats)
            card_path = self._generate_hud_card(stats)

            summary_text = (
                f"Study session finished! Total time: {int(stats.total_seconds // 60)}m {int(stats.total_seconds % 60)}s. "
                f"Focus Efficiency: {stats.focus_score}%. "
                f"Alerts: {stats.sleep_alerts} drowsiness, {stats.phone_alerts} phone distractions."
            )
            self._dispatch_voice_alert(f"Study session completed. Focus score: {stats.focus_score} percent.")
            return {
                "success": True,
                "stats": stats.to_dict(),
                "summary": summary_text,
                "card_path": card_path,
            }

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            if not self.is_active or not self.current_stats:
                return {"is_active": False, "message": "No study session in progress."}
            stats_dict = self.current_stats.to_dict()
            rem_sec = max(0, int((self.current_stats.target_duration_min * 60.0) - self.current_stats.total_seconds))
            mins, secs = divmod(rem_sec, 60)
            return {
                "is_active": True,
                "is_paused": self.is_paused,
                "remaining_time": f"{mins:02d}:{secs:02d}",
                "remaining_seconds": rem_sec,
                "stats": stats_dict,
                "message": f"Session '{self.current_stats.subject}' active. Remaining: {mins}m {secs}s, Focus Score: {self.current_stats.focus_score}%.",
            }

    # =========================================================================
    # WORKER LOOPS (Pure Pomodoro Timer & Vision Sentinel)
    # =========================================================================

    def _run_timer_only_loop(self, play_lofi: bool) -> None:
        """Lightweight timer-only loop when no camera is present or requested."""
        logger.info("Initializing StudyGuard Pomodoro focus timer (camera-free mode)...")
        if play_lofi:
            try:
                import webbrowser
                webbrowser.open("https://www.youtube.com/watch?v=jfKfPfyJRdk")  # Lofi Girl
            except Exception:
                pass

        target_total_sec = self.current_stats.target_duration_min * 60.0 if self.current_stats else 1500.0
        last_tick = time.time()

        try:
            while not self._stop_event.is_set():
                now = time.time()
                dt = now - last_tick
                last_tick = now

                if self.is_paused:
                    time.sleep(0.5)
                    continue

                if self.current_stats and self.current_stats.total_seconds >= target_total_sec:
                    self._dispatch_voice_alert("Great job, sir! Your scheduled study sprint is complete. Excellent work.")
                    break

                self._update_stats_tick(dt=dt, is_focused=True, is_absent=False)
                time.sleep(0.5)
        except Exception as exc:
            logger.error(f"Error in StudyGuard timer loop: {exc}")
        finally:
            logger.info("StudyGuard timer loop finished.")

    def _run_vision_loop(self, play_lofi: bool, cam_index: int = 0) -> None:
        """Webcam processing loop running on dedicated worker thread."""
        logger.info(f"Initializing StudyGuard webcam vision on camera index {cam_index}...")

        if play_lofi:
            try:
                import webbrowser
                webbrowser.open("https://www.youtube.com/watch?v=jfKfPfyJRdk")  # Lofi Girl live
            except Exception:
                pass

        face_landmarker = None
        hand_landmarker = None
        face_mesh = None
        hands = None
        face_cascade = None
        eye_cascade = None

        # 1. Preferred Modern MediaPipe Tasks API (MediaPipe 1.x / Tasks)
        if _MEDIAPIPE_AVAILABLE and mp is not None:
            try:
                from mediapipe.tasks import python as mp_python  # type: ignore[import-not-found,import-untyped]
                from mediapipe.tasks.python import vision as mp_vision  # type: ignore[import-not-found,import-untyped]

                if _ensure_mediapipe_model(FACE_MODEL_PATH, FACE_MODEL_URL):
                    face_landmarker = mp_vision.FaceLandmarker.create_from_options(
                        mp_vision.FaceLandmarkerOptions(
                            base_options=mp_python.BaseOptions(model_asset_path=str(FACE_MODEL_PATH)),
                            output_face_blendshapes=True,
                            num_faces=1,
                        )
                    )
                if _ensure_mediapipe_model(HAND_MODEL_PATH, HAND_MODEL_URL):
                    hand_landmarker = mp_vision.HandLandmarker.create_from_options(
                        mp_vision.HandLandmarkerOptions(
                            base_options=mp_python.BaseOptions(model_asset_path=str(HAND_MODEL_PATH)),
                            num_hands=2,
                        )
                    )
            except Exception as e:
                logger.debug(f"MediaPipe Tasks initialization notice: {e}")

        # 2. Legacy MediaPipe Solutions API fallback (MediaPipe < 0.10)
        if face_landmarker is None and hasattr(mp, "solutions"):
            try:
                face_mesh = mp.solutions.face_mesh.FaceMesh(
                    max_num_faces=1,
                    refine_landmarks=True,
                    min_detection_confidence=0.5,
                    min_tracking_confidence=0.5
                )
                hands = mp.solutions.hands.Hands(
                    max_num_hands=2,
                    min_detection_confidence=0.5,
                    min_tracking_confidence=0.5
                )
            except Exception as e:
                logger.debug(f"MediaPipe Solutions initialization notice: {e}")

        # 3. Fallback to OpenCV Haar Cascades if no MediaPipe engine loaded
        if face_landmarker is None and face_mesh is None and hasattr(cv2, "data") and hasattr(cv2.data, "haarcascades"):
            try:
                fc = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
                ec = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_eye.xml")
                if not fc.empty():
                    face_cascade = fc
                if not ec.empty():
                    eye_cascade = ec
            except Exception as e:
                logger.debug(f"OpenCV cascade loading notice: {e}")

        # Camera capture
        backend = cv2.CAP_DSHOW if os.name == "nt" else cv2.CAP_ANY
        cap = cv2.VideoCapture(cam_index, backend)
        if not cap.isOpened():
            cap.release()
            cap = cv2.VideoCapture(cam_index)

        if not cap.isOpened():
            logger.warning("Webcam failed to open inside vision loop; operating in fallback timer mode.")
            cap.release()
            cap = None

        eyes_closed_start = 0.0
        phone_raised_start = 0.0
        absence_start = 0.0
        last_tick = time.time()

        target_total_sec = self.current_stats.target_duration_min * 60.0 if self.current_stats else 1500.0

        try:
            while not self._stop_event.is_set():
                now = time.time()
                dt = now - last_tick
                last_tick = now

                if self.is_paused:
                    time.sleep(0.5)
                    # If auto-paused due to absence, periodically check if user has returned
                    if self.auto_paused_due_to_absence and cap and cap.isOpened():
                        ret_p, frame_p = cap.read()
                        if ret_p and frame_p is not None:
                            detected_return = False
                            rgb_p = cv2.cvtColor(frame_p, cv2.COLOR_BGR2RGB)
                            if face_landmarker and mp is not None:
                                mp_img_p = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb_p)
                                res_p = face_landmarker.detect(mp_img_p)
                                if res_p.face_landmarks:
                                    detected_return = True
                            elif face_mesh:
                                res_p = face_mesh.process(rgb_p)
                                if res_p.multi_face_landmarks:
                                    detected_return = True
                            elif face_cascade:
                                gray_p = cv2.cvtColor(frame_p, cv2.COLOR_BGR2GRAY)
                                faces_p = face_cascade.detectMultiScale(gray_p, scaleFactor=1.2, minNeighbors=4, minSize=(60, 60))
                                if len(faces_p) > 0:
                                    detected_return = True

                            if detected_return:
                                self.is_paused = False
                                self.auto_paused_due_to_absence = False
                                self.consecutive_absence_alerts = 0
                                self._dispatch_voice_alert("Welcome back, sir. Resuming study session.")
                    continue

                # Check if target duration reached
                if self.current_stats and self.current_stats.total_seconds >= target_total_sec:
                    self._dispatch_voice_alert("Great job, sir! Your scheduled study sprint is complete. Excellent work.")
                    break

                ret, frame = False, None
                if cap and cap.isOpened():
                    ret, frame = cap.read()

                if not ret or frame is None:
                    # Synthetic tick if camera is temporarily unavailable
                    self._update_stats_tick(dt=dt, is_focused=True, is_absent=False)
                    time.sleep(0.2)
                    continue

                h, w = frame.shape[:2]
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)

                face_detected = False
                eyes_closed = False
                phone_or_hand_raised = False

                mp_img = None
                if mp is not None and (face_landmarker or hand_landmarker):
                    mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)

                # 1. Face & Drowsiness Analysis (MediaPipe Tasks)
                if face_landmarker and mp_img:
                    res_f = face_landmarker.detect(mp_img)
                    if res_f.face_landmarks:
                        face_detected = True
                        lms = res_f.face_landmarks[0]

                        left_ear = self._calculate_ear(lms, LEFT_EYE_LANDMARKS, w, h)
                        right_ear = self._calculate_ear(lms, RIGHT_EYE_LANDMARKS, w, h)
                        avg_ear = (left_ear + right_ear) / 2.0

                        # Dual detection: Blendshapes (eye blink probability) + EAR geometric aspect ratio
                        blink_score = 0.0
                        if res_f.face_blendshapes:
                            shapes = {b.category_name: b.score for b in res_f.face_blendshapes[0]}
                            blink_score = (shapes.get("eyeBlinkLeft", 0.0) + shapes.get("eyeBlinkRight", 0.0)) / 2.0

                        # Eyes closed if EAR < threshold OR blink probability > 0.50
                        if avg_ear < self.EAR_SLEEP_THRESHOLD or blink_score > 0.50:
                            eyes_closed = True

                # 1b. Legacy FaceMesh fallback
                elif face_mesh:
                    results_mesh = face_mesh.process(rgb)
                    if results_mesh.multi_face_landmarks:
                        face_detected = True
                        lms = results_mesh.multi_face_landmarks[0].landmark

                        left_ear = self._calculate_ear(lms, LEFT_EYE_LANDMARKS, w, h)
                        right_ear = self._calculate_ear(lms, RIGHT_EYE_LANDMARKS, w, h)
                        avg_ear = (left_ear + right_ear) / 2.0

                        if avg_ear < self.EAR_SLEEP_THRESHOLD:
                            eyes_closed = True

                # 1c. Fallback to OpenCV Haar Cascades
                elif face_cascade:
                    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                    faces = face_cascade.detectMultiScale(gray, scaleFactor=1.2, minNeighbors=4, minSize=(60, 60))
                    if len(faces) > 0:
                        face_detected = True
                        if eye_cascade:
                            (fx, fy, fw, fh) = faces[0]
                            roi_gray = gray[fy : fy + int(fh * 0.6), fx : fx + fw]
                            eyes = eye_cascade.detectMultiScale(roi_gray, scaleFactor=1.1, minNeighbors=3, minSize=(15, 15))
                            if len(eyes) == 0:
                                eyes_closed = True

                # 2. Hand / Phone Proximity Analysis (MediaPipe Tasks)
                if hand_landmarker and mp_img:
                    res_h = hand_landmarker.detect(mp_img)
                    if res_h.hand_landmarks:
                        for hand_lms in res_h.hand_landmarks:
                            wrist = hand_lms[0]
                            index_tip = hand_lms[8]
                            # Hand/phone raised in upper 65% of frame (near face/chest)
                            if wrist.y < 0.70 or index_tip.y < 0.65:
                                phone_or_hand_raised = True
                                break

                # 2b. Legacy Hands fallback
                elif hands:
                    results_hands = hands.process(rgb)
                    if results_hands.multi_hand_landmarks:
                        for hand_lms in results_hands.multi_hand_landmarks:
                            wrist = hand_lms.landmark[0]
                            index_tip = hand_lms.landmark[8]
                            if wrist.y < 0.70 or index_tip.y < 0.65:
                                phone_or_hand_raised = True
                                break

                # Fallback if no detector loaded
                if not face_detected and not face_landmarker and not face_mesh and not face_cascade:
                    face_detected = True

                # --- 3. Drowsiness / Sleep Trigger ---
                if eyes_closed and face_detected:
                    if eyes_closed_start == 0.0:
                        eyes_closed_start = now
                    elif (now - eyes_closed_start) >= self.SLEEP_TRIGGER_SECONDS:
                        self._trigger_intervention("sleep", "Wake up, sir! Take a deep breath or grab some water.")
                        eyes_closed_start = now
                else:
                    eyes_closed_start = 0.0

                # --- 4. Phone Distraction Trigger ---
                if phone_or_hand_raised and face_detected:
                    if phone_raised_start == 0.0:
                        phone_raised_start = now
                    elif (now - phone_raised_start) >= self.PHONE_TRIGGER_SECONDS:
                        self._trigger_intervention("phone", "Sir, please put your phone down and stay focused on your work.")
                        phone_raised_start = now
                else:
                    phone_raised_start = 0.0

                # --- 5. Absence Trigger (Anti-Spam with Auto-Pause) ---
                if not face_detected:
                    if absence_start == 0.0:
                        absence_start = now
                    elif (now - absence_start) >= self.ABSENCE_TRIGGER_SECONDS:
                        if self.consecutive_absence_alerts == 0:
                            self._trigger_intervention("absence", "Sir, you've stepped away from your desk. Study session is still running.")
                            self.consecutive_absence_alerts += 1
                            absence_start = now
                        elif self.consecutive_absence_alerts == 1 and (now - absence_start) >= 20.0:
                            self._trigger_intervention("absence", "Sir, you are still away. Pausing study session until you return.")
                            self.consecutive_absence_alerts += 1
                            self.is_paused = True
                            self.auto_paused_due_to_absence = True
                            absence_start = now
                else:
                    absence_start = 0.0
                    if self.auto_paused_due_to_absence:
                        self.is_paused = False
                        self.auto_paused_due_to_absence = False
                        self.consecutive_absence_alerts = 0
                        self._dispatch_voice_alert("Welcome back, sir. Resuming study session.")
                    elif self.consecutive_absence_alerts > 0:
                        self.consecutive_absence_alerts = 0

                # Update running counters
                is_focused = face_detected and not eyes_closed and not phone_or_hand_raised
                self._update_stats_tick(dt=dt, is_focused=is_focused, is_absent=(not face_detected))

                # Keep loop frequency balanced (~12 FPS analysis is plenty and keeps CPU under 5%)
                time.sleep(0.08)

        except Exception as exc:
            logger.error(f"Error in StudyGuard vision loop: {exc}")
        finally:
            if cap:
                cap.release()
            if face_landmarker and hasattr(face_landmarker, "close"):
                face_landmarker.close()
            if hand_landmarker and hasattr(hand_landmarker, "close"):
                hand_landmarker.close()
            if face_mesh:
                face_mesh.close()
            if hands:
                hands.close()
            logger.info("StudyGuard vision loop terminated.")

    def _update_stats_tick(self, dt: float, is_focused: bool, is_absent: bool) -> None:
        with self._lock:
            if not self.current_stats:
                return
            self.current_stats.total_seconds += dt
            if is_absent:
                self.current_stats.absent_seconds += dt
            elif is_focused:
                self.current_stats.active_focus_seconds += dt
            else:
                self.current_stats.distracted_seconds += dt

            # Update live score
            total = max(1.0, self.current_stats.total_seconds)
            focus = self.current_stats.active_focus_seconds
            raw_score = (focus / total) * 100.0
            penalty = (self.current_stats.sleep_alerts * 4.0) + (self.current_stats.phone_alerts * 3.0)
            self.current_stats.focus_score = max(0.0, min(100.0, round(raw_score - penalty, 1)))

            # HUD tick callback throttled to once per second
            cur_sec = int(self.current_stats.total_seconds)
            if self._hud_update_cb and cur_sec != self._last_hud_sec:
                self._last_hud_sec = cur_sec
                pct = int((self.current_stats.total_seconds / (self.current_stats.target_duration_min * 60.0)) * 100)
                rem_sec = max(0, int((self.current_stats.target_duration_min * 60.0) - self.current_stats.total_seconds))
                mins, secs = divmod(rem_sec, 60)
                status_str = f"Focus Score: {self.current_stats.focus_score}% | Remaining: {mins:02d}:{secs:02d}"
                self._hud_update_cb(status_str, min(100, pct))

    def _trigger_intervention(self, alert_type: str, voice_msg: str) -> None:
        # Check game sentinel if available to avoid interrupting games
        try:
            # pyrefly: ignore[missing-import]
            from core.game_sentinel import get_game_sentinel_manager
            if get_game_sentinel_manager().is_game_mode_active:
                logger.debug("Suppressing StudyGuard alert because Game Mode is active.")
                return
        except Exception:
            pass

        now = time.time()
        cooldown = self.ALERT_COOLDOWN_SECONDS
        if alert_type == "sleep":
            cooldown = self.SLEEP_COOLDOWN_SECONDS
        elif alert_type == "phone":
            cooldown = self.PHONE_COOLDOWN_SECONDS
        elif alert_type == "absence":
            cooldown = self.ABSENCE_COOLDOWN_SECONDS

        last_type_time = self._last_alert_times.get(alert_type, 0.0)
        if (now - last_type_time) < cooldown:
            return

        self._last_alert_time = now
        self._last_alert_times[alert_type] = now
        with self._lock:
            if not self.current_stats:
                return
            if alert_type == "sleep":
                self.current_stats.sleep_alerts += 1
            elif alert_type == "phone":
                self.current_stats.phone_alerts += 1
            elif alert_type == "absence":
                self.current_stats.absence_alerts += 1

            self.current_stats.events.append({
                "time": datetime.now().strftime("%H:%M:%S"),
                "type": alert_type,
                "message": voice_msg,
            })

        self._dispatch_voice_alert(voice_msg)

    def _dispatch_voice_alert(self, msg: str) -> None:
        logger.info(f"[StudyGuard Voice Alert] {msg}")
        if self._speak_cb:
            try:
                self._speak_cb(msg)
                return
            except Exception as e:
                logger.warning(f"Voice callback failed: {e}")

        # Native Windows SAPI asynchronous speech fallback (does not freeze video loop)
        if os.name == "nt":
            try:
                import win32com.client  # type: ignore[import-untyped]
                speaker = win32com.client.Dispatch("SAPI.SpVoice")
                speaker.Speak(msg, 1)  # 1 = SVSFlagAsync
            except Exception:
                pass

    # =========================================================================
    # PERSISTENCE & HUD DELIVERABLE CARDS
    # =========================================================================

    def _save_history(self, stats: StudyGuardStats) -> None:
        try:
            history = []
            if HISTORY_FILE.exists() and HISTORY_FILE.stat().st_size > 0:
                try:
                    with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                        history = json.load(f)
                except Exception:
                    history = []
            history.append(stats.to_dict())
            with open(HISTORY_FILE, "w", encoding="utf-8") as f:
                json.dump(history, f, indent=2)
        except Exception as e:
            logger.error(f"Failed to save study history: {e}")

    def _generate_hud_card(self, stats: StudyGuardStats) -> str:
        """Renders an interactive cyberpunk study report card HTML."""
        total_m = int(stats.total_seconds // 60)
        total_s = int(stats.total_seconds % 60)
        focus_m = int(stats.active_focus_seconds // 60)
        focus_s = int(stats.active_focus_seconds % 60)

        card_path = STUDY_DIR / f"{stats.session_id}_report.html"

        html_content = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>AYU StudyGuard Session Report</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }}
  body {{ background: #080c14; color: #e2e8f0; padding: 28px 16px; min-height: 100vh; display: flex; justify-content: center; align-items: flex-start; }}
  .container {{ width: 100%; max-width: 680px; background: rgba(15, 23, 42, 0.85); border: 1px solid #1e293b; border-radius: 18px; padding: 32px; box-shadow: 0 16px 40px rgba(0,0,0,0.6); backdrop-filter: blur(14px); }}
  .header {{ display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid #334155; padding-bottom: 18px; margin-bottom: 24px; }}
  .badge {{ background: linear-gradient(135deg, #0ea5e9, #3b82f6); color: #fff; font-size: 11px; font-weight: 700; text-transform: uppercase; padding: 5px 12px; border-radius: 20px; letter-spacing: 0.05em; }}
  .title {{ font-size: 24px; font-weight: 800; color: #f8fafc; letter-spacing: -0.02em; }}
  .grid {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 14px; margin-bottom: 24px; }}
  .stat-card {{ background: rgba(30, 41, 59, 0.6); border: 1px solid #334155; border-radius: 12px; padding: 18px 14px; text-align: center; }}
  .stat-val {{ font-size: 26px; font-weight: 800; color: #38bdf8; margin-top: 4px; }}
  .stat-label {{ font-size: 11px; color: #94a3b8; text-transform: uppercase; letter-spacing: 0.06em; }}
  .score-card {{ background: linear-gradient(135deg, rgba(14, 165, 233, 0.18), rgba(99, 102, 241, 0.18)); border: 1px solid #0ea5e9; border-radius: 14px; padding: 22px; text-align: center; margin-bottom: 24px; }}
  .score-val {{ font-size: 52px; font-weight: 900; color: #38bdf8; text-shadow: 0 0 24px rgba(56, 189, 248, 0.45); }}
  .events-box {{ background: rgba(30, 41, 59, 0.45); border-radius: 12px; padding: 18px; border: 1px solid #1e293b; }}
  .event-item {{ font-size: 13px; color: #cbd5e1; padding: 10px 0; border-bottom: 1px solid rgba(255,255,255,0.06); display: flex; justify-content: space-between; }}
  .event-item:last-child {{ border-bottom: none; }}
</style>
</head>
<body>
<div class="container">
  <div class="header">
    <div>
      <div class="title">🧠 AYU StudyGuard Focus Report</div>
      <div style="font-size: 13px; color: #94a3b8; margin-top: 4px;">Subject: <strong>{stats.subject}</strong> • {stats.started_at_str}</div>
    </div>
    <div class="badge">Session Complete</div>
  </div>

  <div class="score-card">
    <div class="stat-label">Focus Efficiency Score</div>
    <div class="score-val">{stats.focus_score}%</div>
    <div style="font-size: 13px; color: #93c5fd; margin-top: 6px;">Deep Flow State Maintained</div>
  </div>

  <div class="grid">
    <div class="stat-card">
      <div class="stat-label">Total Time</div>
      <div class="stat-val">{total_m}m {total_s}s</div>
    </div>
    <div class="stat-card">
      <div class="stat-label">Active Focus</div>
      <div class="stat-val">{focus_m}m {focus_s}s</div>
    </div>
    <div class="stat-card">
      <div class="stat-label">Alerts</div>
      <div class="stat-val" style="color: {'#ef4444' if (stats.sleep_alerts + stats.phone_alerts) > 0 else '#22c55e'};">{stats.sleep_alerts + stats.phone_alerts}</div>
    </div>
  </div>

  <div class="events-box">
    <div style="font-size: 12px; font-weight: 700; color: #94a3b8; margin-bottom: 10px; text-transform: uppercase; letter-spacing: 0.05em;">Sentinel Interventions</div>
    <div class="event-item"><span>😴 Drowsiness / Sleep Warnings</span><span style="font-weight: 700;">{stats.sleep_alerts}</span></div>
    <div class="event-item"><span>📱 Phone / Doomscroll Alerts</span><span style="font-weight: 700;">{stats.phone_alerts}</span></div>
    <div class="event-item"><span>🙈 Desk Absence Events</span><span style="font-weight: 700;">{stats.absence_alerts}</span></div>
  </div>
</div>
</body>
</html>
"""
        try:
            with open(card_path, "w", encoding="utf-8") as f:
                f.write(html_content)
        except Exception as e:
            logger.error(f"Failed to write study HUD card: {e}")

        return str(card_path.resolve())


# =============================================================================
# CONVENIENCE MODULE-LEVEL FUNCTIONS
# =============================================================================

def get_study_guard_manager() -> StudyGuardManager:
    """Return the global StudyGuardManager singleton."""
    return StudyGuardManager.get_instance()


def start_study_session(
    duration_minutes: int = 25,
    subject: str = "Deep Focus Sprint",
    play_lofi: bool = False,
    timer_only: bool = False,
    speak_cb: Optional[Callable[[str], None]] = None,
    hud_update_cb: Optional[Callable[[str, int], None]] = None,
) -> Dict[str, Any]:
    """Starts a new study session."""
    return get_study_guard_manager().start_session(
        duration_minutes=duration_minutes,
        subject=subject,
        play_lofi=play_lofi,
        timer_only=timer_only,
        speak_cb=speak_cb,
        hud_update_cb=hud_update_cb,
    )


def stop_study_session() -> Dict[str, Any]:
    """Stops the active study session and generates report."""
    return get_study_guard_manager().stop_session()


def pause_study_session() -> Dict[str, Any]:
    """Pauses the active study session."""
    return get_study_guard_manager().pause_session()


def resume_study_session() -> Dict[str, Any]:
    """Resumes the paused study session."""
    return get_study_guard_manager().resume_session()


def get_study_status() -> Dict[str, Any]:
    """Returns current active session stats and status."""
    return get_study_guard_manager().get_status()


def check_camera() -> Tuple[bool, int, str]:
    """Checks if a functional webcam is available."""
    return StudyGuardManager.check_camera_available()


def get_study_history() -> List[Dict[str, Any]]:
    """Loads all completed study session records."""
    if HISTORY_FILE.exists():
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []
    return []


# =============================================================================
# CLI ENTRY POINT
# =============================================================================

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="AYU StudyGuard & Focus Sentinel CLI")
    parser.add_argument("action", choices=["start", "stop", "pause", "resume", "status", "test-cam"], help="Action to run")
    parser.add_argument("--minutes", "-m", type=int, default=25, help="Session duration in minutes (default: 25)")
    parser.add_argument("--subject", "-s", type=str, default="Deep Focus Sprint", help="Subject or task name")
    parser.add_argument("--timer-only", action="store_true", help="Run without webcam tracking")
    parser.add_argument("--lofi", action="store_true", help="Launch background Lofi music")

    args = parser.parse_args()

    if args.action == "test-cam":
        available, idx, msg = check_camera()
        print(f"Camera check: available={available}, index={idx}, message='{msg}'")
    elif args.action == "start":
        res = start_study_session(
            duration_minutes=args.minutes,
            subject=args.subject,
            play_lofi=args.lofi,
            timer_only=args.timer_only,
        )
        print(json.dumps(res, indent=2))
        if res.get("success"):
            print("\nSession running in background. Run 'python study_guard.py status' or 'stop'.")
            try:
                # Keep main thread alive if launched directly
                while get_study_guard_manager().is_active:
                    time.sleep(1)
            except KeyboardInterrupt:
                print("\nInterrupted by user. Stopping session...")
                stop_res = stop_study_session()
                print(json.dumps(stop_res, indent=2))
    elif args.action == "stop":
        res = stop_study_session()
        print(json.dumps(res, indent=2))
    elif args.action == "pause":
        res = pause_study_session()
        print(json.dumps(res, indent=2))
    elif args.action == "resume":
        res = resume_study_session()
        print(json.dumps(res, indent=2))
    elif args.action == "status":
        res = get_study_status()
        print(json.dumps(res, indent=2))

