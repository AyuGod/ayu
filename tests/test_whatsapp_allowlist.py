"""Tests for .config/config/whatsapp.json allowlist, whatsapp_allowlist tool, and CognitiveBridge gating."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def test_whatsapp_allowlist_tool_add_list_remove(tmp_path: Path) -> None:
    from tools.builtins.whatsapp_allowlist_tool import (
        execute_whatsapp_allowlist,
        is_whatsapp_contact_allowed,
    )

    ctx = {"workspace_root": str(tmp_path)}

    async def _run() -> None:
        res_add = await execute_whatsapp_allowlist(
            {"action": "add", "name": "Kiran ❤️", "number": "916394624739"},
            context=ctx,
        )
        assert res_add["success"] is True
        assert is_whatsapp_contact_allowed("916394624739@s.whatsapp.net", workspace_root=tmp_path) is True
        assert is_whatsapp_contact_allowed("916394624739", workspace_root=tmp_path) is True
        assert is_whatsapp_contact_allowed("Kiran ❤️", workspace_root=tmp_path) is True
        assert is_whatsapp_contact_allowed("919999999999@s.whatsapp.net", workspace_root=tmp_path) is False

        res_list = await execute_whatsapp_allowlist({"action": "list"}, context=ctx)
        assert res_list["success"] is True
        assert res_list["count"] == 1

        res_rem = await execute_whatsapp_allowlist({"action": "remove", "name": "Kiran ❤️"}, context=ctx)
        assert res_rem["success"] is True
        assert res_rem["remaining_count"] == 0
        assert is_whatsapp_contact_allowed("916394624739@s.whatsapp.net", workspace_root=tmp_path) is False

    asyncio.run(_run())


def test_cognitive_bridge_whatsapp_allowlist_and_read_all(tmp_path: Path) -> None:
    from core.cognitive_bridge import AyuCognitiveBridge
    from tools.builtins.whatsapp_allowlist_tool import save_whatsapp_config

    save_whatsapp_config(
        {
            "allow_read_all": True,
            "allowed_contacts": [
                {
                    "name": "Kiran ❤️",
                    "number": "916394624739",
                    "jid": "916394624739@s.whatsapp.net",
                }
            ],
        },
        workspace_root=tmp_path,
    )

    bridge = AyuCognitiveBridge(workspace_root=tmp_path, in_memory=True, offline_scan=True)
    try:
        # 1. Read-all WhatsApp allowed
        r_read = bridge.authorize_tool("whatsapp__list_messages", {"limit": 10}, context={})
        assert r_read.allowed is True

        # 2. Allowlisted recipient allowed without confirmation
        r_ok = bridge.authorize_tool(
            "whatsapp__send_message",
            {"recipient": "916394624739@s.whatsapp.net", "message": "hi"},
            context={},
        )
        assert r_ok.allowed is True
        assert r_ok.verdict == "ALLOWLISTED"

        # 3. Unlisted recipient still gated
        r_gate = bridge.authorize_tool(
            "whatsapp__send_message",
            {"recipient": "919999999999@s.whatsapp.net", "message": "hi"},
            context={},
        )
        assert r_gate.allowed is False
    finally:
        bridge.close()

