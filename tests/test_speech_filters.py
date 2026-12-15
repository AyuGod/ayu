"""
tests/test_speech_filters.py
═══════════════════════════════════════════════════════════════════════════════
Comprehensive test suite for the 5-Pillar Addressee Detection System (V2).

Covers:
- Multi-voice ID enrollment, verification, and removal.
- Adaptive intent classifier with training from telemetry.
- Soft cues engine adjustments.
- Three-way confirmation arbiter decisions.
- Telemetry logging, metrics, and auto-calibration.
- Full E2E pipeline scenarios (VAD reject, wake word bypass, intruder rejection).
- Input activity monitor lifecycle.
═══════════════════════════════════════════════════════════════════════════════
"""

import os
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import pytest

# Ensure project root is on sys.path
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from src.speech.filters.speaker_verifier import SpeakerVerifier, _compute_spectral_filterbanks
from src.speech.filters.intent_classifier import (
    ContentIntentClassifier,
    AdaptiveIntentClassifier,
    _extract_features,
)
from src.speech.filters.soft_cues import SoftCuesEngine
from src.speech.filters.confirmation_arbiter import ConfirmationArbiter, ArbiterDecisionType
from src.speech.filters.telemetry import AddresseeTelemetry
from src.speech.filters.input_monitor import InputActivityMonitor
from src.speech.filters import SpeechAddresseePipeline


# ── Helper: Synthetic Audio Generation ────────────────────────────────────────

def _synth_tone(freq: float, duration: float = 2.0, sr: int = 16000) -> np.ndarray:
    """Generates a pure sine tone with harmonics to simulate a distinct voice."""
    t = np.linspace(0, duration, int(sr * duration), dtype=np.float32)
    signal = np.sin(2 * np.pi * freq * t) * 0.5
    signal += np.sin(2 * np.pi * freq * 1.5 * t) * 0.2  # Harmonic
    signal += np.sin(2 * np.pi * freq * 2.3 * t) * 0.1  # Harmonic
    signal += np.random.randn(len(t)).astype(np.float32) * 0.02  # Noise
    return signal


# ── 1. Speaker Verifier — Multi-Voice ID ──────────────────────────────────────

def test_speaker_verifier_multi_voice_enrollment():
    """Tests enrolling multiple voices by voice_id and listing them."""
    with tempfile.TemporaryDirectory() as tmpdir:
        profiles_dir = Path(tmpdir) / "voices"
        sv = SpeakerVerifier(profiles_dir=profiles_dir)

        assert not sv.is_enrolled
        assert sv.list_voices() == []

        # Enroll two distinct voices
        voice_a = _synth_tone(300.0, duration=2.0)
        voice_b = _synth_tone(900.0, duration=2.0)

        assert sv.enroll_voice(voice_a, voice_id="ayush")
        assert sv.enroll_voice(voice_b, voice_id="roommate")

        assert sv.is_enrolled
        assert set(sv.list_voices()) == {"ayush", "roommate"}

        # Voice info
        info = sv.get_voice_info("ayush")
        assert info is not None
        assert info["voice_id"] == "ayush"
        assert info["samples_count"] == 1


def test_speaker_verifier_multi_voice_verification():
    """Tests that verify_speaker returns the correct matched voice_id."""
    with tempfile.TemporaryDirectory() as tmpdir:
        profiles_dir = Path(tmpdir) / "voices"
        sv = SpeakerVerifier(profiles_dir=profiles_dir)

        voice_a = _synth_tone(300.0, duration=2.0)
        voice_b = _synth_tone(900.0, duration=2.0)

        sv.enroll_voice([voice_a, _synth_tone(305.0)], voice_id="ayush")
        sv.enroll_voice([voice_b, _synth_tone(895.0)], voice_id="roommate")

        # Test voice similar to ayush
        test_a = _synth_tone(302.0, duration=1.5)
        is_match, sim, matched_id = sv.verify_speaker(test_a)
        assert is_match, f"Expected match for ayush, got sim={sim}"
        assert matched_id == "ayush"

        # Test voice similar to roommate
        test_b = _synth_tone(898.0, duration=1.5)
        is_match_b, sim_b, matched_id_b = sv.verify_speaker(test_b)
        assert is_match_b, f"Expected match for roommate, got sim={sim_b}"
        assert matched_id_b == "roommate"


def test_speaker_verifier_intruder_rejection():
    """Tests that an unenrolled voice is rejected."""
    with tempfile.TemporaryDirectory() as tmpdir:
        profiles_dir = Path(tmpdir) / "voices"
        sv = SpeakerVerifier(profiles_dir=profiles_dir)

        sv.enroll_voice(_synth_tone(300.0), voice_id="ayush")

        intruder = _synth_tone(1200.0, duration=1.5)
        is_match, sim, matched_id = sv.verify_speaker(intruder)
        assert not is_match, f"Intruder should be rejected, got sim={sim}"
        assert matched_id is None


def test_speaker_verifier_remove_voice():
    """Tests removing a specific voice and resetting all."""
    with tempfile.TemporaryDirectory() as tmpdir:
        profiles_dir = Path(tmpdir) / "voices"
        sv = SpeakerVerifier(profiles_dir=profiles_dir)

        sv.enroll_voice(_synth_tone(300.0), voice_id="ayush")
        sv.enroll_voice(_synth_tone(900.0), voice_id="mom")

        assert len(sv.list_voices()) == 2

        sv.remove_voice("mom")
        assert sv.list_voices() == ["ayush"]

        sv.reset_enrollment()
        assert sv.list_voices() == []
        assert not sv.is_enrolled


