"""
Unit tests for A.Y.U.'s 3-way simultaneous screen awareness verification ladder:
  - Gate #3: privacy_gate (password, incognito, banking, DMs, post-extraction leaks)
  - Reader #2: pywinauto/UIA + lightweight app hints
  - Reader #1: diff-gated LocalOcrReader (cooldown + backend detection)
  - Cross-check merger & ActivityTimeline
  - End-to-end SituationEngine -> CuriositySignalProducer wiring
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
for p in (str(ROOT), str(SRC)):
    if p not in sys.path:
        sys.path.insert(0, p)

from brain.awareness.proactive.contracts import (
    ScreenContext,
    SituationSnapshot,
    UserFlowState,
)
from brain.awareness.proactive.memory.curiosity_signals import CuriositySignalProducer
from brain.awareness.proactive.situation import SituationEngine
from brain.cognitive.sensory.activity_timeline import ActivityTimeline
from brain.cognitive.sensory.local_ocr import LocalOcrReader, ocr_backend_name
from brain.cognitive.sensory.privacy_gate import (
    check_extracted_text_privacy,
    evaluate_privacy_gate,
)
from brain.cognitive.sensory.screen_glimpse import ScreenGlimpseReader, extract_app_hint


def test_privacy_gate_blocks_sensitive_windows_and_leaks():
    assert evaluate_privacy_gate(process_name="code.exe", window_title="main.py").blocked is False
    assert evaluate_privacy_gate(process_name="code.exe", is_sensitive=True).blocked is True
    assert evaluate_privacy_gate(process_name="chrome.exe", window_title="New Tab - InPrivate").blocked is True
    assert evaluate_privacy_gate(process_name="chrome.exe", window_title="My Bank - Online Banking").blocked is True
    assert evaluate_privacy_gate(process_name="WhatsApp.exe", window_title="Mom").blocked is True
    assert evaluate_privacy_gate(process_name="chrome.exe", category="SENSITIVE").blocked is True

    assert check_extracted_text_privacy("TimeoutError: socket hung up").blocked is False
    assert check_extracted_text_privacy("Your one-time password is 482910").blocked is True


def test_ocr_backend_installed_and_cooldown_enforced():
    # Both rapidocr-onnxruntime and winrt-Windows.Media.Ocr are installed in .venv
    assert ocr_backend_name() in ("rapidocr", "winrt", "pytesseract")

    calls = 0

    def _fake_backend(hwnd: int) -> str:
        nonlocal calls
        calls += 1
        return "TimeoutError connection reset"

    reader = LocalOcrReader(cooldown_s=60.0, backend_fn=_fake_backend)
    out1 = reader.extract(hwnd=123, now=1000.0)
    out2 = reader.extract(hwnd=123, now=1010.0)
    out3 = reader.extract(hwnd=123, now=1061.0)
    assert out1 == "TimeoutError connection reset"
    assert out2 == ""
    assert out3 == "TimeoutError connection reset"
    assert calls == 2


def test_three_way_ladder_agreement_disagreement_and_veto():
    # 1. Privacy gate blocks BEFORE calling UIA or OCR
    uia_called = False
    ocr_called = False

    def _uia(proc: str) -> str:
        nonlocal uia_called
        uia_called = True
        return "should not run"

    def _ocr(hwnd: int) -> str:
        nonlocal ocr_called
        ocr_called = True
        return "should not run"

    gated = ScreenGlimpseReader(reader_fn=_uia, ocr_fn=_ocr, cooldown_s=0.0)
    res_priv = gated.maybe_glimpse(
        process_name="chrome.exe",
        window_title="Secret - Incognito",
        is_sensitive=False,
        dwell_s=120.0,
        frustration_score=0.2,
        visual_changed=True,
        now=100.0,
    )
    assert res_priv is None
    assert uia_called is False
    assert ocr_called is False

    # 2. Agreement boosts confidence to 0.90 ("merged" / "specific")
    agree = ScreenGlimpseReader(
        reader_fn=lambda p: "Antigravity chat screen awareness ladder",
        ocr_fn=lambda h: "screen awareness ladder TimeoutError retry",
        cooldown_s=0.0,
    )
    res_agree = agree.maybe_glimpse(
        process_name="antigravity.exe",
        window_title="Chat - Antigravity",
        is_sensitive=False,
        dwell_s=90.0,
        frustration_score=0.2,
        visual_changed=True,
        now=200.0,
    )
    assert res_agree is not None
    assert res_agree.source == "merged"
    assert res_agree.confidence == 0.90
    assert res_agree.speech_tier == "specific"
    assert res_agree.app_hint == "ide:chat"

    # 3. Disagreement trusts structured UIA at soft confidence (0.60)
    disagree = ScreenGlimpseReader(
        reader_fn=lambda p: "ollama.py editor buffer",
        ocr_fn=lambda h: "completely unrelated footer pixels",
        cooldown_s=0.0,
    )
    res_dis = disagree.maybe_glimpse(
        process_name="code.exe",
        window_title="ollama.py - VS Code",
        is_sensitive=False,
        dwell_s=90.0,
        frustration_score=0.2,
        visual_changed=True,
        now=300.0,
    )
    assert res_dis is not None
    assert res_dis.source == "uia"
    assert res_dis.confidence == 0.60
    assert res_dis.speech_tier == "soft"

    # 4. OCR-only fallback when UIA returns empty
    ocr_only = ScreenGlimpseReader(
        reader_fn=lambda p: "",
        ocr_fn=lambda h: "ConnectionRefusedError while calling local endpoint",
        cooldown_s=0.0,
    )
    res_ocr = ocr_only.maybe_glimpse(
        process_name="terminal.exe",
        window_title="Terminal",
        is_sensitive=False,
        dwell_s=90.0,
        frustration_score=0.2,
        visual_changed=True,
        now=400.0,
    )
    assert res_ocr is not None
    assert res_ocr.source == "ocr"
    assert res_ocr.confidence == 0.70
    assert res_ocr.speech_tier == "soft"
    assert "ConnectionRefusedError" in res_ocr.error_signature

    # 5. Post-OCR sensitive leak redacts result completely
    leak = ScreenGlimpseReader(
        reader_fn=lambda p: "",
        ocr_fn=lambda h: "Enter your verification code 991234",
        cooldown_s=0.0,
    )
    assert (
        leak.maybe_glimpse(
            process_name="chrome.exe",
            window_title="Account",
            is_sensitive=False,
            dwell_s=90.0,
            frustration_score=0.2,
            visual_changed=True,
            now=500.0,
        )
        is None
    )


def test_extract_app_hint():
    assert extract_app_hint("Antigravity.exe", "Chat - Antigravity", "") == "ide:chat"
    assert extract_app_hint("code.exe", "ollama.py - VS Code", "editor") == "ide:editor"
    assert extract_app_hint("chrome.exe", "Pull Request #42 - GitHub", "") == "browser:code_review"
    assert extract_app_hint("windowsterminal.exe", "PowerShell", "") == "terminal"


def test_activity_timeline_merges_and_redacts():
    tl = ActivityTimeline(max_entries=10, max_age_s=600.0)
    tl.record_window_switch(
        process_name="code.exe",
        category="DEVELOPMENT",
        active_document="ollama.py",
        dwell_s=120.0,
        now=1000.0,
    )
    tl.record_glimpse(
        process_name="code.exe",
        ui_hint="editing provider config",
        speech_tier="specific",
        dwell_s=180.0,
        now=1060.0,
    )
    tl.record_window_switch(
        process_name="bitwarden.exe",
        category="SENSITIVE",
        active_document="vault",
        is_sensitive=True,
        now=1100.0,
    )
    summary = tl.format_summary(now=1105.0)
    assert "code.exe" in summary
    assert "editing provider config" in summary
    assert "[private]" in summary
    assert "vault" not in summary


def test_situation_and_curiosity_respect_context_tier():
    eng = SituationEngine()
    eng.bind_screen_glimpse(
        ScreenGlimpseReader(
            reader_fn=lambda p: "Antigravity chat screen awareness design",
            ocr_fn=lambda h: "screen awareness design ladder",
            cooldown_s=0.0,
        )
    )
    win = {
        "process_name": "antigravity.exe",
        "title": "Chat - Antigravity",
        "category": "DEVELOPMENT",
        "active_document": "screen_awareness",
        "is_sensitive": False,
    }
    # First evaluate initializes dwell timer (dwell_s=0 -> glimpse properly gated)
    eng.evaluate(window_override=win, study_override={"active": False}, now=2000.0)
    # Second evaluate after 90s dwell triggers the 3-way ladder
    snap = eng.evaluate(window_override=win, study_override={"active": False}, now=2090.0)
    assert snap.screen.context_tier == "specific"
    assert snap.screen.context_confidence >= 0.80
    assert "screen awareness" in snap.screen.ui_context_preview.lower()
    assert snap.recent_event_summary

    # Curiosity uses verified context when non-silent and suppresses when silent
    prod = CuriositySignalProducer(min_curiosity_gap_s=900.0)
    silent_snap = SituationSnapshot(
        timestamp=10000.0,
        flow_state=UserFlowState.IDLE_PRESENT,
        veto_class="NONE",
        r_soft=0.8,
        r_effective=0.8,
        intervenability=0.8,
        timing_action="ACT_NOW",
        recommended_delay_s=0.0,
        idle_s=15.0,
        vad_prob=0.0,
        in_call=False,
        screen_share=False,
        dnd=False,
        password_focus=False,
        ai_speaking=False,
        focus_mode=False,
        dwell_s=200.0,
        screen=ScreenContext(
            process_name="chrome.exe",
            window_title="Account",
            active_document="Account",
            context_tier="silent",
        ),
    )
    assert prod.poll(silent_snap, now=10000.0) == []

    spec_snap = SituationSnapshot(
        timestamp=10100.0,
        flow_state=UserFlowState.IDLE_PRESENT,
        veto_class="NONE",
        r_soft=0.8,
        r_effective=0.8,
        intervenability=0.8,
        timing_action="ACT_NOW",
        recommended_delay_s=0.0,
        idle_s=15.0,
        vad_prob=0.0,
        in_call=False,
        screen_share=False,
        dnd=False,
        password_focus=False,
        ai_speaking=False,
        focus_mode=False,
        dwell_s=200.0,
        recent_event_summary="21:20 antigravity.exe (screen awareness)",
        screen=ScreenContext(
            process_name="antigravity.exe",
            window_title="Chat - Antigravity",
            active_document="screen_awareness",
            ui_context_preview="screen awareness design",
            context_confidence=0.90,
            context_tier="specific",
        ),
    )
    evs = prod.poll(spec_snap, now=10100.0)
    assert len(evs) == 1
    assert "screen awareness design" in evs[0].message
    assert evs[0].metadata["context_tier"] == "specific"
    assert evs[0].metadata["context_confidence"] == 0.9


def test_curiosity_mood_adaptive_cooldowns_and_dmn_gating():
    from types import SimpleNamespace

    class _FakeRetriever:
        def __init__(self, score: float) -> None:
            self.score = score

        def retrieve(self, q: str, top_k: int = 3):
            return [SimpleNamespace(id="mem1", score=self.score, content="Earlier note about ollama")]

    def _make_snap(*, mood: str, frustration: float = 0.0, err: str = "", doc: str = "ollama.py"):
        return SituationSnapshot(
            timestamp=20000.0,
            flow_state=UserFlowState.IDLE_PRESENT,
            veto_class="NONE",
            r_soft=0.8,
            r_effective=0.8,
            intervenability=0.8,
            timing_action="ACT_NOW",
            recommended_delay_s=0.0,
            idle_s=20.0,
            vad_prob=0.0,
            in_call=False,
            screen_share=False,
            dnd=False,
            password_focus=False,
            ai_speaking=False,
            focus_mode=False,
            dwell_s=200.0,
            mood_label=mood,
            frustration_score=frustration,
            active_error_signature=err,
            screen=ScreenContext(process_name="code.exe", window_title=doc, active_document=doc),
        )

    # 1. Frustrated suppresses random DMN callbacks completely
    cog_hit = SimpleNamespace(engine=SimpleNamespace(retriever=_FakeRetriever(0.95)))
    p_frust = CuriositySignalProducer(cognitive_adapter=cog_hit)
    evs_frust = p_frust.poll(_make_snap(mood="frustrated", frustration=0.7), now=20000.0)
    assert all(e.event_type != "DMN_ASSOCIATIVE_CALLBACK" for e in evs_frust)

    # 2. Focused raises DMN score threshold (0.76 rejected, >=0.82 allowed)
    cog_mid = SimpleNamespace(engine=SimpleNamespace(retriever=_FakeRetriever(0.76)))
    p_focus = CuriositySignalProducer(cognitive_adapter=cog_mid)
    evs_focus = p_focus.poll(_make_snap(mood="focused", doc="focus_doc.py"), now=20000.0)
    assert all(e.event_type != "DMN_ASSOCIATIVE_CALLBACK" for e in evs_focus)

    # 3. Upbeat allows DMN at lower threshold and records 0.6x mood gap multiplier
    p_up = CuriositySignalProducer(cognitive_adapter=cog_mid)
    evs_up = p_up.poll(_make_snap(mood="upbeat", doc="upbeat_doc.py"), now=20000.0)
    types = {e.event_type for e in evs_up}
    assert "DMN_ASSOCIATIVE_CALLBACK" in types
    cur_ev = next(e for e in evs_up if e.event_type == "CURIOSITY_INFO_GAP")
    assert cur_ev.metadata["mood_label"] == "upbeat"
    assert cur_ev.metadata["mood_gap_multiplier"] == 0.6

