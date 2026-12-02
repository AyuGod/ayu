"""
Tests for Option A Programmatic Tool Calling & Persistent Stateful Python Kernel (`ayu_exec_code`).
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

_TEST_DIR = Path(__file__).resolve().parent
_PROJECT_ROOT = _TEST_DIR.parent
_SRC = _PROJECT_ROOT / "src"
for _p in (_SRC, _PROJECT_ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from tools.registry.dispatcher import dispatch_tool


class TestProgrammaticPythonKernel(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="ayu_kernel_test_"))
        (self.temp_dir / "sample.txt").write_text("alpha\nbeta\ngamma\n", encoding="utf-8")

    async def asyncTearDown(self):
        await dispatch_tool("ayu_exec_code", {"code": "pass", "reset": True}, context={"workspace_root": self.temp_dir, "session_id": "test_kern"})
        import shutil
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    async def test_state_persists_across_cells_and_resets(self):
        ctx = {"workspace_root": self.temp_dir, "session_id": "test_persist", "task_id": "test_persist", "tool_scope": "dev"}
        r1 = await dispatch_tool("ayu_exec_code", {"code": "x_val = 21\ny_val = 2\nprint(x_val * y_val)"}, context=ctx)
        self.assertTrue(r1["success"], r1)
        self.assertIn("42", r1["output"])

        r2 = await dispatch_tool("ayu_exec_code", {"code": "print(x_val + y_val)"}, context=ctx)
        self.assertTrue(r2["success"], r2)
        self.assertIn("23", r2["output"])

        r3 = await dispatch_tool("ayu_exec_code", {"code": "print('x_val' in globals())", "reset": True}, context=ctx)
        self.assertTrue(r3["success"])
        self.assertIn("False", r3["output"])

    async def test_ayu_tools_rpc_and_failure_hints(self):
        ctx = {"workspace_root": self.temp_dir, "session_id": "test_rpc", "task_id": "test_rpc", "tool_scope": "dev"}
        code = (
            "from ayu_tools import read_file, write_file, json_parse\n"
            "res = read_file(path='sample.txt')\n"
            "assert res['success'] is True\n"
            "w = write_file(path='out.json', content='{\"ok\": true}')\n"
            "parsed = json_parse('{\"k\": 9}')\n"
            "print('READ:', res['total_lines'], 'PARSED:', parsed['k'])\n"
        )
        r = await dispatch_tool("ayu_exec_code", {"code": code}, context=ctx)
        self.assertTrue(r["success"], r)
        self.assertGreaterEqual(r["tool_calls_made"], 2)
        self.assertIn("READ: 3 PARSED: 9", r["output"])
        self.assertTrue((self.temp_dir / "out.json").is_file())

        # Failure hint on bad import
        bad = await dispatch_tool("ayu_exec_code", {"code": "from ayu_tools import nonexistent_fn"}, context=ctx)
        self.assertFalse(bad["success"])
        self.assertIn("not available inside ayu_tools", bad.get("hint", ""))

    async def test_large_stdout_spills_to_disk(self):
        ctx = {"workspace_root": self.temp_dir, "session_id": "test_spill", "task_id": "test_spill", "tool_scope": "dev"}
        r = await dispatch_tool("ayu_exec_code", {"code": "print('A' * 65000)"}, context=ctx)
        self.assertTrue(r["success"], r)
        self.assertTrue(r.get("truncated"))
        spill_path = Path(r["stdout_spill_path"])
        self.assertTrue(spill_path.is_file())
        self.assertGreaterEqual(len(spill_path.read_text(encoding="utf-8")), 65000)


if __name__ == "__main__":
    unittest.main()

