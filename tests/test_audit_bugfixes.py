"""Regression tests covering the post-upgrade audit fixes (Bugs 1-7)."""

from __future__ import annotations

import configparser
import datetime
import json
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
for p in (str(ROOT), str(SRC)):
    if p not in sys.path:
        sys.path.insert(0, p)


def test_get_tools_cold_boot_triggers_lazy_mcp_load():
    import tools.registry.tool as reg

    called = {"count": 0}
    orig_loaded = reg._MCP_LOADED

    def _fake_load() -> int:
        called["count"] += 1
        reg._MCP_LOADED = True
        return 0

    try:
        reg._MCP_LOADED = False
        with patch.object(reg, "ensure_mcp_tools_loaded", side_effect=_fake_load):
            res = reg.get_tools(scope="dev", format_type="canonical", include_mcp=True, deferred=False)
        assert called["count"] == 1
        assert isinstance(res, list)
    finally:
        reg._MCP_LOADED = orig_loaded


def test_checkpoint_record_agent_write_skips_temp_dirs(tmp_path):
    from helpers.agent.tools.checkpoints.git_snapshot import CHECKPOINT_BASE, WorkspaceCheckpointStore

    ledgers_dir = CHECKPOINT_BASE / "store" / "ledgers"
    before = {p.name for p in ledgers_dir.glob("*.json")} if ledgers_dir.exists() else set()

    sample = tmp_path / "scratch_mod.py"
    sample.write_text("x = 1\n", encoding="utf-8")

    mgr = WorkspaceCheckpointStore(skip_temp_dirs=True)
    mgr.record_agent_write(str(sample))

    after = {p.name for p in ledgers_dir.glob("*.json")} if ledgers_dir.exists() else set()
    assert after == before


def test_rhythm_evening_window_and_state_persistence(tmp_path):
    from brain.awareness.proactive.contracts import SituationSnapshot, UserFlowState
    from brain.awareness.proactive.coordinator import ProactiveCoordinator
    from brain.awareness.proactive.hooks.cognitive_hooks import HwSnapshot
    from brain.awareness.proactive.temporal.rhythm_signals import TemporalRhythmSignals

    sig = TemporalRhythmSignals()
    sit = SituationSnapshot(
        timestamp=0.0,
        flow_state=UserFlowState.TASK_BREAKPOINT,
        veto_class="NONE",
        r_soft=0.8,
        r_effective=0.8,
        intervenability=0.8,
        timing_action="ACT_NOW",
        recommended_delay_s=0.0,
        idle_s=10.0,
        vad_prob=0.0,
        in_call=False,
        screen_share=False,
        dnd=False,
        password_focus=False,
        ai_speaking=False,
        focus_mode=False,
    )

    # 20:15 (previously missed because dt.minute >= 30 required minute >= 30 in hour 20!)
    t_2015 = datetime.datetime(2026, 11, 27, 20, 15, 0).timestamp()
    evs_evening = sig.poll(sit, now=t_2015)
    assert any(e.event_type == "END_OF_DAY_WRAPUP" for e in evs_evening)

    # 21:45 is outside 19:30..21:30 window
    sig2 = TemporalRhythmSignals()
    t_2145 = datetime.datetime(2026, 11, 27, 21, 45, 0).timestamp()
    assert not any(e.event_type == "END_OF_DAY_WRAPUP" for e in sig2.poll(sit, now=t_2145))

    # Morning orientation persists across coordinator restarts via state_file
    state_file = tmp_path / "proactive_state.json"
    events_log = tmp_path / "proactive_events.jsonl"
    t_morning = datetime.datetime(2026, 11, 27, 9, 15, 0).timestamp()
    c1 = ProactiveCoordinator(
        allow_network_env=False,
        persist_telemetry=True,
        state_file=state_file,
        events_log=events_log,
    )

    turns1 = c1.step(
        now=t_morning,
        hw_override=HwSnapshot(valid=True, ts=t_morning, idle_s=20.0),
        window_override={"process_name": "explorer.exe", "category": "SYSTEM", "title": "Desktop"},
        study_override={"active": False},
    )
    assert any(e.event_type == "MORNING_ORIENTATION" for t in turns1 for e in t.events)

    c2 = ProactiveCoordinator(
        allow_network_env=False,
        persist_telemetry=True,
        state_file=state_file,
        events_log=events_log,
    )
    assert c2.temporal._last_morning_date == "2026-11-27"
    evs_restarted = c2.temporal.poll(sit, now=t_morning + 120)
    assert not any(e.event_type == "MORNING_ORIENTATION" for e in evs_restarted)


