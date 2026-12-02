import os
import sys
from unittest.mock import MagicMock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from brain.awareness.proactive.system.runtime_signals import (
    SystemRuntimeSignals,
    emit_job_completion_signal,
    emit_security_alert_signal,
    get_active_runtime_signals,
)
from brain.awareness.proactive.contracts import SituationSnapshot
from brain.awareness.proactive.adapter import ProactiveAdapter
from brain.cognitive.security.action_gate import ActionGate
from brain.cognitive.core.engine import AyuEngine, CognitiveEngineV3
from brain.cognitive.adapter import CognitiveAdapter


def test_runtime_signals_emit_helpers():
    sig = SystemRuntimeSignals()
    assert get_active_runtime_signals() is sig

    emit_job_completion_signal("test_job", "done", success=True)
    emit_security_alert_signal("shell_exec", "blocked", tainted=True)

    events = sig.poll(MagicMock(spec=SituationSnapshot))
    types = [e.event_type for e in events]
    assert "BACKGROUND_TASK_DONE" in types
    assert "SECURITY_INJECTION_BLOCKED" in types


def test_action_gate_emits_security_alert():
    sig = SystemRuntimeSignals()
    gate = ActionGate()

    res = gate.evaluate_action("shell_exec", arguments={"cmd": "rm -rf /"}, is_tainted=True)
    assert res is not None

    events = sig.poll(MagicMock(spec=SituationSnapshot))
    assert any(e.event_type in ("SECURITY_INJECTION_BLOCKED", "PENDING_CONFIRMATION") for e in events)


def test_bandit_persistence_and_nightly_prune():
    eng = AyuEngine()
    assert hasattr(eng, "bandit")
    res = eng.nightly(now=1000.0)
    assert isinstance(res, dict)

    v3 = CognitiveEngineV3()
    nightly_res = v3.run_nightly_consolidation([], now=1000.0)
    assert "pruned_memories" in nightly_res
    v3.shutdown()


def test_cognitive_adapter_exposed_methods():
    adapter = CognitiveAdapter()
    briefing = adapter.get_digest_briefing()
    assert isinstance(briefing, str)
    assert adapter.get_why_explanation("nonexistent-id") is None
    adapter.complete_prospective_intention("nonexistent-intention")
    adapter.close()


def test_proactive_adapter_remove_turn_listener():
    adapter = ProactiveAdapter()
    calls = []

    def cb(turn):
        calls.append(turn)

    adapter.on_turn(cb)
    assert cb in adapter._turn_listeners
    adapter.remove_turn_listener(cb)
    assert cb not in adapter._turn_listeners
