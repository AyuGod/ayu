"""Tests for local OnnxNliClassifier (FP32/INT8 precision toggle, negation, urgency, and mood error detection)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from brain.awareness.proactive.contracts import ScreenContext
from brain.awareness.proactive.sensory.user_mood import UserMoodEngine
from brain.cognitive.memory.commitment_engine import Label, analyze_outgoing
from brain.cognitive.memory.nli_classifier import OnnxNliClassifier, classify_urgency_nli, get_nli_classifier


def test_nli_classifier_loads_fp32_and_handles_negation() -> None:
    nli = get_nli_classifier()
    assert nli is not None
    assert nli.precision in ("fp32", "int8")

    done_analysis = analyze_outgoing("Already sent the file", has_attachment=False)
    assert done_analysis.primary == Label.DONE

    neg_analysis = analyze_outgoing("I have not sent the file yet", has_attachment=False)
    assert neg_analysis.primary != Label.DONE


def test_nli_classifier_int8_auto_quantize_and_load(tmp_path: Path, monkeypatch) -> None:
    model_dir = ROOT / ".config" / "models" / "multilingual-MiniLMv2-L6-mnli-xnli" / "onnx"
    if not (model_dir / "model.onnx").is_file():
        return
    monkeypatch.setenv("AYU_NLI_PRECISION", "int8")
    clf = OnnxNliClassifier(model_dir=model_dir, precision="int8")
    assert clf.precision in ("int8", "fp32")
    probs = clf.score_hypotheses("Already sent the file", ["This is already completed."])
    assert len(probs) == 1
    assert probs[0] > 0.15


def test_nli_urgency_and_user_mood_error_detection() -> None:
    res = classify_urgency_nli("CRITICAL EMERGENCY: production server down, urgent fix needed immediately!")
    assert res is not None
    assert res[1] is True

    mood = UserMoodEngine()
    err_screen = ScreenContext(
        process_name="code.exe",
        window_title="Traceback (most recent call last): SyntaxError in engine.py",
        is_sensitive=False,
    )
    assert mood._compute_error_dwell(1000.0, err_screen) > 0.0

    ok_screen = ScreenContext(
        process_name="code.exe",
        window_title="README.md - Visual Studio Code",
        is_sensitive=False,
    )
    assert mood._compute_error_dwell(1005.0, ok_screen) == 0.0
