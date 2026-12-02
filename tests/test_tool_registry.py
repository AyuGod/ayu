"""
Comprehensive unit tests for Tool Registry (voice_tools, dev_tools, tool.py).
"""

from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
import unittest
from pathlib import Path

# Ensure src is on sys.path
import sys
_TEST_DIR = Path(__file__).resolve().parent
_PROJECT_ROOT = _TEST_DIR.parent
_SRC = _PROJECT_ROOT / "src"
for _p in (_SRC, _PROJECT_ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from helpers.agent.tools.file_workspace import (
    execute_edit_file,
    execute_read_file,
    execute_search_files,
    execute_write_file,
)
from tools.registry.dispatcher import (
    ToolDispatcher,
    dispatch_tool,
    get_tool_dispatcher,
    register_tool_handler,
    unregister_tool_handler,
)
from tools.registry.registry import registry
from tools.registry.tool import find_tool, get_tools


class TestToolRegistryArchitecture(unittest.TestCase):
    def test_voice_tools_defined(self):
        registry.discover_builtin_tools()
        names = set(registry.list_names(scope="voice", source="voice"))
        expected = {"system_status", "screen_process", "save_memory", "recall_memory", "undo", "spawn_dev_agent"}
        self.assertTrue(expected.issubset(names))

    def test_dev_tools_defined(self):
        registry.discover_builtin_tools()
        names = set(registry.list_names(scope="all", source="native"))
        expected = {
            "read_file", "write_file", "edit_file", "search_web", "search_files",
            "bash__run_script", "python__run_script",
        }
        self.assertTrue(expected.issubset(names))

    def test_scope_filtering(self):
        voice_tools = get_tools(scope="voice")
        dev_tools = get_tools(scope="dev")

        # Voice session includes voice-specific tools and shared scope='all' tools (MCP + dev file tools)
        voice_names = {t["name"] for t in voice_tools}
        self.assertIn("spawn_dev_agent", voice_names)
        self.assertIn("read_file", voice_names)

        # Dev tools include dev-scoped tools and scope='all' tools, but NOT voice-only tools like spawn_dev_agent
        dev_names = {t["name"] for t in dev_tools}
        self.assertIn("read_file", dev_names)
        self.assertIn("edit_file", dev_names)
        self.assertNotIn("spawn_dev_agent", dev_names)

    def test_openai_format_conversion(self):
        openai_tools = get_tools(scope="dev", format_type="openai")
        self.assertGreaterEqual(len(openai_tools), 7)
        for t in openai_tools:
            self.assertEqual(t.get("type"), "function")
            self.assertIn("name", t.get("function", {}))
            self.assertIn("parameters", t.get("function", {}))

    def test_gemini_format_conversion(self):
        gemini_tools = get_tools(scope="voice", format_type="gemini")
        self.assertGreaterEqual(len(gemini_tools), 6)
        for t in gemini_tools:
            params = t.get("parameters", {})
            if "type" in params:
                self.assertEqual(params["type"], "OBJECT")


class TestDevFileTools(unittest.TestCase):
    def setUp(self):
        self.test_dir = Path(tempfile.mkdtemp(prefix="ayu_tool_test_"))

    def tearDown(self):
        if self.test_dir.exists():
            shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_write_and_read_file(self):
        target_file = self.test_dir / "subfolder" / "hello.py"
        content = "line1\nline2\nline3\nline4\nline5\n"

        # 1. Write file (auto-creates subfolder)
        res_w = execute_write_file(str(target_file), content)
        self.assertTrue(res_w["success"])
        self.assertTrue(target_file.exists())

        # 2. Read whole file
        res_r = execute_read_file(str(target_file))
        self.assertTrue(res_r["success"])
        self.assertEqual(res_r["total_lines"], 5)
        self.assertIn("1: line1", res_r["output"])

        # 3. Read slice (lines 2-4)
        res_slice = execute_read_file(str(target_file), start_line=2, end_line=4)
        self.assertTrue(res_slice["success"])
        self.assertEqual(res_slice["lines_returned"], 3)
        self.assertIn("2: line2", res_slice["output"])
        self.assertIn("4: line4", res_slice["output"])
        self.assertNotIn("5: line5", res_slice["output"])

    def test_edit_file(self):
        target_file = self.test_dir / "code.py"
        content = "def calculate():\n    value = 10\n    return value\n"
        execute_write_file(str(target_file), content)

        # 1. Successful exact replacement
        res_edit = execute_edit_file(
            str(target_file),
            target="value = 10",
            replacement="value = 42",
        )
        self.assertTrue(res_edit["success"])
        new_text = target_file.read_text(encoding="utf-8")
        self.assertIn("value = 42", new_text)

        # 2. Non-existent target fails gracefully
        res_fail = execute_edit_file(
            str(target_file),
            target="value = 999",
            replacement="value = 0",
        )
        self.assertFalse(res_fail["success"])
        self.assertIn("Target text not found", res_fail["output"])

    def test_search_files(self):
        (self.test_dir / "a.txt").write_text("Hello alpha world", encoding="utf-8")
        (self.test_dir / "b.py").write_text("def find_alpha(): pass", encoding="utf-8")
        (self.test_dir / "c.txt").write_text("Nothing here", encoding="utf-8")

        res = execute_search_files(pattern="alpha", path=str(self.test_dir), workspace_root=self.test_dir)
        self.assertTrue(res["success"])
        self.assertEqual(res["count"], 2)


class TestAsyncDispatcher(unittest.IsolatedAsyncioTestCase):
    async def test_dispatch_write_and_read(self):
        temp_dir = Path(tempfile.mkdtemp(prefix="ayu_disp_test_"))
        try:
            fpath = str(temp_dir / "test.txt")
            # Write via dispatcher
            res_w = await dispatch_tool("write_file", {"path": fpath, "content": "alpha\nbeta\ngamma"})
            self.assertTrue(res_w["success"])

            # Read via dispatcher
            res_r = await dispatch_tool("read_file", {"path": fpath, "start_line": 2, "end_line": 2})
            self.assertTrue(res_r["success"])
            self.assertIn("2: beta", res_r["output"])
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    async def test_dispatch_system_status(self):
        res = await dispatch_tool("system_status", {})
        self.assertTrue(res["success"])
        self.assertIn("cpu_percent", res)
        self.assertIn("ram_percent", res)
        self.assertIn("platform", res)
        self.assertIn("Host Status", res["output"])

    async def test_dispatch_undo(self):
        res = await dispatch_tool("undo", {})
        self.assertTrue(res["success"])
        self.assertEqual(res["status"], "ok")

    async def test_dispatch_memory_tools_with_mock(self):
        class MockMemory:
            def __init__(self):
                self.store = {}
            def save_memory(self, key, value, target="operator", section="", category=""):
                self.store[f"{target}/{key}"] = value
                return {"saved": True}
            def recall_memory(self, query):
                matches = [f"{k}: {v}" for k, v in self.store.items() if query.lower() in k.lower() or query.lower() in v.lower()]
                return {"matches": "\n".join(matches)}

        mem = MockMemory()
        ctx = {"memory": mem}

        # Save memory
        save_res = await dispatch_tool(
            "save_memory",
            {"target": "operator", "key": "Name", "value": "AyuOperator"},
            context=ctx,
        )
        self.assertTrue(save_res["success"])
        self.assertEqual(save_res["saved"], "operator/Name")

        # Recall memory
        recall_res = await dispatch_tool(
            "recall_memory",
            {"query": "AyuOperator"},
            context=ctx,
        )
        self.assertTrue(recall_res["success"])
        self.assertIn("AyuOperator", recall_res["output"])

    async def test_dispatch_custom_handler(self):
        async def custom_echo_handler(args, context):
            return {"echo": args.get("msg", ""), "success": True, "output": f"Echo: {args.get('msg')}"}

        register_tool_handler("custom_echo_tool", custom_echo_handler)
        try:
            res = await dispatch_tool("custom_echo_tool", {"msg": "hello_ayu"})
            self.assertTrue(res["success"])
            self.assertEqual(res["echo"], "hello_ayu")
        finally:
            unregister_tool_handler("custom_echo_tool")

        # After unregister, custom_echo_tool falls back to MCP or error
        res_post = await dispatch_tool("custom_echo_tool", {})
        # Not recognized by voice/dev, falls to MCP and returns false/handled
        self.assertFalse(res_post.get("success", True) and "custom_echo_tool" in res_post.get("echo", ""))

    async def test_live_session_dispatch_voice_tool(self):
        from unittest.mock import MagicMock
        from speech.frontend_engine import LiveSessionEngine, HeadlessSessionUI

        engine = LiveSessionEngine(ui=HeadlessSessionUI())
        mock_fc = MagicMock()
        mock_fc.name = "system_status"
        mock_fc.args = {}
        mock_fc.id = "call_voice_status"

        response = await engine.dispatch_tool_call(mock_fc)
        self.assertEqual(response.name, "system_status")
        self.assertEqual(response.id, "call_voice_status")
        self.assertIn("result", response.response)
        result = response.response["result"]
        self.assertTrue(result["success"])
        self.assertIn("cpu_percent", result)

    async def test_tool_dispatcher_singleton(self):
        dispatcher = get_tool_dispatcher()
        self.assertIsInstance(dispatcher, ToolDispatcher)
        status = await dispatcher.dispatch("system_status", {})
        self.assertTrue(status["success"])


class TestSelfRegisteringRegistry(unittest.IsolatedAsyncioTestCase):
    def test_builtin_discovery_and_check_fn(self):
        from tools.registry.registry import registry

        count = registry.discover_builtin_tools()
        self.assertGreaterEqual(count, 30)

        registry.register(
            "temp_gated_tool",
            schema={"name": "temp_gated_tool", "description": "Gated", "parameters": {"type": "object", "properties": {}}},
            handler=lambda args, ctx=None: {"success": True},
            scope="dev",
            check_fn=lambda: False,
        )
        try:
            dev_names = {t["name"] for t in get_tools(scope="dev")}
            self.assertNotIn("temp_gated_tool", dev_names)
        finally:
            registry.unregister("temp_gated_tool")

    async def test_self_registered_sync_and_async_dispatch(self):
        from tools.registry.registry import registry

        def _sync_tool(args, context=None):
            return {"success": True, "mode": "sync", "val": args.get("x")}

        async def _async_tool(args, context=None):
            return {"success": True, "mode": "async", "val": args.get("x")}

        registry.register(
            "temp_sync_self_tool",
            schema={"name": "temp_sync_self_tool", "description": "Sync", "parameters": {"type": "object", "properties": {}}},
            handler=_sync_tool,
            scope="all",
        )
        registry.register(
            "temp_async_self_tool",
            schema={"name": "temp_async_self_tool", "description": "Async", "parameters": {"type": "object", "properties": {}}},
            handler=_async_tool,
            scope="all",
        )
        try:
            res_s = await dispatch_tool("temp_sync_self_tool", {"x": 1})
            self.assertTrue(res_s["success"])
            self.assertEqual(res_s["mode"], "sync")
            self.assertEqual(res_s["val"], 1)

            res_a = await dispatch_tool("temp_async_self_tool", {"x": 2})
            self.assertTrue(res_a["success"])
            self.assertEqual(res_a["mode"], "async")
            self.assertEqual(res_a["val"], 2)
        finally:
            registry.unregister("temp_sync_self_tool")
            registry.unregister("temp_async_self_tool")


if __name__ == "__main__":
    unittest.main()

