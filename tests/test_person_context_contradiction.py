from __future__ import annotations

import time
import numpy as np

from brain.cognitive.memory.person_context import PersonContextTracker
from brain.cognitive.memory.schema import init_database


class _StubEmbedder:
    def embed(self, text: str, mode: str = "query"):
        t = text.lower()
        # Same topic ("pay" / "5000" / "money") maps to close vectors; unrelated maps orthogonal
        if any(k in t for k in ("pay", "5000", "money", "bhej", "paise")):
            return np.array([1.0, 0.1, 0.0, 0.0], dtype=np.float32)
        if "weather" in t or "lunch" in t:
            return np.array([0.0, 0.0, 1.0, 0.0], dtype=np.float32)
        return np.array([0.0, 1.0, 0.0, 0.0], dtype=np.float32)


class _StubNLI:
    def score_contradiction(self, premise: str, hypotheses):
        out = []
        for h in hypotheses:
            if "never" in h.lower() or "nahi" in h.lower():
                out.append(0.92)
            else:
                out.append(0.05)
        return out


def test_cross_platform_person_contradiction_detected():
    conn = init_database(":memory:")
    tracker = PersonContextTracker(
        conn,
        embedder=_StubEmbedder(),
        nli_classifier=_StubNLI(),
        contradiction_threshold=0.55,
        sim_threshold=0.68,
        tau_mem_days=14.0,
    )
    now = time.time()
    five_days_ago = now - 5 * 86400.0

    # 1. Rahul makes a promise on WhatsApp 5 days ago
    pid, _ = tracker.resolve_person_id("whatsapp", "rahul_wa", "Rahul")
    tracker.link_alias(pid, "instagram", "@rahul_ig")

    anoms1 = tracker.observe_message(
        platform="whatsapp",
        sender_id="rahul_wa",
        sender_name="Rahul",
        text="I will pay you 5000 on Friday for sure",
        direction="incoming",
        ts=five_days_ago,
    )
    assert anoms1 == []

    # 2. Noise message is ignored
    anoms_noise = tracker.observe_message(
        platform="instagram",
        sender_id="@rahul_ig",
        sender_name="Rahul",
        text="ok",
        direction="incoming",
        ts=now - 10.0,
    )
    assert anoms_noise == []

    # 3. Rahul denies it today on Instagram -> caught via unified person_id + NLI
    anoms2 = tracker.observe_message(
        platform="instagram",
        sender_id="@rahul_ig",
        sender_name="Rahul",
        text="I never said I would pay you 5000",
        direction="incoming",
        ts=now,
    )
    assert len(anoms2) == 1
    assert anoms2[0].anomaly_type == "PERSON_CONTRADICTION"
    assert anoms2[0].person_id == pid
    assert anoms2[0].past_platform == "whatsapp"
    assert "Rahul" in anoms2[0].format_summary()


def test_unresolved_deflection_detected():
    conn = init_database(":memory:")
    tracker = PersonContextTracker(
        conn,
        embedder=_StubEmbedder(),
        nli_classifier=_StubNLI(),
    )
    anoms = tracker.observe_message(
        platform="whatsapp",
        sender_id="rahul_wa",
        sender_name="Rahul",
        text="Anyway the weather is really nice for lunch today.",
        direction="incoming",
        open_question_text="Are you sending the 5000 payment today?",
    )
    assert any(a.anomaly_type == "UNRESOLVED_DEFLECTION" for a in anoms)


def test_bare_handles_and_attachment_names_never_contradict():
    conn = init_database(":memory:")
    tracker = PersonContextTracker(
        conn,
        embedder=type("_AlwaysClose", (), {"embed": lambda self, text, mode="query": np.array([1.0, 0.0], dtype=np.float32)})(),
        nli_classifier=type("_AlwaysContra", (), {"score_contradiction": lambda self, p, hs: [0.95 for _ in hs]})(),
        contradiction_threshold=0.50,
    )
    now = time.time()
    assert tracker.observe_message(platform="bridge", sender_id="suman", sender_name="suman", text="sumann05__", direction="incoming", ts=now - 3600) == []
    assert tracker.observe_message(platform="bridge", sender_id="suman", sender_name="suman", text="𝑨𝒏𝒔𝒉 𝑪𝒉𝒂𝒖𝒉𝒂𝒏", direction="incoming", ts=now) == []
    assert tracker.observe_message(platform="bridge", sender_id="thread9", sender_name="thread9", text="thread_9", direction="incoming", ts=now) == []
