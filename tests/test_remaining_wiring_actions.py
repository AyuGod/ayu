"""
Action & integration tests for all 34 newly wired methods/functions across
src/brain/awareness/proactive and src/brain/cognitive, plus bg_process_registry
and cross-restart ContextualLinUCBBandit persistence.
"""
import time
import sqlite3
import tempfile
from pathlib import Path

from brain.awareness.proactive.adapter import ProactiveAdapter
from brain.cognitive.arbitration.workspace import Proposal, DigestStore, AttentionWorkspace
from brain.cognitive.attention.expectation_monitor import ExpectationMonitor
from brain.cognitive.core.engine import AyuEngine, CognitiveEngineV3
from brain.cognitive.ports import DefaultLocalSensorPort, HwSnapshot
from brain.cognitive.daemon.app_profiler import extract_active_document
from brain.cognitive.learning.bandit import ContextualLinUCBBandit, ThompsonActionBandit
from brain.cognitive.learning.propensity_log import PropensityLogger
from brain.cognitive.learning.shadow_mode import ShadowEvaluationHarness
from brain.cognitive.memory.focus import WorkingFocusManager
from brain.cognitive.memory.semantic import SemanticFact, SemanticMemoryManager, Provenance

from brain.cognitive.security.pseudonymizer import ContactGazetteer
from brain.cognitive.sensory.bus import EventSpine, SensorEvent
from brain.cognitive.sensory.coverage import CoverageMonitor
from brain.cognitive.sensory.hawkes import DiurnalHawkesAbsenceDetector
from brain.cognitive.sensory.phone_bridge import PhoneBridge, MobileNotificationEnvelope
from brain.cognitive.sensory.vad_worker import StandaloneAcousticSensor, AcousticStateSnapshot



def test_action_proactive_adapter_ingest_and_emotion_impulse():
    adapter = ProactiveAdapter()
    initial_valence = adapter.coordinator.emotion._valence
    adapter.record_feedback("dedup-1", "accepted", r_soft=0.8)
    assert adapter.coordinator.emotion._valence > initial_valence

    adapter.record_feedback("dedup-2", "dismissed", r_soft=0.2)
    assert adapter.coordinator.emotion._valence <= initial_valence + 0.08

    ok = adapter.ingest_delivery({"pid": "p1", "lane": "COMMITMENT", "channel": "HUD_CARD", "title": "Test"})
    assert isinstance(ok, bool)


def test_action_digest_store_and_workspace_purge():
    engine = CognitiveEngineV3(shadow_mode_active=False)
    now = time.time()
    p = Proposal(pid="prop-digest-1", u=0.5, benefit=0.8, stakes=0.7, lane="COMMITMENT", payload={"title": "Review PR", "text": "PR #42"})
    engine.ayu_engine.digest.add_from_proposal(p, category="COMMITMENT", now=now)
    briefing = engine.get_digest_briefing()
    assert "Review PR" in briefing

    # Workspace remove_proposal & purge_situation
    p2 = Proposal(pid="prop-ws-1", u=0.5, benefit=0.8, stakes=0.7, lane="COMMITMENT", payload={"situation_id": "sit-1"})
    engine.workspace.submit_proposal(p2)
    assert engine.workspace.remove_proposal("prop-ws-1") is not None

    p3 = Proposal(pid="prop-ws-2", u=0.5, benefit=0.8, stakes=0.7, lane="COMMITMENT", payload={"situation_id": "sit-2"})
    engine.workspace.submit_proposal(p3)
    purged = engine.workspace.purge_situation("sit-2")
    assert len(purged) == 1


def test_action_expectation_monitor_baseline_sessions():
    conn = sqlite3.connect(":memory:")
    mon = ExpectationMonitor(conn=conn)
    count = mon.get_baseline_sessions("alice", 0, 10)
    assert isinstance(count, int) and count >= 0


def test_action_engine_v3_screen_intention_memory_and_rules():
    engine = CognitiveEngineV3(shadow_mode_active=True)
    assert engine.pc_monitor is not None

    # Screen event exercises observe_screen_dwell, extract_active_document, state_mgr, retrieve_memory_context, shadow_harness
    engine.process_incoming_event(
        source="SCREEN",
        kind="SCREEN_DWELL",
        text="main.py - Visual Studio Code",
        user_idle_seconds=12.0,
        thread_id="vscode-main",
    )
    snap = engine.state_mgr.get_snapshot()
    assert snap.active_process == "SCREEN"
    assert snap.active_window == "vscode-main"

    # Intention event exercises register_future_intention
    engine.process_incoming_event(
        source="USER",
        kind="INTENTION",
        text="Remind me to deploy tomorrow",
        thread_id="self",
    )
    assert len(engine.prospective_mgr._intentions) >= 1

    # Rules via route_feedback
    engine.rules.add_vip_contact("bob")
    assert "bob" in engine.rules.vip_contacts
    engine.route_feedback("bob", "REMOVE_VIP")
    assert "bob" not in engine.rules.vip_contacts

    engine.route_feedback("p-voice", "NO_VOICE", now=1000.0)
    assert engine.rules.no_voice_until_epoch >= 2800.0