def test_desktop_shell_classes_never_trigger_presentation_mode():
    from brain.cognitive.daemon import hardware_probes as hp

    class _FakeUser32:
        def __init__(self, cls_name: str):
            self.cls_name = cls_name

        def GetClassNameW(self, hwnd, buf, n):
            buf.value = self.cls_name
            return len(self.cls_name)

        def GetWindowRect(self, hwnd, rect_ref):
            return 1

        def MonitorFromWindow(self, hwnd, flags):
            return 1

        def GetMonitorInfoW(self, hmon, mi_ref):
            return 1

        def GetWindowLongW(self, hwnd, idx):
            return 0  # stripped WS_CAPTION like Progman/WorkerW

    for cls_name in ("Progman", "WorkerW", "Shell_TrayWnd"):
        with (
            patch.object(hp, "user32", _FakeUser32(cls_name)),
            patch.object(hp, "shell32", None),
            patch.object(hp, "detect_windows_dnd_state", return_value={"is_dnd": False, "profile": "UNRESTRICTED"}),
        ):
            st = hp.get_fullscreen_and_presentation_state(hwnd=12345)
            assert st["is_fullscreen_geometry"] is False
            assert st["is_screen_sharing"] is False


def test_dual_commitment_classifier_filters_noise_and_handles_auto_snooze():
    from brain.cognitive.attention.expectation_monitor import ExpectationMonitor
    from brain.cognitive.attention.situations import Situation
    from brain.cognitive.core.knobs import compile_knobs
    from brain.cognitive.memory.commitment_classifier import DualCommitmentClassifier
    from brain.cognitive.memory.commitment_engine import CommitmentLedger
    from brain.cognitive.security.provenance import Prov

    llm_calls = []

    def _fake_llm(sys_p: str, usr_p: str):
        llm_calls.append(usr_p)
        if "exam" in usr_p.lower() and "fix" in usr_p.lower():
            return {"is_commitment": True, "ctype": "SELF_PROMISE", "confidence": 0.9, "due_hint": "tomorrow", "reason": "task"}
        if "kal bhej" in usr_p.lower():
            return {"relation": "DEFERRED_RESCHEDULE", "due_hint": "tomorrow"}
        return {"is_commitment": False, "ctype": "NONE", "confidence": 0.95, "due_hint": "", "reason": "casual"}

    clf = DualCommitmentClassifier(llm_verifier=_fake_llm)
    led = CommitmentLedger(classifier=clf, sync_verify=True)
    sit = Situation("s1", "chat", "th_wa", np.ones(4), np.ones(4), set(), compile_knobs(), last_t=1_700_000_000.0)
    now = 1_700_000_000.0

    # 1. Single-word polite "Please" & Hinglish scolding rejected without polluting ledger
    _, m1 = led.apply_outgoing(sit, "Please", "199548", now)
    _, m2 = led.apply_outgoing(sit, "Dimag kharab mt kro raat me", "199548", now)
    assert m1 == []
    assert m2 == []
    assert led.open_from_incoming("Please", "Rahul", "th_wa", "s1", now, Prov.EXTERNAL_CONTACT) is None
    assert led.get_open_commitments() == []

    # 2. Ambiguous offline fallback strictly rejects
    offline_clf = DualCommitmentClassifier(llm_verifier=None, use_default_llm=False)
    v_off = offline_clf.stage1_screen("Please check this soonish", direction="outgoing", lexical_hits={"deleg": True})
    if v_off.decision == "AMBIGUOUS":
        assert offline_clf.verify_with_llm("Please check this soonish").is_commitment is False

    # 3. Genuine promise fast-accepted & hourly auto-snooze blocks immediate re-alert
    _, m3 = led.apply_outgoing(sit, "I'll send the exam schedule today", "Rahul", now)
    assert len(m3) == 1
    c = m3[0]
    mon = ExpectationMonitor(commitment_engine=led)
    c.due_ts = now - 60.0  # overdue
    assert len(mon.check_overdue_expectations(now=now)) == 1

    # Dispatch bumps next_eval_ts by +1h
    led.proactive_snooze(c.cid, now=now, delta_s=3600.0)
    assert mon.check_overdue_expectations(now=now + 1800.0) == []
    assert len(mon.check_overdue_expectations(now=now + 3605.0)) == 1

    # 4. manage_commitment reschedules cleanly
    res = led.manage_commitment(action="reschedule", commitment_id=c.cid, new_due="tomorrow", now=now)
    assert res["success"] is True
    assert c.due_ts > now + 3600.0
    assert mon.check_overdue_expectations(now=now + 60.0) == []