def test_speaker_verifier_multi_sample_and_adaptive():
    """Tests multi-sample enrollment and adaptive EMA updates."""
    with tempfile.TemporaryDirectory() as tmpdir:
        profiles_dir = Path(tmpdir) / "voices"
        sv = SpeakerVerifier(profiles_dir=profiles_dir)

        clips = [_synth_tone(300.0 + i * 2) for i in range(3)]
        assert sv.enroll_voice(clips, voice_id="ayush")
        info = sv.get_voice_info("ayush")
        assert info["samples_count"] == 3

        # Adaptive update is frozen by default; explicit force=True is required
        new_clip = _synth_tone(304.0)
        assert sv.update_enrollment(new_clip, voice_id="ayush", alpha=0.15) is False
        assert sv.update_enrollment(new_clip, voice_id="ayush", alpha=0.15, force=True) is True
        info2 = sv.get_voice_info("ayush")
        assert info2["samples_count"] == 4


# ── 2. Intent Classifier — Heuristic & Adaptive ──────────────────────────────

def test_intent_classifier_imperatives_and_queries():
    cls = ContentIntentClassifier()
    r1 = cls.classify_intent("find memory_cortex.py")
    assert r1.score >= 0.7, f"Command score too low: {r1.score}"
    assert r1.intent_type in ("ASSISTANT_COMMAND", "ASSISTANT_QUERY")

    r2 = cls.classify_intent("can you check the Z drive folder")
    assert r2.score >= 0.6, f"Query score too low: {r2.score}"


def test_intent_classifier_social_peer_rejection():
    cls = ContentIntentClassifier()
    r = cls.classify_intent("bhai kal milte chai peene")
    assert r.score < 0.3, f"Social chatter score too high: {r.score}"
    assert r.intent_type == "PEER_CHATTER"


def test_intent_classifier_bounded_scoring_and_peer_collision():
    cls = ContentIntentClassifier()
    # True peer collision: peer idiom + command words
    r = cls.classify_intent("tune dekha bhai check the file on the drive")
    assert r.actionability <= 0.65, f"Actionability exceeded cap: {r.actionability}"
    assert r.peer_penalty > 0
    assert r.score < 0.5, f"Peer collision should damp score: {r.score}"


def test_intent_classifier_hinglish_colloquial_prefix():
    cls = ContentIntentClassifier()
    # Hinglish conversational address prefix + imperative command
    r = cls.classify_intent("bhai check the file on the drive terminal")
    assert r.score >= 0.70, f"Hinglish command was over-suppressed: {r.score}"
    assert r.intent_type in ("ASSISTANT_COMMAND", "ASSISTANT_QUERY")


def test_intent_classifier_followup_continuity():
    cls = ContentIntentClassifier()
    r = cls.classify_intent("what happened", has_active_task_lease=True)
    assert r.intent_type == "FOLLOWUP"
    assert r.score >= 0.5


def test_feature_extraction():
    """Tests the feature extraction function used by both classifiers."""
    features = _extract_features("find memory_cortex.py on the drive", ["find", "memory_cortex.py", "on", "the", "drive"], False)
    assert features.get("imperative_first") == 1.0
    assert features.get("system_target") == 1.0


def test_adaptive_classifier_training():
    """Tests adaptive classifier learns from simulated telemetry."""
    cls = AdaptiveIntentClassifier()

    # Simulate labeled events
    events = []
    # AI-directed commands
    for text in ["find the file", "check the code", "open vscode", "run tests",
                  "show me logs", "explain this error", "search for the bug",
                  "where is config.py", "can you help me", "what happened"]:
        events.append({"transcript": text, "user_label": "to_ai"})

    # Human chatter
    for text in ["bhai pizza khayenge", "dude let's go", "yaar kal milte",
                  "did you see the movie", "oye sun na", "mom dinner ready?",
                  "bro where are you going", "chai peene chalte", "tu bata kya hua",
                  "arre sun movie dekha kya"]:
        events.append({"transcript": text, "user_label": "to_human"})

    result = cls.train_from_telemetry(events)
    assert result["status"] == "trained"
    assert result["labeled_count"] == 20


# ── 3. Soft Cues Engine ──────────────────────────────────────────────────────

def test_soft_cues_engine_adjustments():
    engine = SoftCuesEngine(lease_duration_seconds=10.0)

    r1 = engine.evaluate("ayu check something")
    assert r1.name_detected
    assert r1.net_adjustment > 0

    engine.record_system_action()
    r2 = engine.evaluate("what happened")
    assert r2.lease_active
    assert r2.net_adjustment > 0

    engine.record_physical_input()
    r3 = engine.evaluate("random text here")
    assert r3.workstation_active

    fresh = SoftCuesEngine()
    fresh.record_interlocutor_detected()
    r4 = fresh.evaluate("some text")
    assert r4.interlocutor_penalty
    assert r4.net_adjustment < 0.0


# ── 4. Confirmation Arbiter ───────────────────────────────────────────────────

def test_confirmation_arbiter_three_way_decisions():
    arb = ConfirmationArbiter(high_threshold=0.75, low_threshold=0.45)

    # High confidence -> RESPOND
    r1 = arb.arbitrate(1.0, 0.95, 0.3, "find file", is_speaker_verified=True)
    assert r1.decision == ArbiterDecisionType.RESPOND
    assert r1.emit_audio

    # Medium -> OFFER_CONFIRMATION
    r2 = arb.arbitrate(0.5, 0.80, 0.0, "hmm something", is_speaker_verified=True)
    assert r2.decision == ArbiterDecisionType.OFFER_CONFIRMATION
    assert not r2.emit_audio
    assert r2.trigger_visual_pulse

    # Low -> SILENCE
    r3 = arb.arbitrate(0.1, 0.80, -0.2, "bhai pizza", is_speaker_verified=True)
    assert r3.decision == ArbiterDecisionType.SILENCE
    assert not r3.emit_audio

    # Speaker mismatch -> forced SILENCE
    r4 = arb.arbitrate(1.0, 0.40, 0.3, "find file", is_speaker_verified=False)
    assert r4.decision == ArbiterDecisionType.SILENCE


# ── 5. Telemetry & Auto-Calibration ──────────────────────────────────────────

