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

from connections.phone.daemon import (
    AdbPhoneDaemon,
    PhoneBridgeHttpIngress,
    parse_dumpsys_notifications,
)
from connections.phone.phone_bridge import BridgeValidator, PhoneBridge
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


def test_incoming_call_detection_across_oems_and_apps() -> None:
    from connections.phone.daemon import parse_dumpsys_notifications_detailed

    raw = """
      NotificationRecord(0x111 pkg=com.samsung.android.incallui user=UserHandle{0} id=1 tag=null key=0|com.samsung.android.incallui|1|null|1001)
        extras={
          android.title=String (The Wolf)
          android.text=String (Incoming call)
        }
        category=call
      NotificationRecord(0x222 pkg=com.whatsapp user=UserHandle{0} id=2 tag=null key=0|com.whatsapp|2|null|1002)
        extras={
          android.title=String (Alice)
          android.text=String (Incoming voice call)
        }
      NotificationRecord(0x333 pkg=org.telegram.messenger user=UserHandle{0} id=3 tag=null key=0|org.telegram.messenger|3|null|1003)
        extras={
          android.title=String (Bob)
          android.text=String (Hey, are you free?)
        }
    """
    parsed = parse_dumpsys_notifications_detailed(raw)
    assert parsed["0|com.samsung.android.incallui|1|null|1001"][3] is True
    assert parsed["0|com.whatsapp|2|null|1002"][3] is True
    assert parsed["0|org.telegram.messenger|3|null|1003"][3] is False


