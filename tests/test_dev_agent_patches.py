"""Targeted tests for DevAgent context handoff, CircuitBreaker fail-fast, ledger observation, and quiet progress."""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from helpers.agent.tools.diagnostics.verification_ledger import EditVerificationLedger
from providers.circuit_breaker import CircuitBreaker, ProviderState
from tools.builtins.skill_creation_tool import execute_skill_creation, find_similar_created_files
from tools.builtins.system_tools import execute_spawn_dev_agent


class TestDevAgentPatches(unittest.TestCase):
    def test_circuit_breaker_trips_immediately_on_connection_error(self) -> None:
        cb = CircuitBreaker(connection_error_cooldown_seconds=300.0, max_consecutive_transient_failures=3)
        state = cb.record_failure("ollama", "Connection error.")
        self.assertEqual(state, ProviderState.COOLDOWN)
        self.assertFalse(cb.is_available("ollama"))
        self.assertIn("300.0s", cb.get_reason("ollama"))

    def test_verification_ledger_observe_command_run_clears_dirty_state(self) -> None:
        ledger = EditVerificationLedger()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "app.py"
            ledger.record_code_edit("task-1", str(target), workspace_root=root)
            ready, nudge = ledger.check_completion("task-1", workspace_root=root)
            self.assertFalse(ready)
            self.assertIsNotNone(nudge)

            kind = ledger.observe_command_run(
                "task-1",
                "pytest tests/test_app.py",
                exit_code=0,
                workspace_root=root,
            )
            self.assertEqual(kind, "test")
            ready_after, nudge_after = ledger.check_completion("task-1", workspace_root=root)
            self.assertTrue(ready_after)
            self.assertIsNone(nudge_after)

    def test_spawn_dev_agent_injects_session_context_and_silences_step_voice(self) -> None:
        captured_goal: dict[str, str] = {}
        emit_calls: list[dict] = []

        class FakeDevAgent:
            def __init__(self, **kwargs) -> None:
                pass

            async def run(self, goal: str, on_step_callback=None):
                captured_goal["goal"] = goal
                if on_step_callback is not None:
                    on_step_callback({"turn": 1, "turn_max": 15, "tool": "read_file", "args": {"path": "wife_reminder.py"}, "output": "ok"})
                return {"success": True, "turns": 1, "summary": "Updated file."}

        def fake_emit_task_event(ctx, **kwargs):
            emit_calls.append(kwargs)

        async def _run() -> None:
            ctx = {
                "workspace_root": Path("z:/A.Y.U.bkp"),
                "recent_files": [{"tool": "skill_creation", "path": "src/packages/skills/created/wife_reminder.py"}],
                "recent_turns": [{"role": "user", "content": "remind me that I have a wife every 1 minute"}],
            }
            with (
                patch("helpers.agent.DevAgent", FakeDevAgent),
                patch("tools.registry.task_progress.emit_task_event", side_effect=fake_emit_task_event),
                patch("tools.registry.task_progress.emit_dev_agent_hud_terminal", MagicMock()),
                patch("helpers.ai.interceptor.dynamic_classify_agent_goal", return_value={"is_overkill": False}),
            ):
                res = await execute_spawn_dev_agent(
                    {"goal": "Make it speak to me", "existing_files": ["src/packages/skills/created/wife_reminder.py"]},
                    context=ctx,
                )
                self.assertTrue(res["success"])
                # Give background task a moment to complete
                await asyncio.sleep(0.1)

        asyncio.run(_run())

        self.assertIn("[SESSION CONTEXT]", captured_goal["goal"])
        self.assertIn("src/packages/skills/created/wife_reminder.py", captured_goal["goal"])
        self.assertIn("Recent conversation:", captured_goal["goal"])

        progress_events = [c for c in emit_calls if c.get("phase") == "progress"]
        self.assertTrue(progress_events)
        self.assertTrue(all(c.get("speak") is True for c in progress_events))

        done_events = [c for c in emit_calls if c.get("phase") == "completed"]
        self.assertTrue(done_events)
        self.assertTrue(done_events[0].get("speak") is True)

    def test_skill_creation_prompts_when_existing_skill_matches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skills_dir = root / "src" / "packages" / "skills" / "created"
            skills_dir.mkdir(parents=True)
            (skills_dir / "wife_reminder.py").write_text(
                '"""Periodically remind the user that they have a wife."""\n',
                encoding="utf-8",
            )

            matches = find_similar_created_files(
                root,
                "Remind me that I have a wife every minute and speak to me",
                slug="wife_alert",
            )
            self.assertTrue(matches)
            self.assertEqual(matches[0]["relative_path"], "src/packages/skills/created/wife_reminder.py")

            fake_resp = MagicMock(content="You already have wife_reminder.py — should I add speech to it or make a new skill?")
            with patch("routers.llm_router.dispatch_llm_completion", AsyncMock(return_value=fake_resp)) as mock_llm:
                res = asyncio.run(
                    execute_skill_creation(
                        {"goal": "Remind me that I have a wife every minute", "skill_name": "wife_reminder"},
                        context={"workspace_root": root},
                    )
                )
            mock_llm.assert_awaited_once()
            self.assertTrue(res["success"])
            self.assertTrue(res.get("requires_user_reply"))
            self.assertEqual(
                res["question"],
                "You already have wife_reminder.py — should I add speech to it or make a new skill?",
            )
            self.assertTrue(res.get("existing_matches"))

    def test_self_graph_lists_created_skills_and_digest_mentions_them(self) -> None:
        from brain.awareness.self.context.self_graph import AyuSelfGraph

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            created_dir = root / "src" / "packages" / "skills" / "created"
            created_dir.mkdir(parents=True)
            (created_dir / "wife_reminder.py").write_text(
                '"""Remind the user every minute."""\ndef run():\n    pass\n',
                encoding="utf-8",
            )
            graph = AyuSelfGraph(workspace_root=root, cache_path=root / "self_graph.json")
            skills = graph.list_skills()
            self.assertTrue(any(s["name"] == "wife_reminder" and s["kind"] == "created" for s in skills))
            digest = graph.render_prompt_digest(max_chars=1800)
            self.assertIn("Created Skills", digest)
            self.assertIn("wife_reminder", digest)

    def test_plugin_host_loads_rules_skills_deliverables_spill_and_ast(self) -> None:
        from helpers.agent.core.plugin_host import DevPluginHost

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "sample.py").write_text("class DemoWidget:\n    pass\n", encoding="utf-8")
            host = DevPluginHost(root)

            startup = host.render_startup_block()
            self.assertIn("DevAgent Autonomous Runner Rules", startup)
            self.assertIn("AVAILABLE SKILLS", startup)
            self.assertIn("root-cause-debugging", startup)

            loaded = host.execute_tool("load_skill", {"name": "root-cause-debugging"})
            self.assertIsNotNone(loaded)
            self.assertTrue(loaded["success"])
            self.assertIn("Root-Cause Debugging", loaded["output"])

            host.record_deliverable(str(root / "sample.py"), action="created", tool="write_file")
            delivs = host.list_deliverables()
            self.assertEqual(len(delivs), 1)
            self.assertEqual(delivs[0]["path"], "sample.py")

            big_text = "x" * 10_000
            spilled = host.spill_output(big_text, label="big_test")
            self.assertIn("spilled to", spilled)
            self.assertLess(len(spilled), len(big_text))

            defs = host.execute_tool("ast_lookup", {"action": "definitions", "symbol": "DemoWidget"})
            self.assertIsNotNone(defs)
            self.assertTrue(defs["success"])
            self.assertIn("DemoWidget", defs["output"])


if __name__ == "__main__":
    unittest.main()

