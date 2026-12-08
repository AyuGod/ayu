"""Tests for unified open_app.py phone/ADB resolution and app.map evolution."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from actions.system import open_app as open_app_mod


@pytest.mark.asyncio
async def test_launch_android_uses_app_map_fast_path() -> None:
    with (
        patch.object(open_app_mod, "_discover_android_package") as mock_discover,
        patch(
            "tools.builtins.phone_adb_tool.execute_phone_adb",
            new=AsyncMock(return_value={"success": True, "output": "Launched com.brave.browser."}),
        ) as mock_adb,
    ):
        res = await open_app_mod.open_app_structured({"app_name": "Brave", "target": "phone"})

    assert res["success"] is True
    assert res["package"] == "com.brave.browser"
    assert res["evolved_app_map"] is False
    mock_discover.assert_not_called()
    mock_adb.assert_awaited_once_with(
        {"action": "open_app", "arg": "com.brave.browser", "confirmed": True},
        context=None,
    )


@pytest.mark.asyncio
async def test_launch_android_discovers_and_evolves_app_map(tmp_path: Path) -> None:
    temp_map = tmp_path / "app.map"
    shutil.copy2(open_app_mod.APP_MAP_FILE, temp_map)
    temp_log = tmp_path / "app_map_evolution.log"

    pm_output = "package:com.android.dialer\npackage:com.google.android.apps.messaging\npackage:com.duolingo\n"
    with (
        patch.object(open_app_mod, "APP_MAP_FILE", temp_map),
        patch.object(open_app_mod, "APP_MAP_EVOLUTION_LOG", temp_log),
        patch.object(open_app_mod, "_CACHED_ALIASES", None),
        patch.object(open_app_mod, "_CACHED_MTIME", 0.0),
        patch.dict(open_app_mod._RECENT_LAUNCHES, {}, clear=True),
        patch("connections.phone.daemon.resolve_adb_binary", return_value="adb"),
        patch("tools.builtins.phone_adb_tool._get_first_online_serial", return_value="192.168.1.3:5555"),
        patch(
            "tools.builtins.phone_adb_tool._run_adb_safe",
            return_value=SimpleNamespace(returncode=0, stdout=pm_output, stderr=""),
        ),
        patch(
            "tools.builtins.phone_adb_tool.execute_phone_adb",
            new=AsyncMock(return_value={"success": True, "output": "Launched com.duolingo."}),
        ),
    ):
        res1 = await open_app_mod.open_app_structured({"app_name": "Duolingo", "target": "phone"})
        assert res1["success"] is True
        assert res1["package"] == "com.duolingo"
        assert res1["evolved_app_map"] is True

        evolved_data = json.loads(temp_map.read_text(encoding="utf-8"))
        assert evolved_data["app_launch_aliases"]["duolingo"]["Android"] == "com.duolingo"

        # Clear debounce and verify second call hits app.map directly without pm list packages
        open_app_mod._RECENT_LAUNCHES.clear()
        with patch.object(open_app_mod, "_discover_android_package") as mock_discover2:
            res2 = await open_app_mod.open_app_structured({"app_name": "Duolingo", "target": "phone"})
        assert res2["success"] is True
        assert res2["package"] == "com.duolingo"
        assert res2["evolved_app_map"] is False
        mock_discover2.assert_not_called()


def test_app_grounding_does_not_hijack_arduino_ide_to_code() -> None:
    from brain.cognitive.doubts.grounding_resolver import AppGroundingProvider, GroundingDecision

    provider = AppGroundingProvider()
    res = provider.ground("Arduino IDE", entity_type="APP")
    assert res.decision == GroundingDecision.NOT_FOUND
    assert res.resolved_target == "Arduino IDE"
    # Candidates should never contain duplicates like Code.exe x3
    cand_names = [c[0] for c in res.candidates]
    assert len(cand_names) == len(set(cand_names))


@pytest.mark.asyncio
async def test_launch_pc_discovers_and_evolves_app_map(tmp_path: Path) -> None:
    temp_map = tmp_path / "app.map"
    shutil.copy2(open_app_mod.APP_MAP_FILE, temp_map)
    temp_log = tmp_path / "app_map_evolution.log"
    fake_exe = str(tmp_path / "Arduino IDE.exe")

    with (
        patch.object(open_app_mod, "APP_MAP_FILE", temp_map),
        patch.object(open_app_mod, "APP_MAP_EVOLUTION_LOG", temp_log),
        patch.object(open_app_mod, "_CACHED_ALIASES", None),
        patch.object(open_app_mod, "_CACHED_MTIME", 0.0),
        patch.dict(open_app_mod._RECENT_LAUNCHES, {}, clear=True),
        patch.object(open_app_mod, "_resolve_windows_launch_target", return_value=("exe", fake_exe)),
        patch.dict(open_app_mod._OS_LAUNCHERS, {"Windows": lambda target: target == fake_exe}),
    ):
        res = await open_app_mod.open_app_structured({"app_name": "Arduino IDE 2", "target": "pc"})
    assert res["success"] is True
    evolved_data = json.loads(temp_map.read_text(encoding="utf-8"))
    assert evolved_data["app_launch_aliases"]["arduino ide 2"]["Windows"] == fake_exe


@pytest.mark.asyncio
async def test_stage2_semantic_match_only_on_stage1_miss_and_caches(tmp_path: Path) -> None:
    temp_map = tmp_path / "app.map"
    shutil.copy2(open_app_mod.APP_MAP_FILE, temp_map)
    temp_log = tmp_path / "app_map_evolution.log"
    pm_output = "package:com.bt.bms\npackage:com.instagram.barcelona\n"

    with (
        patch.object(open_app_mod, "APP_MAP_FILE", temp_map),
        patch.object(open_app_mod, "APP_MAP_EVOLUTION_LOG", temp_log),
        patch.object(open_app_mod, "_CACHED_ALIASES", None),
        patch.object(open_app_mod, "_CACHED_MTIME", 0.0),
        patch.dict(open_app_mod._RECENT_LAUNCHES, {}, clear=True),
        patch.dict(open_app_mod._ANDROID_MISS_CACHE, {}, clear=True),
        patch("connections.phone.daemon.resolve_adb_binary", return_value="adb"),
        patch("tools.builtins.phone_adb_tool._get_first_online_serial", return_value="192.168.1.10:5555"),
        patch(
            "tools.builtins.phone_adb_tool._run_adb_safe",
            return_value=SimpleNamespace(returncode=0, stdout=pm_output, stderr=""),
        ),
        patch(
            "tools.builtins.phone_adb_tool.execute_phone_adb",
            new=AsyncMock(return_value={"success": True, "output": "Launched com.bt.bms."}),
        ),
        patch(
            "routers.llm_router.dispatch_llm_completion",
            new=AsyncMock(return_value=SimpleNamespace(content="com.bt.bms")),
        ) as mock_llm,
    ):
        # First call: Stage 1 misses 'BookMyShow' vs 'com.bt.bms', Stage 2 LLM resolves once & evolves app.map
        res1 = await open_app_mod.open_app_structured({"app_name": "BookMyShow", "target": "phone"})
        assert res1["success"] is True
        assert res1["package"] == "com.bt.bms"
        assert res1["evolved_app_map"] is True
        assert mock_llm.await_count == 1

        # Second call: hits app.map directly -> 0 additional LLM calls
        open_app_mod._RECENT_LAUNCHES.clear()
        res2 = await open_app_mod.open_app_structured({"app_name": "BookMyShow", "target": "phone"})
        assert res2["success"] is True
        assert res2["package"] == "com.bt.bms"
        assert res2["evolved_app_map"] is False
        assert mock_llm.await_count == 1


@pytest.mark.asyncio
async def test_stage2_miss_is_negative_cached() -> None:
    pm_output = "package:com.bt.bms\n"
    with (
        patch.dict(open_app_mod._RECENT_LAUNCHES, {}, clear=True),
        patch.dict(open_app_mod._ANDROID_MISS_CACHE, {}, clear=True),
        patch("connections.phone.daemon.resolve_adb_binary", return_value="adb"),
        patch("tools.builtins.phone_adb_tool._get_first_online_serial", return_value="192.168.1.10:5555"),
        patch(
            "tools.builtins.phone_adb_tool._run_adb_safe",
            return_value=SimpleNamespace(returncode=0, stdout=pm_output, stderr=""),
        ),
        patch(
            "routers.llm_router.dispatch_llm_completion",
            new=AsyncMock(return_value=SimpleNamespace(content="NONE")),
        ) as mock_llm,
    ):
        r1 = await open_app_mod.open_app_structured({"app_name": "Blinkit", "target": "phone"})
        r2 = await open_app_mod.open_app_structured({"app_name": "Blinkit", "target": "phone"})
        assert r1["success"] is False
        assert r2["success"] is False
        # LLM called only once; second request used negative cache
        assert mock_llm.await_count == 1

