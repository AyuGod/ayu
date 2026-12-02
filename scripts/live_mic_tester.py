"""
Interactive Gemini Live Voice & Audio Testing Studio.

A production-grade testing PySide6 GUI interface for exercising and testing full-duplex live voice
and multimodal vision sessions over the Google Gemini Live API, fully integrated with
LiveSessionEngine from speech.live_session_main.

Key Capabilities:
    - Live 16 kHz PCM microphone capture with hardware device routing and VU meter.
    - 24 kHz PCM speaker playback with host API routing and diagnostic test tones.
    - 3D Holographic Face Avatar with Mark-LVI lip-sync visemes and state mood shifts.
    - 2D Viseme Aperture Gauge displaying mouth openness and phonetic spread.
    - Dynamic live voice switching across all prebuilt voice presets without dropping session context.
    - Dynamic audio endpoint switching with seamless live stream recovery.
    - Push-to-Talk (PTT) hardware gating with Spacebar shortcut and press-to-hold control.
    - Full-duplex barge-in / Headphone Mode toggle and EchoGuard status.
    - Multimodal Vision snapshot testing: Desktop screen captures, webcam frames, and continuous live cam.
    - Sleep / Wake lifecycle testing with inactivity sleep watchdog support.
    - Auto-confirm gating and tool execution logging for all registered system tools.
    - Real-time telemetry monitoring: dropped frames, buffer underflows, latency, and reconnections.
    - Colored rich-text developer console for user speech, model transcriptions, tool events, and errors.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
import logging
import os
from pathlib import Path
import sys
import threading
from typing import Any, Callable, Dict, Optional, Sequence, Tuple

# Ensure project root is on sys.path so src.core.config can be imported
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from PySide6 import QtCore, QtGui
from PySide6.QtCore import QObject, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QLinearGradient, QPen
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

try:
    from speech.live_session_main import (
        DEFAULT_ASSISTANT_VOICE,
        LIVE_MODEL,
        LIVE_MODELS,
        RECEIVE_SAMPLE_RATE,
        SEND_SAMPLE_RATE,
        LiveSessionEngine,
        fetch_active_tool_declarations,
        resolve_gemini_api_key,
    )
    from speech import audio_devices
except ImportError:
    from src.speech.live_session_main import (
        DEFAULT_ASSISTANT_VOICE,
        LIVE_MODEL,
        LIVE_MODELS,
        RECEIVE_SAMPLE_RATE,
        SEND_SAMPLE_RATE,
        LiveSessionEngine,
        fetch_active_tool_declarations,
        resolve_gemini_api_key,
    )
    try:
        from src.speech import audio_devices
    except ImportError:
        audio_devices = None

try:
    from face.face_widget import Face3DWidget
except ImportError:
    try:
        from src.face.face_widget import Face3DWidget
    except ImportError:
        Face3DWidget = None


# ── Face 3D Fallback Placeholder ─────────────────────────────────────────────

class Face3DPlaceholder(QFrame):
    """Fallback visualizer used when 3D WebEngine or face dependencies are unavailable."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(280, 260)
        self.setObjectName("CardFrame")
        self._state: str = "IDLE"
        self._audio_level: float = 0.0
        self._openness: float = 0.0
        self._width: float = 0.0
        self.muted: bool = False

        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._lbl = QLabel("3D Face Renderer\n(Headless / Standby Mode)")
        self._lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._lbl.setObjectName("MutedLabel")
        layout.addWidget(self._lbl)

    def set_state(self, state: str) -> None:
        self._state = state
        self.update()

    def set_audio_level(self, level: float) -> None:
        self._audio_level = level
        self.update()

    def update_mouth(self, openness: float, width: float) -> None:
        self._openness = openness
        self._width = width
        self.update()

    def push_visemes(self, frames: Sequence[Tuple[float, float, float]], hop: float, at: float) -> None:
        if frames:
            self._audio_level = frames[0][0]
            self._openness = frames[0][1]
            self._width = frames[0][2]
            self.update()

    def feed_text(self, text: str) -> None:
        pass

    def reset(self) -> None:
        self._audio_level = 0.0
        self._openness = 0.0
        self._width = 0.0
        self.update()


# ── Qt Session UI Adapter ────────────────────────────────────────────────────

class QtSessionUIAdapter(QObject):
    """Complete, thread-safe UI bridge fulfilling the LiveSessionEngine UI protocol."""

    state_changed = Signal(str)
    audio_level_changed = Signal(float)
    user_transcribed = Signal(str)
    assistant_transcribed = Signal(str)
    tool_event = Signal(str, str, str)  # name, status, details
    system_event = Signal(str)
    error_event = Signal(str)
    log_received = Signal(str)
    mouth_updated = Signal(float, float)
    visemes_pushed = Signal(list, float, float)
    text_fed = Signal(str)
    confirm_requested = Signal(str, str, object)  # title, description, callback
    session_reset = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.muted: bool = False
        self.push_to_talk: bool = False
        self.auto_confirm: bool = True
        self.current_state: str = "IDLE"

    def set_state(self, state: str) -> None:
        self.current_state = state.upper()
        self.state_changed.emit(self.current_state)

    def set_audio_level(self, level: float) -> None:
        self.audio_level_changed.emit(float(level))

    def write_log(self, message: str) -> None:
        clean = message.strip()
        if not clean:
            return

        now_str = datetime.now().strftime("%H:%M:%S")

        if clean.startswith("Assistant:"):
            txt = clean.replace("Assistant:", "", 1).strip()
            try:
                print(f"[{now_str}] [  𝙰𝙸  ] {txt}", flush=True)
            except Exception:
                pass
            self.assistant_transcribed.emit(txt)
        elif clean.startswith("User:"):
            txt = clean.replace("User:", "", 1).strip()
            try:
                print(f"[{now_str}] [ 𝚄𝚂𝙴𝚁 ] {txt}", flush=True)
            except Exception:
                pass
            self.user_transcribed.emit(txt)
        elif clean.startswith("TOOL:"):
            raw_tool = clean.replace("TOOL:", "", 1).strip()
            try:
                print(f"[{now_str}] [ 𝚃𝙾𝙾𝙻 ] {raw_tool}", flush=True)
            except Exception:
                pass

            if "Executing" in raw_tool:
                name = raw_tool.replace("Executing", "").replace("'", "").replace("...", "").split()[0].strip()
                self.tool_event.emit(name, "running", raw_tool)
            elif "Finished" in raw_tool:
                name = raw_tool.replace("Finished", "").replace("'", "").split()[0].strip()
                self.tool_event.emit(name, "completed", raw_tool)
            else:
                self.tool_event.emit("system", "info", raw_tool)
        elif clean.startswith("ERR:"):
            raw_err = clean.replace("ERR:", "", 1).strip()
            try:
                print(f"[{now_str}] [ 𝙴𝚁𝚁𝙾𝚁 ] {raw_err}", file=sys.stderr, flush=True)
            except Exception:
                pass
            self.error_event.emit(raw_err)
        elif clean.startswith("SYS:"):
            raw_sys = clean.replace("SYS:", "", 1).strip()
            if any(k in raw_sys for k in ("Connected to", "Session disconnected", "Reconnecting session")):
                try:
                    print(f"[{now_str}] [ 𝙻𝙸𝚅𝙴 ] {raw_sys}", flush=True)
                except Exception:
                    pass
            self.system_event.emit(raw_sys)
        else:
            self.log_received.emit(clean)

    def update_mouth(self, openness: float, width: float) -> None:
        self.mouth_updated.emit(float(openness), float(width))

    def push_visemes(self, frames: Sequence[Tuple[float, float, float]], hop: float, at: float) -> None:
        self.visemes_pushed.emit(list(frames), float(hop), float(at))

    def feed_text(self, text: str) -> None:
        self.text_fed.emit(text)

    def reset(self) -> None:
        self.session_reset.emit()

    def show_confirm(self, title: str, description: str, on_confirm: Callable[[], Any]) -> Any:
        if self.auto_confirm:
            self.system_event.emit(f"Auto-Confirmed Tool: {title} — {description}")
            if callable(on_confirm):
                return on_confirm()
            return True
        self.confirm_requested.emit(title, description, on_confirm)
        return False

    def hide_confirm(self) -> None:
        pass