def test_in_memory_bridge_does_not_write_production_logs(tmp_path):
    from brain.awareness.proactive import ProactivePOV
    from brain.awareness.proactive.hooks.cognitive_hooks import HwSnapshot
    from core.config import PROACTIVE_EVENTS_LOG
    from core.cognitive_bridge import AyuCognitiveBridge, reset_cognitive_bridge
    from core.situation import reset_situation_runtime

    before_size = PROACTIVE_EVENTS_LOG.stat().st_size if PROACTIVE_EVENTS_LOG.exists() else 0

    reset_cognitive_bridge()
    reset_situation_runtime()
    try:
        bridge = AyuCognitiveBridge(workspace_root=tmp_path, in_memory=True, offline_scan=True)
        assert bridge.proactive.persist_telemetry is False
        assert bridge.proactive.events_log != PROACTIVE_EVENTS_LOG
        bridge.proactive_adapter.emit(
            pov=ProactivePOV.COMMUNICATION,
            event_type="SOCIAL_MESSAGE_DELIVERY",
            title="IsolationProbe",
            message="Should stay in memory only",
            severity=0.7,
            urgency=0.7,
            requires_breakpoint=False,
        )
        bridge.proactive.step(
            hw_override=HwSnapshot(valid=True, idle_s=20.0),
            window_override={"process_name": "code.exe", "category": "DEVELOPMENT", "title": "main.py"},
            study_override={"active": False},
        )
        bridge.close()
    finally:
        reset_cognitive_bridge()
        reset_situation_runtime()

    after_size = PROACTIVE_EVENTS_LOG.stat().st_size if PROACTIVE_EVENTS_LOG.exists() else 0
    assert after_size == before_size


def test_mgc_uv_command_strips_parent_virtual_env():
    from mgc import mgcfile
    from mgc.adapters import McpAdapter

    prev_mgc = mgcfile.MGC_DIR
    try:
        mgcfile.set_workspace(ROOT, ensure=False)
        cp = configparser.ConfigParser()
        cp.read_dict({"connect": {"command": "uv --directory src/tools/mcp/whatsapp-mcp/whatsapp-mcp-server run python main.py"}})
        src_obj = SimpleNamespace(cp=cp)
        with patch.dict("os.environ", {"VIRTUAL_ENV": r"Z:\A.Y.U.bkp\.venv"}):
            params = McpAdapter(None, src_obj)._build_params()
        assert "VIRTUAL_ENV" not in params.env
    finally:
        mgcfile.MGC_DIR = prev_mgc


