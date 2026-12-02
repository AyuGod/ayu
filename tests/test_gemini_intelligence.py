"""
Unit and Integration Tests for AYU Gemini Intelligence Helper Subsystem.
Tests spatial context injection, pre-flight parameter interception,
native fast file location, and in-flight micro-reflection self-healing.
"""

from __future__ import annotations

import asyncio
import os
import sys
import unittest
from pathlib import Path

# Add src and project root to sys.path
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_SRC = _PROJECT_ROOT / "src"
for p in (_SRC, _PROJECT_ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from helpers.ai.context import (
    find_workspace_root,
    get_runtime_context,
    render_spatial_context_prompt,
)
from helpers.ai.interceptor import (
    auto_anchor_path,
    pre_flight_intercept,
    sanitize_powershell_command,
)
from helpers.ai.locator import (
    locate_file_hierarchy,
    scan_directory,
)
from helpers.ai.micro_reflection import (
    distill_spoken_output,
    micro_reflect_and_heal,
)
from tools.registry.dispatcher import dispatch_tool


class TestGeminiIntelligence(unittest.TestCase):
    """Verifies the core intelligence helper modules."""

    def test_find_workspace_root(self):
        root = find_workspace_root()
        self.assertTrue(root.is_dir())
        self.assertTrue((root / "requirements.txt").is_file() or (root / "src").is_dir())

    def test_get_runtime_context(self):
        ctx = get_runtime_context()
        self.assertIn("workspace_root", ctx)
        self.assertIn("user_home", ctx)
        self.assertIn("platform", ctx)
        self.assertTrue(Path(ctx["workspace_root"]).is_dir())
        self.assertTrue(Path(ctx["user_home"]).is_dir())

    def test_render_spatial_context_prompt(self):
        prompt = render_spatial_context_prompt()
        self.assertIn("Active Workspace Root", prompt)
        self.assertIn("User Home Directory", prompt)
        self.assertIn("Execution Directive", prompt)

    def test_auto_anchor_path(self):
        ws = str(_PROJECT_ROOT)
        # Relative path must anchor to workspace
        rel_path = "src/tools/mcp/mcp_config.json"
        anchored = auto_anchor_path(rel_path, ws)
        self.assertEqual(anchored, str((_PROJECT_ROOT / rel_path).resolve()))

        # Absolute path must remain intact
        abs_path = str((_PROJECT_ROOT / rel_path).resolve())
        self.assertEqual(auto_anchor_path(abs_path, ws), abs_path)

        # URLs must remain untouched
        url = "https://google.com"
        self.assertEqual(auto_anchor_path(url, ws), url)

    def test_sanitize_powershell_command(self):
        ws = "Z:\\A.Y.U.bkp"
        # Unbounded recursive search must be anchored with -Path
        raw_cmd = "Get-ChildItem -Recurse -Filter '*mcpbignore*'"
        sanitized = sanitize_powershell_command(raw_cmd, ws)
        self.assertIn("-Path 'Z:\\A.Y.U.bkp'", sanitized)
        self.assertIn("-ErrorAction SilentlyContinue", sanitized)

        # Command with an existing explicit path must NOT be doubled
        explicit_cmd = "Get-ChildItem -Path 'C:\\Test' -Recurse -Filter '*.txt'"
        sanitized_exp = sanitize_powershell_command(explicit_cmd, ws)
        self.assertIn("-Path 'C:\\Test'", sanitized_exp)

    def test_fast_locator(self):
        res = locate_file_hierarchy(".mcpbignore", workspace_root=str(_PROJECT_ROOT))
        self.assertTrue(res.get("success"))
        self.assertTrue(res.get("found"))
        self.assertGreaterEqual(res.get("count", 0), 1)
        matches = res.get("matches", [])
        matched_names = [m["name"] for m in matches]
        self.assertIn(".mcpbignore", matched_names)

    def test_fast_locator_directory_and_natural_language(self):
        # Test directory match
        res_dir = locate_file_hierarchy("helpers", workspace_root=str(_PROJECT_ROOT))
        self.assertTrue(res_dir.get("success"))
        self.assertTrue(res_dir.get("found"))
        self.assertEqual(res_dir["matches"][0]["type"], "directory")

        # Test natural language noise stripping ("helpers folder")
        res_voice = locate_file_hierarchy("helpers folder", workspace_root=str(_PROJECT_ROOT))
        self.assertTrue(res_voice.get("success"))
        self.assertTrue(res_voice.get("found"))
        self.assertEqual(res_voice["matches"][0]["name"], "helpers")

    def test_distill_spoken_output(self):
        short_text = "Task completed successfully."
        self.assertEqual(distill_spoken_output(short_text), short_text)

        long_text = "\n".join([f"Processing item {i}" for i in range(50)])
        distilled = distill_spoken_output(long_text, max_chars=100)
        self.assertLess(len(distilled), len(long_text))
        self.assertIn("... [and", distilled)

    def test_dispatch_locate_file(self):
        res = asyncio.run(dispatch_tool("locate_file", {"pattern": ".mcpbignore"}))
        self.assertTrue(res.get("success"))
        self.assertTrue(res.get("found"))
        self.assertIn(".mcpbignore", res.get("output", ""))

    def test_dispatch_preflight_anchoring(self):
        # Dispatch read_file with relative path -> should resolve and read without error
        res = asyncio.run(dispatch_tool("read_file", {
            "path": "src/tools/mcp/mcp_config.json",
            "start_line": 1,
            "end_line": 3,
        }))
        self.assertTrue(res.get("success"))
        self.assertIn("mcpServers", res.get("output", ""))

    def test_micro_reflection_healing(self):
        # Simulate a failed search result and verify micro-reflection heals it
        simulated_err = {
            "success": False,
            "output": "Command execution timed out",
            "error": "timed out after 10s",
        }
        healed = asyncio.run(micro_reflect_and_heal(
            name="windows_mcp__PowerShell",
            args={"command": "Get-ChildItem -Recurse -Filter '*mcpbignore*'"},
            initial_result=simulated_err,
            context={"workspace_root": str(_PROJECT_ROOT)},
        ))
        self.assertIsNotNone(healed)
        self.assertTrue(healed.get("success"))
        self.assertTrue(healed.get("healed"))
        self.assertIn(".mcpbignore", healed.get("output", ""))


    def test_gemini_model_ladder_definitions(self):
        """Verifies speech.gemini contains all required models in the fallback ladders."""
        from speech.gemini import FAST, SEARCH, SMART, _LADDERS, get_live_model_ladder

        required_models = [
            "gemini-3.6-flash",
            "gemini-3.8-flash",
            "gemini-3.5-flash-lite",
            "gemini-3.1-flash-lite",
            "gemini-3-flash",
        ]

        for tier in (FAST, SMART, SEARCH):
            ladder = _LADDERS[tier]
            for model in required_models:
                self.assertIn(model, ladder, f"Expected {model} in {tier} ladder")

        live_ladder = get_live_model_ladder()
        self.assertIn("gemini-3.8-live", live_ladder)
        self.assertIn("gemini-3.1-flash-live-preview", live_ladder)

    def test_live_session_uses_gemini_ladder(self):
        """Verifies live_session_main uses speech.gemini for candidate models and cooldowns."""
        from speech.gemini import (
            apply_endpoint_cooldown,
            get_active_live_model,
            get_live_model_candidates,
            is_endpoint_cooling,
        )
        from speech.live_session_main import LIVE_MODEL, LIVE_MODELS

        self.assertIn("gemini-3.8-live", LIVE_MODELS)
        self.assertEqual(LIVE_MODEL, "gemini-3.8-live")

        candidates = get_live_model_candidates()
        self.assertTrue(len(candidates) >= 2)
        self.assertEqual(candidates[0], "gemini-3.8-live")

        # Test failure cooldown
        apply_endpoint_cooldown("gemini-3.8-live", seconds=30)
        self.assertTrue(is_endpoint_cooling("gemini-3.8-live"))
        cooled_candidates = get_live_model_candidates()
        self.assertNotIn("gemini-3.8-live", cooled_candidates)


if __name__ == "__main__":
    unittest.main()
