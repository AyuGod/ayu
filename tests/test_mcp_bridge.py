"""
Comprehensive test suite for AYU Universal MCP Bridge & Multi-Server Manager.
Verifies:
1. Configuration-driven loading and auto-discovery from mcp_config.json.
2. Official MCP Python SDK StdioServerParameters & ClientSession integration.
3. Universal GenericMCPBridge connecting dynamically to any server.
4. Custom Code Sandbox tool (Python and Bash execution) with stdout/stderr logs.
5. Unified Tool Aggregation across MCP servers and Sandbox (Gemini, OpenAI, Anthropic schemas).
6. Double-underscore namespace prefixing and multi-variant resolution.
7. Autonomous Agent Loop routing and error feedback for self-correction.
8. Central registry injection and Gemini Live session integration.
"""

import asyncio
import unittest
from unittest.mock import MagicMock

from tools.mcp.code_sandbox import CodeSandboxTool
from tools.mcp.bridge import (
    GenericMCPBridge,
    MCPBridgeManager,
    MCPConfigRegistry,
    MCPServerConfig,
    convert_mcp_schema_to_gemini,
    mcp_tool_to_anthropic_declaration,
    mcp_tool_to_gemini_declaration,
    mcp_tool_to_openai_declaration,
)
from tools.mcp.mcp_manager import MCPManager, get_mcp_manager
from tools.registry.tool import (
    fetch_active_tool_declarations,
    find_tool_by_name,
)