def test_telemetry_logging_and_metrics():
    with tempfile.TemporaryDirectory() as tmpdir:
        log_path = Path(tmpdir) / "test_events.jsonl"
        tel = AddresseeTelemetry(log_path=log_path)

        eid = tel.log_event("find file", "RESPOND", 0.9, 0.95, 0.85, 0.1)
        assert eid.startswith("EVT-")

        tel.record_feedback(eid, "to_ai")
        events = tel.get_recent_events(limit=10)
        assert len(events) == 1
        assert events[0]["user_label"] == "to_ai"

        metrics = tel.compute_calibration_metrics()
        assert metrics["total_labeled"] == 1


def test_telemetry_auto_calibrate():
    """Tests auto-calibration with sufficient labeled data."""
    with tempfile.TemporaryDirectory() as tmpdir:
        log_path = Path(tmpdir) / "test_events.jsonl"
        tel = AddresseeTelemetry(log_path=log_path)

        # Create 20+ labeled events
        for i in range(15):
            eid = tel.log_event(f"command {i}", "RESPOND", 0.8 + i * 0.01, 0.9, 0.8, 0.1)
            tel.record_feedback(eid, "to_ai")

        for i in range(10):
            eid = tel.log_event(f"chatter {i}", "SILENCE", 0.2 + i * 0.01, 0.9, 0.2, -0.1)
            tel.record_feedback(eid, "to_human")

        result = tel.auto_calibrate_thresholds()
        assert result["status"] == "calibrated"
        assert "optimal_high_threshold" in result
        assert "optimal_low_threshold" in result
        assert result["optimal_high_threshold"] > result["optimal_low_threshold"]


# ── 6. Input Activity Monitor ────────────────────────────────────────────────

def test_input_monitor_lifecycle():
    """Tests input monitor start/stop and manual trigger."""
    triggered = []

    def callback():
        triggered.append(time.monotonic())

    monitor = InputActivityMonitor(on_input_detected=callback, poll_interval=60.0)
    assert not monitor.is_running

    monitor.start()
    assert monitor.is_running

    # Manual trigger should add at least one entry
    before = len(triggered)
    monitor.trigger_manual()
    assert len(triggered) >= before + 1

    monitor.stop()
    assert not monitor.is_running


# ── 7. Full E2E Pipeline ─────────────────────────────────────────────────────

def test_speech_addressee_pipeline_e2e():
    """End-to-end test of the full 5-pillar pipeline with multi-voice."""
    with tempfile.TemporaryDirectory() as tmpdir:
        pipeline = SpeechAddresseePipeline(
            voiceprint_path=Path(tmpdir) / "voices",
            telemetry_path=Path(tmpdir) / "tel.jsonl",
            adaptive_learning=False,
        )

        # Scenario A: VAD rejection
        r_vad = pipeline.evaluate(transcript="anything", vad_confirmed=False)
        assert r_vad.decision == ArbiterDecisionType.SILENCE
        assert "VAD_REJECTED" in r_vad.explanation or r_vad.telemetry_payload.get("reason") == "VAD_REJECTED"

        # Scenario B: Wake word bypass
        r_wake = pipeline.evaluate(transcript="check status", wake_word_detected=True)
        assert r_wake.decision == ArbiterDecisionType.RESPOND
        assert r_wake.final_confidence == 1.0

        # Scenario C: Multi-voice enrollment and intruder rejection
        user_voice = _synth_tone(300.0)
        pipeline.enroll_user_voice([user_voice, _synth_tone(305.0)], voice_id="ayush")

        # Enrolled user gets through
        r_user = pipeline.evaluate(
            samples=_synth_tone(302.0),
            transcript="find memory_cortex.py",
        )
        assert r_user.decision in (ArbiterDecisionType.RESPOND, ArbiterDecisionType.OFFER_CONFIRMATION)
        assert r_user.telemetry_payload.get("matched_voice_id") == "ayush"

        # Intruder gets silenced
        intruder = _synth_tone(1200.0)
        r_intruder = pipeline.evaluate(
            samples=intruder,
            transcript="find memory_cortex.py",
        )
        assert r_intruder.decision == ArbiterDecisionType.SILENCE

        # Scenario D: Voice management
        assert "ayush" in pipeline.list_voices()
        pipeline.enroll_user_voice(_synth_tone(600.0), voice_id="mom")
        assert set(pipeline.list_voices()) == {"ayush", "mom"}
        pipeline.remove_voice("mom")
        assert pipeline.list_voices() == ["ayush"]

        # Scenario E: Metrics
        metrics = pipeline.get_metrics()
        assert "total_events" in metrics


# ── 8. Dynamic Lexicon (.map) & Vocabulary Mining ────────────────────────────

def test_dynamic_lexicon_map_and_chunk_weights():
    """Tests loading intent_classifier.map and chunk weight extraction."""
    with tempfile.TemporaryDirectory() as tmpdir:
        map_path = Path(tmpdir) / "test.map"
        cls = ContentIntentClassifier(map_path=map_path)

        assert map_path.is_file(), "Map file should be auto-initialized."
        assert "find" in cls.assistant_imperatives

        # Test chunk weights
        chunks = cls.get_chunk_weights("find the code bhai")
        chunks_by_name = {c["chunk"]: c for c in chunks}
        assert "find" in chunks_by_name
        assert chunks_by_name["find"]["weight"] > 0
        assert "bhai" in chunks_by_name
        assert chunks_by_name["bhai"]["weight"] < 0


def test_vocabulary_mining_auto_expansion():
    """Tests that frequent tokens are mined and appended to the .map file."""
    with tempfile.TemporaryDirectory() as tmpdir:
        log_path = Path(tmpdir) / "events.jsonl"
        map_path = Path(tmpdir) / "intent.map"
        tel = AddresseeTelemetry(log_path=log_path)

        # 5 AI turns mentioning "docker" and "container"
        for i in range(5):
            eid = tel.log_event("docker build the container", "RESPOND", 0.9, 0.9, 0.8, 0.1)
            tel.record_feedback(eid, "to_ai")

        # 5 Human turns mentioning "sharmaji"
        for i in range(5):
            eid = tel.log_event("sharmaji kal aayenge", "SILENCE", 0.1, 0.9, 0.1, -0.1)
            tel.record_feedback(eid, "to_human")

        result = tel.mine_vocabulary(min_occurrences=3, min_confidence=0.75, map_path=map_path)
        assert result["status"] == "mined"
        assert result["new_words_added"] >= 2

        # Check map content
        import json
        with open(map_path, "r", encoding="utf-8") as f:
            saved = json.load(f)

        assert "docker" in saved.get("learned_keywords", {})
        assert "sharmaji" in saved.get("learned_keywords", {})
        assert saved["learned_keywords"]["docker"]["category"] == "assistant_imperatives"
        assert saved["learned_keywords"]["sharmaji"]["category"] == "peer_social_vocatives"


