"""
src/speech/filters/enroll_gui.py
═══════════════════════════════════════════════════════════════════════════════
Modern Multi-Voice Biometric Enrollment & Verification GUI for A.Y.U.

Features:
- Sleek dark cyber theme matching the A.Y.U. Holo Dashboard.
- Live microphone RMS VU meter & animated countdown.
- Non-blocking audio capture via background QThread workers.
- Multi-utterance averaging with ONNX neural encoder / CMN fallback.
- Test verification tool with instant match/similarity scoring.
- Voiceprint management (list, view info, delete, reset).
- Telemetry & Auto-calibration metrics dashboard.

Launch:
    python -m src.speech.filters.enroll_gui
    python -m src.speech.filters.enroll_cli gui
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import numpy as np

# Resolve project root for imports
_SRC_BOOTSTRAP = Path(__file__).resolve().parents[2]
_ROOT_BOOTSTRAP = _SRC_BOOTSTRAP.parent
if str(_SRC_BOOTSTRAP) not in sys.path:
    sys.path.insert(0, str(_SRC_BOOTSTRAP))


def _maybe_reexec_in_venv() -> None:
    """Re-launches inside project .venv when global Python lacks onnxruntime."""
    if os.environ.get("AYU_VENV_REEXEC") == "1":
        return
    try:
        import onnxruntime  # noqa: F401
        return
    except ImportError:
        pass
    venv_py = _ROOT_BOOTSTRAP / ".venv" / "Scripts" / "python.exe"
    if venv_py.is_file() and Path(sys.executable).resolve() != venv_py.resolve():
        env = dict(os.environ)
        env["AYU_VENV_REEXEC"] = "1"
        rc = subprocess.call([str(venv_py), "-m", "src.speech.filters.enroll_gui", *sys.argv[1:]], env=env)
        sys.exit(rc)


if __name__ == "__main__":
    _maybe_reexec_in_venv()


from PySide6.QtCore import QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from src.speech.filters import SpeechAddresseePipeline

# ── Stylesheet ────────────────────────────────────────────────────────────────

_DARK_THEME = """
QWidget {
    background-color: #0d1117;
    color: #e6edf3;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", sans-serif;
    font-size: 13px;
}
QFrame#sidebarFrame, QFrame#cardFrame {
    background-color: #161b22;
    border: 1px solid #30363d;
    border-radius: 8px;
}
QTabWidget::pane {
    border: 1px solid #30363d;
    background-color: #161b22;
    border-radius: 8px;
    top: -1px;
}
QTabBar::tab {
    background-color: #0d1117;
    border: 1px solid #30363d;
    border-bottom: none;
    color: #8b949e;
    padding: 8px 16px;
    margin-right: 4px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    font-weight: 600;
}
QTabBar::tab:selected {
    background-color: #161b22;
    color: #58a6ff;
    border-color: #30363d;
}
QTabBar::tab:hover:!selected {
    color: #c9d1d9;
    background-color: #161b22;
}
QLineEdit, QSpinBox {
    background-color: #0d1117;
    border: 1px solid #30363d;
    border-radius: 6px;
    padding: 6px 10px;
    color: #f0f6fc;
}
QLineEdit:focus, QSpinBox:focus {
    border: 1px solid #58a6ff;
}
QPushButton {
    background-color: #21262d;
    border: 1px solid #30363d;
    border-radius: 6px;
    padding: 6px 14px;
    font-weight: 600;
    color: #c9d1d9;
}
QPushButton:hover {
    background-color: #30363d;
    color: #f0f6fc;
}
QPushButton#primaryBtn {
    background-color: #238636;
    border-color: #2ea043;
    color: #ffffff;
}
QPushButton#primaryBtn:hover {
    background-color: #2ea043;
}
QPushButton#primaryBtn:disabled {
    background-color: #1b4b27;
    color: #8b949e;
    border-color: #1b4b27;
}
QPushButton#actionCyanBtn {
    background-color: #1f6feb;
    border-color: #388bfd;
    color: #ffffff;
}
QPushButton#actionCyanBtn:hover {
    background-color: #388bfd;
}
QPushButton#dangerBtn {
    background-color: #b62324;
    border-color: #da3633;
    color: #ffffff;
}
QPushButton#dangerBtn:hover {
    background-color: #da3633;
}
QTableWidget {
    background-color: #0d1117;
    border: 1px solid #30363d;
    border-radius: 6px;
    gridline-color: #21262d;
}
QTableWidget::item {
    padding: 6px;
}
QTableWidget::item:selected {
    background-color: #1f6feb;
    color: #ffffff;
}
QHeaderView::section {
    background-color: #161b22;
    color: #8b949e;
    border: 1px solid #21262d;
    padding: 6px;
    font-weight: 600;
}
QProgressBar {
    background-color: #0d1117;
    border: 1px solid #30363d;
    border-radius: 6px;
    text-align: center;
    color: #f0f6fc;
    font-size: 11px;
}
QProgressBar::chunk {
    background-color: #238636;
    border-radius: 5px;
}
QProgressBar#vuMeter::chunk {
    background-color: #58a6ff;
    border-radius: 5px;
}
"""


# ── Audio Recording Worker Thread ─────────────────────────────────────────────

class AudioRecordWorker(QThread):
    """Background worker that records audio utterances without freezing the GUI."""

    level_signal = Signal(float)       # Emits RMS audio level (0.0 to 1.0)
    finished_signal = Signal(np.ndarray, float)  # (audio_arr, rms)
    error_signal = Signal(str)

    def __init__(self, duration: float = 3.0, sample_rate: int = 16000):
        super().__init__()
        self.duration = duration
        self.sample_rate = sample_rate
        self._is_cancelled = False

    def cancel(self):
        self._is_cancelled = True

    def run(self):
        try:
            import sounddevice as sd
        except ImportError:
            self.error_signal.emit("sounddevice package not installed. Run: pip install sounddevice")
            return

        chunk_size = 1024
        total_frames = int(self.duration * self.sample_rate)
        recorded_chunks: list[np.ndarray] = []
        frames_recorded = 0

        try:
            with sd.InputStream(
                samplerate=self.sample_rate,
                channels=1,
                dtype="float32",
                blocksize=chunk_size,
            ) as stream:
                while frames_recorded < total_frames and not self._is_cancelled:
                    chunk, overflowed = stream.read(chunk_size)
                    recorded_chunks.append(chunk.flatten())
                    frames_recorded += len(chunk)

                    # Compute chunk RMS for live VU meter
                    rms = float(np.sqrt(np.mean(chunk ** 2)))
                    norm_level = min(1.0, max(0.0, (rms - 0.005) / 0.15))
                    self.level_signal.emit(norm_level)

            if self._is_cancelled:
                return

            if recorded_chunks:
                full_audio = np.concatenate(recorded_chunks)
                total_rms = float(np.sqrt(np.mean(full_audio ** 2)))
                self.finished_signal.emit(full_audio, total_rms)
            else:
                self.error_signal.emit("No audio frames recorded.")
        except Exception as e:
            self.error_signal.emit(f"Microphone recording error: {e}")


# ── Main Enrollment Window ───────────────────────────────────────────────────

class VoiceEnrollmentWindow(QWidget):
    """Interactive Voiceprint Management & Enrollment Studio."""

    def __init__(self, pipeline: SpeechAddresseePipeline | None = None):
        super().__init__()
        self.pipeline = pipeline or SpeechAddresseePipeline()
        self.verifier = self.pipeline.speaker_verifier

        self._record_worker: AudioRecordWorker | None = None
        self._countdown_timer = QTimer(self)
        self._countdown_timer.timeout.connect(self._on_countdown_tick)
        self._countdown_val = 3

        # State for multi-sample enrollment sequence
        self._enrolling_voice_id = ""
        self._enrolling_samples_needed = 5
        self._enrolling_duration = 3.0
        self._collected_clips: list[np.ndarray] = []
        self._current_sample_idx = 0

        self.setWindowTitle("A.Y.U. Voice Biometrics Studio")
        self.resize(920, 640)
        self.setStyleSheet(_DARK_THEME)

        self._setup_ui()
        self._refresh_voice_list()

    def _setup_ui(self):
        main_layout = QHBoxLayout(self)
        main_layout.setContentsMargins(16, 16, 16, 16)
        main_layout.setSpacing(16)

        # ── Left Column: Enrolled Voices List ─────────────────────────────────
        sidebar = QFrame()
        sidebar.setObjectName("sidebarFrame")
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.setContentsMargins(14, 14, 14, 14)
        sidebar_layout.setSpacing(10)

        title_lbl = QLabel("Enrolled Voices")
        title_lbl.setStyleSheet("font-size: 15px; font-weight: 700; color: #58a6ff;")
        sidebar_layout.addWidget(title_lbl)

        self.voices_table = QTableWidget(0, 4)
        self.voices_table.setHorizontalHeaderLabels(["Voice ID", "Samples", "Threshold", "Dim"])
        self.voices_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.voices_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.voices_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.voices_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.voices_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.voices_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        sidebar_layout.addWidget(self.voices_table)

        btn_row = QHBoxLayout()
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self._refresh_voice_list)
        self.del_voice_btn = QPushButton("Delete")
        self.del_voice_btn.setObjectName("dangerBtn")
        self.del_voice_btn.clicked.connect(self._on_delete_selected_voice)
        btn_row.addWidget(self.refresh_btn)
        btn_row.addWidget(self.del_voice_btn)
        sidebar_layout.addLayout(btn_row)

        self.reset_all_btn = QPushButton("Reset All Voiceprints")
        self.reset_all_btn.setObjectName("dangerBtn")
        self.reset_all_btn.clicked.connect(self._on_reset_all_voices)
        sidebar_layout.addWidget(self.reset_all_btn)

        # Model badge
        model_name = "ONNX Neural Encoder" if self.verifier._onnx_session else "CMN Filterbanks (Fallback)"
        model_color = "#3fb950" if self.verifier._onnx_session else "#d29922"
        self.backend_badge = QLabel(f"● {model_name}")
        self.backend_badge.setStyleSheet(f"color: {model_color}; font-size: 11px; font-weight: 600;")
        sidebar_layout.addWidget(self.backend_badge)

        sidebar.setFixedWidth(280)
        main_layout.addWidget(sidebar)

        # ── Right Column: Tabbed Actions ─────────────────────────────────────
        self.tabs = QTabWidget()
        self.tab_enroll = QWidget()
        self.tab_test = QWidget()
        self.tab_metrics = QWidget()

        self._setup_enroll_tab()
        self._setup_test_tab()
        self._setup_metrics_tab()

        self.tabs.addTab(self.tab_enroll, "Register Voice")
        self.tabs.addTab(self.tab_test, "Test Verification")
        self.tabs.addTab(self.tab_metrics, "Calibration & Telemetry")

        main_layout.addWidget(self.tabs, stretch=1)

    # ── Tab 1: Enroll Voice ───────────────────────────────────────────────────

    def _setup_enroll_tab(self):
        layout = QVBoxLayout(self.tab_enroll)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(14)

        header = QLabel("Register New User Voiceprint")
        header.setStyleSheet("font-size: 16px; font-weight: 700; color: #f0f6fc;")
        layout.addWidget(header)

        desc = QLabel(
            "Record 3 to 5 natural speech utterances to construct a multi-voice profile. "
            "A averaged unit embedding is saved into your .voiceprints directory."
        )
        desc.setWordWrap(True)
        desc.setStyleSheet("color: #8b949e;")
        layout.addWidget(desc)

        if self.verifier._onnx_session is None:
            warn_lbl = QLabel(
                "⚠ WARNING: ONNX Neural Speaker Encoder is NOT loaded (using inaccurate 52-dim fallback). "
                "Launch with .venv\\Scripts\\python.exe -m src.speech.filters.enroll_gui!"
            )
            warn_lbl.setWordWrap(True)
            warn_lbl.setStyleSheet(
                "background-color: #3b1719; color: #ffa198; border: 1px solid #da3633; "
                "border-radius: 6px; padding: 8px; font-weight: 700;"
            )
            layout.addWidget(warn_lbl)

        # Form grid
        form_frame = QFrame()
        form_frame.setObjectName("cardFrame")
        form_layout = QGridLayout(form_frame)
        form_layout.setContentsMargins(14, 14, 14, 14)
        form_layout.setSpacing(10)

        form_layout.addWidget(QLabel("Voice Identifier:"), 0, 0)
        self.voice_id_input = QLineEdit()
        self.voice_id_input.setPlaceholderText("e.g. ayush, mom, roommate")
        form_layout.addWidget(self.voice_id_input, 0, 1)

        form_layout.addWidget(QLabel("Number of Utterances:"), 1, 0)
        self.samples_spin = QSpinBox()
        self.samples_spin.setRange(2, 10)
        self.samples_spin.setValue(5)
        form_layout.addWidget(self.samples_spin, 1, 1)

        form_layout.addWidget(QLabel("Duration per Sample:"), 2, 0)
        self.duration_spin = QSpinBox()
        self.duration_spin.setRange(2, 6)
        self.duration_spin.setValue(3)
        self.duration_spin.setSuffix(" sec")
        form_layout.addWidget(self.duration_spin, 2, 1)

        layout.addWidget(form_frame)

        # Prompt suggestions card
        prompts_frame = QFrame()
        prompts_frame.setObjectName("cardFrame")
        prompts_layout = QVBoxLayout(prompts_frame)
        prompts_layout.setContentsMargins(12, 12, 12, 12)
        prompts_title = QLabel("Suggested Utterance Prompts:")
        prompts_title.setStyleSheet("font-weight: 700; color: #58a6ff;")
        prompts_layout.addWidget(prompts_title)

        self.prompt_display = QLabel("Click 'Start Enrollment' to begin recording session.")
        self.prompt_display.setStyleSheet("font-size: 14px; font-weight: 600; color: #e6edf3;")
        self.prompt_display.setWordWrap(True)
        prompts_layout.addWidget(self.prompt_display)
        layout.addWidget(prompts_frame)

        # Visual progress & VU meters
        meter_layout = QVBoxLayout()
        self.sample_progress_bar = QProgressBar()
        self.sample_progress_bar.setRange(0, 5)
        self.sample_progress_bar.setValue(0)
        self.sample_progress_bar.setFormat("Sample %v of %m")
        meter_layout.addWidget(self.sample_progress_bar)

        vu_row = QHBoxLayout()
        vu_lbl = QLabel("Mic Level:")
        vu_lbl.setStyleSheet("color: #8b949e; font-size: 11px;")
        self.vu_bar = QProgressBar()
        self.vu_bar.setObjectName("vuMeter")
        self.vu_bar.setRange(0, 100)
        self.vu_bar.setValue(0)
        self.vu_bar.setTextVisible(False)
        self.vu_bar.setFixedHeight(8)
        vu_row.addWidget(vu_lbl)
        vu_row.addWidget(self.vu_bar)
        meter_layout.addLayout(vu_row)

        layout.addLayout(meter_layout)

        # Status text
        self.status_lbl = QLabel("Ready to enroll.")
        self.status_lbl.setStyleSheet("font-weight: 600; color: #8b949e;")
        layout.addWidget(self.status_lbl)

        # Buttons
        btn_box = QHBoxLayout()
        self.start_enroll_btn = QPushButton("Start Enrollment Sequence")
        self.start_enroll_btn.setObjectName("primaryBtn")
        self.start_enroll_btn.setFixedHeight(36)
        self.start_enroll_btn.clicked.connect(self._on_start_enrollment)
        self.cancel_enroll_btn = QPushButton("Cancel")
        self.cancel_enroll_btn.setFixedHeight(36)
        self.cancel_enroll_btn.setEnabled(False)
        self.cancel_enroll_btn.clicked.connect(self._on_cancel_enrollment)
        btn_box.addWidget(self.start_enroll_btn)
        btn_box.addWidget(self.cancel_enroll_btn)
        layout.addLayout(btn_box)

        layout.addStretch()

    # ── Tab 2: Test Verification ──────────────────────────────────────────────

    def _setup_test_tab(self):
        layout = QVBoxLayout(self.tab_test)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(14)

        header = QLabel("Live Voice Verification Tester")
        header.setStyleSheet("font-size: 16px; font-weight: 700; color: #f0f6fc;")
        layout.addWidget(header)

        desc = QLabel(
            "Speak a short command (2.5s) to test verification against all currently enrolled voices. "
            "The system evaluates cosine similarity against each profile."
        )
        desc.setWordWrap(True)
        desc.setStyleSheet("color: #8b949e;")
        layout.addWidget(desc)

        # Test prompt
        test_frame = QFrame()
        test_frame.setObjectName("cardFrame")
        test_layout = QVBoxLayout(test_frame)
        test_layout.setContentsMargins(16, 16, 16, 16)
        test_layout.setSpacing(12)

        self.test_prompt_lbl = QLabel("Prompt: \"Find my latest commit on branch master\"")
        self.test_prompt_lbl.setStyleSheet("font-size: 14px; font-style: italic; color: #58a6ff;")
        test_layout.addWidget(self.test_prompt_lbl)

        # Result badge card
        self.test_result_card = QFrame()
        self.test_result_card.setStyleSheet("background-color: #0d1117; border: 1px solid #30363d; border-radius: 6px; padding: 12px;")
        card_inner = QVBoxLayout(self.test_result_card)
        self.test_result_title = QLabel("Status: Awaiting test speech")
        self.test_result_title.setStyleSheet("font-size: 15px; font-weight: 700; color: #8b949e;")
        self.test_result_sub = QLabel(f"Decision Threshold: {self.verifier.threshold:.2f}")
        self.test_result_sub.setStyleSheet("color: #8b949e; font-size: 12px;")
        card_inner.addWidget(self.test_result_title)
        card_inner.addWidget(self.test_result_sub)
        test_layout.addWidget(self.test_result_card)

        # Test VU Bar
        test_vu_row = QHBoxLayout()
        test_vu_lbl = QLabel("Mic Input:")
        test_vu_lbl.setStyleSheet("color: #8b949e; font-size: 11px;")
        self.test_vu_bar = QProgressBar()
        self.test_vu_bar.setObjectName("vuMeter")
        self.test_vu_bar.setRange(0, 100)
        self.test_vu_bar.setValue(0)
        self.test_vu_bar.setFixedHeight(8)
        self.test_vu_bar.setTextVisible(False)
        test_vu_row.addWidget(test_vu_lbl)
        test_vu_row.addWidget(self.test_vu_bar)
        test_layout.addLayout(test_vu_row)

        layout.addWidget(test_frame)

        self.test_record_btn = QPushButton("Record & Verify Voice (2.5s)")
        self.test_record_btn.setObjectName("actionCyanBtn")
        self.test_record_btn.setFixedHeight(38)
        self.test_record_btn.clicked.connect(self._on_start_test_record)
        layout.addWidget(self.test_record_btn)

        self._last_test_audio: np.ndarray | None = None
        self.add_cohort_btn = QPushButton("Add Last Test Clip to AS-Norm Cohort (Non-Owner)")
        self.add_cohort_btn.setEnabled(False)
        self.add_cohort_btn.clicked.connect(self._on_add_last_to_cohort)
        layout.addWidget(self.add_cohort_btn)

        layout.addStretch()

    # ── Tab 3: Metrics & Telemetry ───────────────────────────────────────────

    def _setup_metrics_tab(self):
        layout = QVBoxLayout(self.tab_metrics)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(14)

        header = QLabel("Addressee Calibration & Telemetry Metrics")
        header.setStyleSheet("font-size: 16px; font-weight: 700; color: #f0f6fc;")
        layout.addWidget(header)

        self.metrics_text = QTextEdit()
        self.metrics_text.setReadOnly(True)
        self.metrics_text.setStyleSheet("background-color: #0d1117; font-family: monospace; color: #c9d1d9;")
        layout.addWidget(self.metrics_text)

        btn_row = QHBoxLayout()
        self.refresh_metrics_btn = QPushButton("Refresh Metrics")
        self.refresh_metrics_btn.clicked.connect(self._refresh_metrics)
        self.import_cohort_btn = QPushButton("Import AS-Norm Cohort Folder...")
        self.import_cohort_btn.clicked.connect(self._on_import_cohort_folder)
        self.auto_calibrate_btn = QPushButton("Run Full Auto-Calibration")
        self.auto_calibrate_btn.setObjectName("primaryBtn")
        self.auto_calibrate_btn.clicked.connect(self._on_run_auto_calibration)
        btn_row.addWidget(self.refresh_metrics_btn)
        btn_row.addWidget(self.import_cohort_btn)
        btn_row.addWidget(self.auto_calibrate_btn)
        layout.addLayout(btn_row)

        self._refresh_metrics()

    # ── Logic & Handlers ──────────────────────────────────────────────────────

    def _refresh_voice_list(self):
        voices = self.verifier.list_voices()
        self.voices_table.setRowCount(len(voices))

        for row, vid in enumerate(voices):
            info = self.verifier.get_voice_info(vid)
            samples_str = str(info["samples_count"]) if info else "-"
            th_val = info.get("threshold", self.verifier.threshold) if info else "-"
            th_str = f"{th_val:.2f}" if isinstance(th_val, (int, float)) else str(th_val)
            dim_str = str(info["embedding_dim"]) if info else "-"

            self.voices_table.setItem(row, 0, QTableWidgetItem(vid))
            self.voices_table.setItem(row, 1, QTableWidgetItem(samples_str))
            self.voices_table.setItem(row, 2, QTableWidgetItem(th_str))
            self.voices_table.setItem(row, 3, QTableWidgetItem(dim_str))

    def _on_delete_selected_voice(self):
        curr_row = self.voices_table.currentRow()
        if curr_row < 0:
            QMessageBox.information(self, "Select Voice", "Please select a voice from the table to delete.")
            return

        vid_item = self.voices_table.item(curr_row, 0)
        if not vid_item:
            return
        vid = vid_item.text()

        confirm = QMessageBox.question(
            self,
            "Confirm Removal",
            f"Are you sure you want to delete voice '{vid}'? This cannot be undone.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if confirm == QMessageBox.StandardButton.Yes:
            self.verifier.remove_voice(vid)
            self._refresh_voice_list()
            QMessageBox.information(self, "Voice Removed", f"Voiceprint '{vid}' deleted.")

    def _on_reset_all_voices(self):
        confirm = QMessageBox.warning(
            self,
            "Reset All Voiceprints",
            "Are you sure you want to wipe ALL enrolled voiceprints? System will return to open pass-through mode.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if confirm == QMessageBox.StandardButton.Yes:
            self.pipeline.reset_enrollment()
            self._refresh_voice_list()
            QMessageBox.information(self, "Reset Complete", "All enrolled voiceprints cleared.")

    # ── Enrollment Sequence ───────────────────────────────────────────────────

    _SUGGESTED_PROMPTS = [
        "Command: \"Open the terminal and check system status\"",
        "Question: \"What happened to the last build test?\"",
        "Anchored: \"Hey AYU, find memory_cortex.py in the project\"",
        "Hinglish: \"Dekho kya hua test mein\"",
        "Casual: \"Show me the recent telemetry logs please\"",
    ]

    def _on_start_enrollment(self):
        voice_id = self.voice_id_input.text().strip()
        if not voice_id:
            QMessageBox.warning(self, "Missing Voice ID", "Please enter a unique voice identifier (e.g. 'ayush').")
            return

        self._enrolling_voice_id = voice_id
        self._enrolling_samples_needed = self.samples_spin.value()
        self._enrolling_duration = float(self.duration_spin.value())
        self._collected_clips = []
        self._current_sample_idx = 0

        self.sample_progress_bar.setRange(0, self._enrolling_samples_needed)
        self.sample_progress_bar.setValue(0)
        self.start_enroll_btn.setEnabled(False)
        self.cancel_enroll_btn.setEnabled(True)
        self.voice_id_input.setEnabled(False)

        self._start_next_sample_countdown()

    def _start_next_sample_countdown(self):
        self._countdown_val = 3
        idx = self._current_sample_idx
        prompt = self._SUGGESTED_PROMPTS[idx % len(self._SUGGESTED_PROMPTS)]
        self.prompt_display.setText(f"Prompt [{idx+1}/{self._enrolling_samples_needed}]:\n{prompt}")
        self.status_lbl.setText(f"Get ready to speak in {self._countdown_val}...")
        self._countdown_timer.start(1000)

    def _on_countdown_tick(self):
        self._countdown_val -= 1
        if self._countdown_val > 0:
            self.status_lbl.setText(f"Get ready to speak in {self._countdown_val}...")
        else:
            self._countdown_timer.stop()
            self.status_lbl.setText("🎙️ RECORDING NOW — Speak clearly!")
            self._begin_sample_recording()

    def _begin_sample_recording(self):
        self._record_worker = AudioRecordWorker(
            duration=self._enrolling_duration,
            sample_rate=16000,
        )
        self._record_worker.level_signal.connect(self._on_level_update)
        self._record_worker.finished_signal.connect(self._on_sample_recorded)
        self._record_worker.error_signal.connect(self._on_record_error)
        self._record_worker.start()

    def _on_level_update(self, lvl: float):
        self.vu_bar.setValue(int(lvl * 100))

    def _on_sample_recorded(self, audio: np.ndarray, rms: float):
        self.vu_bar.setValue(0)
        self._collected_clips.append(audio)
        self._current_sample_idx += 1
        self.sample_progress_bar.setValue(self._current_sample_idx)

        if rms < 0.005:
            self.status_lbl.setText("⚠ Warning: Very quiet audio. Make sure mic is unmuted.")
        else:
            self.status_lbl.setText(f"✓ Recorded sample {self._current_sample_idx}/{self._enrolling_samples_needed}")

        if self._current_sample_idx < self._enrolling_samples_needed:
            QTimer.singleShot(800, self._start_next_sample_countdown)
        else:
            self._finalize_enrollment()

    def _finalize_enrollment(self):
        self.status_lbl.setText("⚙️ Averaging embeddings & updating voiceprint database...")
        success = self.pipeline.enroll_user_voice(
            samples=self._collected_clips,
            voice_id=self._enrolling_voice_id,
        )

        self.start_enroll_btn.setEnabled(True)
        self.cancel_enroll_btn.setEnabled(False)
        self.voice_id_input.setEnabled(True)

        if success:
            self.status_lbl.setText(f"✅ Voice '{self._enrolling_voice_id}' enrolled successfully!")
            self._refresh_voice_list()
            QMessageBox.information(
                self,
                "Enrollment Complete",
                f"Voice '{self._enrolling_voice_id}' successfully enrolled from {len(self._collected_clips)} utterances!",
            )
        else:
            self.status_lbl.setText("❌ Enrollment failed. Audio was too short or quiet.")
            QMessageBox.critical(self, "Enrollment Failed", "Failed to compute voiceprint embedding. Please try again.")

    def _on_cancel_enrollment(self):
        self._countdown_timer.stop()
        if self._record_worker and self._record_worker.isRunning():
            self._record_worker.cancel()
            self._record_worker.wait()
        self.start_enroll_btn.setEnabled(True)
        self.cancel_enroll_btn.setEnabled(False)
        self.voice_id_input.setEnabled(True)
        self.status_lbl.setText("Enrollment cancelled.")

    def _on_record_error(self, err_msg: str):
        self.status_lbl.setText(f"❌ Error: {err_msg}")
        self.start_enroll_btn.setEnabled(True)
        self.cancel_enroll_btn.setEnabled(False)
        self.voice_id_input.setEnabled(True)
        QMessageBox.critical(self, "Recording Error", err_msg)

    # ── Test Verification ─────────────────────────────────────────────────────

    def _on_start_test_record(self):
        if not self.verifier.is_enrolled:
            QMessageBox.warning(self, "No Enrolled Voices", "Please enroll at least one voice before running test verification.")
            return

        self.test_record_btn.setEnabled(False)
        self.test_result_title.setText("🎙️ Listening... Speak now!")
        self.test_result_title.setStyleSheet("font-size: 15px; font-weight: 700; color: #58a6ff;")

        self._record_worker = AudioRecordWorker(duration=2.5, sample_rate=16000)
        self._record_worker.level_signal.connect(lambda lvl: self.test_vu_bar.setValue(int(lvl * 100)))
        self._record_worker.finished_signal.connect(self._on_test_recorded)
        self._record_worker.error_signal.connect(self._on_test_error)
        self._record_worker.start()

    def _on_test_recorded(self, audio: np.ndarray, rms: float):
        self.test_vu_bar.setValue(0)
        self.test_record_btn.setEnabled(True)
        self._last_test_audio = audio
        self.add_cohort_btn.setEnabled(True)

        is_match, similarity, matched_id = self.verifier.verify_speaker(audio)
        details = (
            self.verifier.get_last_verification_details()
            if hasattr(self.verifier, "get_last_verification_details")
            else {}
        )
        target_vid = matched_id or details.get("best_candidate_voice_id")
        voice_th = self.verifier.get_voice_threshold(target_vid)
        p_owner = details.get("p_owner")
        speaker_z = details.get("speaker_z")
        snr_db = details.get("snr_db")
        dur_s = details.get("voiced_duration_s")
        z_str = f"{speaker_z:.2f}" if speaker_z is not None else "n/a (no cohort)"
        p_str = f"{p_owner:.3f}" if p_owner is not None else "n/a"
        qmf_line = f"QMF p_owner: {p_str} | AS-Norm z: {z_str} | SNR: {snr_db} dB | Voiced: {dur_s}s"

        if is_match:
            self.test_result_title.setText(f"✅ MATCH: '{matched_id}'")
            self.test_result_title.setStyleSheet("font-size: 16px; font-weight: 800; color: #3fb950;")
            self.test_result_sub.setText(
                f"Similarity: {similarity:.3f} >= Threshold: {voice_th:.2f} (Authorized)\n{qmf_line}"
            )
            self.test_result_card.setStyleSheet("background-color: #0f2d19; border: 1px solid #2ea043; border-radius: 6px; padding: 12px;")
        else:
            self.test_result_title.setText("❌ NO MATCH: Unknown Speaker")
            self.test_result_title.setStyleSheet("font-size: 16px; font-weight: 800; color: #f85149;")
            self.test_result_sub.setText(
                f"Best Similarity: {similarity:.3f} (Threshold: {voice_th:.2f}, Rejected)\n{qmf_line}"
            )
            self.test_result_card.setStyleSheet("background-color: #2b1113; border: 1px solid #da3633; border-radius: 6px; padding: 12px;")

    def _on_add_last_to_cohort(self):
        if self._last_test_audio is None:
            return
        ok = self.verifier.add_cohort_sample(self._last_test_audio)
        if ok:
            total = len(self.verifier._cohort_embeddings) if self.verifier._cohort_embeddings is not None else 0
            self.add_cohort_btn.setEnabled(False)
            self._refresh_metrics()
            QMessageBox.information(
                self,
                "AS-Norm Cohort Updated",
                f"Added non-owner sample to AS-Norm cohort.\nTotal cohort speakers: {total}",
            )
        else:
            QMessageBox.warning(self, "Cohort Skipped", "Clip was too short or silent to add to cohort.")

    def _on_import_cohort_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Select Folder with Non-Owner WAV/NPY Clips")
        if not folder:
            return
        from pathlib import Path
        from .enroll_cli import _load_audio_clips_from_dir

        clips = _load_audio_clips_from_dir(Path(folder))
        if not clips:
            QMessageBox.warning(self, "No Clips Found", f"No valid .wav or .npy clips found in:\n{folder}")
            return
        added = sum(1 for c in clips if self.verifier.add_cohort_sample(c))
        total = len(self.verifier._cohort_embeddings) if self.verifier._cohort_embeddings is not None else 0
        self._refresh_metrics()
        QMessageBox.information(
            self,
            "AS-Norm Cohort Imported",
            f"Imported {added} clip(s).\nTotal AS-Norm cohort size: {total}",
        )

    def _on_test_error(self, err: str):
        self.test_record_btn.setEnabled(True)
        self.test_result_title.setText("Error during test")
        QMessageBox.critical(self, "Test Error", err)

    # ── Metrics ───────────────────────────────────────────────────────────────

    def _refresh_metrics(self):
        metrics = self.pipeline.get_metrics()
        cohort_sz = len(self.verifier._cohort_embeddings) if self.verifier._cohort_embeddings is not None else 0
        qmf = getattr(self.verifier, "qmf_scorer", None)
        qmf_mode = "Custom Fitted" if (qmf and qmf.is_custom_fitted) else "Default Prior"
        lines = [
            "=== Gate 1: AS-Norm & QMF Biometrics ===",
            f"{'asnorm_cohort_size':<25}: {cohort_sz} ({'ACTIVE' if cohort_sz >= 5 else 'NEED >=5 CLIPS'})",
            f"{'qmf_scorer_mode':<25}: {qmf_mode}",
            f"{'qmf_threshold':<25}: {getattr(self.verifier, 'qmf_threshold', 0.65)}",
            "",
            "=== Addressee Telemetry & Empirical Calibration ===",
        ]
        for k, v in metrics.items():
            lines.append(f"{k:<25}: {v}")
        self.metrics_text.setPlainText("\n".join(lines))

    def _on_run_auto_calibration(self):
        self.metrics_text.append("\n\nRunning 3-tier auto-calibration...")
        results = self.pipeline.auto_calibrate()
        self.metrics_text.append(f"Calibration completed:\n{results}")
        self._refresh_metrics()


def launch_enrollment_gui(pipeline: SpeechAddresseePipeline | None = None):
    """Entry point to launch the Enrollment GUI application."""
    app = QApplication.instance() or QApplication(sys.argv)
    window = VoiceEnrollmentWindow(pipeline=pipeline)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(launch_enrollment_gui())

