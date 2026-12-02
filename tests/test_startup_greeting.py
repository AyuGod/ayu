"""
tests/test_startup_greeting.py
Unit tests for `brain.awareness.proactive.startup` and `LiveSessionEngine.deliver_startup_briefing`.
"""

from __future__ import annotations

import datetime
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from brain.awareness.proactive.contracts import (
    ScreenContext,
    SituationSnapshot,
    UserFlowState,
)
from brain.awareness.proactive.startup import StartupGreeter


class _FakeRoutineStore:
    def __init__(self, items=None):
        self._items = list(items or [])

    def get_items_for_date(self, _date_str: str):
        return list(self._items)


def _make_snapshot(
    *,
    is_dev: bool = False,
    category: str = "GENERAL",
    active_document: str = "",
    in_call: bool = False,
    is_sensitive: bool = False,
    flow_state: UserFlowState = UserFlowState.ACTIVE_TASK,
    mood_label: str = "calm",
    frustration_score: float = 0.0,
) -> SituationSnapshot:
    return SituationSnapshot(
        timestamp=1700000000.0,
        flow_state=flow_state,
        veto_class="HARD" if (in_call or is_sensitive) else "NONE",
        r_soft=0.8,
        r_effective=0.0 if (in_call or is_sensitive) else 0.8,
        intervenability=0.0 if (in_call or is_sensitive) else 0.7,
        timing_action="DEFER" if (in_call or is_sensitive) else "ACT_NOW",
        recommended_delay_s=0.0,
        idle_s=5.0,
        vad_prob=0.0,
        in_call=in_call,
        screen_share=False,
        dnd=False,
        password_focus=is_sensitive,
        ai_speaking=False,
        focus_mode=False,
        mood_label=mood_label,
        frustration_score=frustration_score,
        screen=ScreenContext(
            process_name="Code.exe" if is_dev else "explorer.exe",
            window_title="Secret" if is_sensitive else "main.py",
            category=category,
            active_document=active_document,
            is_dev=is_dev,
            is_sensitive=is_sensitive,
        ),
    )