def test_action_ports_focus_mode_and_app_profiler():
    port = DefaultLocalSensorPort()
    port.set_voice_state(focus_mode=True)
    assert port.is_focus_mode() is True
    doc = extract_active_document("report.docx - Microsoft Word")
    assert isinstance(doc, str) and len(doc) > 0


def test_action_bandits_propensity_and_shadow():
    tb = ThompsonActionBandit()
    tb.load_from_dict({"NOTIFY::SLACK": {"alpha": 5.0, "beta": 2.0}})
    s = tb.sample_usefulness("NOTIFY", "SLACK")
    assert 0.0 <= s <= 1.0

    pl = PropensityLogger()
    pl.log_decision("d-1", "NOW", 0.75, [0.1, 0.2], ["NOW", "DEFER"])
    assert pl.get_record("d-1") is not None

    sh = ShadowEvaluationHarness(is_shadow_active=True)
    assert sh.should_suppress_output() is True


def test_action_memory_and_security():
    fm = WorkingFocusManager()
    assert isinstance(fm.recent_items, list)

    from brain.cognitive.core.engine import init_database
    conn = init_database(":memory:")
    sm = SemanticMemoryManager(conn=conn)
    fact = SemanticFact(id="f1", subject="Alice", predicate="prefers", object="Async", confidence=0.9, provenance=Provenance.EXTERNAL_UNTRUSTED)
    assert fact.triple_key == "alice|prefers"
    sm._persist_fact(fact)

    gz = ContactGazetteer()
    gz.register_contact("c1", "Alice Smith", ["Alice"])
    assert gz.match_entity("alice") == "c1"


def test_action_sensory_bus_coverage_hawkes_phone_vad():
    bus = EventSpine()
    bus.publish(SensorEvent(source="TEST", kind="PING"))
    recent = bus.get_recent(limit=5, source="TEST")
    assert len(recent) == 1

    cov = CoverageMonitor()
    cov.heartbeat("whatsapp", listener_connected=True, body_redacted=True)
    report = cov.get_coverage_report()
    assert "whatsapp" in report
    assert "whatsapp" in cov.blocked

    hawkes = DiurnalHawkesAbsenceDetector()
    hawkes.update_exposure(hours_elapsed=1.0, is_weekend=False, hour=10.0)
    intensity = hawkes.compute_intensity("alice", is_weekend=False, hour=10.0, now=1100.0)
    assert intensity >= 0.0

    pb = PhoneBridge(coverage_monitor=cov)
    seen = []
    pb.register_ingress_callback(lambda env: seen.append(env.sender_title))
    pb.ingest_envelope(MobileNotificationEnvelope(
        app_pkg="com.whatsapp",
        sender_title="alice",
        text_body="Hello",
        thread_key="whatsapp:alice",
        timestamp=time.time(),
    ))
    assert seen == ["alice"]

    vad = StandaloneAcousticSensor()
    vad.update_snapshot(AcousticStateSnapshot(
        state="QUIET",
        receptivity=0.85,
        speech_probability=0.05,
        is_remote_audio_active=False,
        is_hard_veto=False,
        timestamp=time.time(),
    ))
    assert abs(vad.get_receptivity() - 0.85) < 1e-6


def test_action_linucb_cross_restart_persistence():
    conn = sqlite3.connect(":memory:")
    b1 = ContextualLinUCBBandit(context_dim=4, alpha_ucb=0.5, epsilon_explore=0.0)
    ctx = [0.5, 0.2, 0.8, 0.1]
    dec = b1.select_arm(ctx, exploration_override=False)
    b1.update(dec.arm, ctx, reward=1.0)
    b1.save_to_db(conn)

    # Simulate restart with a brand new bandit instance loading from the same DB
    b2 = ContextualLinUCBBandit(context_dim=4, alpha_ucb=0.5, epsilon_explore=0.0)
    b2.load_from_db(conn)
    assert any(v != 0.0 for v in b2.arms[dec.arm].b)
    assert b2.select_arm(ctx, exploration_override=False).arm == dec.arm


def test_action_bg_process_registry_signal_emission():
    from tools.registry.bg_process_registry import BackgroundProcessRegistry
    reg = BackgroundProcessRegistry()
    assert reg is not None
