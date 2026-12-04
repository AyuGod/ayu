"""Tests for dynamic, session-aware StartupGreeter anti-repetition and today-session continuity."""

from __future__ import annotations

import datetime
import json
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from brain.awareness.proactive.contracts import (
    ScreenContext,
    SituationSnapshot,
    UserFlowState,
)
from brain.awareness.proactive.startup import StartupGreeter


def _fake_adapters(now_dt: datetime.datetime, doc: str = "run_dts.py", commitment: str = "Exam prep"):
    sit = SituationSnapshot(
        timestamp=now_dt.timestamp(),
        flow_state=UserFlowState.ACTIVE_TASK,
        veto_class="NONE",
        r_soft=0.8,
        r_effective=0.8,
        intervenability=0.8,
        timing_action="ACT_NOW",
        recommended_delay_s=0.0,
        idle_s=2.0,
        vad_prob=0.0,
        in_call=False,
        screen_share=False,
        dnd=False,
        password_focus=False,
        ai_speaking=False,
        focus_mode=False,
        screen=ScreenContext(
            process_name="windowsterminal.exe",
            window_title=doc,
            active_document=doc,
            category="DEVELOPMENT",
            is_dev=True,
        ),
    )
    proactive_adapter = SimpleNamespace(
        coordinator=SimpleNamespace(
            situation=SimpleNamespace(get_latest_snapshot=lambda: sit),
            _recent_turns=[],
            policy=None,
        )
    )
    cognitive_adapter = SimpleNamespace(
        archive=None,
        expectation_monitor=SimpleNamespace(
            check_overdue_expectations=lambda now=0.0: [SimpleNamespace(title=commitment, is_overdue=True)]
        ),
    )
    return cognitive_adapter, proactive_adapter


def test_startup_greeter_avoids_repeating_doc_and_commitment_and_reads_today_logs(tmp_path: Path) -> None:
    state_file = tmp_path / "proactive_startup.json"
    pro_log = tmp_path / "proactive_events.jsonl"
    cog_log = tmp_path / "cognitive.jsonl"

    t1 = datetime.datetime(2026, 12, 4, 18, 30, 0)
    pro_log.write_text(
        json.dumps({"ts": t1.timestamp() - 600, "title": "Social update", "body": "Finished reviewing social_signals.py"}) + "\n",
        encoding="utf-8",
    )
    cog_log.write_text(
        json.dumps({
            "ts": t1.timestamp() - 300,
            "event": "PC_WINDOW_SWITCH",
            "data": {"active_document": "informative_detector.py", "description": "Antigravity IDE"},
        }) + "\n",
        encoding="utf-8",
    )

    cog, pro = _fake_adapters(t1, doc="run_dts.py", commitment="Exam prep")
    greeter = StartupGreeter(
        state_file=state_file,
        proactive_events_log=pro_log,
        cognitive_log_file=cog_log,
    )

    # First boot today: mentions run_dts.py and Exam prep, plus today's session notes
    prompt1 = greeter.build_prompt(now=t1, cognitive_adapter=cog, proactive_adapter=pro, record_boot=True)
    assert "run_dts.py" in prompt1
    assert "Exam prep" in prompt1
    assert "social_signals.py" in prompt1

    # Second boot 10 minutes later: dynamically skips run_dts.py and Exam prep
    t2 = t1 + datetime.timedelta(minutes=10)
    prompt2 = greeter.build_prompt(now=t2, cognitive_adapter=cog, proactive_adapter=pro, record_boot=True)
    assert "run_dts.py" not in prompt2
    assert "Exam prep" not in prompt2
    assert "back in your dev workspace" in prompt2
    assert "without repeating old reminders" in prompt2

    # Next day: announced_topics_today resets automatically
    t3 = t1 + datetime.timedelta(days=1)
    pro_log.write_text("", encoding="utf-8")
    cog_log.write_text("", encoding="utf-8")
    prompt3 = greeter.build_prompt(now=t3, cognitive_adapter=cog, proactive_adapter=pro, record_boot=True)
    assert "run_dts.py" in prompt3
    assert "Exam prep" in prompt3

