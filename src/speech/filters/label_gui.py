#!/usr/bin/env python3
"""
label_gui.py - Step-3 local PySide6 labeling screen for A.Y.U. Gate 2.

Usage:
  # Label newly logged turns from Step-2 telemetry (module or direct script):
  python -m src.speech.filters.label_gui --in .telemetry/nn_turns.jsonl --out .telemetry/labeled_turns.jsonl
  python src/speech/filters/label_gui.py --in .telemetry/nn_turns.jsonl --out .telemetry/labeled_turns.jsonl

  # Step-3 acceptance check (blindly relabel 100 random turns & compute Cohen's kappa):
  python -m src.speech.filters.label_gui --in .telemetry/labeled_turns.jsonl --out .telemetry/relabel_pass2.jsonl --relabel-sample 100

Shortcuts:
  1 = TO_AI   |   2 = TO_HUMAN   |   3 = UNSURE   |   Space = Replay WAV   |   S = Skip   |   Z = Undo
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import random
import sys
from typing import Any

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

try:
    import winsound
except ImportError:
    winsound = None

try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    HAS_QT_MEDIA = True
except Exception:
    HAS_QT_MEDIA = False

try:
    from .nn import cohens_kappa
except ImportError:
    from pathlib import Path

    _src_root = str(Path(__file__).resolve().parents[2])
    if _src_root not in sys.path:
        sys.path.insert(0, _src_root)
    from speech.filters.nn import cohens_kappa


def _load_jsonl(path: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not os.path.exists(path):
        return rows
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def _write_jsonl(path: str, rows: list[dict[str, Any]]) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


class LabelerWindow(QMainWindow):
    def __init__(
        self,
        queue: list[dict[str, Any]],
        out_path: str,
        existing_rows: list[dict[str, Any]],
        relabel_reference: dict[str, str] | None = None,
    ):
        super().__init__()
        self.queue = queue
        self.out_path = out_path
        self.labeled_rows = list(existing_rows)
        self.relabel_reference = relabel_reference
        self.idx = 0
        self.undo_stack: list[tuple[int, bool]] = []  # (queue_idx, appended_to_labeled)

        self.player = None
        self.audio_out = None
        if winsound is None and HAS_QT_MEDIA:
            self.audio_out = QAudioOutput()
            self.player = QMediaPlayer()
            self.player.setAudioOutput(self.audio_out)

        self.setWindowTitle("A.Y.U. Gate-2 Turn Labeler")
        self.resize(840, 620)
        self._build_ui()
        self._bind_shortcuts()
        self._render_current()

    def _build_ui(self) -> None:
        self.setStyleSheet("""
            QWidget { background-color: #11141a; color: #e6ebf2; font-family: 'Segoe UI', sans-serif; }
            QTextEdit { background-color: #191e27; border: 1px solid #2b3342; border-radius: 8px; padding: 10px; font-size: 14px; }
            QPushButton { border-radius: 8px; padding: 12px 16px; font-size: 14px; font-weight: 600; }
            QProgressBar { background-color: #191e27; border: 1px solid #2b3342; border-radius: 6px; text-align: center; height: 20px; }
            QProgressBar::chunk { background-color: #3b82f6; border-radius: 5px; }
        """)

        root = QWidget()
        layout = QVBoxLayout(root)
        layout.setSpacing(12)

        # Header + progress + balance counters
        self.stats_lbl = QLabel("")
        self.stats_lbl.setStyleSheet("font-size: 13px; color: #9aa7bd;")
        layout.addWidget(self.stats_lbl)

        self.progress = QProgressBar()
        self.progress.setMaximum(max(1, len(self.queue)))
        layout.addWidget(self.progress)

        # Meta / sensor strip
        self.meta_lbl = QLabel("")
        self.meta_lbl.setWordWrap(True)
        self.meta_lbl.setStyleSheet(
            "background-color: #191e27; border: 1px solid #2b3342; border-radius: 8px; "
            "padding: 10px; font-family: Consolas, monospace; font-size: 12px; color: #b8c4d9;"
        )
        layout.addWidget(self.meta_lbl)

        # Previous 3 turns context
        ctx_title = QLabel("Previous Context (last 3 turns)")
        ctx_title.setStyleSheet("font-size: 12px; font-weight: 600; color: #7f8ea3;")
        layout.addWidget(ctx_title)

        self.ctx_box = QTextEdit()
        self.ctx_box.setReadOnly(True)
        self.ctx_box.setMaximumHeight(140)
        layout.addWidget(self.ctx_box)

        # Current turn transcript
        cur_title = QLabel("Current Turn (Owner passed Gate 1)")
        cur_title.setStyleSheet("font-size: 12px; font-weight: 600; color: #7f8ea3;")
        layout.addWidget(cur_title)

        self.turn_box = QTextEdit()
        self.turn_box.setReadOnly(True)
        self.turn_box.setStyleSheet(
            "background-color: #151b26; border: 2px solid #3b82f6; border-radius: 8px; "
            "padding: 14px; font-size: 19px; font-weight: 600; color: #ffffff;"
        )
        self.turn_box.setMaximumHeight(120)
        layout.addWidget(self.turn_box)

        # Audio controls
        audio_row = QHBoxLayout()
        self.play_btn = QPushButton("Replay Audio  [Space]")
        self.play_btn.setStyleSheet("background-color: #263145; color: #e6ebf2;")
        self.play_btn.clicked.connect(self.play_audio)
        audio_row.addWidget(self.play_btn)

        self.audio_lbl = QLabel("")
        self.audio_lbl.setStyleSheet("color: #8b98ad; font-size: 12px;")
        audio_row.addWidget(self.audio_lbl, stretch=1)
        layout.addLayout(audio_row)

        # Labeling buttons
        btn_row = QHBoxLayout()
        self.btn_ai = QPushButton("1 : TO_AI")
        self.btn_ai.setStyleSheet("background-color: #166534; color: #ffffff;")
        self.btn_ai.clicked.connect(lambda: self.assign_label("TO_AI"))

        self.btn_human = QPushButton("2 : TO_HUMAN")
        self.btn_human.setStyleSheet("background-color: #991b1b; color: #ffffff;")
        self.btn_human.clicked.connect(lambda: self.assign_label("TO_HUMAN"))

        self.btn_unsure = QPushButton("3 : UNSURE")
        self.btn_unsure.setStyleSheet("background-color: #92400e; color: #ffffff;")
        self.btn_unsure.clicked.connect(lambda: self.assign_label("UNSURE"))

        btn_row.addWidget(self.btn_ai)
        btn_row.addWidget(self.btn_human)
        btn_row.addWidget(self.btn_unsure)
        layout.addLayout(btn_row)

        # Utility buttons
        util_row = QHBoxLayout()
        self.btn_undo = QPushButton("Undo  [Z]")
        self.btn_undo.setStyleSheet("background-color: #232a36; color: #cbd5e1;")
        self.btn_undo.clicked.connect(self.undo)

        self.btn_skip = QPushButton("Skip  [S]")
        self.btn_skip.setStyleSheet("background-color: #232a36; color: #cbd5e1;")
        self.btn_skip.clicked.connect(self.skip)

        util_row.addWidget(self.btn_undo)
        util_row.addWidget(self.btn_skip)
        layout.addLayout(util_row)

        self.setCentralWidget(root)

    def _bind_shortcuts(self) -> None:
        QShortcut(QKeySequence("1"), self).activated.connect(lambda: self.assign_label("TO_AI"))
        QShortcut(QKeySequence("2"), self).activated.connect(lambda: self.assign_label("TO_HUMAN"))
        QShortcut(QKeySequence("3"), self).activated.connect(lambda: self.assign_label("UNSURE"))
        QShortcut(QKeySequence(Qt.Key.Key_Space), self).activated.connect(self.play_audio)
        QShortcut(QKeySequence("S"), self).activated.connect(self.skip)
        QShortcut(QKeySequence("Z"), self).activated.connect(self.undo)
        QShortcut(QKeySequence(Qt.Key.Key_Backspace), self).activated.connect(self.undo)

    def _update_stats(self) -> None:
        n_ai = sum(r.get("label") == "TO_AI" for r in self.labeled_rows)
        n_hu = sum(r.get("label") == "TO_HUMAN" for r in self.labeled_rows)
        n_un = sum(r.get("label") == "UNSURE" for r in self.labeled_rows)
        tot = n_ai + n_hu
        pct = (100.0 * n_ai / tot) if tot else 0.0
        mode = "BLIND RELABEL (Kappa Mode)" if self.relabel_reference else "LABELING MODE"
        self.stats_lbl.setText(
            f"{mode}  |  Queue: {self.idx}/{len(self.queue)}  |  "
            f"Saved: TO_AI={n_ai} ({pct:.0f}%), TO_HUMAN={n_hu}, UNSURE={n_un}"
        )
        self.progress.setValue(self.idx)

    def _render_current(self) -> None:
        self._update_stats()
        if self.idx >= len(self.queue):
            self._finish()
            return

        r = self.queue[self.idx]
        f = r.get("features", {})
        ts = r.get("timestamp", 0.0)
        t_str = _dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S") if ts else "unknown"
        gaze = "unknown" if f.get("gaze_known", 0) < 0.5 else ("FACING" if f.get("gaze_facing", 0) > 0.5 else "AWAY")
        self.meta_lbl.setText(
            f"id={r.get('id', '?')}   session={r.get('session', '?')}   time={t_str}   source={r.get('source', 'random')}\n"
            f"speaker_z={f.get('speaker_z', 0):.2f}   secs_since_ai={f.get('secs_since_last_ai', 600):.1f}s   "
            f"other_spk_recent={int(f.get('other_speaker_recent', 0))}   gaze={gaze}   "
            f"kbd={int(f.get('keyboard_active', 0))}   old_arbiter={r.get('old_arbiter_decision', '-')}"
        )

        prev = r.get("prev_turns") or []
        if prev:
            lines = [f"[{p.get('speaker', '?')}] {p.get('text', '')}" for p in prev]
            self.ctx_box.setPlainText("\n".join(lines))
        else:
            self.ctx_box.setPlainText("(no prior turns in session window)")

        self.turn_box.setPlainText(r.get("transcript") or "(empty transcript)")

        audio_ref = r.get("audio_ref") or ""
        if audio_ref and os.path.exists(audio_ref):
            self.audio_lbl.setText(audio_ref)
            self.play_btn.setEnabled(True)
            self.play_audio()
        else:
            self.audio_lbl.setText("(no local WAV clip found)")
            self.play_btn.setEnabled(False)

    def play_audio(self) -> None:
        if self.idx >= len(self.queue):
            return
        audio_ref = self.queue[self.idx].get("audio_ref") or ""
        if not audio_ref or not os.path.exists(audio_ref):
            return
        if winsound is not None:
            winsound.PlaySound(audio_ref, winsound.SND_FILENAME | winsound.SND_ASYNC)
        elif self.player is not None:
            self.player.setSource(QUrl.fromLocalFile(os.path.abspath(audio_ref)))
            self.player.play()

    def assign_label(self, label: str) -> None:
        if self.idx >= len(self.queue):
            return
        rec = dict(self.queue[self.idx])
        rec["label"] = label
        rec["labeled_at"] = _dt.datetime.now(_dt.timezone.utc).isoformat()
        self.labeled_rows.append(rec)
        _write_jsonl(self.out_path, self.labeled_rows)
        self.undo_stack.append((self.idx, True))
        self.idx += 1
        self._render_current()

    def skip(self) -> None:
        if self.idx >= len(self.queue):
            return
        self.undo_stack.append((self.idx, False))
        self.idx += 1
        self._render_current()

    def undo(self) -> None:
        if not self.undo_stack:
            return
        prev_idx, was_saved = self.undo_stack.pop()
        if was_saved and self.labeled_rows:
            self.labeled_rows.pop()
            _write_jsonl(self.out_path, self.labeled_rows)
        self.idx = prev_idx
        self._render_current()

    def _finish(self) -> None:
        msg = f"Done! Saved {len(self.labeled_rows)} labeled turns to:\n{self.out_path}"
        if self.relabel_reference:
            new_map = {str(r.get("id")): r["label"] for r in self.labeled_rows if "label" in r}
            common = sorted(set(new_map) & set(self.relabel_reference))
            if common:
                la = [self.relabel_reference[k] for k in common]
                lb = [new_map[k] for k in common]
                k = cohens_kappa(la, lb)
                agree = sum(a == b for a, b in zip(la, lb)) / len(common)
                verdict = "PASS (>= 0.80)" if k >= 0.80 else "TIGHTEN GUIDE (< 0.80)"
                msg += f"\n\nBlind Relabel Check (n={len(common)}):\nRaw agreement: {agree:.3f}\nCohen's kappa: {k:.4f} -> {verdict}"
        QMessageBox.information(self, "Labeling Complete", msg)
        self.close()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--in", dest="in_path", required=True, help="Input JSONL (e.g. .telemetry/nn_turns.jsonl)")
    ap.add_argument("--out", dest="out_path", required=True, help="Output labeled JSONL")
    ap.add_argument("--relabel-sample", type=int, default=0, help="Sample N already-labeled turns blindly for Cohen's kappa")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    src_rows = _load_jsonl(args.in_path)
    existing = _load_jsonl(args.out_path)
    done_ids = {str(r.get("id")) for r in existing if r.get("id") is not None}

    relabel_ref: dict[str, str] | None = None
    if args.relabel_sample > 0:
        pool = [r for r in src_rows if r.get("label") and str(r.get("id")) not in done_ids]
        rng = random.Random(args.seed)
        rng.shuffle(pool)
        sample = pool[:args.relabel_sample]
        relabel_ref = {str(r.get("id")): str(r["label"]) for r in sample}
        # Strip old labels so relabeling is strictly blind
        queue = [{k: v for k, v in r.items() if k != "label"} for r in sample]
    else:
        queue = [r for r in src_rows if str(r.get("id")) not in done_ids]

    if not queue:
        print("Nothing left to label in", args.in_path)
        return

    app = QApplication(sys.argv)
    win = LabelerWindow(queue, args.out_path, existing, relabel_reference=relabel_ref)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()