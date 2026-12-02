"""
Tests for Deferred Tool Disclosure, Scope Isolation (voice/dev/all), BM25 Catalog Search,
Schema Normalization, Argument Validation, and End-to-End Bridge Dispatch.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

_TEST_DIR = Path(__file__).resolve().parent
_PROJECT_ROOT = _TEST_DIR.parent
_SRC = _PROJECT_ROOT / "src"
for _p in (_SRC, _PROJECT_ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from tools.registry.arg_validator import normalize_json_schema, validate_bridge_call_args
from tools.registry.catalog_index import (
    BRIDGE_TOOL_NAMES,
    build_tool_catalog,
    render_deferred_manifest,
    search_tool_catalog,
)
from tools.registry.deferred_router import (
    ToolDeferralConfig,
    assemble_scoped_tools,
)
from tools.registry.dispatcher import dispatch_tool
from tools.registry.tool import (
    ensure_mcp_tools_loaded,
    fetch_active_tool_declarations,
    fetch_raw_tool_declarations,
    find_tool,
    find_tool_declaration,
    get_tools,
)
from tools.registry.registry import registry


class TestDeferredToolDisclosure(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        registry.discover_builtin_tools()
        ensure_mcp_tools_loaded()

    def test_voice_keeps_all_voice_tools_and_excludes_rea(self):
        voice_deferred = fetch_active_tool_declarations()
        voice_names = {t["name"] for t in voice_deferred}

        # Every daily voice tool must stay always loaded
        for vt_name in registry.list_names(scope="voice", source="voice"):
            self.assertIn(vt_name, voice_names)

        # Essential shared + clarify + manage_process + dronzer + 3 bridges stay visible
        for req in ("clarify", "read_file", "write_file", "edit_file", "locate_file", "bash__run_script", "manage_process", "dronzer_execute", *BRIDGE_TOOL_NAMES):
            self.assertIn(req, voice_names)

        # Cached external MCP tools are deferred and REA tools are strictly excluded
        self.assertNotIn("whatsapp__send_message", voice_names)
        self.assertNotIn("windows_mcp__Click", voice_names)
        self.assertFalse(any(n.startswith("rea__") for n in voice_names))

        # Verify significant payload size reduction vs raw
        raw_voice = fetch_raw_tool_declarations(scope="voice", format_type="gemini")
        raw_bytes = len(json.dumps(raw_voice))
        def_bytes = len(json.dumps(voice_deferred))
        self.assertLess(def_bytes, raw_bytes * 0.70)

    def test_dev_scope_unlocks_rea_via_bridge_without_bloating(self):
        dev_tools = get_tools(scope="dev", format_type="openai", include_mcp=True, deferred=True)
        dev_names = {t["function"]["name"] for t in dev_tools}

        self.assertIn("patch_files", dev_names)
        self.assertIn("ayu_exec_code", dev_names)
        self.assertIn("workspace_checkpoint", dev_names)
        self.assertIn("clarify", dev_names)
        self.assertIn("tool_search", dev_names)
        self.assertNotIn("spawn_dev_agent", dev_names)
        self.assertNotIn("globe_control", dev_names)
        self.assertFalse(any(n.startswith("rea__") for n in dev_names))

        # Native tools must retain lowercase OpenAI parameter schemas & native metadata after MCP load
        native_bash = find_tool("bash__run_script")
        self.assertIsNotNone(native_bash)
        self.assertEqual(native_bash.get("tier"), "primary_native")
        for td in dev_tools:
            self.assertEqual(td["function"]["parameters"]["type"], "object")

    def test_bm25_rarest_gate_and_manifest_stability(self):
        raw_all = get_tools(scope="all", format_type="canonical", include_mcp=True, deferred=False)
        res1 = assemble_scoped_tools(raw_all, scope="dev", force_defer=True)
        res2 = assemble_scoped_tools(raw_all, scope="dev", force_defer=True)
        self.assertTrue(res1.activated)
        self.assertGreater(res1.deferred_count, 200)

        # Byte-stable listing for KV cache parity
        desc1 = next(t["description"] for t in res1.tool_defs if t["name"] == "tool_search")
        desc2 = next(t["description"] for t in res2.tool_defs if t["name"] == "tool_search")
        self.assertEqual(desc1, desc2)

        catalog = build_tool_catalog(res1.deferrable_defs)
        wa_hits = search_tool_catalog(catalog, "send whatsapp message", limit=5)
        self.assertTrue(any(h.name.startswith("whatsapp__") for h in wa_hits))

        # Tight budget gracefully degrades listing
        listing_tight, form = render_deferred_manifest(res1.deferrable_defs, max_tokens=200)
        self.assertIn(form, ("mixed", "groups", "none"))

    def test_normalize_gemini_schema_and_validation(self):
        decl = find_tool_declaration("whatsapp__send_message")
        self.assertIsNotNone(decl)
        norm = normalize_json_schema(decl["parameters"])
        self.assertEqual(norm["type"], "object")

        missing_err = validate_bridge_call_args("whatsapp__send_message", {}, lambda n: find_tool_declaration(n))
        self.assertIsNotNone(missing_err)
        self.assertIn("missing required", missing_err)

        ok_err = validate_bridge_call_args(
            "whatsapp__send_message",
            {"recipient": "+919999999999", "message": "hi"},
            lambda n: find_tool_declaration(n),
        )
        self.assertIsNone(ok_err)


class TestAsyncBridgeDispatch(unittest.IsolatedAsyncioTestCase):
    async def test_search_describe_and_voice_rea_block(self):
        s_res = await dispatch_tool("tool_search", {"queries": ["whatsapp send message"]}, context={"tool_scope": "voice"})
        self.assertTrue(s_res["success"])
        self.assertTrue(any(n.startswith("whatsapp__") for n in s_res["tools"]))

        # Voice scope must never find or invoke dev-only rea__ tools
        rea_search = await dispatch_tool("tool_search", {"queries": ["rea binary overview"]}, context={"tool_scope": "voice"})
        self.assertFalse(any(n.startswith("rea__") for n in rea_search["tools"]))

        rea_call = await dispatch_tool(
            "tool_call",
            {"calls": [{"name": "rea__binary_overview", "arguments": {}}]},
            context={"tool_scope": "voice"},
        )
        self.assertFalse(rea_call["success"])

        # Dev scope finds rea__ and describes normalized parameters
        dev_search = await dispatch_tool("tool_search", {"queries": ["binary_overview"]}, context={"tool_scope": "dev"})
        self.assertIn("rea__binary_overview", dev_search["tools"])

        desc_res = await dispatch_tool("tool_describe", {"names": ["whatsapp__send_message", "read_file"]}, context={"tool_scope": "voice"})
        self.assertIn("whatsapp__send_message", desc_res["tools"])
        self.assertEqual(desc_res["tools"]["whatsapp__send_message"]["parameters"]["type"], "object")
        self.assertIn("read_file", desc_res["errors"])

    async def test_tool_call_unwraps_through_dispatcher_pipeline(self):
        # High-risk external messaging still enforces CognitiveGate even via tool_call
        blocked = await dispatch_tool(
            "tool_call",
            {"calls": [{"name": "whatsapp__send_message", "arguments": {"recipient": "Alice", "message": "Hello"}}]},
            context={"tool_scope": "voice"},
        )
        self.assertFalse(blocked["success"])
        self.assertTrue(blocked.get("blocked_by_cognitive_gate"))
        self.assertEqual(blocked.get("bridged_tool"), "whatsapp__send_message")

        # Read-only external MCP tool unwraps through full dispatcher pipeline
        with patch("tools.registry.dispatcher.execute_mcp_tool", new_callable=AsyncMock) as mock_mcp:
            mock_mcp.return_value = {"success": True, "output": "OK", "status": "healthy"}
            res = await dispatch_tool(
                "tool_call",
                {"calls": [{"name": "windows_mcp__ControlStatus", "arguments": {}}]},
                context={"tool_scope": "voice"},
            )
            self.assertTrue(res["success"], res)
            mock_mcp.assert_awaited_once_with(
                name="windows_mcp__ControlStatus",
                args={},
            )

    async def test_clarify_tool_execution(self):
        res = await dispatch_tool("clarify", {"question": "Which file do you mean?", "options": ["src/a.py", "src/b.py"]})
        self.assertTrue(res["success"])
        self.assertTrue(res["requires_user_reply"])
        self.assertIn("Which file do you mean?", res["output"])


if __name__ == "__main__":
    unittest.main()