# ── Async Engine Runner Thread ───────────────────────────────────────────────

class EngineWorkerThread(QThread):
    """Runs the asynchronous LiveSessionEngine inside an isolated QThread and event loop."""

    session_started = Signal()
    session_stopped = Signal()
    session_error = Signal(str)

    def __init__(
        self,
        adapter: QtSessionUIAdapter,
        voice: str = DEFAULT_ASSISTANT_VOICE,
        model: str = LIVE_MODEL,
        input_device: Optional[str] = None,
        output_device: Optional[str] = None,
        assume_headphones: bool = False,
        ptt_enabled: bool = False,
    ) -> None:
        super().__init__()
        self.adapter = adapter
        self.voice = voice
        self.model = model
        self.input_device = input_device
        self.output_device = output_device
        self.assume_headphones = assume_headphones
        self.ptt_enabled = ptt_enabled

        self.engine: Optional[LiveSessionEngine] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    def run(self) -> None:
        """Entry point executing the asyncio event loop."""
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)

        try:
            self.engine = LiveSessionEngine(
                ui=self.adapter,
                assume_headphones=self.assume_headphones,
            )
            try:
                from core.cognitive_bridge import get_cognitive_bridge
                bridge = get_cognitive_bridge()
                bridge.mount_ui(self.adapter)
                bridge.attach_speech_engine(self.engine)
            except Exception:
                pass
            self.engine._active_voice = self.voice
            self.engine._active_model = self.model

            # Bind dynamic hardware endpoint resolution
            self._bind_device_resolvers()

            # Configure Push-To-Talk if pre-enabled
            if self.ptt_enabled:
                self.engine.configure_push_to_talk(True)

            self.session_started.emit()
            self._loop.run_until_complete(self.engine.run_live_session())
        except asyncio.CancelledError:
            pass
        except Exception as err:
            now_str = datetime.now().strftime("%H:%M:%S")
            try:
                print(f"[{now_str}] [ 𝙴𝚁𝚁𝙾𝚁 ] Live Engine: {err}", file=sys.stderr, flush=True)
            except Exception:
                pass
            self.session_error.emit(str(err))
        finally:
            if self._loop and not self._loop.is_closed():
                try:
                    self._loop.close()
                except Exception:
                    pass
            self.session_stopped.emit()

    def _bind_device_resolvers(self) -> None:
        """Injects dynamic device resolver linking selected GUI endpoints to sounddevice indices."""
        if self.engine is None:
            return

        def _custom_resolve(direction: str) -> Any:
            target = self.input_device if direction == "input" else self.output_device
            if not target or target in ("Default Microphone", "Default Speaker", "System default"):
                return None
            if audio_devices is not None:
                try:
                    return audio_devices.resolve_audio_device_index(target, direction)
                except Exception:
                    pass
            return None

        self.engine._resolve_audio_device = _custom_resolve

    # ── Thread-Safe Engine Controls ──────────────────────────────────────────

    def stop_session(self) -> None:
        """Triggers clean teardown of the running engine."""
        if self.engine is not None:
            self.engine.stop_engine()

    def send_text_prompt(self, text: str) -> None:
        """Submits user text turn into the live session."""
        if self.engine is not None and self.isRunning():
            self.engine.send_text_prompt(text)

    def interrupt_playback(self) -> None:
        """Immediately halts active assistant audio playback."""
        if self.engine is not None and self.isRunning():
            self.engine.interrupt_playback()

    def set_ptt_state(self, held: bool) -> None:
        """Updates Push-to-Talk held status."""
        if self.engine is not None and self.isRunning():
            self.engine.handle_push_to_talk_event(held)

    def configure_push_to_talk(self, enabled: bool) -> None:
        """Enables or disables Push-to-Talk mic gating."""
        self.ptt_enabled = enabled
        if self.engine is not None and self.isRunning():
            self.engine.configure_push_to_talk(enabled)

    def set_voice(self, new_voice: str) -> None:
        """Switches assistant voice and requests live session renewal."""
        self.voice = new_voice
        if self.engine is not None and self.isRunning():
            self.engine._active_voice = new_voice
            self.engine.handle_voice_configuration_change()

    def set_audio_device(self, direction: str, device_name: Optional[str]) -> None:
        """Updates active audio hardware device and re-initializes endpoints."""
        if direction == "input":
            self.input_device = device_name
        else:
            self.output_device = device_name

        if self.engine is not None and self.isRunning():
            self.engine.handle_audio_endpoint_change()

    def set_headphone_mode(self, enabled: bool) -> None:
        """Toggles full-duplex barge-in mode."""
        self.assume_headphones = enabled
        if self.engine is not None:
            self.engine._assume_headphones = enabled

    def toggle_sleep(self) -> None:
        """Toggles between awake and asleep standby modes."""
        if self.engine is not None and self.isRunning():
            self.engine.manual_wake_toggle()

    def request_visual_snapshot(self, source: str = "screen", focus_text: str = "") -> None:
        """Captures and transmits a desktop screen or webcam frame to Gemini Live."""
        if self.engine is not None and self.isRunning():
            self.engine.request_visual_snapshot(source=source, focus_text=focus_text)

    def toggle_webcam_stream(self, active: bool) -> None:
        """Toggles continuous webcam streaming."""
        if self.engine is not None:
            self.engine._vision_cam_active = active

    def get_telemetry_metrics(self) -> Dict[str, Any]:
        """Collects engine health, buffer metrics, and tuning parameters."""
        if self.engine is None:
            return {}
        metrics = dict(getattr(self.engine, "_metrics", {}))
        return {
            "metrics": metrics,
            "state": getattr(self.adapter, "current_state", "IDLE"),
            "model": getattr(self.engine, "_active_model", self.model),
            "voice": getattr(self.engine, "_active_voice", self.voice),
            "input_active": getattr(self.engine, "_device_input_active", False),
            "output_active": getattr(self.engine, "_device_output_active", False),
            "awake": getattr(self.engine, "_awake", True),
            "muted": getattr(self.adapter, "muted", False),
            "ptt_enabled": getattr(self.engine, "_ptt_enabled", False),
            "ptt_held": getattr(self.engine, "_ptt_held", False),
            "vision_cam_active": getattr(self.engine, "_vision_cam_active", False),
            "latency": getattr(self.engine, "_out_latency", 0.05),
        }


# ── Audio VU Level Meter ─────────────────────────────────────────────────────

class AudioVUMeter(QFrame):
    """Hardware graphical audio level VU meter with smooth decibel gradient decay."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(24)
        self.setFixedHeight(24)
        self._level: float = 0.0
        self._target_level: float = 0.0
        self.setStyleSheet("background-color: #0b111e; border-radius: 4px; border: 1px solid #1e293b;")

        # Decay animation timer (40 FPS)
        self._timer = QTimer(self)
        self._timer.setInterval(25)
        self._timer.timeout.connect(self._decay_step)
        self._timer.start()

    def set_level(self, level: float) -> None:
        clipped = max(0.0, min(1.0, float(level)))
        if clipped > self._target_level:
            self._target_level = clipped
            self._level = clipped
        else:
            self._target_level = clipped
        self.update()

    def _decay_step(self) -> None:
        if self._level > self._target_level:
            self._level = max(self._target_level, self._level - 0.05)
            self.update()

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = self.contentsRect()
        fill_width = int(rect.width() * self._level)

        if fill_width > 0:
            gradient = QLinearGradient(0, 0, rect.width(), 0)
            gradient.setColorAt(0.0, QColor("#10b981"))   # Emerald Green
            gradient.setColorAt(0.55, QColor("#38bdf8"))  # Cyan / Light Blue
            gradient.setColorAt(0.80, QColor("#f59e0b"))  # Amber Warning
            gradient.setColorAt(1.0, QColor("#ef4444"))   # Red Peak

            fill_rect = QtCore.QRect(rect.x(), rect.y(), fill_width, rect.height())
            painter.fillRect(fill_rect, gradient)


# ── Viseme Lip-Sync Aperture Gauge ───────────────────────────────────────────

class VisemeApertureWidget(QFrame):
    """Visualizes real-time mouth openness and horizontal phonetic spread."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedSize(140, 70)
        self.setStyleSheet("background-color: #0b111e; border: 1px solid #1e293b; border-radius: 8px;")
        self._openness: float = 0.0
        self._width: float = 0.0

    def update_values(self, openness: float, width: float) -> None:
        self._openness = max(0.0, min(1.0, float(openness)))
        self._width = max(-1.0, min(1.0, float(width)))
        self.update()

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        cx, cy = self.width() / 2.0, self.height() / 2.0
        base_rx = 26.0 + (self._width * 14.0)
        base_ry = 5.0 + (self._openness * 22.0)

        pen = QPen(QColor("#a855f7"), 2.5)
        painter.setPen(pen)
        painter.setBrush(QColor(168, 85, 247, 50))
        painter.drawEllipse(QtCore.QPointF(cx, cy), base_rx, base_ry)