class TestStartupGreeter(unittest.TestCase):
    def test_time_of_day_salutations_and_date(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "startup.json"
            greeter = StartupGreeter(state_file=state_path, routine_store=_FakeRoutineStore())

            with patch("brain.awareness.proactive.startup.safe_get_user_name", return_value="Boss"):
                morning_dt = datetime.datetime(2026, 12, 2, 9, 30)
                ctx_m = greeter.build_context(now=morning_dt, record_boot=False)
                self.assertEqual(ctx_m.time_bucket, "morning")
                self.assertEqual(ctx_m.salutation, "Good morning Boss")
                prompt_m = greeter.render_prompt(ctx_m)
                self.assertIn("Wednesday, December 2, 2026", prompt_m)
                self.assertIn("NEVER say robotic lines", prompt_m)

                afternoon_dt = datetime.datetime(2026, 12, 2, 14, 15)
                ctx_a = greeter.build_context(now=afternoon_dt, record_boot=False)
                self.assertEqual(ctx_a.time_bucket, "afternoon")
                self.assertEqual(ctx_a.salutation, "Good afternoon Boss")

                evening_dt = datetime.datetime(2026, 12, 2, 19, 0)
                ctx_e = greeter.build_context(now=evening_dt, record_boot=False)
                self.assertEqual(ctx_e.time_bucket, "evening")
                self.assertEqual(ctx_e.salutation, "Good evening Boss")

                night_dt = datetime.datetime(2026, 12, 2, 23, 45)
                ctx_n = greeter.build_context(now=night_dt, record_boot=False)
                self.assertEqual(ctx_n.time_bucket, "late_night")
                prompt_n = greeter.render_prompt(ctx_n)
                self.assertIn("low-pressure", prompt_n)

    def test_boot_continuity_and_today_session_memory(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "startup.json"
            greeter = StartupGreeter(state_file=state_path, routine_store=_FakeRoutineStore())

            con = sqlite3.connect(":memory:")
            con.execute("CREATE TABLE events (ts REAL, source TEXT, content TEXT)")
            first_dt = datetime.datetime(2026, 12, 2, 9, 0)
            second_dt = datetime.datetime(2026, 12, 2, 9, 10)
            con.execute(
                "INSERT INTO events (ts, source, content) VALUES (?, ?, ?)",
                (first_dt.timestamp() + 120, "voice_session", "user: fix startup greeting\nassistant: creating startup.py"),
            )
            con.commit()

            cog = SimpleNamespace(archive=SimpleNamespace(con=con), expectation_monitor=None)

            with patch("brain.awareness.proactive.startup.safe_get_user_name", return_value="Boss"):
                ctx1 = greeter.build_context(now=first_dt, cognitive_adapter=cog, record_boot=True)
                self.assertTrue(ctx1.is_first_boot_today)
                self.assertEqual(ctx1.boot_count_today, 1)

                ctx2 = greeter.build_context(now=second_dt, cognitive_adapter=cog, record_boot=True)
                self.assertFalse(ctx2.is_first_boot_today)
                self.assertEqual(ctx2.boot_count_today, 2)
                self.assertAlmostEqual(ctx2.seconds_since_last_boot or 0.0, 600.0, delta=1.0)
                self.assertTrue(any("fix startup greeting" in n for n in ctx2.today_session_notes))

                prompt2 = greeter.render_prompt(ctx2)
                self.assertIn("Quick restart", prompt2)
                self.assertIn("Today's earlier session context", prompt2)

            con.close()

    def test_live_activity_coding_and_sensitive_masking(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "startup.json"
            greeter = StartupGreeter(state_file=state_path, routine_store=_FakeRoutineStore())

            coding_snap = _make_snapshot(
                is_dev=True,
                category="DEVELOPMENT",
                active_document="z:/A.Y.U.bkp/src/brain/awareness/proactive/startup.py",
            )
            pro_coding = SimpleNamespace(
                coordinator=SimpleNamespace(
                    situation=SimpleNamespace(get_latest_snapshot=lambda: coding_snap),
                    policy=None,
                    _recent_turns=[],
                )
            )
            ctx_code = greeter.build_context(
                now=datetime.datetime(2026, 12, 2, 10, 0),
                proactive_adapter=pro_coding,
                record_boot=False,
            )
            self.assertIn("busy coding", ctx_code.activity_summary)
            self.assertIn("startup.py", ctx_code.activity_summary)
            self.assertFalse(ctx_code.in_call_or_sensitive)

            sens_snap = _make_snapshot(is_sensitive=True, active_document="passwords.kdbx")
            pro_sens = SimpleNamespace(
                coordinator=SimpleNamespace(
                    situation=SimpleNamespace(get_latest_snapshot=lambda: sens_snap),
                    policy=None,
                    _recent_turns=[],
                )
            )
            ctx_sens = greeter.build_context(
                now=datetime.datetime(2026, 12, 2, 10, 0),
                proactive_adapter=pro_sens,
                record_boot=False,
            )
            self.assertTrue(ctx_sens.in_call_or_sensitive)
            self.assertNotIn("passwords.kdbx", ctx_sens.activity_summary)
            self.assertIn("brief, discreet sentence", greeter.render_prompt(ctx_sens))

    def test_pending_updates_from_commitments_and_routine(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "startup.json"
            routine_items = [SimpleNamespace(title="Team standup", time_str="11:00")]
            greeter = StartupGreeter(
                state_file=state_path,
                routine_store=_FakeRoutineStore(routine_items),
            )
            alerts = [SimpleNamespace(title="Send build status to Alex", is_overdue=True)]
            cog = SimpleNamespace(
                archive=None,
                expectation_monitor=SimpleNamespace(check_overdue_expectations=lambda now: alerts),
            )
            ctx = greeter.build_context(
                now=datetime.datetime(2026, 12, 2, 10, 0),
                cognitive_adapter=cog,
                record_boot=False,
            )
            self.assertTrue(any("Commitment (overdue): Send build status to Alex" in u for u in ctx.pending_updates))
            self.assertTrue(any("Routine at 11:00: Team standup" in u for u in ctx.pending_updates))

    def test_auto_detects_preferred_name_from_cognitive_facts(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "startup.json"
            greeter = StartupGreeter(state_file=state_path, routine_store=_FakeRoutineStore())
            con = sqlite3.connect(":memory:")
            con.execute(
                "CREATE TABLE facts (id TEXT, subject TEXT, predicate TEXT, object TEXT, "
                "status TEXT, user_verified INTEGER, last_confirmed_ts REAL)"
            )
            con.execute(
                "INSERT INTO facts VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("f1", "user", "preferred_name", "Captain", "ACTIVE", 1, 1700000000.0),
            )
            con.commit()
            cog = SimpleNamespace(archive=SimpleNamespace(con=con), expectation_monitor=None)

            with (
                patch("brain.awareness.proactive.startup._name_from_user_md", return_value=""),
                patch("brain.awareness.proactive.startup._name_from_memories_md", return_value=""),
                patch("actions.user.get_user_settings", return_value={}),
            ):
                ctx = greeter.build_context(
                    now=datetime.datetime(2026, 12, 2, 10, 0),
                    cognitive_adapter=cog,
                    record_boot=False,
                )
            self.assertEqual(ctx.user_name, "Captain")
            self.assertEqual(ctx.salutation, "Good morning Captain")
            con.close()

    def test_user_md_and_memories_md_take_priority_over_facts(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "startup.json"
            greeter = StartupGreeter(state_file=state_path, routine_store=_FakeRoutineStore())
            con = sqlite3.connect(":memory:")
            con.execute(
                "CREATE TABLE facts (id TEXT, subject TEXT, predicate TEXT, object TEXT, "
                "status TEXT, user_verified INTEGER, last_confirmed_ts REAL)"
            )
            con.execute(
                "INSERT INTO facts VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("f1", "user", "preferred_name", "OldFactName", "ACTIVE", 1, 1700000000.0),
            )
            con.commit()
            cog = SimpleNamespace(archive=SimpleNamespace(con=con), expectation_monitor=None)

            with (
                patch("actions.user.get_user_profile", return_value={"identity": {"Name / Alias": "Boss"}}),
                patch("brain.awareness.proactive.startup._name_from_memories_md", return_value="MemName"),
            ):
                ctx_u = greeter.build_context(
                    now=datetime.datetime(2026, 12, 2, 10, 0),
                    cognitive_adapter=cog,
                    record_boot=False,
                )
            self.assertEqual(ctx_u.user_name, "Boss")

            with (
                patch("brain.awareness.proactive.startup._name_from_user_md", return_value=""),
                patch("brain.awareness.proactive.startup._name_from_memories_md", return_value="Chief"),
            ):
                ctx_m = greeter.build_context(
                    now=datetime.datetime(2026, 12, 2, 10, 0),
                    cognitive_adapter=cog,
                    record_boot=False,
                )
            self.assertEqual(ctx_m.user_name, "Chief")
            con.close()


class TestLiveSessionStartupHook(unittest.IsolatedAsyncioTestCase):
    async def test_deliver_startup_briefing_uses_service_hook(self):
        from speech.live_session_main import LiveSessionEngine

        engine = LiveSessionEngine.__new__(LiveSessionEngine)
        engine._awake = True
        engine._briefing_sent = False
        engine.service_hooks = {
            "build_startup_greeting": MagicMock(return_value="[Human Companion Boot Greeting] Back online Boss.")
        }
        engine._invoke_callable = AsyncMock(
            side_effect=lambda fn, *a, **kw: fn(*a, **kw)
        )
        engine._send_text = AsyncMock()

        with patch("speech.live_session_main.asyncio.sleep", new=AsyncMock()):
            await engine.deliver_startup_briefing()

        engine._send_text.assert_awaited_once_with(
            "[Human Companion Boot Greeting] Back online Boss.",
            record=False,
        )
        self.assertTrue(engine._briefing_sent)


if __name__ == "__main__":
    unittest.main()

