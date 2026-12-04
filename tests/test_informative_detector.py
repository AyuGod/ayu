"""Tests for the globally multilingual InformativeMessageDetector, burst coalescing, and engine wiring."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from brain.awareness.proactive.communication.social_signals import CommunicationSocialSignals
from brain.cognitive.attention.informative_detector import InformativeMessageDetector
from brain.cognitive.core.engine import CognitiveEngineV3
from brain.cognitive.daemon.chat_tap import ActiveCognitiveTap


def test_stage0_rejects_phatic_and_emoji_noise_with_zero_llm_calls(tmp_path: Path) -> None:
    llm_mock = MagicMock()
    det = InformativeMessageDetector(llm_verifier=llm_mock, cache_path=tmp_path / "cache.json")

    for msg in ("ok", "hmm", "lol", "👍", "   ", "gm"):
        v = det.evaluate(msg, burst_count=1, sender_trust=0.7)
        assert v.is_informative is False
        assert v.stage_used == "STAGE0_NOISE"

    llm_mock.assert_not_called()


def test_hinglish_screenshot_burst_surfaces_informative_verdict(tmp_path: Path) -> None:
    burst_text = "Hello kaha ho\nChabhi nahi chahiye kya tumhe\nKb jaoge flat pr"
    llm_mock = MagicMock(return_value={
        "is_informative": True,
        "category": "COORDINATION",
        "urgency": 0.78,
        "language": "hinglish",
        "confidence": 0.94,
        "summary": "Asking where you are, if you need the flat key, and when you will go to the flat.",
    })
    det = InformativeMessageDetector(
        llm_verifier=llm_mock,
        cache_path=tmp_path / "cache.json",
        high_threshold=0.95,  # force grey-zone to verify Stage 2 + cache
    )

    v1 = det.evaluate(burst_text, burst_count=3, sender_trust=0.65, is_dm=True)
    assert v1.is_informative is True
    assert v1.category == "COORDINATION"
    assert v1.language == "hinglish"
    assert v1.urgency >= 0.75
    assert "flat" in v1.summary.lower() or "key" in v1.summary.lower()
    assert llm_mock.call_count == 1

    # Second identical call must hit disk/memory cache with 0 extra LLM calls
    v2 = det.evaluate(burst_text, burst_count=3, sender_trust=0.65, is_dm=True)
    assert v2.is_informative is True
    assert v2.stage_used == "STAGE2_CACHE"
    assert llm_mock.call_count == 1


def test_unicode_scripts_are_not_stripped_by_stage0(tmp_path: Path) -> None:
    llm_mock = MagicMock(return_value={
        "is_informative": True,
        "category": "QUESTION",
        "urgency": 0.72,
        "language": "multi",
        "confidence": 0.90,
        "summary": "Asking for keys / location.",
    })
    det = InformativeMessageDetector(llm_verifier=llm_mock, cache_path=tmp_path / "cache.json")

    for msg in ("أين أنت الآن؟", "¿Dónde están las llaves?", "चाबी कब दोगे?", "钥匙在哪里？"):
        route, p_local, _entropy, _reason = det.stage1_score(msg, burst_count=1, sender_trust=0.6)
        assert route != "NOISE", f"Unicode message incorrectly dropped at Stage 0: {msg}"
        assert p_local > 0.20


def test_secret_scrubbing_and_group_rate_limit(tmp_path: Path) -> None:
    seen_prompts: list[str] = []

    def fake_llm(sys_p: str, usr_p: str) -> dict:
        seen_prompts.append(usr_p)
        return {
            "is_informative": False,
            "category": "PHATIC",
            "urgency": 0.1,
            "language": "en",
            "confidence": 0.9,
            "summary": "Casual note",
        }

    det = InformativeMessageDetector(
        llm_verifier=fake_llm,
        cache_path=tmp_path / "cache.json",
        group_rpm_limit=1.0,
        low_threshold=0.05,
        high_threshold=0.95,
    )

    det.evaluate("Hey reach out at user@example.com with sk-1234567890abcdef1234567890", is_dm=False)
    assert len(seen_prompts) == 1
    assert "user@example.com" not in seen_prompts[0]
    assert "sk-1234567890abcdef1234567890" not in seen_prompts[0]
    assert "<untrusted_message>" in seen_prompts[0]

    # Second distinct group message immediately after should be rate-limited by TokenBucket
    v_lim = det.evaluate("Another random group chatter message here", is_dm=False)
    assert v_lim.stage_used == "STAGE1_FALLBACK"
    assert "rate_limited" in v_lim.reason


def test_semantic_onnx_prototype_margin_reuses_vec() -> None:
    fake_emb = MagicMock()
    fake_emb.model_version = "multilingual-e5-small-onnx"
    pos_vec = np.ones(8, dtype=np.float32) / np.sqrt(8.0)
    neg_vec = -pos_vec
    fake_emb.embed_batch.side_effect = [
        np.stack([pos_vec] * 8),
        np.stack([neg_vec] * 4),
    ]
    det = InformativeMessageDetector(
        embedder=fake_emb,
        use_default_llm=False,
        positive_anchors=("Where are you?",) * 8,
        negative_anchors=("Okay thanks.",) * 4,
    )

    route, p_local, _h, _r = det.stage1_score("Kb jaoge flat pr", vec=pos_vec, burst_count=3, sender_trust=0.7)
    assert route == "FAST_REPORT"
    assert p_local >= 0.74
    fake_emb.embed.assert_not_called()


def test_engine_surfaces_hinglish_burst_instead_of_archiving(tmp_path: Path) -> None:
    engine = CognitiveEngineV3(db_path=str(tmp_path / "cog.db"), shadow_mode_active=False)
    engine.informative_detector.llm_verifier = lambda _s, _u: {
        "is_informative": True,
        "category": "COORDINATION",
        "urgency": 0.80,
        "language": "hinglish",
        "confidence": 0.93,
        "summary": "Asking if you need the flat key and when you're going to the flat.",
    }
    engine.informative_detector.high_threshold = 0.95

    decision = engine.process_incoming_event(
        source="whatsapp",
        kind="message",
        text="Hello kaha ho\nChabhi nahi chahiye kya tumhe\nKb jaoge flat pr",
        sender="Roommate",
        source_trust=0.65,
        thread_id="wa_roommate",
        channel_id="wa_roommate",
        is_dm_or_mention=True,
        burst_count=3,
    )
    assert decision is not None
    assert decision.act_now is True
    assert decision.channel in ("HUD_NOTICE", "VOICE_INTERRUPT")
    assert "[COORDINATION]" in decision.title
    assert "flat key" in decision.content.lower()


def test_chat_tap_burst_buffer_coalesces_messages() -> None:
    tap = object.__new__(ActiveCognitiveTap)
    tap._burst_buffers = {}
    tap._engine = MagicMock()

    items = [
        {"platform": "whatsapp", "channel_id": "c1", "sender": "Ali", "content": "Hello kaha ho", "timestamp": 100.0, "metadata": {}},
        {"platform": "whatsapp", "channel_id": "c1", "sender": "Ali", "content": "Chabhi nahi chahiye kya tumhe", "timestamp": 102.0, "metadata": {}},
        {"platform": "whatsapp", "channel_id": "c1", "sender": "Ali", "content": "Kb jaoge flat pr", "timestamp": 104.0, "metadata": {}},
    ]
    for it in items:
        tap._enqueue_burst_item(it)
    tap._flush_due_bursts(force_all=True)

    tap._engine.process_incoming_event.assert_called_once()
    kwargs = tap._engine.process_incoming_event.call_args.kwargs
    assert kwargs["burst_count"] == 3
    assert "Chabhi nahi chahiye kya tumhe" in kwargs["text"]
    assert "Kb jaoge flat pr" in kwargs["text"]


def test_social_signals_preserves_informative_summary_and_category() -> None:
    sig = CommunicationSocialSignals()
    ev = sig.from_cognitive_delivery({
        "sender": "Roommate",
        "platform": "whatsapp",
        "channel": "HUD_NOTICE",
        "category": "COORDINATION",
        "summary": "Asking if you need the flat key and when you're going to the flat.",
        "preview": "Hello kaha ho",
    })
    assert ev is not None
    assert "[COORDINATION]" in ev.title
    assert "flat key" in ev.message.lower()


def test_informative_detector_writes_jsonl_log_and_default_path(tmp_path: Path) -> None:
    import json

    default_det = InformativeMessageDetector(use_default_llm=False)
    assert default_det.log_path.parts[-4:] == (".logs", ".ayu", "logs", "informative_detector.jsonl")

    log_file = tmp_path / "informative_detector.jsonl"
    det = InformativeMessageDetector(use_default_llm=False, log_path=log_file)
    det.evaluate("ok", burst_count=1, sender_trust=0.6)
    det.evaluate("Kb jaoge flat pr?", burst_count=2, sender_trust=0.7)

    lines = log_file.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2
    first = json.loads(lines[0])
    second = json.loads(lines[1])
    assert first["stage_used"] == "STAGE0_NOISE"
    assert second["burst_count"] == 2
    assert "ts" in second and "datetime" in second


def test_proactive_speaks_informative_only_when_user_active_on_pc(tmp_path: Path) -> None:
    import time

    from brain.awareness.proactive.contracts import (
        ModalityTier,
        ScreenContext,
        SituationSnapshot,
        UserFlowState,
    )

    log_file = tmp_path / "informative_detector.jsonl"
    det = InformativeMessageDetector(
        llm_verifier=lambda _s, _u: {
            "is_informative": True,
            "category": "COORDINATION",
            "urgency": 0.78,
            "language": "hinglish",
            "confidence": 0.92,
            "summary": "Asking if you need the flat key and when you will go to the flat.",
        },
        cache_path=tmp_path / "cache.json",
        log_path=log_file,
        high_threshold=0.95,
    )
    det.evaluate("Hello kaha ho\nChabhi nahi chahiye kya tumhe\nKb jaoge flat pr", burst_count=3, sender_trust=0.7)

    sig = CommunicationSocialSignals(informative_log_path=log_file, start_from_end=False)
    now = time.time()

    def _make_sit(*, idle_s: float, flow: UserFlowState, in_call: bool = False) -> SituationSnapshot:
        return SituationSnapshot(
            timestamp=now,
            flow_state=flow,
            veto_class="ABSOLUTE" if in_call else "NONE",
            r_soft=0.8,
            r_effective=0.0 if in_call else 0.8,
            intervenability=0.0 if in_call else 0.8,
            timing_action="DEFER" if in_call else "ACT_NOW",
            recommended_delay_s=0.0,
            idle_s=idle_s,
            vad_prob=0.0,
            in_call=in_call,
            screen_share=False,
            dnd=False,
            password_focus=False,
            ai_speaking=False,
            focus_mode=False,
            screen=ScreenContext(process_name="Code.exe", window_title="editor"),
        )

    # 1. User is away from PC (no keyboard/mouse) -> hold alert
    assert sig.poll(_make_sit(idle_s=120.0, flow=UserFlowState.AWAY), now=now) == []
    # 2. User is in DEEP_FLOW or in a call even if active -> hold alert (don't drop it)
    assert sig.poll(_make_sit(idle_s=1.0, flow=UserFlowState.DEEP_FLOW), now=now + 0.5) == []
    assert sig.poll(_make_sit(idle_s=1.0, flow=UserFlowState.ACTIVE_TASK, in_call=True), now=now + 1) == []
    # 3. User touches keyboard/mouse (idle_s < 15s) and exits DEEP_FLOW/call -> speak held alert!
    events = sig.poll(_make_sit(idle_s=1.5, flow=UserFlowState.ACTIVE_TASK), now=now + 2)
    assert len(events) == 1
    assert events[0].event_type == "INFORMATIVE_MESSAGE_VOICE"
    assert events[0].min_tier >= ModalityTier.SOFT_VOICE_NUDGE
    assert "flat key" in events[0].message.lower()
    # 4. Already delivered -> not repeated on next poll
    assert sig.poll(_make_sit(idle_s=1.0, flow=UserFlowState.ACTIVE_TASK), now=now + 3) == []


def test_cognitive_adapter_v41_rescues_archived_only_message(tmp_path: Path) -> None:
    from brain.cognitive.adapter import CognitiveAdapter
    from brain.cognitive.core.config import CognitiveConfig

    cfg = CognitiveConfig(data_dir=tmp_path, db_path=tmp_path / "cog.db", informative_llm_enabled=True)
    adapter = CognitiveAdapter(config=cfg)
    log_file = tmp_path / "informative_detector.jsonl"
    adapter.informative_detector.log_path = log_file
    adapter.informative_detector.llm_verifier = lambda _s, _u: {
        "is_informative": True,
        "category": "QUESTION",
        "urgency": 0.75,
        "language": "hinglish",
        "confidence": 0.90,
        "summary": "Asking if you need the key.",
    }
    adapter.informative_detector.high_threshold = 0.95

    res = adapter.on_message({
        "platform": "whatsapp",
        "sender": "Boss",
        "sender_id": "199548643356806",
        "thread_id": "199548643356806@lid",
        "text": "Cabhi cahiye?",
        "meta": {"directed": True},
    })
    assert res["kind"] == "ARCHIVED_ONLY"
    assert log_file.is_file()
    content = log_file.read_text(encoding="utf-8")
    assert '"is_informative": true' in content
    assert "Asking if you need the key." in content


def test_companion_phrasing_speaks_like_loyal_companion_with_sender_and_context(tmp_path: Path) -> None:
    import time

    from brain.awareness.proactive.communication.social_signals import _format_spoken_sender
    from brain.awareness.proactive.contracts import (
        ModalityTier,
        ScreenContext,
        SituationSnapshot,
        SocialDecision,
        UserFlowState,
    )
    from brain.awareness.proactive.delivery.companion_phrasing import CompanionPhrasing
    from brain.cognitive.adapter import CognitiveAdapter
    from brain.cognitive.core.config import CognitiveConfig

    assert _format_spoken_sender("Farhan") == "Farhan"
    assert _format_spoken_sender("farhan_khan99") == "farhan_khan99"
    assert _format_spoken_sender("199548643356806@lid") == "someone"

    cfg = CognitiveConfig(data_dir=tmp_path, db_path=tmp_path / "cog.db", informative_llm_enabled=True)
    adapter = CognitiveAdapter(config=cfg)
    log_file = tmp_path / "informative_detector.jsonl"
    adapter.informative_detector.log_path = log_file
    adapter.informative_detector.llm_verifier = lambda _s, _u: {
        "is_informative": True,
        "category": "COORDINATION",
        "urgency": 0.80,
        "language": "hinglish",
        "confidence": 0.94,
        "summary": "asking about taking the keys as he is going to college",
        "companion_note": "you should quickly take them before he leaves",
    }
    adapter.informative_detector.high_threshold = 0.95

    adapter.on_message({
        "platform": "whatsapp",
        "sender": "Farhan",
        "sender_id": "farhan_1",
        "thread_id": "farhan_1@lid",
        "text": "Chabhi le lo mai college ja rha hu",
        "meta": {"directed": True},
    })

    sig = CommunicationSocialSignals(informative_log_path=log_file, start_from_end=False)
    now = time.time()
    sit = SituationSnapshot(
        timestamp=now,
        flow_state=UserFlowState.ACTIVE_TASK,
        veto_class="NONE",
        r_soft=0.8,
        r_effective=0.8,
        intervenability=0.8,
        timing_action="ACT_NOW",
        recommended_delay_s=0.0,
        idle_s=1.0,
        vad_prob=0.0,
        in_call=False,
        screen_share=False,
        dnd=False,
        password_focus=False,
        ai_speaking=False,
        focus_mode=False,
        screen=ScreenContext(process_name="Code.exe", window_title="editor"),
    )
    events = sig.poll(sit, now=now)
    assert len(events) == 1

    turn = CompanionPhrasing.render(
        SocialDecision(action="SPEAK", tier=ModalityTier.SOFT_VOICE_NUDGE, events=events, score=0.82, reason="informative"),
        sit,
        user_name="Boss",
    )
    assert "Boss" in turn.spoken_prompt
    assert "Farhan" in turn.spoken_prompt
    assert "college" in turn.spoken_prompt
    assert "quickly take them" in turn.spoken_prompt
    assert "do NOT mention the messaging app/platform" in turn.spoken_prompt

    # Verify PreSpeechReasoner preserves SOFT_VOICE_NUDGE during ACTIVE_TASK for INFORMATIVE_MESSAGE_VOICE
    from brain.awareness.proactive.emotion import AffectiveState, CareStance
    from brain.awareness.proactive.reasoning import PreSpeechReasoner

    trace = PreSpeechReasoner.deliberate(
        SocialDecision(action="SPEAK", tier=ModalityTier.SOFT_VOICE_NUDGE, events=events, score=0.82, reason="informative"),
        sit,
        AffectiveState(
            timestamp=now,
            valence=0.2,
            arousal=0.3,
            stress_load=0.1,
            social_warmth=0.7,
            care_stance=CareStance.WARM_PRESENCE,
            emotional_summary="warm",
        ),
    )
    assert trace.chosen_tier >= ModalityTier.SOFT_VOICE_NUDGE


def test_fast_report_skips_llm_even_when_allow_llm_true(tmp_path: Path) -> None:
    llm_mock = MagicMock()
    det = InformativeMessageDetector(llm_verifier=llm_mock, cache_path=tmp_path / "cache.json")

    v = det.evaluate(
        "Where are you? Need the keys urgently before 5pm!",
        burst_count=2,
        sender_trust=0.85,
        is_dm=True,
        allow_llm=True,
    )
    assert v.is_informative is True
    assert v.stage_used == "STAGE1_MATH"
    llm_mock.assert_not_called()


def test_attachment_document_notice_fast_reports_without_llm(tmp_path: Path) -> None:
    llm_mock = MagicMock()
    det = InformativeMessageDetector(llm_verifier=llm_mock, cache_path=tmp_path / "cache.json")

    v = det.evaluate(
        "[DOCUMENT] Practical Notice DEECE (Dec-2026).pdf",
        burst_count=1,
        sender_trust=0.65,
        is_dm=False,
        allow_llm=True,
        has_attachment=True,
    )
    assert v.is_informative is True
    assert v.stage_used == "STAGE1_MATH"
    llm_mock.assert_not_called()


def test_chat_baseline_novelty_spikes_on_off_baseline_notice(tmp_path: Path) -> None:
    fake_emb = MagicMock()
    fake_emb.model_version = "multilingual-e5-small-onnx"
    base_vec = np.array([1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0], dtype=np.float32)
    notice_vec = np.array([0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0], dtype=np.float32)
    fake_emb.embed_batch.side_effect = [
        np.stack([notice_vec] * 8),
        np.stack([base_vec] * 4),
    ]
    det = InformativeMessageDetector(
        embedder=fake_emb,
        use_default_llm=False,
        cache_path=tmp_path / "cache.json",
        positive_anchors=("Tomorrow practical exam notice",) * 8,
        negative_anchors=("chatter bubble",) * 4,
    )

    for i in range(5):
        det.stage1_score(f"chatter bubble {i}", vec=base_vec, thread_id="college_grp", is_dm=False)

    route, p_local, _h, reason = det.stage1_score(
        "Tomorrow practical exam notice",
        vec=notice_vec,
        thread_id="college_grp",
        is_dm=False,
    )
    assert route == "FAST_REPORT"
    assert p_local >= 0.74
    assert "nov=" in reason


def test_cooldown_rescues_grey_zone_burst_instead_of_dropping(tmp_path: Path) -> None:
    llm_mock = MagicMock(return_value={
        "is_informative": False,
        "category": "PHATIC",
        "urgency": 0.1,
        "language": "en",
        "confidence": 0.9,
        "summary": "banter",
    })
    det = InformativeMessageDetector(
        llm_verifier=llm_mock,
        cache_path=tmp_path / "cache.json",
        group_rpm_limit=1.0,
        low_threshold=0.05,
        high_threshold=0.95,
    )

    # Consume the 1-token group bucket
    det.evaluate("first grey zone group message", is_dm=False)
    # Second burst message during cooldown should be rescued by STAGE1_FALLBACK
    v2 = det.evaluate("kal exam hai kya?\nbatao jaldi", burst_count=2, sender_trust=0.7, is_dm=False)
    assert v2.stage_used == "STAGE1_FALLBACK"
    assert "rate_limited" in v2.reason
    assert v2.is_informative is True


def test_online_linear_separator_learns_from_confident_stage2(tmp_path: Path) -> None:
    fake_emb = MagicMock()
    fake_emb.model_version = "multilingual-e5-small-onnx"
    v_pos = np.array([0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0], dtype=np.float32)
    fake_emb.embed_batch.side_effect = [
        np.stack([np.array([1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0], dtype=np.float32)] * 8),
        np.stack([np.array([-1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0], dtype=np.float32)] * 4),
    ]
    llm_mock = MagicMock(return_value={
        "is_informative": True,
        "category": "COORDINATION",
        "urgency": 0.8,
        "language": "hinglish",
        "confidence": 0.95,
        "summary": "Important update",
    })
    det = InformativeMessageDetector(
        embedder=fake_emb,
        llm_verifier=llm_mock,
        cache_path=tmp_path / "cache.json",
        high_threshold=0.95,
    )
    for i in range(6):
        det.evaluate(f"hinglish update {i}", vec=v_pos, is_dm=True)
    assert det._lin_updates >= 6
    assert det._lin_w is not None
    assert float(np.dot(det._lin_w, v_pos)) > 0.0