# ── Main Testing Window ──────────────────────────────────────────────────────

class LiveMicTesterWindow(QMainWindow):
    """Main desktop testing studio for Gemini Live bidirectional voice and vision sessions."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Gemini Live — Interactive Voice & Multimodal Studio")
        self.resize(1240, 860)
        self.setMinimumSize(980, 680)

        self.adapter = QtSessionUIAdapter()
        self.worker_thread: Optional[EngineWorkerThread] = None
        self.face_widget: Any = None

        self._active_tools_count: int = 0
        self._diagnostics_active: bool = False

        self._init_ui()
        self._wire_signals()
        self._apply_styles()
        self._populate_audio_devices()
        self._discover_tools()

        # Telemetry poll timer (1 Hz)
        self._telemetry_timer = QTimer(self)
        self._telemetry_timer.setInterval(1000)
        self._telemetry_timer.timeout.connect(self._update_telemetry_bar)
        self._telemetry_timer.start()

    def _init_ui(self) -> None:
        """Constructs desktop layouts, hardware selector panels, and controls."""
        main_widget = QWidget(self)
        self.setCentralWidget(main_widget)
        root_layout = QVBoxLayout(main_widget)
        root_layout.setContentsMargins(18, 14, 18, 14)
        root_layout.setSpacing(10)

        # ── 1. Header Banner ─────────────────────────────────────────────────
        header_bar = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(2)

        title_label = QLabel("Gemini Live Voice & Multimodal Studio")
        title_label.setObjectName("MainTitle")
        subtitle_label = QLabel("Real-Time Full-Duplex Bidirectional Audio, Vision & Tool Calling Engine")
        subtitle_label.setObjectName("SubTitle")
        title_box.addWidget(title_label)
        title_box.addWidget(subtitle_label)

        header_bar.addLayout(title_box)
        header_bar.addStretch()

        # Tools Indicator Badge
        self.btn_tools_badge = QPushButton("🛠️ Tools: 0 Active")
        self.btn_tools_badge.setObjectName("BadgeAmber")
        self.btn_tools_badge.setToolTip("Click to view declared live tools")
        self.btn_tools_badge.clicked.connect(self._show_tools_dialog)
        header_bar.addWidget(self.btn_tools_badge)

        # API Key Status Badge
        api_key = resolve_gemini_api_key()
        if api_key:
            masked = f"API Key: {api_key[:6]}...{api_key[-4:]}"
            self.key_badge = QLabel(f"🔑 {masked}")
            self.key_badge.setObjectName("BadgeGreen")
        else:
            self.key_badge = QLabel("⚠️ NO API KEY DETECTED")
            self.key_badge.setObjectName("BadgeRed")
        header_bar.addWidget(self.key_badge)

        # Status badge
        self.status_badge = QLabel("● IDLE")
        self.status_badge.setObjectName("StatusBadge")
        header_bar.addWidget(self.status_badge)

        root_layout.addLayout(header_bar)

        # ── 2. Hardware VU Meter & Viseme Visualization ──────────────────────
        meter_card = QFrame()
        meter_card.setObjectName("CardFrame")
        meter_layout = QHBoxLayout(meter_card)
        meter_layout.setContentsMargins(14, 10, 14, 10)
        meter_layout.setSpacing(14)

        vu_section = QVBoxLayout()
        vu_header = QHBoxLayout()
        vu_label = QLabel("AUDIO INPUT / OUTPUT LEVEL (RMS)")
        vu_label.setObjectName("SectionHeader")
        self.level_percent_label = QLabel("0 %")
        self.level_percent_label.setObjectName("MutedLabel")
        vu_header.addWidget(vu_label)
        vu_header.addStretch()
        vu_header.addWidget(self.level_percent_label)

        self.vu_meter = AudioVUMeter()
        vu_section.addLayout(vu_header)
        vu_section.addWidget(self.vu_meter)
        meter_layout.addLayout(vu_section, stretch=4)

        # Mouth Lip-Sync Preview (2D Aperture Gauge)
        mouth_section = QVBoxLayout()
        mouth_label = QLabel("SPECTRAL LIP-SYNC")
        mouth_label.setObjectName("SectionHeader")
        self.viseme_widget = VisemeApertureWidget()
        mouth_section.addWidget(mouth_label)
        mouth_section.addWidget(self.viseme_widget)
        meter_layout.addLayout(mouth_section, stretch=1)

        root_layout.addWidget(meter_card)

        # ── 3. Configuration & Hardware Selectors ────────────────────────────
        config_card = QFrame()
        config_card.setObjectName("CardFrame")
        cfg_layout = QGridLayout(config_card)
        cfg_layout.setContentsMargins(14, 10, 14, 10)
        cfg_layout.setHorizontalSpacing(12)
        cfg_layout.setVerticalSpacing(8)

        # Row 0: Microphone Input & Speaker Output
        # Mic
        mic_box = QVBoxLayout()
        mic_header = QHBoxLayout()
        mic_header.addWidget(QLabel("MICROPHONE INPUT"))
        self.btn_mic_test = QPushButton("🎙️ Mic Check")
        self.btn_mic_test.setObjectName("BtnSubtle")
        self.btn_mic_test.setToolTip("Record 2-second diagnostic sample to evaluate mic amplitude")
        self.btn_mic_test.clicked.connect(self._run_mic_diagnostic)
        mic_header.addWidget(self.btn_mic_test)
        mic_box.addLayout(mic_header)

        self.mic_combo = QComboBox()
        self.mic_combo.currentIndexChanged.connect(self._on_mic_device_changed)
        mic_box.addWidget(self.mic_combo)
        cfg_layout.addLayout(mic_box, 0, 0)

        # Speaker
        spk_box = QVBoxLayout()
        spk_header = QHBoxLayout()
        spk_header.addWidget(QLabel("SPEAKER OUTPUT"))
        self.btn_spk_test = QPushButton("🔊 Test Tone")
        self.btn_spk_test.setObjectName("BtnSubtle")
        self.btn_spk_test.setToolTip("Emit 660 Hz diagnostic frequency through selected output")
        self.btn_spk_test.clicked.connect(self._run_speaker_diagnostic)
        spk_header.addWidget(self.btn_spk_test)
        spk_box.addLayout(spk_header)

        self.spk_combo = QComboBox()
        self.spk_combo.currentIndexChanged.connect(self._on_spk_device_changed)
        spk_box.addWidget(self.spk_combo)
        cfg_layout.addLayout(spk_box, 0, 1)

        # Voice Preset
        voice_box = QVBoxLayout()
        voice_box.addWidget(QLabel("ASSISTANT VOICE"))
        self.voice_combo = QComboBox()
        self.voice_combo.addItems([
            "Aoede", "Puck", "Charon", "Kore", "Fenrir",
            "Zephyr", "Ursa", "Leda", "Orus", "Lyra",
        ])
        self.voice_combo.setCurrentText(DEFAULT_ASSISTANT_VOICE)
        self.voice_combo.currentTextChanged.connect(self._on_voice_changed)
        voice_box.addWidget(self.voice_combo)
        cfg_layout.addLayout(voice_box, 0, 2)

        # Live Model
        model_box = QVBoxLayout()
        model_box.addWidget(QLabel("LIVE MODEL"))
        self.model_combo = QComboBox()
        self.model_combo.setEditable(True)
        for m in LIVE_MODELS:
            self.model_combo.addItem(m)
        if LIVE_MODEL not in LIVE_MODELS:
            self.model_combo.addItem(LIVE_MODEL)
        self.model_combo.setCurrentText(LIVE_MODEL)
        model_box.addWidget(self.model_combo)
        cfg_layout.addLayout(model_box, 0, 3)

        # Row 1: Engine Operating Mode Toggles
        modes_bar = QHBoxLayout()
        modes_bar.setSpacing(16)

        self.chk_headphones = QCheckBox("🎧 Headphone Mode (Barge-in / Interruptible)")
        env_mode = os.environ.get("LIVE_ASSUME_HEADPHONES", "auto").strip().lower()
        if env_mode in {"1", "true", "yes"}:
            initial_hp = True
        elif env_mode in {"0", "false", "no"}:
            initial_hp = False
        else:
            initial_hp = (
                audio_devices.detect_headphone_in_use()
                if audio_devices is not None
                else False
            )
        self.chk_headphones.setChecked(initial_hp)
        self.chk_headphones.setToolTip(
            "When checked, allows full-duplex interruption without cutting off mic during assistant speech."
        )
        self.chk_headphones.toggled.connect(self._on_headphone_mode_toggled)
        modes_bar.addWidget(self.chk_headphones)

        self.chk_ptt = QCheckBox("🎙️ Push-to-Talk (PTT) Mode [Hold Spacebar]")
        self.chk_ptt.setChecked(False)
        self.chk_ptt.setToolTip("When enabled, mic streams only while holding PTT button or Spacebar.")
        self.chk_ptt.toggled.connect(self._on_ptt_mode_toggled)
        modes_bar.addWidget(self.chk_ptt)

        self.chk_autoconfirm = QCheckBox("🤖 Auto-Confirm Tools")
        self.chk_autoconfirm.setChecked(True)
        self.chk_autoconfirm.setToolTip("Automatically grants permission to tools dispatched during live session.")
        self.chk_autoconfirm.toggled.connect(self._on_autoconfirm_toggled)
        modes_bar.addWidget(self.chk_autoconfirm)

        modes_bar.addStretch()
        cfg_layout.addLayout(modes_bar, 1, 0, 1, 4)

        root_layout.addWidget(config_card)

        # ── 4. Main Control Action Buttons ───────────────────────────────────
        controls_bar = QHBoxLayout()
        controls_bar.setSpacing(8)

        self.btn_toggle_session = QPushButton("🚀 Start Live Session")
        self.btn_toggle_session.setObjectName("BtnPrimary")
        self.btn_toggle_session.setFixedHeight(42)
        self.btn_toggle_session.clicked.connect(self._toggle_session)
        controls_bar.addWidget(self.btn_toggle_session, stretch=3)

        self.btn_mute = QPushButton("🎤 Mute Mic")
        self.btn_mute.setObjectName("BtnSecondary")
        self.btn_mute.setFixedHeight(42)
        self.btn_mute.clicked.connect(self._toggle_mute)
        controls_bar.addWidget(self.btn_mute, stretch=2)

        self.btn_ptt = QPushButton("🎙️ PTT (Hold)")
        self.btn_ptt.setObjectName("BtnSecondary")
        self.btn_ptt.setFixedHeight(42)
        self.btn_ptt.setEnabled(False)
        self.btn_ptt.pressed.connect(lambda: self._set_ptt_state(True))
        self.btn_ptt.released.connect(lambda: self._set_ptt_state(False))
        controls_bar.addWidget(self.btn_ptt, stretch=2)

        self.btn_interrupt = QPushButton("🛑 Interrupt")
        self.btn_interrupt.setObjectName("BtnDanger")
        self.btn_interrupt.setFixedHeight(42)
        self.btn_interrupt.clicked.connect(self._interrupt_playback)
        controls_bar.addWidget(self.btn_interrupt, stretch=2)

        self.btn_sleep = QPushButton("💤 Sleep")
        self.btn_sleep.setObjectName("BtnSecondary")
        self.btn_sleep.setFixedHeight(42)
        self.btn_sleep.clicked.connect(self._toggle_sleep)
        controls_bar.addWidget(self.btn_sleep, stretch=2)

        # Multimodal Vision Actions
        self.btn_screen_snap = QPushButton("🖥️ Screen Snap")
        self.btn_screen_snap.setObjectName("BtnCyan")
        self.btn_screen_snap.setFixedHeight(42)
        self.btn_screen_snap.setToolTip("Capture desktop display snapshot and feed to Gemini Live")
        self.btn_screen_snap.clicked.connect(lambda: self._send_vision_snapshot("screen"))
        controls_bar.addWidget(self.btn_screen_snap, stretch=2)

        self.btn_cam_snap = QPushButton("📷 Cam Snap")
        self.btn_cam_snap.setObjectName("BtnCyan")
        self.btn_cam_snap.setFixedHeight(42)
        self.btn_cam_snap.setToolTip("Capture single webcam frame and feed to Gemini Live")
        self.btn_cam_snap.clicked.connect(lambda: self._send_vision_snapshot("camera"))
        controls_bar.addWidget(self.btn_cam_snap, stretch=2)

        self.btn_cam_stream = QPushButton("📹 Live Cam")
        self.btn_cam_stream.setCheckable(True)
        self.btn_cam_stream.setObjectName("BtnSecondary")
        self.btn_cam_stream.setFixedHeight(42)
        self.btn_cam_stream.setToolTip("Toggle continuous webcam snapshot feed (1 frame/sec)")
        self.btn_cam_stream.clicked.connect(self._toggle_continuous_cam)
        controls_bar.addWidget(self.btn_cam_stream, stretch=2)

        root_layout.addLayout(controls_bar)

        # ── 5. Center Stage: 3D Face Avatar & Interactive Console ────────────
        center_splitter = QSplitter(Qt.Orientation.Horizontal)
        center_splitter.setObjectName("CenterSplitter")

        # 3D Holographic Face Avatar Card
        avatar_card = QFrame()
        avatar_card.setObjectName("CardFrame")
        avatar_layout = QVBoxLayout(avatar_card)
        avatar_layout.setContentsMargins(14, 12, 14, 12)
        avatar_layout.setSpacing(8)

        avatar_header = QHBoxLayout()
        avatar_title = QLabel("3D HOLOGRAPHIC FACE AVATAR")
        avatar_title.setObjectName("SectionHeader")
        avatar_badge = QLabel("MARK-LVI LIP-SYNC")
        avatar_badge.setObjectName("BadgeCyan")
        avatar_header.addWidget(avatar_title)
        avatar_header.addStretch()
        avatar_header.addWidget(avatar_badge)
        avatar_layout.addLayout(avatar_header)

        if Face3DWidget is not None:
            try:
                self.face_widget = Face3DWidget(self)
                avatar_layout.addWidget(self.face_widget, stretch=1)
            except Exception as e:
                self._append_system_log(f"3D Face Widget initialization note: {e}")
                self.face_widget = Face3DPlaceholder(self)
                avatar_layout.addWidget(self.face_widget, stretch=1)
        else:
            self.face_widget = Face3DPlaceholder(self)
            avatar_layout.addWidget(self.face_widget, stretch=1)

        center_splitter.addWidget(avatar_card)

        # Live Transcript & Interactive Console Card
        transcript_card = QFrame()
        transcript_card.setObjectName("CardFrame")
        tc_layout = QVBoxLayout(transcript_card)
        tc_layout.setContentsMargins(14, 12, 14, 12)
        tc_layout.setSpacing(8)

        tc_header = QHBoxLayout()
        tc_label = QLabel("LIVE CONSOLE & STREAMING TRANSCRIPTS")
        tc_label.setObjectName("SectionHeader")

        self.btn_clear_log = QPushButton("Clear Console")
        self.btn_clear_log.setObjectName("BtnSubtle")
        self.btn_clear_log.clicked.connect(self._clear_transcript)

        tc_header.addWidget(tc_label)
        tc_header.addStretch()
        tc_header.addWidget(self.btn_clear_log)
        tc_layout.addLayout(tc_header)

        self.transcript_box = QTextEdit()
        self.transcript_box.setReadOnly(True)
        self.transcript_box.setObjectName("TranscriptBox")
        tc_layout.addWidget(self.transcript_box)

        # Text prompt input bar
        input_bar = QHBoxLayout()
        self.txt_input = QLineEdit()
        self.txt_input.setObjectName("PromptInput")
        self.txt_input.setPlaceholderText("Type a prompt or command for Gemini Live (or speak into your mic)...")
        self.txt_input.returnPressed.connect(self._send_text_command)

        self.btn_send_txt = QPushButton("Send")
        self.btn_send_txt.setObjectName("BtnPrimarySmall")
        self.btn_send_txt.clicked.connect(self._send_text_command)

        input_bar.addWidget(self.txt_input)
        input_bar.addWidget(self.btn_send_txt)
        tc_layout.addLayout(input_bar)

        center_splitter.addWidget(transcript_card)
        center_splitter.setStretchFactor(0, 4)
        center_splitter.setStretchFactor(1, 6)

        root_layout.addWidget(center_splitter, stretch=6)

        # ── 6. Bottom Information & Telemetry Footer ─────────────────────────
        footer_card = QFrame()
        footer_card.setObjectName("FooterFrame")
        footer_layout = QHBoxLayout(footer_card)
        footer_layout.setContentsMargins(12, 6, 12, 6)

        self.lbl_telemetry = QLabel("Engine: Standby | Ready")
        self.lbl_telemetry.setObjectName("TelemetryLabel")
        footer_layout.addWidget(self.lbl_telemetry)

        footer_layout.addStretch()

        self.lbl_transport = QLabel(
            f"PCM Audio: {SEND_SAMPLE_RATE} Hz In / {RECEIVE_SAMPLE_RATE} Hz Out | 1 Channel 16-bit LE"
        )
        self.lbl_transport.setObjectName("MutedLabel")
        footer_layout.addWidget(self.lbl_transport)

        root_layout.addWidget(footer_card)

    def _wire_signals(self) -> None:
        """Binds adapter events and Qt signals to window handlers."""
        self.adapter.state_changed.connect(self._on_state_changed)
        self.adapter.audio_level_changed.connect(self._on_audio_level)
        self.adapter.log_received.connect(self._append_system_log)
        self.adapter.system_event.connect(self._append_system_log)
        self.adapter.error_event.connect(self._append_error_log)
        self.adapter.tool_event.connect(self._append_tool_event)
        self.adapter.user_transcribed.connect(self._append_user_transcript)
        self.adapter.assistant_transcribed.connect(self._append_assistant_transcript)
        self.adapter.mouth_updated.connect(self._on_mouth_update)
        self.adapter.visemes_pushed.connect(self._on_visemes_pushed)
        self.adapter.text_fed.connect(self._on_text_fed)
        self.adapter.confirm_requested.connect(self._on_confirm_requested)
        self.adapter.session_reset.connect(self._on_session_reset)

    def _discover_tools(self) -> None:
        """Retrieves declared tool specifications and updates badge."""
        try:
            tools = fetch_active_tool_declarations()
            self._active_tools_count = len(tools)
            self.btn_tools_badge.setText(f"🛠️ Tools: {self._active_tools_count} Active")
        except Exception:
            self.btn_tools_badge.setText("🛠️ Tools: System Status")

    def _populate_audio_devices(self) -> None:
        """Discovers and populates system hardware endpoints using audio_devices."""
        self.mic_combo.blockSignals(True)
        self.spk_combo.blockSignals(True)

        self.mic_combo.clear()
        self.spk_combo.clear()

        self.mic_combo.addItem("Default Microphone", None)
        self.spk_combo.addItem("Default Speaker", None)

        if audio_devices is not None:
            try:
                inputs = audio_devices.list_available_audio_devices("input")
                outputs = audio_devices.list_available_audio_devices("output")

                for dev in inputs:
                    self.mic_combo.addItem(dev, dev)
                for spk in outputs:
                    self.spk_combo.addItem(spk, spk)

                # Auto-detect default playback and capture endpoints
                auto_hp = audio_devices.detect_headphone_in_use(
                    selected_output=self.spk_combo.currentData(),
                    selected_input=self.mic_combo.currentData(),
                )
                self.chk_headphones.setChecked(auto_hp)
                mode_str = "Headphones (barge-in active)" if auto_hp else "Speakers (echo suppression active)"
                self._append_system_log(f"Audio auto-detected: {mode_str}")
            except Exception as e:
                self._append_system_log(f"Device discovery note: {e}")

        self.mic_combo.blockSignals(False)
        self.spk_combo.blockSignals(False)

    # ── Session Lifecycle Actions ────────────────────────────────────────────

    def _toggle_session(self) -> None:
        """Starts or stops the live streaming engine."""
        if self.worker_thread is not None and self.worker_thread.isRunning():
            self._append_system_log("Disconnecting live session...")
            self.btn_toggle_session.setEnabled(False)
            self.btn_toggle_session.setText("⏳ Disconnecting...")
            self.worker_thread.stop_session()
        else:
            api_key = resolve_gemini_api_key()
            if not api_key:
                QMessageBox.critical(
                    self,
                    "API Key Missing",
                    "No Google Gemini API key detected.\n\nPlease define GEMINI_API_KEY in your .env or environment.",
                )
                return

            chosen_voice = self.voice_combo.currentText().strip()
            chosen_model = self.model_combo.currentText().strip() or LIVE_MODEL
            chosen_mic = self.mic_combo.currentData()
            chosen_spk = self.spk_combo.currentData()
            headphones = self.chk_headphones.isChecked()
            ptt = self.chk_ptt.isChecked()

            self.btn_toggle_session.setEnabled(False)
            self.btn_toggle_session.setText("⏳ Connecting...")
            self._on_state_changed("CONNECTING")

            self.worker_thread = EngineWorkerThread(
                adapter=self.adapter,
                voice=chosen_voice,
                model=chosen_model,
                input_device=chosen_mic,
                output_device=chosen_spk,
                assume_headphones=headphones,
                ptt_enabled=ptt,
            )
            self.worker_thread.session_started.connect(self._on_session_started)
            self.worker_thread.session_stopped.connect(self._on_session_stopped)
            self.worker_thread.session_error.connect(self._on_session_error)
            self.worker_thread.start()

    def _on_session_started(self) -> None:
        self.btn_toggle_session.setEnabled(True)
        self.btn_toggle_session.setText("🛑 Stop Live Session")
        self.btn_toggle_session.setObjectName("BtnDanger")
        self.btn_toggle_session.setStyle(self.btn_toggle_session.style())
        self._append_system_log(f"Live bidirectional stream established ({self.model_combo.currentText()}).")

    def _on_session_stopped(self) -> None:
        self.btn_toggle_session.setEnabled(True)
        self.btn_toggle_session.setText("🚀 Start Live Session")
        self.btn_toggle_session.setObjectName("BtnPrimary")
        self.btn_toggle_session.setStyle(self.btn_toggle_session.style())
        self._on_state_changed("IDLE")
        self.vu_meter.set_level(0.0)
        self.level_percent_label.setText("0 %")
        self.viseme_widget.update_values(0.0, 0.0)
        if self.face_widget and hasattr(self.face_widget, "reset"):
            self.face_widget.reset()
        self.btn_cam_stream.setChecked(False)
        self._append_system_log("Session disconnected.")

    def _on_session_error(self, err_msg: str) -> None:
        now_str = datetime.now().strftime("%H:%M:%S")
        try:
            print(f"[{now_str}] [ 𝙴𝚁𝚁𝙾𝚁 ] Live Connection Exception: {err_msg}", file=sys.stderr, flush=True)
        except Exception:
            pass
        self._append_error_log(f"Connection Exception: {err_msg}")
        self._on_session_stopped()

    def _toggle_mute(self) -> None:
        """Toggles microphone hardware ingestion."""
        self.adapter.muted = not self.adapter.muted
        if self.face_widget and hasattr(self.face_widget, "muted"):
            self.face_widget.muted = self.adapter.muted

        if self.adapter.muted:
            self.btn_mute.setText("🔇 Unmute Mic")
            self.btn_mute.setStyleSheet("background-color: #ef4444; color: white;")
            self._append_system_log("Microphone hardware input muted.")
        else:
            self.btn_mute.setText("🎤 Mute Mic")
            self.btn_mute.setStyleSheet("")
            self._append_system_log("Microphone hardware input unmuted.")

    def _set_ptt_state(self, held: bool) -> None:
        """Updates Push-to-Talk held state."""
        if self.worker_thread and self.worker_thread.isRunning():
            self.worker_thread.set_ptt_state(held)
        if held:
            self.btn_ptt.setStyleSheet("background-color: #059669; color: white;")
        else:
            self.btn_ptt.setStyleSheet("")

    def _on_ptt_mode_toggled(self, checked: bool) -> None:
        """Enables or disables PTT mic gating."""
        self.btn_ptt.setEnabled(checked)
        if self.worker_thread and self.worker_thread.isRunning():
            self.worker_thread.configure_push_to_talk(checked)
        self._append_system_log(f"Push-to-Talk mode {'enabled' if checked else 'disabled'}.")

    def _on_headphone_mode_toggled(self, checked: bool) -> None:
        """Updates full-duplex headphone mode on engine."""
        if self.worker_thread is not None:
            self.worker_thread.set_headphone_mode(checked)
        self._append_system_log(
            f"Headphone mode {'enabled (full-duplex barge-in active)' if checked else 'disabled (speaker echo suppression active)'}."
        )

    def _on_autoconfirm_toggled(self, checked: bool) -> None:
        """Toggles auto-approval of tool invocations."""
        self.adapter.auto_confirm = checked
        self._append_system_log(f"Tool auto-confirm set to {checked}.")

    def _on_voice_changed(self, new_voice: str) -> None:
        """Dynamically switches assistant voice in real-time."""
        if self.worker_thread and self.worker_thread.isRunning():
            self._append_system_log(f"Switching assistant voice to '{new_voice}'...")
            self.worker_thread.set_voice(new_voice)

    def _on_mic_device_changed(self) -> None:
        """Switches active microphone device dynamically."""
        chosen_mic = self.mic_combo.currentData()
        chosen_spk = self.spk_combo.currentData()
        if audio_devices is not None:
            is_hp = audio_devices.detect_headphone_in_use(
                selected_output=chosen_spk,
                selected_input=chosen_mic,
            )
            if self.chk_headphones.isChecked() != is_hp:
                self.chk_headphones.setChecked(is_hp)

        if self.worker_thread and self.worker_thread.isRunning():
            self._append_system_log(f"Switching microphone endpoint to: {chosen_mic or 'Default'}...")
            self.worker_thread.set_audio_device("input", chosen_mic)

    def _on_spk_device_changed(self) -> None:
        """Switches active speaker device dynamically."""
        chosen_mic = self.mic_combo.currentData()
        chosen_spk = self.spk_combo.currentData()
        if audio_devices is not None:
            is_hp = audio_devices.detect_headphone_in_use(
                selected_output=chosen_spk,
                selected_input=chosen_mic,
            )
            if self.chk_headphones.isChecked() != is_hp:
                self.chk_headphones.setChecked(is_hp)

        if self.worker_thread and self.worker_thread.isRunning():
            self._append_system_log(f"Switching speaker endpoint to: {chosen_spk or 'Default'}...")
            self.worker_thread.set_audio_device("output", chosen_spk)

    def _toggle_sleep(self) -> None:
        """Toggles between awake and asleep standby modes."""
        if self.worker_thread and self.worker_thread.isRunning():
            self.worker_thread.toggle_sleep()
        else:
            self._append_system_log("Session not running — start live session first.")

    def _interrupt_playback(self) -> None:
        """Halts assistant audio output immediately."""
        if self.worker_thread and self.worker_thread.isRunning():
            self.worker_thread.interrupt_playback()
            self._append_system_log("Playback interrupted by user.")
        if self.face_widget and hasattr(self.face_widget, "reset"):
            self.face_widget.reset()

    def _send_text_command(self) -> None:
        """Sends user prompt text into the active session."""
        txt = self.txt_input.text().strip()
        if not txt:
            return
        self.txt_input.clear()
        self._append_user_transcript(txt)

        if self.worker_thread and self.worker_thread.isRunning():
            self.worker_thread.send_text_prompt(txt)
        else:
            self._append_system_log("Note: Connect session to receive live response.")

    def _send_vision_snapshot(self, source: str) -> None:
        """Transmits desktop screen capture or webcam frame to Gemini Live."""
        if not (self.worker_thread and self.worker_thread.isRunning()):
            self._append_system_log("Connect live session before sending visual snapshot.")
            return

        focus = self.txt_input.text().strip()
        self.txt_input.clear()

        label = "Desktop Screen Capture" if source == "screen" else "Webcam Snapshot"
        self._append_system_log(f"Capturing & transmitting {label}...")
        self.worker_thread.request_visual_snapshot(source=source, focus_text=focus)

    def _toggle_continuous_cam(self) -> None:
        """Toggles continuous webcam stream feed."""
        checked = self.btn_cam_stream.isChecked()
        if self.worker_thread is not None:
            self.worker_thread.toggle_webcam_stream(checked)
        self._append_system_log(f"Continuous webcam feed {'activated (1 frame/sec)' if checked else 'deactivated'}.")

    # ── Audio Hardware Diagnostics ───────────────────────────────────────────

    def _run_mic_diagnostic(self) -> None:
        """Evaluates mic amplitude and signal health via audio_devices."""
        if audio_devices is None:
            self._append_system_log("Audio diagnostics module not available.")
            return

        mic_name = self.mic_combo.currentData() or ""
        self.btn_mic_test.setEnabled(False)
        self.btn_mic_test.setText("🎙️ Testing...")
        self._append_system_log(f"Running 2-second microphone level diagnostic on '{mic_name or 'Default'}'...")

        def _test_worker() -> None:
            if audio_devices is None:
                return
            try:
                res = audio_devices.measure_input_peak_level(
                    name=mic_name,
                    seconds=2.0,
                    on_level=lambda lvl: QtCore.QMetaObject.invokeMethod(
                        self,
                        "_on_audio_level",
                        Qt.ConnectionType.QueuedConnection,
                        QtCore.Q_ARG(float, lvl),
                    ),
                )
                verdict = res.get("verdict", "")
                peak = res.get("peak", 0)
                ok = res.get("ok", False)
                msg = f"Mic Test Verdict: Peak={peak} | {verdict}"
                QtCore.QMetaObject.invokeMethod(
                    self,
                    "_on_mic_diagnostic_done",
                    Qt.ConnectionType.QueuedConnection,
                    QtCore.Q_ARG(str, msg),
                    QtCore.Q_ARG(bool, ok),
                )
            except Exception as ex:
                QtCore.QMetaObject.invokeMethod(
                    self,
                    "_on_mic_diagnostic_done",
                    Qt.ConnectionType.QueuedConnection,
                    QtCore.Q_ARG(str, f"Mic Test Failed: {ex}"),
                    QtCore.Q_ARG(bool, False),
                )

        threading.Thread(target=_test_worker, daemon=True, name="mic-diagnostic").start()

    @QtCore.Slot(str, bool)
    def _on_mic_diagnostic_done(self, message: str, ok: bool) -> None:
        self.btn_mic_test.setEnabled(True)
        self.btn_mic_test.setText("🎙️ Mic Check")
        if ok:
            self._append_system_log(f"✅ {message}")
        else:
            self._append_error_log(f"⚠️ {message}")
        self.vu_meter.set_level(0.0)

    def _run_speaker_diagnostic(self) -> None:
        """Plays 660 Hz test frequency tone through selected speaker."""
        if audio_devices is None:
            self._append_system_log("Audio diagnostics module not available.")
            return

        spk_name = self.spk_combo.currentData() or ""
        self.btn_spk_test.setEnabled(False)
        self.btn_spk_test.setText("🔊 Playing...")
        self._append_system_log(f"Emitting diagnostic tone (660 Hz) through '{spk_name or 'Default'}'...")

        def _tone_worker() -> None:
            if audio_devices is None:
                return
            try:
                res = audio_devices.play_diagnostic_audio_tone(name=spk_name, seconds=0.6)
                msg = res.get("verdict", "Tone finished")
                ok = res.get("ok", False)
            except Exception as ex:
                msg = f"Tone test failed: {ex}"
                ok = False

            QtCore.QMetaObject.invokeMethod(
                self,
                "_on_speaker_diagnostic_done",
                Qt.ConnectionType.QueuedConnection,
                QtCore.Q_ARG(str, msg),
                QtCore.Q_ARG(bool, ok),
            )

        threading.Thread(target=_tone_worker, daemon=True, name="spk-diagnostic").start()

    @QtCore.Slot(str, bool)
    def _on_speaker_diagnostic_done(self, message: str, ok: bool) -> None:
        self.btn_spk_test.setEnabled(True)
        self.btn_spk_test.setText("🔊 Test Tone")
        if ok:
            self._append_system_log(f"✅ Speaker Test: {message}")
        else:
            self._append_error_log(f"⚠️ Speaker Test: {message}")

    # ── Keyboard Shortcuts (PTT via Spacebar) ────────────────────────────────

    def keyPressEvent(self, event: QtGui.QKeyEvent) -> None:
        if (
            event.key() == Qt.Key.Key_Space
            and not event.isAutoRepeat()
            and self.chk_ptt.isChecked()
            and not self.txt_input.hasFocus()
        ):
            self._set_ptt_state(True)
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QtGui.QKeyEvent) -> None:
        if (
            event.key() == Qt.Key.Key_Space
            and not event.isAutoRepeat()
            and self.chk_ptt.isChecked()
            and not self.txt_input.hasFocus()
        ):
            self._set_ptt_state(False)
            event.accept()
            return
        super().keyReleaseEvent(event)

    # ── Real-Time Feedback Handlers ──────────────────────────────────────────

    def _on_state_changed(self, state: str) -> None:
        colors = {
            "IDLE": ("#64748b", "#0f172a"),
            "CONNECTING": ("#f59e0b", "#451a03"),
            "LISTENING": ("#10b981", "#022c22"),
            "THINKING": ("#38bdf8", "#082f49"),
            "SPEAKING": ("#c084fc", "#3b0764"),
            "SLEEPING": ("#94a3b8", "#1e293b"),
            "MUTED": ("#ef4444", "#450a0a"),
            "RECONNECTING": ("#f97316", "#431407"),
            "STOPPED": ("#475569", "#0f172a"),
        }
        fg, bg = colors.get(state, ("#94a3b8", "#1e293b"))
        self.status_badge.setText(f"● {state}")
        self.status_badge.setStyleSheet(
            f"color: {fg}; background-color: {bg}; border: 1px solid {fg}; "
            "padding: 6px 14px; border-radius: 12px; font-weight: bold; font-size: 13px;"
        )
        if self.face_widget and hasattr(self.face_widget, "set_state"):
            self.face_widget.set_state(state)

    def _on_audio_level(self, level: float) -> None:
        self.vu_meter.set_level(level)
        pct = int(level * 100)
        self.level_percent_label.setText(f"{pct} %")
        if self.face_widget and hasattr(self.face_widget, "set_audio_level"):
            self.face_widget.set_audio_level(level)

    def _on_mouth_update(self, openness: float, width: float) -> None:
        self.viseme_widget.update_values(openness, width)
        if self.face_widget and hasattr(self.face_widget, "update_mouth"):
            self.face_widget.update_mouth(openness, width)

    def _on_visemes_pushed(self, frames: list, hop: float, at: float) -> None:
        if self.face_widget and hasattr(self.face_widget, "push_visemes"):
            self.face_widget.push_visemes(frames, hop, at)

    def _on_text_fed(self, text: str) -> None:
        if self.face_widget and hasattr(self.face_widget, "feed_text"):
            self.face_widget.feed_text(text)

    def _on_session_reset(self) -> None:
        if self.face_widget and hasattr(self.face_widget, "reset"):
            self.face_widget.reset()
        self.viseme_widget.update_values(0.0, 0.0)
        self.vu_meter.set_level(0.0)

    def _on_confirm_requested(self, title: str, description: str, on_confirm: Any) -> None:
        """Handles tool execution confirmation when auto-confirm is disabled."""
        reply = QMessageBox.question(
            self,
            f"Confirm Tool: {title}",
            f"{description}\n\nExecute this operation?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes and callable(on_confirm):
            on_confirm()

    def _update_telemetry_bar(self) -> None:
        """Updates status line metrics every 1000 ms."""
        if not (self.worker_thread and self.worker_thread.isRunning()):
            self.lbl_telemetry.setText("Engine: Standby | Ready")
            return

        tel = self.worker_thread.get_telemetry_metrics()
        metrics = tel.get("metrics", {})
        state = tel.get("state", "IDLE")
        model = tel.get("model", LIVE_MODEL)
        voice = tel.get("voice", DEFAULT_ASSISTANT_VOICE)

        in_drops = metrics.get("microphone_frames_dropped", 0)
        up_drops = metrics.get("upstream_frames_dropped", 0)
        underflows = metrics.get("output_underflows", 0)
        reconnects = metrics.get("reconnections", 0)
        lat = tel.get("latency", 0.05) * 1000.0

        status_text = (
            f"STATUS: {state} | MODEL: {model} | VOICE: {voice} | "
            f"LATENCY: {lat:.0f}ms | DROPS: In {in_drops} / Out {up_drops} | "
            f"UNDERFLOWS: {underflows} | RECONNECTS: {reconnects}"
        )
        self.lbl_telemetry.setText(status_text)

    # ── Dialogs & Transcripts ────────────────────────────────────────────────

    def _show_tools_dialog(self) -> None:
        """Displays dialog listing active tools registered with Gemini Live."""
        dialog = QDialog(self)
        dialog.setWindowTitle("Declared Active Tools")
        dialog.resize(560, 420)
        d_layout = QVBoxLayout(dialog)

        lbl = QLabel(f"<b>Registered Tool Declarations ({self._active_tools_count} active)</b>")
        d_layout.addWidget(lbl)

        txt = QTextEdit(dialog)
        txt.setReadOnly(True)
        try:
            tools = fetch_active_tool_declarations()
            lines = []
            for t in tools:
                lines.append(f"<b>{t.get('name', 'unknown')}</b>: {t.get('description', '')}")
            txt.setHtml("<br>".join(lines))
        except Exception as e:
            txt.setText(f"Tool query note: {e}")

        d_layout.addWidget(txt)
        btn_close = QPushButton("Close")
        btn_close.clicked.connect(dialog.accept)
        d_layout.addWidget(btn_close)
        dialog.exec()

    def _append_system_log(self, text: str) -> None:
        time_str = datetime.now().strftime("%H:%M:%S")
        html = f"<div style='color: #64748b; font-size: 12px; margin: 2px 0;'>[{time_str}] <i>{text}</i></div>"
        self.transcript_box.append(html)

    def _append_error_log(self, text: str) -> None:
        time_str = datetime.now().strftime("%H:%M:%S")
        html = (
            f"<div style='color: #ef4444; font-size: 13px; font-weight: bold; margin: 3px 0;'>"
            f"[{time_str}] ⚠️ {text}"
            f"</div>"
        )
        self.transcript_box.append(html)

    def _append_tool_event(self, tool_name: str, status: str, details: str) -> None:
        time_str = datetime.now().strftime("%H:%M:%S")
        color = "#f59e0b" if status == "running" else "#10b981"
        icon = "⚙️" if status == "running" else "✅"
        html = (
            f"<div style='margin: 4px 0;'>"
            f"<span style='color: {color}; font-weight: bold;'>[{time_str}] {icon} [TOOL:{status.upper()}]</span> "
            f"<span style='color: #e2e8f0; font-family: monospace;'>{details}</span>"
            f"</div>"
        )
        self.transcript_box.append(html)

    def _append_user_transcript(self, text: str) -> None:
        time_str = datetime.now().strftime("%H:%M:%S")
        html = (
            f"<div style='margin: 6px 0;'>"
            f"<span style='color: #38bdf8; font-weight: bold;'>You [{time_str}]:</span> "
            f"<span style='color: #f1f5f9; font-size: 14px;'>{text}</span>"
            f"</div>"
        )
        self.transcript_box.append(html)

    def _append_assistant_transcript(self, text: str) -> None:
        time_str = datetime.now().strftime("%H:%M:%S")
        html = (
            f"<div style='margin: 6px 0;'>"
            f"<span style='color: #c084fc; font-weight: bold;'>Gemini Live [{time_str}]:</span> "
            f"<span style='color: #f8fafc; font-size: 14px;'>{text}</span>"
            f"</div>"
        )
        self.transcript_box.append(html)

    def _clear_transcript(self) -> None:
        self.transcript_box.clear()
        self._append_system_log("Console cleared.")

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        """Cleanly terminates the worker thread and event loop on window close."""
        if self.worker_thread and self.worker_thread.isRunning():
            self.worker_thread.stop_session()
            self.worker_thread.wait(2500)
        event.accept()

    # ── Stylesheet ───────────────────────────────────────────────────────────

    def _apply_styles(self) -> None:
        self.setStyleSheet("""
            QMainWindow {
                background-color: #0b0f17;
            }
            QLabel {
                color: #e2e8f0;
                font-family: 'Segoe UI', system-ui, -apple-system, sans-serif;
            }
            #MainTitle {
                font-size: 20px;
                font-weight: 700;
                color: #f8fafc;
            }
            #SubTitle {
                font-size: 12px;
                color: #94a3b8;
            }
            #SectionHeader {
                font-size: 11px;
                font-weight: 700;
                color: #94a3b8;
                letter-spacing: 0.8px;
            }
            #MutedLabel {
                font-size: 11px;
                color: #64748b;
            }
            #TelemetryLabel {
                font-size: 12px;
                font-weight: 600;
                color: #38bdf8;
                font-family: 'Consolas', 'Cascadia Code', monospace;
            }
            #CardFrame {
                background-color: #131b29;
                border: 1px solid #1e293b;
                border-radius: 8px;
            }
            #FooterFrame {
                background-color: #0d1422;
                border: 1px solid #1e293b;
                border-radius: 6px;
            }
            QComboBox {
                background-color: #0f172a;
                color: #f8fafc;
                border: 1px solid #334155;
                border-radius: 6px;
                padding: 6px 10px;
                font-size: 13px;
            }
            QComboBox::drop-down {
                border: none;
            }
            QComboBox QAbstractItemView {
                background-color: #0f172a;
                color: #f8fafc;
                selection-background-color: #2563eb;
                border: 1px solid #334155;
            }
            QCheckBox {
                color: #cbd5e1;
                font-size: 12px;
                font-weight: 500;
                spacing: 6px;
            }
            QCheckBox::indicator {
                width: 16px;
                height: 16px;
                border-radius: 4px;
                border: 1px solid #475569;
                background-color: #0f172a;
            }
            QCheckBox::indicator:checked {
                background-color: #2563eb;
                border: 1px solid #3b82f6;
            }
            #BtnPrimary {
                background-color: #2563eb;
                color: #ffffff;
                font-weight: 700;
                font-size: 14px;
                border: none;
                border-radius: 6px;
                padding: 8px 16px;
            }
            #BtnPrimary:hover {
                background-color: #1d4ed8;
            }
            #BtnSecondary {
                background-color: #1e293b;
                color: #f8fafc;
                font-weight: 600;
                font-size: 13px;
                border: 1px solid #334155;
                border-radius: 6px;
                padding: 8px 14px;
            }
            #BtnSecondary:hover {
                background-color: #334155;
            }
            #BtnDanger {
                background-color: #b91c1c;
                color: #ffffff;
                font-weight: 700;
                font-size: 13px;
                border: none;
                border-radius: 6px;
                padding: 8px 14px;
            }
            #BtnDanger:hover {
                background-color: #991b1b;
            }
            #BtnCyan {
                background-color: #0e7490;
                color: #ffffff;
                font-weight: 600;
                font-size: 13px;
                border: none;
                border-radius: 6px;
                padding: 8px 14px;
            }
            #BtnCyan:hover {
                background-color: #0891b2;
            }
            #BtnSubtle {
                background-color: transparent;
                color: #94a3b8;
                border: 1px solid #334155;
                border-radius: 4px;
                padding: 3px 8px;
                font-size: 11px;
            }
            #BtnSubtle:hover {
                color: #f8fafc;
                background-color: #1e293b;
            }
            #BtnPrimarySmall {
                background-color: #2563eb;
                color: white;
                font-weight: 600;
                border: none;
                border-radius: 6px;
                padding: 8px 18px;
            }
            #BtnPrimarySmall:hover {
                background-color: #1d4ed8;
            }
            #TranscriptBox {
                background-color: #090d16;
                border: 1px solid #1e293b;
                border-radius: 6px;
                color: #f8fafc;
                padding: 10px;
                font-family: 'Segoe UI', system-ui, sans-serif;
            }
            #PromptInput {
                background-color: #0f172a;
                color: #f8fafc;
                border: 1px solid #334155;
                border-radius: 6px;
                padding: 8px 12px;
                font-size: 13px;
            }
            #PromptInput:focus {
                border: 1px solid #38bdf8;
            }
            #BadgeGreen {
                color: #34d399;
                background-color: rgba(52, 211, 153, 0.12);
                border: 1px solid #059669;
                padding: 4px 10px;
                border-radius: 12px;
                font-size: 11px;
                font-weight: 600;
            }
            #BadgeRed {
                color: #f87171;
                background-color: rgba(248, 113, 113, 0.12);
                border: 1px solid #dc2626;
                padding: 4px 10px;
                border-radius: 12px;
                font-size: 11px;
                font-weight: 600;
            }
            #BadgeAmber {
                color: #fbbf24;
                background-color: rgba(251, 191, 36, 0.12);
                border: 1px solid #d97706;
                padding: 4px 10px;
                border-radius: 12px;
                font-size: 11px;
                font-weight: 600;
            }
            #BadgeAmber:hover {
                background-color: rgba(251, 191, 36, 0.22);
            }
            #BadgeCyan {
                color: #00f3ff;
                background-color: rgba(0, 243, 255, 0.10);
                border: 1px solid #00f3ff;
                padding: 2px 8px;
                border-radius: 4px;
                font-size: 10px;
                font-weight: bold;
                letter-spacing: 0.5px;
            }
            QSplitter::handle {
                background-color: #1e293b;
                width: 3px;
            }
        """)


def main() -> None:
    """Application entry point."""
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass

    log_level_name = os.environ.get("LIVE_LOG_LEVEL", "INFO").upper()
    if log_level_name == "DEBUG":
        logging.basicConfig(
            level=logging.DEBUG,
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        )
    else:
        logging.basicConfig(
            level=logging.WARNING,
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        )

    app = QApplication.instance() or QApplication(sys.argv)
    window = LiveMicTesterWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
