"""Tests for verified Windows open_app, Phone-vs-PC clarification, and codebase capabilities manifest."""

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


def test_windows_launch_rejects_missing_app_and_launches_uwp() -> None:
    from actions.system.open_app import _launch_windows

    with (
        patch("actions.system.open_app.shutil.which", return_value=None),
        patch("actions.system.open_app._find_start_menu_shortcut", return_value=None),
        patch("actions.system.open_app._get_windows_start_apps", return_value=[]),
    ):
        assert _launch_windows("NonExistentFakeAppXYZ123") is False

    with (
        patch("actions.system.open_app.shutil.which", return_value=None),
        patch("actions.system.open_app._find_start_menu_shortcut", return_value=None),
        patch(
            "actions.system.open_app._get_windows_start_apps",
            return_value=[("WhatsApp", "5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App")],
        ),
        patch("actions.system.open_app.subprocess.Popen") as mock_popen,
    ):
        assert _launch_windows("WhatsApp") is True
        mock_popen.assert_called_once_with(
            ["explorer.exe", r"shell:AppsFolder\5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App"]
        )


def test_execute_open_app_asks_pc_or_phone_when_adb_online() -> None:
    from tools.builtins.system_tools import execute_open_app

    async def _run() -> None:
        with patch("tools.builtins.system_tools._is_phone_adb_online", return_value=True):
            res = await execute_open_app({"app_name": "WhatsApp"}, context={"user_utterance": "open WhatsApp"})
        assert res["success"] is False
        assert res["needs_clarification"] is True
        assert "PC" in res["spoken_question"]
        assert "Phone" in res["spoken_question"]

        # Explicit target="phone" skips clarification and calls phone_adb
        with patch(
            "tools.builtins.phone_adb_tool.execute_phone_adb",
            return_value={"success": True, "output": "Launched com.whatsapp"},
        ) as mock_phone:
            res_phone = await execute_open_app({"app_name": "WhatsApp", "target": "phone"}, context={})
        assert res_phone["success"] is True
        mock_phone.assert_called_once()

    asyncio.run(_run())


def test_build_codebase_capabilities_prompt() -> None:
    from core.capabilities import build_codebase_capabilities_prompt

    manifest = build_codebase_capabilities_prompt(
        workspace_root=ROOT,
        active_tools=[{"name": "phone_adb"}, {"name": "whatsapp_allowlist"}],
        ttl_s=0.0,
    )
    assert "Codebase & Runtime Capabilities" in manifest
    assert "brain/cognitive/doubts" in manifest
    assert "whatsapp_allowlist" in manifest
    assert "phone_adb" in manifest