def test_cognitive_bridge_bypasses_llm_for_incoming_calls(tmp_path: Path, monkeypatch: Any) -> None:
    import json
    from connections.phone import call_policy
    from core.cognitive_bridge import AyuCognitiveBridge

    cfg_path = tmp_path / "calls.json"
    cfg_path.write_text(
        json.dumps({
            "categories": {"friends": [{"name": "The Wolf", "aliases": ["your friend Pranjal", "Pranjal"], "numbers": []}], "family": [], "business": [], "others": []},
            "spam": {},
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(call_policy, "_default_evaluator", call_policy.CallPolicyEvaluator(cfg_path))

    bridge = AyuCognitiveBridge(in_memory=True)
    ingested: list[Any] = []
    emitted: list[Any] = []
    bridge.ingest_chat_message = lambda **kwargs: ingested.append(kwargs)  # type: ignore[method-assign]
    bridge.proactive.emit_event = lambda ev: emitted.append(ev)  # type: ignore[method-assign]

    bridge.phone_bridge.ingest_envelope({
        "app_pkg": "com.whatsapp",
        "sender_title": "The Wolf",
        "text_body": "Incoming voice call",
        "thread_key": "0|com.whatsapp|call|1",
        "is_group": False,
        "action_taken": "POSTED",
        "metadata": {"is_incoming_call": True},
    })

    assert ingested == []
    assert len(emitted) == 1
    assert emitted[0].event_type == "INCOMING_CALL"
    assert any(n in emitted[0].message for n in ("The Wolf", "Pranjal", "your friend Pranjal"))


def test_call_policy_priority_and_spam_filtering(tmp_path: Path) -> None:
    import json
    from connections.phone.call_policy import CallPolicyEvaluator

    cfg_path = tmp_path / "calls.json"
    cfg_path.write_text(
        json.dumps({
            "categories": {
                "family": [{"name": "The Wolf", "aliases": ["your Dad", "Papa"], "numbers": ["+91 98765 43210"]}],
                "friends": ["Pranjal Singh"],
                "business": [{"name": "Client", "aliases": ["Acme Corp"], "numbers": []}],
                "others": ["Dr. Rao"],
            },
            "spam": {
                "ignore_suspected_spam": True,
                "ignore_telemarketer_prefixes": ["140", "160", "1800"],
                "blocked_numbers": ["+91 99887 76655"],
                "spam_keywords": ["suspected spam", "telemarketer"],
            },
        }),
        encoding="utf-8",
    )

    ev = CallPolicyEvaluator(cfg_path)
    dad_saved = ev.classify("The Wolf", "Incoming call")
    assert dad_saved.tier_name == "URGENT_VOICE_INTERRUPT"
    assert dad_saved.display_name in ("your Dad", "Papa")

    # Unsaved number in list -> speaks random alias instead of raw digits
    dad_unsaved = ev.classify("+919876543210", "Incoming call")
    assert dad_unsaved.category == "family"
    assert dad_unsaved.display_name in ("your Dad", "Papa")
    assert ev.classify("Pranjal Singh", "Incoming voice call").tier_name == "URGENT_VOICE_INTERRUPT"
    assert ev.classify("Acme Corp", "Incoming call").category == "business"
    assert ev.classify("Dr. Rao", "Incoming call").category == "others"

    # Non-priority unknown caller -> SOFT_VOICE_NUDGE
    unknown = ev.classify("Random Person", "Incoming call")
    assert unknown.tier_name == "SOFT_VOICE_NUDGE"
    assert unknown.is_spam is False

    # Spam cases -> SILENT_RECORD
    assert ev.classify("Suspected spam", "Incoming call").is_spam is True
    assert ev.classify("+91 1409123456", "Incoming call").is_spam is True
    assert ev.classify("1800123456", "Incoming call").is_spam is True
    assert ev.classify("+91 99887 76655", "Incoming call").is_spam is True
    assert ev.classify("9999999999", "Incoming call").is_spam is True


def test_cognitive_bridge_drops_spam_and_routes_priority_calls(tmp_path: Path, monkeypatch: Any) -> None:
    import json
    from brain.awareness.proactive.contracts import ModalityTier
    from connections.phone import call_policy
    from core.cognitive_bridge import AyuCognitiveBridge

    cfg_path = tmp_path / "calls.json"
    cfg_path.write_text(
        json.dumps({
            "categories": {"friends": ["Pranjal Singh"], "family": [], "business": [], "others": []},
            "spam": {"ignore_suspected_spam": True, "ignore_telemarketer_prefixes": ["140"], "blocked_numbers": [], "spam_keywords": ["suspected spam"]},
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(call_policy, "_default_evaluator", call_policy.CallPolicyEvaluator(cfg_path))

    bridge = AyuCognitiveBridge(in_memory=True)
    ingested: list[Any] = []
    emitted: list[Any] = []
    bridge.ingest_chat_message = lambda **kwargs: ingested.append(kwargs)  # type: ignore[method-assign]
    bridge.proactive.emit_event = lambda ev: emitted.append(ev)  # type: ignore[method-assign]

    # 1. Spam call -> completely ignored
    bridge.phone_bridge.ingest_envelope({
        "app_pkg": "com.google.android.dialer",
        "sender_title": "1409876543",
        "text_body": "Suspected spam",
        "thread_key": "0|dialer|spam|1",
        "is_group": False,
        "action_taken": "POSTED",
        "metadata": {"is_incoming_call": True},
    })
    assert emitted == []
    assert ingested == []

    # 2. Priority call -> URGENT_VOICE_INTERRUPT
    bridge.phone_bridge.ingest_envelope({
        "app_pkg": "com.whatsapp",
        "sender_title": "Pranjal Singh",
        "text_body": "Incoming voice call",
        "thread_key": "0|wa|call|2",
        "is_group": False,
        "action_taken": "POSTED",
        "metadata": {"is_incoming_call": True},
    })
    assert len(emitted) == 1
    assert emitted[0].min_tier == ModalityTier.URGENT_VOICE_INTERRUPT

    # 3. Unknown non-spam call -> SOFT_VOICE_NUDGE
    bridge.phone_bridge.ingest_envelope({
        "app_pkg": "com.google.android.dialer",
        "sender_title": "Delivery Guy",
        "text_body": "Incoming call",
        "thread_key": "0|dialer|call|3",
        "is_group": False,
        "action_taken": "POSTED",
        "metadata": {"is_incoming_call": True},
    })
    assert len(emitted) == 2
    assert emitted[1].min_tier == ModalityTier.SOFT_VOICE_NUDGE
    assert ingested == []


def test_frontend_engine_system_turn_ignores_addressee_gate_suppression() -> None:
    import time
    from speech.filters import ArbiterDecisionType
    from speech.frontend_engine import LiveSessionEngine

    worker = LiveSessionEngine.__new__(LiveSessionEngine)
    worker._system_turn_active = True
    worker._system_turn_until = time.monotonic() + 10.0
    worker._text_turn_active = True
    worker._text_prompt_authorized = False
    worker._is_authorized_turn = True
    worker._suppress_current_turn_audio = False
    worker._last_arbiter_result = None
    worker._turn_audio_needs_reset = False
    worker._wake_triggered_this_turn = False
    worker._addressee_eval_pending = True

    # Empty ambient noise during system turn must not schedule AddresseeGate evaluation
    worker._evaluate_addressee_turn("")
    assert worker._addressee_eval_pending is False

    # SILENCE and OFFER_CONFIRMATION must not suppress an active system turn
    silence_res = SimpleNamespace(
        decision=ArbiterDecisionType.SILENCE,
        explanation="Neural VAD classified audio as non-vocal ambient noise.",
        final_confidence=0.0,
        telemetry_payload={},
    )
    worker._apply_arbiter_result(silence_res, "")
    assert worker._suppress_current_turn_audio is False
    assert worker._is_authorized_turn is True

    confirm_res = SimpleNamespace(
        decision=ArbiterDecisionType.OFFER_CONFIRMATION,
        explanation="Low confidence",
        final_confidence=0.3,
        emit_audio=False,
        telemetry_payload={},
    )
    worker._apply_arbiter_result(confirm_res, "")
    assert worker._is_authorized_turn is True
    assert worker._text_turn_active is True


def test_manage_call_priority_tool_clarification_and_add(tmp_path: Path, monkeypatch: Any) -> None:
    import asyncio
    import json
    from connections.phone import call_policy
    from tools.builtins.call_priority_tool import execute_manage_call_priority

    cfg_path = tmp_path / "calls.json"
    cfg_path.write_text(
        json.dumps({"categories": {"family": [], "friends": [], "business": [], "others": []}, "spam": {}}),
        encoding="utf-8",
    )
    ev = call_policy.CallPolicyEvaluator(cfg_path)
    monkeypatch.setattr(call_policy, "_default_evaluator", ev)

    # Simulate an incoming call from "Rahul"
    ev.record_last_caller("Rahul", "Incoming call", "com.whatsapp")

    # 1. Missing category -> asks which category + optional aliases
    res_ask = asyncio.run(execute_manage_call_priority(action="add_priority", name="this contact"))
    assert res_ask["success"] is False
    assert res_ask["needs_clarification"] is True
    assert "Rahul" in res_ask["question"]
    assert "family" in res_ask["question"]

    # 2. Category provided without aliases -> adds and asks for optional alias
    res_added = asyncio.run(execute_manage_call_priority(action="add_priority", category="friends", name="this contact"))
    assert res_added["success"] is True
    assert res_added["ask_optional_alias"] is True
    assert ev.classify("Rahul", "Incoming call").tier_name == "URGENT_VOICE_INTERRUPT"
    assert ev.classify("Rahul", "Incoming call").category == "friends"

    # 3. Merge optional alias -> speaks alias
    res_alias = asyncio.run(
        execute_manage_call_priority(action="add_priority", category="friends", name="Rahul", aliases=["your friend Rahul"])
    )
    assert res_alias["success"] is True
    assert res_alias["ask_optional_alias"] is False
    assert ev.classify("Rahul", "Incoming call").display_name == "your friend Rahul"

    # 4. Block spam number
    res_spam = asyncio.run(execute_manage_call_priority(action="block_spam", name="+91 99112 23344"))
    assert res_spam["success"] is True
    assert ev.classify("+919911223344", "Incoming call").is_spam is True


def test_phone_adb_ring_phone_plays_audible_alert() -> None:
    calls: list[tuple[str, ...]] = []

    def _fake_run(adb_bin: str, serial: str, *args: str, timeout: float = 8.0) -> SimpleNamespace:
        calls.append(args)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    async def _fast_sleep(_sec: float) -> None:
        return None

    async def _run() -> None:
        with (
            patch("tools.builtins.phone_adb_tool.resolve_adb_binary", return_value="adb"),
            patch("tools.builtins.phone_adb_tool._get_first_online_serial", return_value="192.168.1.50:5555"),
            patch("tools.builtins.phone_adb_tool._run_adb_safe", side_effect=_fake_run),
            patch("tools.builtins.phone_adb_tool.asyncio.sleep", side_effect=_fast_sleep),
        ):
            res = await execute_phone_adb({"action": "ring_phone", "confirmed": True})
            assert res["success"] is True
            assert ("shell", "input", "keyevent", "224") in calls
            assert ("shell", "cmd", "media_session", "volume", "--stream", "2", "--set", "15") in calls
            assert ("shell", "cmd", "media_session", "volume", "--stream", "5", "--set", "15") in calls
            assert ("shell", "cmd", "vibrator_manager", "synced", "-f", "-B", "waveform", "400", "200", "400", "200", "400") in calls
            notif_pings = [c for c in calls if len(c) >= 4 and c[:4] == ("shell", "cmd", "notification", "post")]
            assert len(notif_pings) == 2

    asyncio.run(_run())


def test_call_assistant_screen_guards_when_no_call() -> None:
    from tools.builtins.system_tools import execute_call_assistant

    with (
        patch("actions.call_assistant.find_active_or_incoming_call", return_value=None),
        patch("actions.call_assistant.start_call_proxy") as mock_start,
    ):
        res = execute_call_assistant({"action": "screen"})
        assert res["success"] is False
        assert res["status"] == "no_call"
        assert res["incoming_call"] is False
        mock_start.assert_not_called()


def test_parse_dumpsys_notifications_with_when_extracts_timestamp() -> None:
    from connections.phone.daemon import parse_dumpsys_notifications_with_when

    raw = """
      NotificationRecord(0x222 pkg=com.whatsapp user=UserHandle{0} id=23 tag=null key=0|com.whatsapp|23|null|10127)
        when=1797311400236/1797311400236
        extras={
          android.title=String (Kiran💗)
          android.text=String (Incoming voice call)
        }
        category=call
    """
    parsed = parse_dumpsys_notifications_with_when(raw)
    pkg, title, body, is_call, is_group, when_s = parsed["0|com.whatsapp|23|null|10127"]
    assert pkg == "com.whatsapp"
    assert title == "Kiran💗"
    assert body == "Incoming voice call"
    assert is_call is True
    assert is_group is False
    assert when_s is not None
    assert abs(when_s - 1797311400.236) < 0.01


def test_cognitive_bridge_formats_stale_call_as_missed_call(tmp_path: Path, monkeypatch: Any) -> None:
    import json
    from connections.phone import call_policy
    from core.cognitive_bridge import AyuCognitiveBridge

    cfg_path = tmp_path / "calls.json"
    cfg_path.write_text(
        json.dumps({
            "categories": {"family": [{"name": "Wife", "aliases": ["Kiran💗"], "numbers": []}], "friends": [], "business": [], "others": []},
            "spam": {},
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(call_policy, "_default_evaluator", call_policy.CallPolicyEvaluator(cfg_path))

    bridge = AyuCognitiveBridge(in_memory=True)
    emitted: list[Any] = []
    bridge.proactive.emit_event = lambda ev: emitted.append(ev)  # type: ignore[method-assign]

    bridge.phone_bridge.ingest_envelope({
        "app_pkg": "com.whatsapp",
        "sender_title": "Kiran💗",
        "text_body": "Incoming voice call",
        "thread_key": "0|com.whatsapp|23|null|10127",
        "action_taken": "POSTED",
        "metadata": {"is_incoming_call": True, "is_stale_call": True, "call_age_s": 960.0},
    })

    assert len(emitted) == 1
    ev = emitted[0]
    assert ev.event_type == "MISSED_CALL"
    assert ev.message == "Kiran💗 was trying to reach you on Whatsapp 16 minutes ago"
    assert ev.metadata["is_stale_call"] is True
    assert ev.metadata["is_incoming_call"] is False

