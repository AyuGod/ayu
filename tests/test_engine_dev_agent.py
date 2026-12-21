"""
Unit and integration tests for Autonomous Engine (ActionCycleBreaker & DevAgent).
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
import unittest

# Ensure src is on sys.path
_TEST_DIR = Path(__file__).resolve().parent
_PROJECT_ROOT = _TEST_DIR.parent
_SRC = _PROJECT_ROOT / "src"
for _p in (_SRC, _PROJECT_ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from helpers.agent import ActionCycleBreaker, DevAgent, DevAgent
from helpers.agent.core.autonomous_runner import _DESTRUCTIVE_PATTERN
from tools.registry.tool import find_tool_by_name, fetch_active_tool_declarations


class TestActionCycleBreaker(unittest.TestCase):
    def setUp(self):
        self.guard = ActionCycleBreaker(max_consecutive_errors=3, history_window=6, cycle_threshold=2)

    def test_immediate_duplicate_blocked(self):
        ok1, msg1 = self.guard.check_and_record("bash__run_script", {"command": "npm test"})
        self.assertTrue(ok1)
        self.assertIsNone(msg1)

        # Same command with irregular whitespace
        ok2, msg2 = self.guard.check_and_record("bash__run_script", {"command": "  npm    test  "})
        self.assertFalse(ok2)
        self.assertIn("LOOP BLOCKED", msg2)

    def test_cycle_detection(self):
        # Action A -> Action B -> Action A -> Action B -> Action A (triggers cycle)
        self.guard.check_and_record("tool_a", {"cmd": "1"})
        self.guard.check_and_record("tool_b", {"cmd": "2"})
        self.guard.check_and_record("tool_a", {"cmd": "1"})
        self.guard.check_and_record("tool_b", {"cmd": "2"})

        ok, msg = self.guard.check_and_record("tool_a", {"cmd": "1"})
        self.assertFalse(ok)
        self.assertIn("CYCLE BLOCKED", msg)

    def test_stagnation_escalation_counter(self):
        self.assertFalse(self.guard.is_stagnant)

        self.guard.record_outcome(exit_code=1)
        self.assertFalse(self.guard.is_stagnant)

        self.guard.record_outcome(exit_code=1)
        self.assertFalse(self.guard.is_stagnant)

        self.guard.record_outcome(exit_code=1)
        self.assertTrue(self.guard.is_stagnant)

        # Success resets stagnation
        self.guard.record_outcome(exit_code=0, has_error=False)
        self.assertFalse(self.guard.is_stagnant)


class TestDevAgentSafetyAndSandbox(unittest.TestCase):
    def setUp(self):
        self.agent = DevAgent(workspace_root=_PROJECT_ROOT)

    def test_dedicated_sandbox_instance(self):
        self.assertIsNotNone(self.agent.sandbox)
        self.assertEqual(self.agent.sandbox.workspace_root, _PROJECT_ROOT)

    def test_destructive_safety_gate(self):
        # Destructive commands
        dangerous = [
            "rm -rf /",
            "Remove-Item -Recurse -Force src",
            "del /s /q *.py",
            "rmdir /s /q build",
            "git reset --hard HEAD~1",
            "git clean -fd",
        ]
        for cmd in dangerous:
            self.assertTrue(
                bool(_DESTRUCTIVE_PATTERN.search(cmd)),
                f"Failed to catch destructive command: {cmd}",
            )
            is_safe, warn = self.agent._check_safety("bash__run_script", {"command": cmd})
            self.assertFalse(is_safe, f"Should have blocked: {cmd}")
            self.assertIn("SAFETY INTERCEPTION", warn)

        # Benign commands
        benign = [
            "Get-ChildItem -Path src",
            "cat README.md",
            "git status",
            "python --version",
            "pytest tests",
        ]
        for cmd in benign:
            self.assertFalse(
                bool(_DESTRUCTIVE_PATTERN.search(cmd)),
                f"Falsely flagged benign command: {cmd}",
            )
            is_safe, warn = self.agent._check_safety("bash__run_script", {"command": cmd})
            self.assertTrue(is_safe, f"Should have permitted: {cmd}")
            self.assertIsNone(warn)


class TestRegistryIntegration(unittest.TestCase):
    def test_spawn_dev_agent_registered(self):
        tool = find_tool_by_name("spawn_dev_agent")
        self.assertIsNotNone(tool, "spawn_dev_agent must be registered in BUILTIN_TOOL_SPECS")
        self.assertEqual(tool.get("behavior"), "NON_BLOCKING")
        params = tool.get("parameters", {}).get("properties", {})
        self.assertIn("goal", params)


class TestLiveSessionToolActionCycleBreaker(unittest.IsolatedAsyncioTestCase):
    async def test_live_engine_loopguard_suppresses_identical_repetition(self):
        from speech.frontend_engine import LiveSessionEngine, HeadlessSessionUI
        from types import SimpleNamespace

        engine = LiveSessionEngine(ui=HeadlessSessionUI())

        # Mock fc
        fc1 = SimpleNamespace(name="whatsapp__search_contacts", args={"query": "potta"}, id="c1")
        fc2 = SimpleNamespace(name="whatsapp__search_contacts", args={"query": "potta"}, id="c2")
        fc3 = SimpleNamespace(name="whatsapp__search_contacts", args={"query": "potta"}, id="c3")

        # Dispatches 1 and 2
        await engine.dispatch_tool_call(fc1)
        await engine.dispatch_tool_call(fc2)

        # 3rd identical call must be blocked by ActionCycleBreaker
        resp = await engine.dispatch_tool_call(fc3)
        res_data = resp.response.get("result", {})
        self.assertTrue(res_data.get("loop_blocked"))
        self.assertEqual(res_data.get("status"), "repeated_call_suppressed")
        self.assertIn("identical parameters was already executed", res_data.get("output", ""))

    async def test_live_engine_loopguard_burst_rate_limit(self):
        from speech.frontend_engine import LiveSessionEngine, HeadlessSessionUI
        from types import SimpleNamespace

        engine = LiveSessionEngine(ui=HeadlessSessionUI())

        for i in range(4):
            fc = SimpleNamespace(name="locate_file", args={"pattern": f"variant_{i}"}, id=f"c_{i}")
            await engine.dispatch_tool_call(fc)

        # 5th call to locate_file within 10s must trigger burst limiter
        fc_burst = SimpleNamespace(name="locate_file", args={"pattern": "variant_5"}, id="c_5")
        resp = await engine.dispatch_tool_call(fc_burst)
        res_data = resp.response.get("result", {})
        self.assertTrue(res_data.get("loop_blocked"))
        self.assertEqual(res_data.get("status"), "rate_limit_exceeded")
        self.assertIn("Search limit reached", res_data.get("output", ""))


if __name__ == "__main__":
    unittest.main()

