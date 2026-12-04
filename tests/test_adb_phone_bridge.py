"""Tests for AdbPhoneDaemon, dumpsys notification diff loop, HMAC HTTP ingress, and 3-tier phone_adb tool."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from brain.cognitive.sensory.adb_phone_daemon import (
    AdbPhoneDaemon,
    PhoneBridgeHttpIngress,
    parse_dumpsys_notifications,
)
from brain.cognitive.sensory.phone_bridge import BridgeValidator, PhoneBridge
from tools.builtins.phone_adb_tool import execute_phone_adb

_SAMPLE_DUMPSYS = """
  NotificationRecord(0x1a2b3c: pkg=com.whatsapp user=UserHandle{0} id=101 key=0|com.whatsapp|101|null|10234):
    Notification(channel=messages pri=1 contentView=null)
      extras={
        android.title=String (Farhan)
        android.text=String (Are you coming to lab?)
      }
  NotificationRecord(0x4d5e6f: pkg=com.android.systemui user=UserHandle{0} id=1 key=0|com.android.systemui|1|null|1000):
    extras={
      android.title=String (Charging)
      android.text=String (85%)
    }
"""


def test_parse_dumpsys_notifications_extracts_app_and_skips_systemui() -> None:
    parsed = parse_dumpsys_notifications(_SAMPLE_DUMPSYS)
    assert "0|com.whatsapp|101|null|10234" in parsed
    pkg, title, text = parsed["0|com.whatsapp|101|null|10234"]
    assert pkg == "com.whatsapp"
    assert title == "Farhan"
    assert text == "Are you coming to lab?"
    assert all("systemui" not in k for k in parsed)


def test_adb_phone_daemon_diffs_posted_and_dismissed() -> None:
    pb = PhoneBridge()
    posted: list[str] = []
    dismissed: list[str] = []
    pb.register_ingress_callback(lambda env: posted.append(env.sender_title))
    pb.register_action_callback(lambda env: dismissed.append(env.action_taken))

    daemon = AdbPhoneDaemon(pb, adb_path="adb")
    with patch.object(
        daemon,
        "_run_adb",
        return_value=SimpleNamespace(returncode=0, stdout=_SAMPLE_DUMPSYS, stderr=""),
    ):
        daemon._poll_notifications_once("192.168.1.50:5555")
    assert posted == ["Farhan"]
    assert dismissed == []

    # Second poll with empty notifications -> MOBILE_DISMISSED
    with patch.object(
        daemon,
        "_run_adb",
        return_value=SimpleNamespace(returncode=0, stdout="", stderr=""),
    ):
        daemon._poll_notifications_once("192.168.1.50:5555")
    assert dismissed == ["MOBILE_DISMISSED"]


def test_phone_bridge_http_ingress_hmac_validation() -> None:
    secret = b"supersecret_key"
    pb = PhoneBridge(validator=BridgeValidator({"pixel8": secret}))
    seen: list[str] = []
    pb.register_ingress_callback(lambda env: seen.append(env.text_body))

    srv = PhoneBridgeHttpIngress(pb, host="127.0.0.1", port=0)
    srv.start()
    assert srv._server is not None
    port = srv._server.server_address[1]
    try:
        payload = {
            "app_pkg": "org.telegram.messenger",
            "sender_title": "Alex",
            "text_body": "Meeting moved to 4pm",
            "thread_key": "tg_alex",
            "is_group": False,
            "action_taken": "POSTED",
            "ts": time.time(),
            "seq": 1,
            "device_id": "pixel8",
        }
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        payload["mac"] = hmac.new(secret, canonical, hashlib.sha256).hexdigest()

        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/phone/envelope",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            assert resp.status == 200
        assert seen == ["Meeting moved to 4pm"]

        # Replay with same seq must be rejected (403)
        req_replay = urllib.request.Request(
            f"http://127.0.0.1:{port}/phone/envelope",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(req_replay, timeout=3.0)
            raise AssertionError("Expected 403 on replayed sequence")
        except urllib.error.HTTPError as he:
            assert he.code == 403
    finally:
        srv.stop()


def test_phone_adb_tool_three_tier_security() -> None:
    async def _run() -> None:
        # Tier 3: Hard-blocked destructive / shell injection attempts
        for bad_args in (
            {"action": "rm -rf /sdcard"},
            {"action": "open_app", "arg": "com.whatsapp; rm -rf /"},
            {"action": "input_text", "arg": "hello && su -c id"},
            {"action": "tap", "arg": "$(reboot)"},
            {"action": "pm uninstall com.whatsapp"},
            {"action": "fastboot"},
        ):
            res = await execute_phone_adb(bad_args)
            assert res["success"] is False
            assert res.get("blocked") is True

        # Tier 2: Mutating action without confirmed=True requires confirmation
        t2 = await execute_phone_adb({"action": "open_app", "arg": "com.whatsapp"})
        assert t2["success"] is False
        assert t2.get("needs_confirmation") is True

        # Tier 1: Read-only allowed immediately
        with (
            patch("tools.builtins.phone_adb_tool.resolve_adb_binary", return_value="adb"),
            patch("tools.builtins.phone_adb_tool._get_first_online_serial", return_value="192.168.1.50:5555"),
            patch(
                "tools.builtins.phone_adb_tool._run_adb_safe",
                return_value=SimpleNamespace(returncode=0, stdout=_SAMPLE_DUMPSYS, stderr=""),
            ),
        ):
            t1 = await execute_phone_adb({"action": "notifications"})
            assert t1["success"] is True
            assert t1["count"] == 1
            assert t1["notifications"][0]["title"] == "Farhan"

    asyncio.run(_run())



def test_adb_phone_daemon_dedup_across_restart(tmp_path: Path) -> None:
    seen_file = tmp_path / "phone_notif_seen.json"
    pb1 = PhoneBridge()
    posted1: list[str] = []
    pb1.register_ingress_callback(lambda env: posted1.append(env.sender_title))

    d1 = AdbPhoneDaemon(pb1, adb_path="adb", seen_store_path=seen_file)
    with patch.object(
        d1,
        "_run_adb",
        return_value=SimpleNamespace(returncode=0, stdout=_SAMPLE_DUMPSYS, stderr=""),
    ):
        d1._poll_notifications_once("192.168.1.50:5555")
    assert posted1 == ["Farhan"]
    assert seen_file.is_file()

    # Simulated AYU restart / phone reconnect with same notification still in shade
    pb2 = PhoneBridge()
    posted2: list[str] = []
    pb2.register_ingress_callback(lambda env: posted2.append(env.sender_title))
    d2 = AdbPhoneDaemon(pb2, adb_path="adb", seen_store_path=seen_file)
    with patch.object(
        d2,
        "_run_adb",
        return_value=SimpleNamespace(returncode=0, stdout=_SAMPLE_DUMPSYS, stderr=""),
    ):
        d2._poll_notifications_once("192.168.1.50:5555")
    assert posted2 == []