def test_commitment_closure_and_72h_pc_clock_expiration():
    from brain.cognitive.attention.expectation_monitor import ExpectationMonitor
    from brain.cognitive.attention.situations import Situation
    from brain.cognitive.core.knobs import compile_knobs
    from brain.cognitive.memory.commitment_classifier import DualCommitmentClassifier
    from brain.cognitive.memory.commitment_engine import CommitmentLedger
    from brain.cognitive.memory.schema import init_database
    from brain.cognitive.security.provenance import Prov

    con = init_database(":memory:")

    def _llm(sys_p: str, usr_p: str):
        if "bhej diya" in usr_p.lower():
            return {"relation": "COMPLETED", "due_hint": ""}
        return {"relation": "UNRELATED_TOPIC", "due_hint": ""}

    clf = DualCommitmentClassifier(llm_verifier=_llm)
    led = CommitmentLedger(conn=con, classifier=clf, sync_verify=True)
    mon = ExpectationMonitor(conn=con, commitment_engine=led)
    sit = Situation("s1", "chat", "199548@lid", np.ones(4), np.ones(4), set(), compile_knobs(), last_t=1_700_000_000.0)
    now = 1_700_000_000.0

    # 1. WAITING_ON_OTHER closes when counterparty replies with completion text (no attachment)
    w = led.open_from_incoming("I will send you report tomorrow", "199548", "199548@lid", "s1", now, Prov.EXTERNAL_CONTACT)
    assert w is not None and w.ctype == "WAITING_ON_OTHER"
    touched = led.on_incoming_reply("199548@lid", "199548@lid", now + 300.0, has_attachment=False, text="bhej diya")
    assert w.cid in touched
    assert w.status == "COMPLETED"

    # 2. Mixed-clause outgoing ("bhej diya, kal check kar lena") closes SELF_PROMISE instead of rescheduling
    _, made = led.apply_outgoing(sit, "I will send the ppt today", "199548", now)
    assert len(made) == 1
    sp = made[0]
    led.apply_outgoing(sit, "bhej diya, kal check kar lena", "199548", now + 600.0)
    assert sp.status == "COMPLETED"

    # 3. 72h PC-clock expiration from created_ts (even if AI was turned off), without expiring future-due items
    c_old = led.create_commitment("Old forgotten task", due_offset_hours=12.0, now=now)
    c_future = led.create_commitment("Next week task", due_offset_hours=120.0, now=now)
    # Before 72h -> still OPEN
    assert mon.check_overdue_expectations(now=now + 71 * 3600.0) != []
    assert c_old.status == "OPEN"
    # After 72h from created_ts and past due_ts -> c_old EXPIRED, c_future still OPEN
    mon.check_overdue_expectations(now=now + 73 * 3600.0)
    assert c_old.status == "EXPIRED"
    assert c_future.status == "OPEN"
    # Verify persisted to SQLite
    row = con.execute("SELECT status FROM commitments WHERE id = ?", (c_old.cid,)).fetchone()
    assert row is not None and row[0] == "EXPIRED"