class TestGenericMCPBridge(unittest.IsolatedAsyncioTestCase):
    """Test suite for universal, dynamic GenericMCPBridge components."""

    def setUp(self):
        MCPManager.reset_instance()

    async def asyncTearDown(self):
        """Ensures global singleton manager is shut down after each test to release loop resources."""
        mgr = get_mcp_manager()
        try:
            await mgr.shutdown()
        except Exception:
            pass
        MCPManager.reset_instance()

    def test_config_registry_loading(self):
        """Verifies loading configurations dynamically from mcp_config.json."""
        registry = MCPConfigRegistry()
        servers = registry.list_servers()
        self.assertGreaterEqual(len(servers), 2)

        win_cfg = registry.get_server("windows-mcp")
        wa_cfg = registry.get_server("whatsapp")

        assert win_cfg is not None
        assert wa_cfg is not None
        self.assertIsNotNone(win_cfg)
        self.assertIsNotNone(wa_cfg)
        self.assertTrue(win_cfg.enabled)
        self.assertTrue(wa_cfg.enabled)
        self.assertEqual(win_cfg.prefix, "windows_mcp__")
        self.assertEqual(wa_cfg.prefix, "whatsapp__")

    def test_multi_model_schema_converters(self):
        """Tests converting MCP JSON schemas to Gemini, OpenAI, and Anthropic formats."""
        mcp_tool = {
            "name": "create_issue",
            "description": "Creates a GitHub issue.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Issue title"},
                    "labels": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["title"],
            },
        }

        # 1. Gemini format
        gemini_decl = mcp_tool_to_gemini_declaration(mcp_tool, prefix="github__", use_prefixed_name=True)
        self.assertEqual(gemini_decl["name"], "github__create_issue")
        self.assertEqual(gemini_decl["parameters"]["type"], "OBJECT")
        self.assertIn("title", gemini_decl["parameters"]["properties"])
        self.assertEqual(gemini_decl["parameters"]["properties"]["title"]["type"], "STRING")

        # 2. OpenAI format
        openai_decl = mcp_tool_to_openai_declaration(mcp_tool, prefix="github__", use_prefixed_name=True)
        self.assertEqual(openai_decl["type"], "function")
        self.assertEqual(openai_decl["function"]["name"], "github__create_issue")
        self.assertIn("title", openai_decl["function"]["parameters"]["properties"])

        # 3. Anthropic format
        anthropic_decl = mcp_tool_to_anthropic_declaration(mcp_tool, prefix="github__", use_prefixed_name=True)
        self.assertEqual(anthropic_decl["name"], "github__create_issue")
        self.assertIn("input_schema", anthropic_decl)

    async def test_code_sandbox_execution(self):
        """Tests the CodeSandboxTool executing Python and shell commands."""
        sandbox = CodeSandboxTool()
        tools = sandbox.tools
        tool_names = [t["name"] for t in tools]
        self.assertIn("bash__run_script", tool_names)
        self.assertIn("python__run_script", tool_names)

        # Test Python execution
        py_res = await sandbox.execute_python("print('Sandbox Python is OK')\nx = 10 * 5\nprint(f'x={x}')")
        self.assertTrue(py_res["success"])
        self.assertEqual(py_res["exit_code"], 0)
        self.assertIn("x=50", py_res["stdout"])

        # Test Bash / PowerShell execution
        cmd_res = await sandbox.execute_bash("echo 'Sandbox Shell is OK'")
        self.assertTrue(cmd_res["success"])
        self.assertIn("Sandbox Shell is OK", cmd_res["stdout"])

        # Test error capturing for self-correction
        err_res = await sandbox.execute_python("raise ValueError('Intentional self-correction test')")
        self.assertFalse(err_res["success"])
        self.assertIsNotNone(err_res["error"])
        self.assertIn("ValueError", err_res["output"])

    async def test_generic_mcp_bridge_official_sdk_connection(self):
        """Tests real stdio connection, tool discovery, and execution via official MCP SDK."""
        registry = MCPConfigRegistry()
        cfg = registry.get_server("windows-mcp")
        assert cfg is not None
        self.assertIsNotNone(cfg)

        bridge = GenericMCPBridge(cfg)
        ok = await bridge.connect()
        self.assertTrue(ok, f"Failed to connect to {cfg.name}")
        self.assertTrue(bridge.is_connected)

        tools = bridge.cached_tools
        self.assertGreaterEqual(len(tools), 20)
        tool_names = [t["name"] for t in tools]
        self.assertIn("ControlStatus", tool_names)
        self.assertIn("Click", tool_names)

        # Test dynamic Pythonic proxy call
        status = await bridge.ControlStatus()
        self.assertTrue(status["success"])
        self.assertEqual(status["tool"], "ControlStatus")
        self.assertIn("state", status["output"])

        # Test canonical resolver with double underscore and single underscore
        self.assertEqual(bridge.resolve_canonical_name("windows_mcp__Click"), "Click")
        self.assertEqual(bridge.resolve_canonical_name("windows_Click"), "Click")
        self.assertEqual(bridge.resolve_canonical_name("Click"), "Click")

        await bridge.disconnect()
        self.assertFalse(bridge.is_connected)

    async def test_aggregated_tool_schemas_and_routing(self):
        """Tests aggregating all MCP clients + Code Sandbox into unified schemas and routing."""
        mgr = MCPBridgeManager()
        try:
            await mgr.initialize()

            # 1. Aggregated tools in Gemini format
            gemini_tools = await mgr.get_aggregated_tools(format_type="gemini", include_sandbox=True)
            self.assertGreaterEqual(len(gemini_tools), 30)
            g_names = [t["name"] for t in gemini_tools]
            self.assertIn("windows_mcp__ControlStatus", g_names)
            self.assertIn("whatsapp__search_contacts", g_names)
            self.assertIn("python__run_script", g_names)
            self.assertIn("bash__run_script", g_names)

            # 2. Aggregated tools in OpenAI format
            openai_tools = await mgr.get_aggregated_tools(format_type="openai", include_sandbox=True)
            o_names = [t["function"]["name"] for t in openai_tools]
            self.assertIn("windows_mcp__Click", o_names)
            self.assertIn("python__run_script", o_names)

            # 3. Route destination tests
            dest_mcp = mgr.route_tool_destination("windows_mcp__ControlStatus")
            self.assertEqual(dest_mcp[0], "windows-mcp")
            self.assertEqual(dest_mcp[1], "ControlStatus")

            dest_sandbox = mgr.route_tool_destination("python__run_script")
            self.assertEqual(dest_sandbox[0], "sandbox")

            # 4. Dispatch tool to sandbox
            py_call_res = await mgr.dispatch_tool("python__run_script", {"code": "print('Dynamic agent dispatch!')"})
            self.assertTrue(py_call_res["success"])
            self.assertIn("Dynamic agent dispatch!", py_call_res["stdout"])

            # 5. Dispatch tool to MCP
            mcp_call_res = await mgr.dispatch_tool("windows_mcp__ControlStatus", {})
            self.assertTrue(mcp_call_res["success"])
            self.assertEqual(mcp_call_res["routed_to"], "windows-mcp")

            # 6. Self-correction error feedback on unknown tool
            unknown_res = await mgr.dispatch_tool("nonexistent__action", {})
            self.assertFalse(unknown_res["success"])
            self.assertTrue(unknown_res["is_error"])
            self.assertIn("Inspect aggregated tools", unknown_res["output"])
        finally:
            await mgr.shutdown()

    async def test_mcp_manager_singleton_and_ayu_registry(self):
        """Tests the MCPManager facade and injection into AYU's central registry."""
        manager = get_mcp_manager()
        try:
            # Dynamic attribute access (manager.<any_server_name>)
            self.assertIsNotNone(manager.windows_mcp)
            self.assertIsNotNone(manager.whatsapp)

            # Register tools into AYU registry asynchronously
            count = await manager.register_tools_into_registry_async()
            self.assertGreater(count, 30)

            from tools.registry.tool import fetch_raw_tool_declarations
            raw_active = fetch_raw_tool_declarations()
            raw_names = [t["name"] for t in raw_active]
            self.assertIn("windows_mcp__Click", raw_names)
            self.assertIn("whatsapp__send_message", raw_names)
            self.assertIn("python__run_script", raw_names)

            active = fetch_active_tool_declarations()
            active_names = [t["name"] for t in active]
            self.assertIn("python__run_script", active_names)
            self.assertIn("tool_search", active_names)
            self.assertIn("tool_describe", active_names)
            self.assertIn("tool_call", active_names)
            self.assertNotIn("windows_mcp__Click", active_names)
            self.assertNotIn("whatsapp__send_message", active_names)
        finally:
            await manager.shutdown()

    async def test_live_session_tool_dispatch(self):
        """Simulates AYU LiveSessionEngine dispatching an aggregated MCP / Sandbox tool call."""
        from speech.live_session_main import LiveSessionEngine, HeadlessSessionUI

        engine = LiveSessionEngine(ui=HeadlessSessionUI())
        mock_fc = MagicMock()
        mock_fc.name = "windows_mcp__ControlStatus"
        mock_fc.args = {}
        mock_fc.id = "call_test_universal"

        response = await engine.dispatch_tool_call(mock_fc)
        self.assertEqual(response.name, "windows_mcp__ControlStatus")
        self.assertEqual(response.id, "call_test_universal")
        self.assertIn("result", response.response or {})

    async def test_process_reaper_tree_termination(self):
        """Tests that ProcessReaper aggressively terminates subprocesses and avoids zombies."""
        import subprocess
        import sys
        import time
        from tools.mcp.bridge.process_reaper import get_process_reaper

        reaper = get_process_reaper()
        cmd = ["powershell", "-NoProfile", "-Command", "Start-Sleep -Seconds 30"] if sys.platform == "win32" else ["sleep", "30"]
        proc = subprocess.Popen(cmd)
        pid = proc.pid
        reaper.register(pid, "test_sleep")

        # Verify process is running
        self.assertTrue(proc.poll() is None)

        # Terminate tree via reaper
        reaper.terminate_tree(pid)
        time.sleep(0.3)

        # Verify process is dead
        self.assertIsNotNone(proc.poll())
        self.assertNotIn(pid, reaper._tracked_pids)

    async def test_cross_event_loop_bridge_resilience(self):
        """
        Critical regression test: Verifies GenericMCPBridge recovers gracefully across closed event loops.
        Simulates:
        1. Bridge connecting in an active loop.
        2. Simulating that loop closing / session loop becoming stale.
        3. Executing call_tool on the new active loop must auto-reconnect and succeed.
        """
        registry = MCPConfigRegistry()
        win_cfg = registry.get_server("windows-mcp")
        assert win_cfg is not None
        self.assertIsNotNone(win_cfg)
        bridge = GenericMCPBridge(win_cfg)

        # 1. Connect normally in current loop
        ok = await bridge.connect()
        self.assertTrue(ok)
        self.assertTrue(bridge.is_connected)

        # Disconnect cleanly to wind down the first process
        await bridge.disconnect()
        self.assertFalse(bridge.is_connected)

        # 2. Simulate stale session reference bound to an already-closed event loop
        dummy_loop = asyncio.new_event_loop()
        dummy_loop.close()
        bridge._session = MagicMock()
        bridge._session_loop = dummy_loop

        # 3. is_connected must immediately report False (stale/closed loop detected)
        self.assertFalse(bridge.is_connected)

        # 4. Calling a tool must auto-detect the stale session, reconnect on the active loop, and succeed
        res = await bridge.call_tool("ControlStatus", {})
        self.assertTrue(res.get("success", False))
        self.assertIn("ready", res.get("output", "").lower())
        self.assertTrue(bridge.is_connected)

        # 5. Clean shutdown
        await bridge.disconnect()


if __name__ == "__main__":
    unittest.main()