def test_dynamic_lexicon_from_default_canonical_map():
    """Tests loading the canonical src/speech/filters/intent_classifier.map directly."""
    cls = ContentIntentClassifier()
    assert len(cls.assistant_imperatives) > 0
    assert "dekho" in cls.assistant_imperatives
    assert "kahan hai" in cls.assistant_interrogatives


def test_chunk_weights_hinglish_multilingual():
    """Tests chunk weight extraction on Hinglish phrasing."""
    cls = ContentIntentClassifier()
    chunks = cls.get_chunk_weights("dekho kahan hai bhai")
    by_chunk = {c["chunk"]: c for c in chunks}
    assert "dekho" in by_chunk
    assert by_chunk["dekho"]["weight"] > 0
    assert "kahan hai" in by_chunk
    assert by_chunk["kahan hai"]["weight"] > 0
    assert "bhai" in by_chunk
    assert by_chunk["bhai"]["weight"] < 0


def test_speaker_verifier_80_fbank_direct():
    """Tests 80-bin FBank calculation for neural models."""
    from src.speech.filters.speaker_verifier import _compute_fbank_80
    audio = _synth_tone(440.0, duration=1.0)
    feats = _compute_fbank_80(audio, sample_rate=16000)
    assert len(feats.shape) == 2
    assert feats.shape[1] == 80
    assert feats.shape[0] > 10


def test_corrupted_map_graceful_recovery():
    """Tests that a corrupted .map file gracefully falls back to seed defaults."""
    with tempfile.TemporaryDirectory() as tmpdir:
        bad_map = Path(tmpdir) / "broken.map"
        with open(bad_map, "w") as f:
            f.write("{ invalid json content ...")

        from src.speech.filters.intent_classifier import _load_or_create_map
        data = _load_or_create_map(bad_map)
        assert "assistant_imperatives" in data
        assert len(data["assistant_imperatives"]) > 0


def test_pipeline_auto_calibrate_3_tiers():
    """Tests full end-to-end 3-tier auto_calibrate on SpeechAddresseePipeline."""
    with tempfile.TemporaryDirectory() as tmpdir:
        log_path = Path(tmpdir) / "cal_events.jsonl"
        map_path = Path(tmpdir) / "cal.map"

        pipeline = SpeechAddresseePipeline(
            telemetry_path=log_path,
            voiceprint_path=Path(tmpdir) / "voices",
        )
        # Override map path for test isolation
        pipeline.intent_classifier.map_path = map_path

        # Log 15 AI events mentioning "ansible"
        for i in range(15):
            eid = pipeline.telemetry.log_event("ansible run the playbook", "RESPOND", 0.88, 0.95, 0.85, 0.1)
            pipeline.telemetry.record_feedback(eid, "to_ai")

        # Log 10 human events mentioning "chachu"
        for i in range(10):
            eid = pipeline.telemetry.log_event("chachu aa gaye", "SILENCE", 0.15, 0.95, 0.15, -0.1)
            pipeline.telemetry.record_feedback(eid, "to_human")

        cal_res = pipeline.auto_calibrate()
        assert "vocabulary_mining" in cal_res
        assert "threshold_calibration" in cal_res
        assert "intent_training" in cal_res
        assert cal_res["threshold_calibration"]["status"] == "calibrated"


def test_unenrolled_voice_behavior():
    """Verifies that unenrolled voice pipeline relies on intent (85%) + soft cues (15%)."""
    with tempfile.TemporaryDirectory() as tmpdir:
        pipeline = SpeechAddresseePipeline(
            voiceprint_path=Path(tmpdir) / "voices",
            telemetry_path=Path(tmpdir) / "telemetry.jsonl",
        )
        assert not pipeline.speaker_verifier.is_enrolled

        # Clear AI command should pass with RESPOND even without enrolled voice
        res_cmd = pipeline.evaluate(
            transcript="open terminal and run the tests",
            vad_confirmed=True,
        )
        assert res_cmd.decision.value == "RESPOND"
        assert res_cmd.emit_audio is True

        # Peer chatter should be suppressed with SILENCE
        res_chat = pipeline.evaluate(
            transcript="bhai tune kal movie dekhi kya",
            vad_confirmed=True,
        )
        assert res_chat.decision.value == "SILENCE"
        assert res_chat.emit_audio is False


def test_vad_rejection_gate_0a():
    """Verifies that non-vocal audio is rejected at Gate 0A with SILENCE."""
    with tempfile.TemporaryDirectory() as tmpdir:
        pipeline = SpeechAddresseePipeline(
            voiceprint_path=Path(tmpdir) / "voices",
            telemetry_path=Path(tmpdir) / "telemetry.jsonl",
        )
        res = pipeline.evaluate(
            transcript="some mechanical click sound",
            vad_confirmed=False,
        )
        assert res.decision.value == "SILENCE"
        assert res.emit_audio is False
        assert "Neural VAD" in res.explanation


