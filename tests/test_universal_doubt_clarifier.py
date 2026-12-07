"""Tests for brain.cognitive.doubts universal DoubtClarifier, tool awareness, and dispatcher guardrails."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def test_clean_split_between_doubts_and_learning() -> None:
    import brain.cognitive.doubts as doubts_pkg
    import helpers.ai.learning as learning_pkg

    doubts_files = {p.name for p in (SRC / "brain" / "cognitive" / "doubts").glob("*.py")}
    learning_files = {p.name for p in (SRC / "helpers" / "ai" / "learning").glob("*.py")}
    assert doubts_files == {"__init__.py", "doubt_clarifier.py", "grounding_resolver.py"}
    assert learning_files == {"__init__.py", "db.py", "mistake_vault.py", "reflexion_engine.py"}
    assert hasattr(doubts_pkg, "DoubtEngine")
    assert hasattr(doubts_pkg, "DoubtClarifier")
    assert hasattr(doubts_pkg, "GroundingResolver")
    assert hasattr(learning_pkg, "LearningEngine")
    assert hasattr(learning_pkg, "ReflexionEngine")
    assert hasattr(learning_pkg, "MistakeVault")


def test_defer_private_keeps_phone_adb_and_clarify_visible() -> None:
    from tools.registry.deferred_router import ToolDeferralConfig
    from tools.registry.tool import fetch_active_tool_declarations

    assert ToolDeferralConfig().defer_private is True
    names = {t["name"] for t in fetch_active_tool_declarations(include_mcp=True)}
    assert "phone_adb" in names
    assert "clarify" in names


def test_universal_doubt_clarifier_locales_and_cooldown() -> None:
    from brain.cognitive.doubts import DoubtClarifier, detect_locale

    dc = DoubtClarifier()
    assert detect_locale("Are you connected with my phone?") == "en"
    assert detect_locale("Hola amigo, donde esta mi carpeta?") == "es"

    p_en = dc.clarify_any("phone", entity_type="tool", candidates=["phone_adb", "dronzer_get_devices"], language="en")
    assert "phone_adb" in p_en.spoken_text
    assert "dronzer_get_devices" in p_en.spoken_text

    p_tool = dc.clarify_tool_choice("Are you connected with my phone?", ["phone_adb", "dronzer_get_devices"], language="hi-en")
    assert p_tool.entity_type.upper() == "TOOL"
    assert "phone_adb" in p_tool.spoken_text

    assert dc.should_ask("k1", ttl_s=60.0) is True
    assert dc.should_ask("k1", ttl_s=60.0) is False


def test_dispatcher_halts_on_doubt_and_respects_security_gate() -> None:
    from brain.cognitive.doubts import DoubtEngine, GroundingDecision, GroundingResult
    from tools.registry.dispatcher import dispatch_tool

    eng = DoubtEngine.get_instance()
    doubt_res = GroundingResult(
        decision=GroundingDecision.DOUBT,
        original_target="my_device",
        resolved_target="14029315C4014733",
        entity_type="DEVICE",
        confidence=0.62,
        candidates=[("14029315C4014733", 0.62), ("192.168.1.3:5555", 0.60)],
    )

    async def _run() -> None:
        with (
            patch.object(eng, "ground_target", return_value=doubt_res),
            patch.object(eng, "should_ask", return_value=True),
        ):
            res = await dispatch_tool("phone_adb", {"action": "status", "serial": "my_device"}, context={})
        assert res["success"] is False
        assert res["needs_clarification"] is True
        assert "spoken_question" in res

        # Security Gate precedence: blocked actions must stay blocked, never clarified
        blocked_auth = SimpleNamespace(
            allowed=False,
            verdict="BLOCKED",
            requires_confirmation=False,
            reason="Forbidden",
            why_card={},
        )
        fake_bridge = SimpleNamespace(authorize_tool=lambda *a, **kw: blocked_auth, sync_tool_outbound=lambda *a, **kw: None)
        with (
            patch("core.cognitive_bridge.get_cognitive_bridge", return_value=fake_bridge),
            patch.object(eng, "ground_target", return_value=doubt_res),
        ):
            res_blk = await dispatch_tool("phone_adb", {"action": "status", "serial": "my_device"}, context={})
        assert res_blk["success"] is False
        assert res_blk.get("blocked_by_cognitive_gate") is True
        assert res_blk.get("needs_clarification") is not True

    asyncio.run(_run())


def test_detect_tool_confusion_dronzer_pivot_to_local_adb() -> None:
    from tools.registry.toolroute import detect_tool_confusion

    with patch("tools.registry.toolroute._has_online_local_adb", return_value=(True, ["14029315C4014733"])):
        res = detect_tool_confusion(
            "dronzer_get_devices",
            args={},
            result={"success": True, "connected_count": 0, "active_ids": []},
            context={},
        )
    assert res is not None
    assert res["confused"] is True
    assert res["suggested_tool"] == "phone_adb"


def test_doubts_package_has_zero_regex_and_supports_all_languages() -> None:
    import ast

    from brain.cognitive.doubts import DoubtClarifier, detect_locale
    from helpers.ai.learning import ReflexionEngine

    doubts_dir = SRC / "brain" / "cognitive" / "doubts"
    for py_file in doubts_dir.glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                assert all(alias.name != "re" for alias in node.names), f"Unexpected import re in {py_file.name}"
            elif isinstance(node, ast.ImportFrom):
                assert node.module != "re", f"Unexpected from re import in {py_file.name}"

    import brain.cognitive.doubts.doubt_clarifier as dc_mod

    assert not hasattr(dc_mod, "_SCRIPT_TO_LOCALE")
    assert not hasattr(dc_mod, "_LOCALE_ANCHOR_PROTOTYPES")

    assert detect_locale("こんにちは、電話を確認して") == "ja"
    assert detect_locale("هل هاتفي متصل الآن؟") == "ar"
    assert detect_locale("मेरा फोन कनेक्ट है क्या?") == "hi"

    dc = DoubtClarifier()
    p_ja = dc.clarify_any("phone", entity_type="DEVICE", candidates=["Pixel 8", "Infinix"], language="ja")
    assert p_ja.language == "ja"
    assert "Pixel 8" in p_ja.spoken_text

    rex = ReflexionEngine()
    corr = rex.detect_feedback("No, that was the wrong folder, check again please.")
    assert corr.is_corrective is True
    assert corr.method.value == "NEURAL_NLI_LOCAL"
