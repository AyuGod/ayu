"""
Tests for A.Y.U. CognitiveWatcher and live event logging to .ayu/logs/cognitive.jsonl
"""

import json
import tempfile
import threading
from pathlib import Path

import pytest
from brain.cognitive.watcher import CognitiveWatcher, get_cognitive_watcher
from brain.cognitive.core.engine import (
    AyuEngine,
    Incoming,
    Identity,
    CognitiveEngineV3,
)
from brain.cognitive.security.action_gate import evaluate_provenance_action_gate
from brain.cognitive.security.provenance import Prov


def test_watcher_basic_logging_and_tail(tmp_path: Path):
    log_file = tmp_path / "test_cognitive.jsonl"
    watcher = CognitiveWatcher(log_file)

    watcher.log("INGRESS_RECEIVED", {"source": "whatsapp", "text": "Hello"})
    watcher.log("SALIENCE_EVALUATED", {"salience": 0.85, "trust": 0.90})
    watcher.log("ACTION_GATE_CHECK", {"level": 2, "verdict": "CONFIRM_MODAL"}, level="WARNING")

    assert log_file.exists()
    lines = log_file.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 3

    parsed = [json.loads(line) for line in lines]
    assert parsed[0]["event"] == "INGRESS_RECEIVED"
    assert parsed[0]["data"]["source"] == "whatsapp"
    assert parsed[1]["event"] == "SALIENCE_EVALUATED"
    assert parsed[1]["data"]["salience"] == 0.85
    assert parsed[2]["level"] == "WARNING"
    assert parsed[2]["event"] == "ACTION_GATE_CHECK"

    # Test tail
    tail_items = watcher.tail(2)
    assert len(tail_items) == 2
    assert tail_items[0]["event"] == "SALIENCE_EVALUATED"
    assert tail_items[1]["event"] == "ACTION_GATE_CHECK"


def test_watcher_thread_safety(tmp_path: Path):
    log_file = tmp_path / "concurrent_cognitive.jsonl"
    watcher = CognitiveWatcher(log_file)

    def worker(worker_id: int):
        for i in range(50):
            watcher.log("CONCURRENT_EVENT", {"worker": worker_id, "seq": i})

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    lines = log_file.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 250
    # Every single line must parse as valid JSON
    for line in lines:
        rec = json.loads(line)
        assert rec["event"] == "CONCURRENT_EVENT"


def test_ayu_engine_emits_watcher_events(tmp_path: Path):
    log_file = tmp_path / "engine_cognitive.jsonl"
    watcher = get_cognitive_watcher(log_file)

    engine = AyuEngine()
    engine.book.bind("Alice", Identity("wa", "+919999999999"), True, ["Alice"])

    ev = Incoming(
        ev_id="ev_test_1",
        ts=1000.0,
        channel="wa",
        identity=Identity("wa", "+919999999999"),
        display_name="Alice",
        thread_id="th_1",
        text="Could you review the report by 5pm tomorrow?",
        features={"N": 0.8, "U_raw": 0.7, "D": 0.9, "E": 0.5, "Sp": 0.0},
        goal_rel=0.7,
        stakes=0.8,
        stakes_origin="SYSTEM",
        p_spam=0.01,
        sensitivity=0.2,
        informational=False,
        directed=True,
        is_new_request=True,
        hours_to_deadline=24.0,
        has_attachment=False,
    )

    outcome = engine.handle_incoming(ev, now=1000.0)
    assert outcome is not None

    # Check that events were written to the log file
    events = [json.loads(line) for line in log_file.read_text(encoding="utf-8").strip().splitlines()]
    event_names = [e["event"] for e in events]

    assert "INGRESS_RECEIVED" in event_names
    assert "SALIENCE_EVALUATED" in event_names
    assert "SITUATION_ASSIGNED" in event_names
    assert "DECISION_OUTCOME" in event_names


def test_action_gate_emits_watcher_events(tmp_path: Path):
    log_file = tmp_path / "gate_cognitive.jsonl"
    get_cognitive_watcher(log_file)

    eff, verdict = evaluate_provenance_action_gate(
        proposed_level=3,
        action_type="send_reply",
        context_provenance=Prov.EXTERNAL_CONTACT,
    )

    events = [json.loads(line) for line in log_file.read_text(encoding="utf-8").strip().splitlines()]
    event_names = [e["event"] for e in events]
    assert "ACTION_GATE_CHECK" in event_names