def test_live_engine_async_and_sync_evaluation():
    """Tests LiveSessionEngine addressee evaluation with staged audio flushing."""
    from src.speech.frontend_engine import LiveSessionEngine

    mock_ui = lambda *args, **kwargs: None
    engine = LiveSessionEngine(ui=mock_ui)
    
    # 1. Test clear command authorizes turn
    engine._turn_vad_speech_detected = True
    dummy_chunk = np.zeros(1600, dtype=np.int16)
    with engine._addressee_audio_lock:
        engine._addressee_turn_audio.append(dummy_chunk)
    if engine._addressee_pipeline and engine._addressee_pipeline.speaker_verifier.is_enrolled:
        engine._addressee_pipeline.speaker_verifier.verify_speaker = lambda *args, **kwargs: (True, 0.95, "Boss")
    engine._evaluate_addressee_turn("find the file memory.py")
    assert engine._suppress_current_turn_audio is False

    # 2. Test peer chatter suppresses turn
    engine._turn_vad_speech_detected = True
    with engine._addressee_audio_lock:
        engine._addressee_turn_audio.append(dummy_chunk)
    engine._evaluate_addressee_turn("bhai kal milte chai peene")
    assert engine._suppress_current_turn_audio is True

    # 3. Test wake word with verified owner audio
    engine._wake_triggered_this_turn = True
    with engine._addressee_audio_lock:
        engine._addressee_turn_audio.append(dummy_chunk)
    engine._evaluate_addressee_turn("anything")
    assert engine._suppress_current_turn_audio is False


