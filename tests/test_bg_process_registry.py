"""
Tests for Background Process Execution & Continuous Monitoring
(`bash__run_script(background=True)` + `manage_process` + watch circuit breakers).
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_TEST_DIR = Path(__file__).resolve().parent
_PROJECT_ROOT = _TEST_DIR.parent
_SRC = _PROJECT_ROOT / "src"
for _p in (_SRC, _PROJECT_ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from tools.registry.bg_process_registry import BackgroundProcessRegistry
from tools.registry.dispatcher import dispatch_tool


class TestBgProcessRegistry(unittest.IsolatedAsyncioTestCase):
    async def test_spawn_poll_log_wait_via_dispatcher(self):
        events = []
        cmd = f'& "{sys.executable}" -c "import time; print(\'step1\', flush=True); time.sleep(0.2); print(\'step2\', flush=True)"' if sys.platform == "win32" else f'"{sys.executable}" -c "import time; print(\'step1\', flush=True); time.sleep(0.2); print(\'step2\', flush=True)"'
        res = await dispatch_tool(
            "bash__run_script",
            {
                "command": cmd,
                "background": True,
                "notify_on_complete": True,
            },
            context={"on_process_event": events.append, "tool_scope": "voice"},
        )
        self.assertTrue(res["success"], res)
        sid = res["session_id"]

        wait_res = await dispatch_tool("manage_process", {"action": "wait", "session_id": sid, "timeout": 10})
        self.assertTrue(wait_res["success"], wait_res)
        self.assertTrue(wait_res["exited"])

        log_res = await dispatch_tool("manage_process", {"action": "log", "session_id": sid})
        self.assertTrue(log_res["success"])
        self.assertIn("step1", log_res["output"])
        self.assertIn("step2", log_res["output"])
        self.assertTrue(any(e.get("type") == "process_completed" for e in events))

    async def test_interactive_stdin_and_kill_cleanup(self):
        py_code = "import sys; line = sys.stdin.readline().strip(); print('GOT:' + line, flush=True); import time; time.sleep(10)"
        cmd = f'& "{sys.executable}" -u -c "{py_code}"' if sys.platform == "win32" else f'"{sys.executable}" -u -c "{py_code}"'
        res = await dispatch_tool("bash__run_script", {"command": cmd, "background": True})
        self.assertTrue(res["success"], res)
        sid = res["session_id"]

        sub_res = await dispatch_tool("manage_process", {"action": "submit", "session_id": sid, "data": "hello_ayu"})
        self.assertTrue(sub_res["success"])

        import asyncio
        seen_output = ""
        for _ in range(25):
            await asyncio.sleep(0.2)
            poll_res = await dispatch_tool("manage_process", {"action": "poll", "session_id": sid})
            seen_output += poll_res.get("output", "")
            if "GOT:hello_ayu" in seen_output:
                break
        self.assertIn("GOT:hello_ayu", seen_output)

        kill_res = await dispatch_tool("manage_process", {"action": "kill", "session_id": sid})
        self.assertTrue(kill_res["success"])
        self.assertEqual(kill_res["status"], "killed")

    def test_watch_pattern_strike_circuit_breaker(self):
        reg = BackgroundProcessRegistry()
        hits = []
        cmd = (
            f'& "{sys.executable}" -c "for i in range(12): print(\'ERROR_EVENT\', flush=True)"'
            if sys.platform == "win32"
            else f'"{sys.executable}" -c "for i in range(12): print(\'ERROR_EVENT\', flush=True)"'
        )
        res = reg.spawn(
            cmd,
            watch_patterns=["ERROR_EVENT"],
            event_callback=hits.append,
        )
        self.assertTrue(res["success"])
        reg.wait(res["session_id"], timeout=10)
        # Per-session cooldown (15s) + strike limit (3) prevents flooding from 12 identical bursts
        self.assertEqual(len(hits), 1)
        reg.kill_all()


if __name__ == "__main__":
    unittest.main()