def test_multilingual_commitment_classifier_and_deadlines():
    from pathlib import Path
    from brain.cognitive.attention.situations import Situation
    from brain.cognitive.core.knobs import compile_knobs
    from brain.cognitive.memory.commitment_classifier import DualCommitmentClassifier
    from brain.cognitive.memory.commitment_engine import CommitmentLedger, parse_deadline
    from brain.cognitive.memory.embedder import create_embedder
    from brain.cognitive.memory.schema import init_database
    from brain.cognitive.security.provenance import Prov

    model_dir = Path(ROOT) / ".config" / "models" / "multilingual-e5-small"
    if not model_dir.is_dir():
        return

    emb = create_embedder(model_dir=model_dir)
    con = init_database(":memory:")

    def _llm(sys_p: str, usr_p: str):
        if "mañana" in usr_p.lower() or "завтра" in usr_p.lower():
            return {
                "is_commitment": True,
                "ctype": "SELF_PROMISE",
                "confidence": 0.9,
                "due_hint": "",
                "due_offset_hours": 18.0,
                "reason": "multilingual_promise",
            }
        return {"is_commitment": False, "ctype": "NONE", "confidence": 0.95, "due_hint": "", "reason": "casual"}

    clf = DualCommitmentClassifier(embedder=emb, llm_verifier=_llm)
    led = CommitmentLedger(conn=con, classifier=clf, sync_verify=True)
    sit = Situation("s_ml", "chat", "th_es", np.ones(4), np.ones(4), set(), compile_knobs(), last_t=1_700_000_000.0)
    now = 1_700_000_000.0

    # 1. Unicode phatic/noise rejected across scripts without LLM
    v_ja = clf.stage1_screen("おはよう、ありがとう", direction="incoming")
    assert v_ja.decision == "REJECT"

    # 2. Multilingual semantic deadline parsing (Spanish & Hindi Devanagari) without LLM
    dl_es = parse_deadline("Te lo envío mañana por la tarde", now, embedder=emb)
    assert dl_es.src.startswith("SEMANTIC_")
    assert dl_es.due_ts > now

    dl_hi = parse_deadline("मैं कल सुबह भेज दूंगा", now, embedder=emb)
    assert dl_hi.src.startswith("SEMANTIC_")
    assert dl_hi.due_ts > now

    # 3. Multilingual incoming promise (Spanish) + multilingual completion reply (Spanish)
    c_es = led.open_from_incoming("Te envío el informe mañana por la tarde", "Carlos", "th_es", "s_ml", now, Prov.EXTERNAL_CONTACT)
    assert c_es is not None
    assert c_es.ctype == "WAITING_ON_OTHER"
    led.on_incoming_reply("th_es", "Carlos", now + 600.0, has_attachment=False, text="Ya lo envié, está listo y terminado")
    assert c_es.status == "COMPLETED"

    # 4. Multilingual outgoing promise + receipt ack / completion in Hindi Devanagari
    _, made = led.apply_outgoing(sit, "मैं कल शाम तक रिपोर्ट भेज दूंगा", "Carlos", now)
    assert len(made) == 1
    assert made[0].ctype == "SELF_PROMISE"
    led.apply_outgoing(sit, "मैंने भेज दिया है, काम हो गया है", "Carlos", now + 1200.0)
    assert made[0].status == "COMPLETED"


def test_slang_self_learning_from_llm_to_tier1():
    from pathlib import Path
    from brain.cognitive.memory.commitment_classifier import DualCommitmentClassifier
    from brain.cognitive.memory.embedder import create_embedder
    from brain.cognitive.memory.schema import init_database

    model_dir = Path(ROOT) / ".config" / "models" / "multilingual-e5-small"
    if not model_dir.is_dir():
        return

    emb = create_embedder(model_dir=model_dir)
    con = init_database(":memory:")
    llm_calls = []

    def _llm(sys_p: str, usr_p: str):
        llm_calls.append(usr_p)
        return {
            "is_commitment": True,
            "ctype": "SELF_PROMISE",
            "confidence": 0.92,
            "due_hint": "tomorrow",
            "reason": "slang_promise",
        }

    clf = DualCommitmentClassifier(embedder=emb, llm_verifier=_llm, conn=con)

    # First time seeing slang: Tier 2 LLM classifies it and learns its vector
    v_llm = clf.verify_with_llm(
        "aight bet, kal pakka bhejta",
        direction="outgoing",
        context_lines=["Friend: send the deck by tomorrow?"],
    )
    assert v_llm.is_commitment is True
    assert len(llm_calls) == 1
    assert "send the deck by tomorrow?" in llm_calls[0]

    # Second time seeing similar slang on a fresh classifier sharing the same DB:
    # Tier 1 ONNX matches the learned vector locally with 0 LLM calls!
    clf2 = DualCommitmentClassifier(embedder=emb, llm_verifier=_llm, conn=con)
    v_fast = clf2.stage1_screen("aight bet kal pakka", direction="outgoing")
    assert v_fast.decision == "FAST_ACCEPT"
    assert v_fast.suggested_ctype == "SELF_PROMISE"
    assert len(llm_calls) == 1  # No extra LLM call!
