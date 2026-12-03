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
    det = InformativeMessageDetector(embedder=fake_emb, use_default_llm=False)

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