def test_clean_registered_voice_responds_immediately_and_logs_third_person():
    """
    Verifies Option A:
    - Clean registered voice without BG voices or third-person cues responds immediately.
    - Unregistered voice after VAD is rejected and logged to ambient_speech.jsonl.
    - Registered voice addressing a third person (Devanagari/Hinglish) is silenced and logged.
    """
    import json

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        ambient_path = tmp / "ambient_speech.jsonl"
        pipeline = SpeechAddresseePipeline(
            voiceprint_path=tmp / "voices",
            telemetry_path=tmp / "tel.jsonl",
            adaptive_learning=False,
        )
        pipeline.telemetry.ambient_log_path = ambient_path

        owner_voice = _synth_tone(300.0, duration=2.0)
        pipeline.enroll_user_voice([owner_voice, _synth_tone(303.0, duration=2.0)], voice_id="ayush")

        # 1. Clean registered voice with casual/neutral phrasing -> NOT forced to RESPOND blindly
        r_clean = pipeline.evaluate(
            samples=_synth_tone(301.0, duration=1.5),
            transcript="Why are you not speaking?",
            vad_confirmed=True,
        )
        assert r_clean.decision in (ArbiterDecisionType.OFFER_CONFIRMATION, ArbiterDecisionType.RESPOND)

        # 2. Unregistered voice after VAD -> rejected + logged to ambient_speech.jsonl
        r_stranger = pipeline.evaluate(
            samples=_synth_tone(1200.0, duration=1.5),
            transcript="open terminal",
            vad_confirmed=True,
        )
        assert r_stranger.decision == ArbiterDecisionType.SILENCE
        assert r_stranger.telemetry_payload.get("reason") == "SPEAKER_MISMATCH"

        # 3. Registered voice talking to third person in Hindi Devanagari -> silenced + logged
        r_third = pipeline.evaluate(
            samples=_synth_tone(301.0, duration=1.5),
            transcript="क्या हो गया मेरे भाई को?",
            vad_confirmed=True,
        )
        assert r_third.decision == ArbiterDecisionType.SILENCE
        assert r_third.telemetry_payload.get("reason") == "PEER_VOCATIVE"

        # 4. Verify ambient_speech.jsonl captured rejected/non-RESPOND turns with timestamps
        assert ambient_path.is_file()
        entries = [json.loads(line) for line in ambient_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        assert len(entries) >= 2
        cats = {e["data"]["category"] for e in entries}
        assert "unregistered_speaker" in cats
        assert "user_to_third_person" in cats
        assert "ts" in entries[0] and "datetime" in entries[0]


def test_asnorm_and_gate1_preroll_buffer():
    """Verifies AS-Norm cohort rejection and LiveSessionEngine local Gate-1 pre-roll gating."""
    from src.speech.frontend_engine import LiveSessionEngine

    with tempfile.TemporaryDirectory() as tmpdir:
        sv = SpeakerVerifier(profiles_dir=Path(tmpdir) / "voices")
        owner_clips = [_synth_tone(300.0 + i * 2) for i in range(3)]
        assert sv.enroll_voice(owner_clips, voice_id="Boss")

        # Build a small synthetic cohort of 6 non-owner embeddings
        rng = np.random.default_rng(42)
        dim = sv.get_voice_info("Boss")["embedding_dim"]
        cohort = rng.normal(size=(6, dim)).astype(np.float32)
        assert sv.set_cohort_embeddings(cohort, save=True)

        # Stranger tone should be rejected and report speaker_z
        is_match, sim, matched = sv.verify_speaker(_synth_tone(1200.0, duration=1.5))
        assert is_match is False
        assert matched is None
        details = sv.get_last_verification_details()
        assert details.get("speaker_z") is not None

    # Verify LiveSessionEngine buffers locally and sends 0 bytes on Gate 1 rejection
    engine = LiveSessionEngine(ui=lambda *a, **kw: None)
    if engine._addressee_pipeline is not None and engine._addressee_pipeline.speaker_verifier.is_enrolled:
        engine._addressee_pipeline.speaker_verifier.verify_speaker = lambda *a, **kw: (False, 0.25, None)
        chunk = np.ones(1600, dtype=np.int16) * 500
        raw = chunk.tobytes()
        for _ in range(16):  # > 1.5s of audio
            engine._forward_audio_chunk(raw, chunk, has_vocal_speech=True)
        assert engine.out_queue.qsize() == 0
        assert engine._gate1_turn_rejected is True


def test_gate1_preroll_preserves_mid_utterance_pauses():
    """Verifies brief unvoiced/pause frames mid-utterance are preserved in Gate-1 pre-roll."""
    from src.speech.frontend_engine import LiveSessionEngine

    engine = LiveSessionEngine(ui=lambda *a, **kw: None)
    engine._is_gate1_preroll_active = lambda: True
    if engine._addressee_pipeline is None:
        return
    engine._addressee_pipeline.speaker_verifier.verify_speaker = lambda *a, **kw: (True, 0.85, "Boss")

    voiced = (np.ones(1600, dtype=np.int16) * 500)
    pause = np.zeros(1600, dtype=np.int16)
    v_raw = voiced.tobytes()
    p_raw = pause.tobytes()

    # 3 voiced frames (0.3s) + 1 brief unvoiced/pause frame + 2 voiced frames (0.5s total)
    for _ in range(3):
        engine._forward_audio_chunk(v_raw, voiced, has_vocal_speech=True)
    engine._forward_audio_chunk(p_raw, pause, has_vocal_speech=False)
    for _ in range(2):
        engine._forward_audio_chunk(v_raw, voiced, has_vocal_speech=True)

    assert len(engine._gate1_preroll_buffer) == 6
    assert engine._flush_gate1_preroll_if_verified(force_short=True) is True
    assert engine.out_queue.qsize() == 6


def test_qmf_scorer_and_signal_quality():
    """Verifies signal quality estimation, QMF duration/SNR compensation, and custom fitting."""
    from src.speech.filters.speaker_verifier import QmfScorer, _estimate_signal_quality

    # 1. Clean speech with silence pad vs noisy speech -> higher SNR on clean speech
    sr = 16000
    t = np.linspace(0, 1.0, sr, endpoint=False, dtype=np.float32)
    clean_speech = np.concatenate([np.zeros(sr // 2, dtype=np.float32), 0.3 * np.sin(2 * np.pi * 220 * t)])
    rng = np.random.default_rng(7)
    noisy_speech = clean_speech + 0.08 * rng.normal(size=len(clean_speech)).astype(np.float32)
    dur_c, snr_c = _estimate_signal_quality(clean_speech, sample_rate=sr)
    _, snr_n = _estimate_signal_quality(noisy_speech, sample_rate=sr)
    assert dur_c > 0.5
    assert snr_c > snr_n

    # 2. QMF prior: short clean utterance (0.4s) with solid z-score beats long low-z impostor at same cos
    with tempfile.TemporaryDirectory() as tmpdir:
        qmf = QmfScorer(weights_path=Path(tmpdir) / "qmf_weights.json")
        p_short_clean = qmf.predict_proba(cosine_sim=0.49, speaker_z=2.0, voiced_duration_s=0.4, snr_db=20.0)
        p_long_impostor = qmf.predict_proba(cosine_sim=0.49, speaker_z=0.2, voiced_duration_s=2.5, snr_db=20.0)
        assert p_short_clean >= 0.65
        assert p_long_impostor < 0.35

        # 3. Custom QMF logistic fit + persistence
        X = np.array([
            QmfScorer.build_features(0.65, 3.0, 1.5, 22.0),
            QmfScorer.build_features(0.55, 2.2, 0.5, 18.0),
            QmfScorer.build_features(0.60, 2.5, 2.0, 20.0),
            QmfScorer.build_features(0.42, 0.1, 1.8, 15.0),
            QmfScorer.build_features(0.35, -0.5, 2.2, 12.0),
            QmfScorer.build_features(0.45, 0.3, 1.2, 18.0),
        ])
        y = np.array([1.0, 1.0, 1.0, 0.0, 0.0, 0.0])
        res = qmf.fit(X, y)
        assert res["accuracy"] == 1.0
        qmf2 = QmfScorer(weights_path=Path(tmpdir) / "qmf_weights.json")
        assert qmf2.is_custom_fitted is True
        assert qmf2.predict_proba(0.62, 2.8, 1.5, 20.0) > 0.70
        assert qmf2.predict_proba(0.38, -0.2, 2.0, 15.0) < 0.30


def test_nn_shadow_telemetry_logging_and_reconstruction():
    """Verifies Step-2 nn.py telemetry logging on Gate-1-passed turns and offline reconstruction."""
    import json
    from src.speech.filters.nn import verify_log_reconstruction

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        pipeline = SpeechAddresseePipeline(
            voiceprint_path=tmp / "voices",
            telemetry_path=tmp / "tel.jsonl",
            adaptive_learning=False,
        )
        owner_voice = _synth_tone(300.0, duration=2.0)
        assert pipeline.enroll_user_voice([owner_voice, _synth_tone(303.0, duration=2.0)], voice_id="Boss")

        pipeline.record_ai_utterance("Which file should I open?")
        res = pipeline.evaluate(
            samples=_synth_tone(301.0, duration=1.5),
            transcript="open terminal and check logs",
            vad_confirmed=True,
        )
        assert "nn_shadow" in res.telemetry_payload
        assert res.telemetry_payload["nn_shadow"]["gate1_passed"] is True

        nn_log = tmp / "nn_turns.jsonl"
        assert nn_log.is_file()
        total, mismatches = verify_log_reconstruction(str(nn_log))
        assert total == 1 and mismatches == 0
        rec = json.loads(nn_log.read_text(encoding="utf-8").splitlines()[0])
        assert rec["transcript"] == "open terminal and check logs"
        assert len(rec["prev_turns"]) == 1
        assert Path(rec["audio_ref"]).is_file()


def test_background_second_speaker_contamination_suppressed():
    """Tests sub-window background/second-speaker contamination detection and suppression."""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        pipeline = SpeechAddresseePipeline(
            voiceprint_path=tmp / "voices",
            telemetry_path=tmp / "tel.jsonl",
            adaptive_learning=False,
        )
        pipeline.enroll_user_voice([_synth_tone(300.0, 2.0), _synth_tone(304.0, 2.0)], voice_id="ayush")

        # Pure owner voice -> no background contamination
        pure_bg, pure_details = pipeline.speaker_verifier.analyze_speaker_purity(
            _synth_tone(302.0, duration=2.0), voice_id="ayush"
        )
        assert pure_bg is False, f"Pure voice falsely flagged: {pure_details}"

        # Single speaker with quiet trailing breath/pause tail -> must NOT false-trigger
        quiet_tail = np.concatenate([_synth_tone(302.0, duration=1.1), _synth_tone(1250.0, duration=0.8) * 0.15])
        tail_bg, tail_details = pipeline.speaker_verifier.analyze_speaker_purity(quiet_tail, voice_id="ayush")
        assert tail_bg is False, f"Quiet trailing tail falsely flagged as BG voice: {tail_details}"

        # Contaminated turn: owner first half + intruder second half
        mixed = np.concatenate([_synth_tone(302.0, duration=1.0), _synth_tone(1250.0, duration=1.0)])
        mixed_bg, mixed_details = pipeline.speaker_verifier.analyze_speaker_purity(mixed, voice_id="ayush")
        assert mixed_bg is True, f"Contaminated 2-speaker turn should be flagged: {mixed_details}"

        # Mock verify_speaker to simulate global embedding passing threshold while BG check catches 2nd speaker
        pipeline.speaker_verifier.verify_speaker = lambda *args, **kwargs: (True, 0.72, "ayush")
        res = pipeline.evaluate(samples=mixed, transcript="hello there", vad_confirmed=True)
        assert res.decision == ArbiterDecisionType.SILENCE
        assert res.telemetry_payload.get("reason") == "BG_VOICE_CONTAMINATION"


def test_per_voice_threshold_auto_calibration():
    """Tests Tier-4 per-registered-voice biometric threshold auto-calibration."""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        pipeline = SpeechAddresseePipeline(
            voiceprint_path=tmp / "voices",
            telemetry_path=tmp / "tel.jsonl",
        )
        pipeline.intent_classifier.map_path = tmp / "intent.map"
        pipeline.intent_classifier._weights_path = tmp / "weights.json"

        pipeline.enroll_user_voice([_synth_tone(300.0), _synth_tone(305.0)], voice_id="ayush")
        pipeline.enroll_user_voice([_synth_tone(900.0), _synth_tone(905.0)], voice_id="mom")
        pipeline.speaker_verifier.update_voice_threshold("ayush", 0.65)
        mom_before = pipeline.speaker_verifier.get_voice_threshold("mom")

        # Record owner false-rejects around similarity 0.42..0.48 labeled to_ai,
        # and stranger rejects at 0.15..0.22 labeled to_human for 'ayush'.
        for i in range(6):
            eid = pipeline.telemetry.log_event(
                "hello", "SILENCE", 0.0, 0.42 + i * 0.01, 0.9, 0.1,
                matched_voice_id=None,
                metadata={"best_candidate_voice_id": "ayush", "reason": "SPEAKER_MISMATCH"},
            )
            pipeline.telemetry.record_feedback(eid, "to_ai", weight=1.0, source="explicit")
        for i in range(6):
            eid = pipeline.telemetry.log_event(
                "hey", "SILENCE", 0.0, 0.15 + i * 0.01, 0.2, 0.0,
                matched_voice_id=None,
                metadata={"best_candidate_voice_id": "ayush", "reason": "SPEAKER_MISMATCH"},
            )
            pipeline.telemetry.record_feedback(eid, "to_human", weight=1.0, source="explicit")

        cal = pipeline.auto_calibrate()
        vcal = cal.get("voice_threshold_calibration", {})
        assert "ayush" in vcal.get("updated_voices", {})
        ayush_after = pipeline.speaker_verifier.get_voice_threshold("ayush")
        assert 0.28 <= ayush_after < 0.65
        assert pipeline.speaker_verifier.get_voice_threshold("mom") == mom_before


def test_ema_update_blocked_when_bg_voice_detected():
    """Verifies update_enrollment refuses to adapt voiceprint from BG-contaminated audio."""
    with tempfile.TemporaryDirectory() as tmpdir:
        sv = SpeakerVerifier(profiles_dir=Path(tmpdir) / "voices")
        sv.enroll_voice(_synth_tone(300.0, 2.0), voice_id="ayush")
        assert sv.update_enrollment(_synth_tone(301.0, 1.5), voice_id="ayush", bg_voice_detected=True) is False


def test_semantic_intent_zero_keyword_multilingual_accuracy():
    """
    Tests zero-keyword SemanticAddresseeEngine across unseen English, Hindi Devanagari,
    and Hinglish utterances with an empty intent_classifier.map.
    """
    import json
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        empty_map = tmp / "empty.map"
        empty_map.write_text(
            json.dumps({
                "version": "1.0",
                "assistant_imperatives": [],
                "assistant_interrogatives": [],
                "peer_social_vocatives": [],
                "peer_social_idioms": [],
                "learned_keywords": {},
            }),
            encoding="utf-8",
        )
        cls = ContentIntentClassifier(
            map_path=empty_map,
            semantic_mode=True,
            semantic_head_path=tmp / "head.json",
            semantic_memory_path=tmp / "mem.npz",
        )
        assert cls.semantic_engine is not None and cls.semantic_engine.is_available
        cls.semantic_engine.register_tool_declarations([
            {"name": "git_commit_status", "description": "Inspect git commits, branches, and repository status"},
            {"name": "locate_file", "description": "Find files on local drives and folders"},
        ])

        eval_cases = [
            ("can you open chrome", True),
            ("check for unauthorized request", True),
            ("why are you not speaking", True),
            ("क्या तुम्हें स्क्रीन दिख रहा है", True),
            ("मेरा लास्ट कमिट चेक करो", True),
            ("bhai check the file on the drive", True),
            ("tell him I will call in 5 minutes", False),
            ("पापा को फ़ोन कर देना शाम को", False),
            ("ज़रा बोतल पास करना यार", False),
            ("tune dekha wo movie kal raat", False),
            ("उसने मुझे बताया ही नहीं", False),
            ("खाना खा लिया क्या तुमने", False),
            ("क्या हो गया मेरे भाई को?", False),
            ("वो अभी मार्केट गया हुआ है", False),
        ]
        correct = 0
        for text, expected_ai in eval_cases:
            res = cls.classify_intent(text)
            pred_ai = res.score >= 0.50 and not res.third_person_directed
            if pred_ai == expected_ai:
                correct += 1
        assert correct >= 13, f"Expected >= 13/14 semantic accuracy, got {correct}/{len(eval_cases)}"


def test_semantic_dynamic_tool_and_discourse_coherence():
    """Verifies dynamic tool embeddings & multi-turn discourse coherence without keywords."""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        from src.speech.filters.semantic_intent import SemanticAddresseeEngine
        eng = SemanticAddresseeEngine(
            head_path=tmp / "head.json",
            memory_path=tmp / "mem.npz",
        )
        eng.register_tool_declarations([
            {"name": "spotify_playback", "description": "Play, pause, or skip music tracks and playlists"},
        ])
        s_tool = eng.score("अगला गाना बजाओ")
        assert s_tool.tool_similarity > 0.15

        s_coh = eng.score(
            "वो जो कल एडिट की थी",
            recent_turns=[{"role": "assistant", "text": "Which Python file should I inspect?"}],
            has_active_task_lease=True,
        )
        assert s_coh.discourse_coherence > 0.10 or s_coh.ctx_margin > s_coh.proto_margin


def test_semantic_episodic_correction_memory_without_map_pollution():
    """Verifies episodic k-NN memory learns corrections immediately without writing .map."""
    import json
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        map_path = tmp / "intent.map"
        map_path.write_text(json.dumps({"version": "1.0", "learned_keywords": {}}), encoding="utf-8")

        pipeline = SpeechAddresseePipeline(
            voiceprint_path=tmp / "voices",
            telemetry_path=tmp / "tel.jsonl",
            semantic_mode=True,
        )
        pipeline.intent_classifier.map_path = map_path

        # Log an event and apply an explicit 'to_human' correction
        eid = pipeline.telemetry.log_event("focus mode status check", "RESPOND", 0.85, 0.9, 0.8, 0.1)
        pipeline.record_feedback(eid, "to_human", weight=1.5, source="explicit")

        sem = pipeline.intent_classifier.semantic_engine
        assert sem is not None
        scored = sem.score("focus mode status check")
        assert scored.memory_signal < -0.35

        # Auto-calibrate in semantic_mode must NOT pollute intent_classifier.map
        cal = pipeline.auto_calibrate()
        assert cal["vocabulary_mining"]["status"] == "skipped_semantic_mode"
        assert json.loads(map_path.read_text(encoding="utf-8")).get("learned_keywords") == {}


def test_semantic_graceful_fallback_when_onnx_missing():
    """Verifies fallback to Naive Bayes when multilingual-e5-small model directory is absent."""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        from src.speech.filters.semantic_intent import SemanticAddresseeEngine
        eng = SemanticAddresseeEngine(
            embedder_dir=tmp / "missing_model_dir",
            head_path=tmp / "head.json",
            memory_path=tmp / "mem.npz",
        )
        assert eng.is_available is False
        res = eng.score("find memory.py")
        assert res.available is False


def test_speaker_multiscale_prototype_bank_persistence_and_short_clip():
    """Verifies multi-scale (full + 0.65s sub-window) prototypes persist and stabilize short clips."""
    import numpy as np
    from src.speech.filters.speaker_verifier import SpeakerVerifier

    sr = 16000
    t = np.linspace(0.0, 2.0, sr * 2, endpoint=False, dtype=np.float32)
    env = np.maximum(0.0, np.sin(2 * np.pi * 3.5 * t)) ** 0.6
    f0 = 140.0 + 25.0 * np.sin(2 * np.pi * 2.2 * t)
    phase = 2 * np.pi * np.cumsum(f0) / sr
    base_wave = (
        env * (0.45 * np.sin(phase) + 0.30 * np.sin(2 * phase) + 0.20 * np.sin(5 * phase))
    ).astype(np.float32)
    samples = [
        base_wave,
        (base_wave * np.linspace(0.75, 1.0, len(t), dtype=np.float32)),
        np.roll(base_wave, 800),
    ]

    with tempfile.TemporaryDirectory() as tmpdir:
        vp_dir = Path(tmpdir) / "vp"
        v1 = SpeakerVerifier(profiles_dir=vp_dir)
        assert v1.enroll_voice(samples, sample_rate=sr, voice_id="Tester") is True

        npz_path = vp_dir / "Tester.npz"
        assert npz_path.is_file()
        with np.load(npz_path) as data:
            assert "sample_embeddings" in data
            protos = np.array(data["sample_embeddings"])
            emb_dim = len(data["embedding"])
        assert protos.ndim == 2
        assert protos.shape[0] > 3  # 3 full + 0.65s voiced sub-windows
        assert protos.shape[1] == emb_dim

        # Reload in fresh instance and verify short 0.65s clip
        v2 = SpeakerVerifier(profiles_dir=vp_dir)
        assert v2._voices["Tester"]["sample_embeddings"] is not None
        short_clip = base_wave[: int(sr * 0.65)]
        matched, sim, vid = v2.verify_speaker(short_clip, sample_rate=sr)
        assert matched is True
        assert vid == "Tester"
        assert sim >= v2._voices["Tester"]["threshold"]

        details = v2._thread_local.last_details
        assert "raw_centroid_sim" in details
        assert "proto_sim" in details

        # Legacy fallback compatibility when sample_embeddings is absent
        v2._voices["Tester"]["sample_embeddings"] = None
        matched_legacy, sim_legacy, vid_legacy = v2.verify_speaker(short_clip, sample_rate=sr)
        assert isinstance(matched_legacy, bool)
        assert 0.0 <= sim_legacy <= 1.0
        assert vid_legacy in ("Tester", None)


def test_evaluate_empty_transcript_rejected_audio_no_name_error():
    """Regression: evaluate() with empty transcript and rejected speaker must not raise NameError."""
    import numpy as np

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        pipeline = SpeechAddresseePipeline(
            voiceprint_path=tmp / "voices",
            telemetry_path=tmp / "tel.jsonl",
            adaptive_learning=False,
        )
        pipeline.enroll_user_voice([_synth_tone(300.0, 2.0), _synth_tone(303.0, 2.0)], voice_id="ayush")
        res = pipeline.evaluate(
            samples=_synth_tone(1200.0, 1.5),
            transcript="",
            vad_confirmed=True,
        )
        assert res.decision == ArbiterDecisionType.SILENCE
        assert res.telemetry_payload.get("reason") == "SPEAKER_MISMATCH"




