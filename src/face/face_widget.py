"""
PySide6 3D Face Avatar Widget integrating Mark-LVI Lip-Sync with WebEngine 3D Model Renderer.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from face.face_server import get_face_server
from face.lypsyn.lipsync import ModelLipSync

try:
    from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
    from PySide6.QtWidgets import QStackedLayout, QVBoxLayout, QWidget
    try:
        from PySide6.QtWebEngineCore import QWebEngineSettings  # type: ignore
        from PySide6.QtWebEngineWidgets import QWebEngineView  # type: ignore
        HAS_WEBENGINE = True
    except ImportError:
        HAS_WEBENGINE = False
        QWebEngineView = None
        QWebEngineSettings = None
except ImportError:
    # Headless stub when running without Qt GUI environment
    HAS_WEBENGINE = False
    QWidget = object  # type: ignore
    QObject = object  # type: ignore
    QTimer: Any = None
    QUrl: Any = None
    Qt: Any = None
    Signal: Any = None
    QVBoxLayout: Any = None
    QStackedLayout: Any = None
    QObject = object
    QTimer: Any = None
    QUrl: Any = None
    Qt: Any = None
    Signal: Any = None
    QVBoxLayout: Any = None
    QStackedLayout: Any = None


class Face3DWidget(QWidget):  # type: ignore
    """Interactive 3D Face Avatar Widget with Mark-LVI Lip-Sync.

    Compatible with frontend_engine.py UIProtocol:
      - update_mouth(openness, width)
      - push_visemes(frames, hop, at)
      - set_audio_level(level)
      - feed_text(text)
      - set_state(state)
    """

    def __init__(self, parent: Any | None = None, renderer: str = "face") -> None:
        self._renderer = "sentinel" if str(renderer).lower() == "sentinel" else "face"
        app = None
        if QWidget is not object:
            try:
                from PySide6.QtWidgets import QApplication
                app = QApplication.instance()
            except Exception:
                app = None

        if app is not None:
            super().__init__(parent)
            self._has_gui = True
        else:
            self._has_gui = False

        self.lipsync = ModelLipSync()
        self._server = get_face_server()
        self._port = self._server.start()

        self._web_view: Any | None = None
        self._is_ready: bool = False
        self._state: str = "IDLE"
        self._speaking: bool = False
        self.muted: bool = False
        self._audio_level: float = 0.0

        if self._has_gui:
            self._init_ui()

    def _init_ui(self) -> None:
        if QWidget is object:
            return

        self.setMinimumSize(280, 260)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        if HAS_WEBENGINE and QWebEngineView is not None and QWebEngineSettings is not None:
            self._web_view = QWebEngineView(self)
            self._web_view.page().setBackgroundColor(Qt.GlobalColor.transparent)
            self._web_view.setStyleSheet("background: transparent; border: none;")

            settings = self._web_view.settings()
            settings.setAttribute(QWebEngineSettings.WebAttribute.WebGLEnabled, True)
            settings.setAttribute(QWebEngineSettings.WebAttribute.Accelerated2dCanvasEnabled, False)
            settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, True)
            settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
            settings.setAttribute(QWebEngineSettings.WebAttribute.PlaybackRequiresUserGesture, False)

            asset = "sentinel/sentinel.html" if self._renderer == "sentinel" else "face_renderer.html"
            url = self._server.get_url(asset)
            self._web_view.load(QUrl(url))
            layout.addWidget(self._web_view)

            # Polling timer for model ready status
            self._ready_timer = QTimer(self)
            self._ready_timer.setInterval(100)
            self._ready_timer.timeout.connect(self._check_ready)
            self._ready_timer.start()

            # Animation step timer (60 Hz)
            self._step_timer = QTimer(self)
            self._step_timer.setInterval(16)
            self._step_timer.timeout.connect(self._on_tick)
            self._step_timer.start()

    def _check_ready(self) -> None:
        if not self._web_view or self._is_ready:
            if hasattr(self, "_ready_timer"):
                self._ready_timer.stop()
            return

        def _cb(res):
            if res:
                self._is_ready = True
                if hasattr(self, "_ready_timer"):
                    self._ready_timer.stop()

        self._web_view.page().runJavaScript(
            "Boolean(window.ayuFace && window.ayuFace.isReady());",
            _cb
        )

    def _on_tick(self) -> None:
        """Periodic 60Hz step pushing computed Mark-LVI weights to the 3D model."""
        try:
            amp = getattr(self, "_audio_level", 0.0) if self._speaking else None
            weights = self.lipsync.step(
                speaking=self._speaking,
                muted=self.muted,
                state=self._state,
                amp=amp
            )
            if self._web_view and self._is_ready:
                head_pose = self.lipsync.get_head_pose()
                blend = self.lipsync.speech_blend
                is_spk = self.lipsync.is_speaking
                payload = json.dumps(weights)
                pose_json = json.dumps(list(head_pose))
                js = f"window.ayuFace && window.ayuFace.applyWeights({payload}, {pose_json}, {str(is_spk).lower()}, {blend:.3f});"
                self._web_view.page().runJavaScript(js)
        except Exception:
            pass

    # ── UIProtocol & Speech Engine Interfaces ─────────────────────────────────

    def update_mouth(self, openness: float, width: float) -> None:
        """Updates mouth aperture and lip spread using Mark-LVI viseme formulation."""
        self.lipsync.update_mouth(openness, width)

    def push_visemes(self, frames: Sequence[tuple[float, float, float]], hop: float, at: float) -> None:
        """Posts continuous schedule of (level, openness, width) frames."""
        self.lipsync.push_visemes(frames, hop, at)

    def feed_text(self, text: str) -> None:
        """Feeds upcoming assistant spoken text into the phonetic viseme pipeline."""
        self.lipsync.feed_text(text)

    def set_audio_level(self, level: float) -> None:
        """Sets display audio energy level."""
        self._audio_level = max(0.0, min(1.0, float(level)))
        self.lipsync.set_audio_level(level)

    def set_state(self, state: str) -> None:
        """Sets assistant operational state (e.g. LISTENING, SPEAKING, THINKING, SLEEPING)."""
        self._state = str(state).upper()
        self._speaking = (self._state == "SPEAKING")
        if self._web_view and self._is_ready:
            self._web_view.page().runJavaScript(
                f"window.ayuFace && window.ayuFace.setState && window.ayuFace.setState('{self._state.lower()}');"
            )
            if self._state == "THINKING":
                self.set_mood("#ffaa00")
            elif self._state == "SLEEPING":
                self.set_mood("#555555")
            else:
                self.set_mood("#00f3ff")

    def set_speaking(self, speaking: bool) -> None:
        """Notifies whether voice output is currently sounding."""
        self._speaking = bool(speaking)

    def set_mood(self, color_hex: str) -> None:
        """Changes conduit, eye, and ambient aura accent colors."""
        if self._web_view and self._is_ready:
            self._web_view.page().runJavaScript(f"window.ayuFace && window.ayuFace.setMood('{color_hex}');")

    def look_at(self, nx: float, ny: float) -> None:
        """Directs head gaze toward normalized coordinates (-1.0..+1.0)."""
        if self._web_view and self._is_ready:
            self._web_view.page().runJavaScript(f"window.ayuFace && window.ayuFace.lookAt({nx:.3f}, {ny:.3f});")

    def reset(self) -> None:
        """Resets lipsync and 3D face to idle state."""
        self._speaking = False
        self._audio_level = 0.0
        self.lipsync.reset()
        if self._web_view and self._is_ready:
            self._web_view.page().runJavaScript("window.ayuFace && window.ayuFace.reset();")
