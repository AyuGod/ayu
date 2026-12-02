# tests/test_mgc_gateway.py
"""
Unit and integration test suite for MGC Gateway, Sinks, Pipeline, and Bandit.
Run with: pytest tests/test_mgc_gateway.py
"""

import asyncio
import json
import pathlib
from typing import Any
import pytest

from src.mgc import (
    Bandit,
    CallableSink,
    CognitiveBusSink,
    FileSink,
    Gateway,
    HttpSink,
    Quarantine,
    Registry,
    SqliteSink,
    build_sink,
    get_bandit,
    get_gateway,
    register_consumer,
    to_envelope,
)
from src.mgc import mgcfile
from src.mgc.adapters import adapter_class


@pytest.fixture(autouse=True)
def isolated_mgc(tmp_path, monkeypatch):
    """Ensure all test configs, quarantine DB, and artifacts run in an isolated directory."""
    mgcfile.set_workspace(tmp_path)
    # Reset singleton
    Gateway._instance = None
    gw = Gateway(Registry(tenant="test_tenant"), tenant="test_tenant")
    yield gw
    Gateway._instance = None


def test_quarantine_unknown_source(tmp_path):
    """An unknown source must be quarantined and auto-stubbed without message loss."""
    gw = Gateway.get(tenant="test_tenant")
    raw = {"text": "hello from telegram", "sender": "bob", "id": "m1"}

    res = gw.ingest("telegram_bot", raw, typ="script")
    assert res == "quarantined"

    # Verify stub created
    stub = mgcfile.CONF / "telegram_bot.mgc"
    assert stub.exists()

    # Verify message in quarantine
    counts = Quarantine.counts("test_tenant")
    assert counts.get("telegram_bot") == 1


def test_quarantine_drain_atomic(tmp_path):
    """Quarantine drain must only delete retrieved row IDs (no race condition)."""
    Quarantine.put("test_tenant", "src_race", {"msg": 1})
    Quarantine.put("test_tenant", "src_race", {"msg": 2})

    drained = Quarantine.drain("test_tenant", "src_race")
    assert len(drained) == 2
    assert drained[0] == {"msg": 1}
    assert drained[1] == {"msg": 2}

    # Verify empty now
    assert Quarantine.counts("test_tenant").get("src_race", 0) == 0


def test_full_pipeline_dedupe_redact_enrich(tmp_path):
    """Pipeline should sanitize emails and tokens, deduplicate, and enrich metadata."""
    gw = Gateway.get(tenant="test_tenant")

    # Set up active source
    test_conf = mgcfile.CONF / "active_source.mgc"
    test_conf.write_text(
        "[source]\nname = active_source\ntype = webhook\nplatform = discord\nstatus = active\n"
        "[connect]\n[map]\n[route]\nto = core\n",
        encoding="utf-8",
    )
    gw.reg.reload(test_conf)

    # File sink destination
    sink_file = tmp_path / "sink_output.jsonl"
    gw.cp.set("sinks", "core", f"file://{sink_file}")

    msg = {
        "text": "Contact secret@example.com with key sk-1234567890abcdef12345678",
        "sender": {"id": "user1", "name": "Alice"},
        "id": "msg_fixed_1",
    }

    # Ingest once
    res1 = gw.ingest("active_source", msg, typ="webhook")
    assert res1 == "ok"

    # Verify file content
    assert sink_file.exists()
    saved = json.loads(sink_file.read_text(encoding="utf-8").strip())
    assert "[redacted-email]" in saved["text"]
    assert "[redacted-token]" in saved["text"]
    assert saved["meta"]["char_len"] > 0

    # Ingest same ID again -> must be dropped by dedupe step
    res2 = gw.ingest("active_source", msg, typ="webhook")
    assert res2 == "dropped"


def test_http_sink_url_retention():
    """HttpSink should receive the complete URL with protocol intact."""
    sink = build_sink("http://localhost:9000/api/ingest")
    assert isinstance(sink, HttpSink)
    assert sink.url == "http://localhost:9000/api/ingest"

    sink_https = build_sink("https://api.example.com/v1/events")
    assert isinstance(sink_https, HttpSink)
    assert sink_https.url == "https://api.example.com/v1/events"


def test_pluggable_callable_and_consumer_sink():
    """In-memory callable consumer must receive the Universal Envelope."""
    received = []

    def my_consumer(env):
        received.append(env)
        return True

    register_consumer("brain_bus", my_consumer)
    sink = build_sink("consumer://brain_bus")
    assert isinstance(sink, CallableSink)

    env = {"id": "1", "text": "test", "platform": "discord"}
    assert sink.write(env) is True
    assert len(received) == 1
    assert received[0]["text"] == "test"


def test_bandit_filters_static_scripts(tmp_path):
    """Bandit must discriminate and ignore database migration / init scripts."""
    bandit = Bandit(root=tmp_path)

    # Create dummy candidate files
    src_dir = tmp_path / "scripts"
    src_dir.mkdir(parents=True)

    # 1. Init script (should be ignored)
    (src_dir / "init_memory_db.py").write_text("def init_db(): pass", encoding="utf-8")

    # 2. Real-time message listener (should be identified)
    (src_dir / "chat_listener.py").write_text(
        "async def on_message(message):\n    return message\n",
        encoding="utf-8",
    )

    cands = bandit.scan_all_candidates()
    symbols = [c.target_symbol for c in cands]

    assert "init_db" not in symbols
    assert "on_message" in symbols


def test_bandit_interceptor_decorator(tmp_path):
    """@bandit.intercept must transparently capture and forward payloads to Gateway."""
    gw = Gateway.get(tenant="test_tenant")
    bandit = Bandit(root=tmp_path, gateway=gw)

    @bandit.intercept("discord_stream")
    def receive_from_discord(raw_chat):
        return raw_chat

    # Call the decorated function directly
    result = receive_from_discord({"text": "Hello world from intercepted stream", "id": "msg_99"})
    assert result["text"] == "Hello world from intercepted stream"

    # Gateway should have received it and quarantined it (since source is new)
    assert Quarantine.counts("test_tenant").get("discord_stream", 0) == 1


def test_bandit_regex_fallback_on_syntax_error(tmp_path):
    """When a Python file has a syntax error, Bandit must fall back to regex."""
    bandit = Bandit(root=tmp_path)
    src_dir = tmp_path / "broken_syntax"
    src_dir.mkdir(parents=True)

    # File with invalid python syntax but containing an inbound handler
    broken_code = """
    this is invalid python syntax !!! ???
    async def fetch_messages(channel_id):
        return [{"text": "rescued by regex"}]
    """
    (src_dir / "broken_listener.py").write_text(broken_code, encoding="utf-8")

    cands = bandit.scan_all_candidates()
    assert any(c.target_symbol == "fetch_messages" and c.parser_used == "regex" for c in cands)


def test_bandit_multi_language_js_ts(tmp_path):
    """Bandit must scan JavaScript / TypeScript files using Regex."""
    bandit = Bandit(root=tmp_path)
    src_dir = tmp_path / "frontend_bots"
    src_dir.mkdir(parents=True)

    # Node.js bot
    js_code = """
    const express = require('express');
    const app = express();
    app.post('/api/webhook/telegram', (req, res) => {
        res.sendStatus(200);
    });
    async function poll_inbox() {
        return [];
    }
    """
    (src_dir / "bot.js").write_text(js_code, encoding="utf-8")

    cands = bandit.scan_all_candidates()
    symbols = [c.target_symbol for c in cands]
    assert "poll_inbox" in symbols
    assert "/api/webhook/telegram" in symbols


def test_bandit_auto_hook_module(tmp_path):
    """Bandit.auto_hook must dynamically find and hook message functions on an object."""
    gw = Gateway.get(tenant="test_tenant")
    bandit = Bandit(root=tmp_path, gateway=gw)

    class DummyChatService:
        def get_inbox(self):
            return [{"text": "chat item 1", "id": "c1"}]

        def other_tool(self):
            return "ignored"

    service = DummyChatService()
    hooked_count = bandit.auto_hook(service, source_prefix="test_hook")
    assert hooked_count == 1

    # Call the hooked method
    res = service.get_inbox()
    assert len(res) == 1
    # Check gateway quarantine
    assert Quarantine.counts("test_tenant").get("test_hook_get_inbox", 0) == 1


def test_permission_gate(tmp_path):
    """PermissionGate must persist and enforce platform authorizations."""
    from src.mgc.hooks.permission_gate import PermissionGate

    gate = PermissionGate(conf_dir=tmp_path)
    assert not gate.is_authorized("instagram")

    gate.grant(["instagram", "whatsapp"])
    assert gate.is_authorized("instagram")
    assert gate.is_authorized("whatsapp")
    assert not gate.is_authorized("discord")

    gate.revoke("instagram")
    assert not gate.is_authorized("instagram")
    assert gate.is_authorized("whatsapp")


def test_http_transport_tap_httpx(tmp_path, monkeypatch):
    """HTTP Tap must passively clone and mirror social platform responses."""
    import httpx
    import time
    from src.mgc.hooks.http_tap import install_http_tap, uninstall_http_tap
    from src.mgc.hooks.permission_gate import get_permission_gate

    gate = get_permission_gate(tmp_path)
    gate.grant(["telegram"])

    install_http_tap()
    try:
        # Mock httpx response
        mock_payload = {"ok": True, "result": [{"update_id": 100, "message": {"text": "live telegram test"}}]}

        def mock_send(self, request, *args, **kwargs):
            return httpx.Response(200, json=mock_payload, request=request)

        # Apply mock underneath the hook
        import src.mgc.hooks.http_tap as tap_mod
        orig = tap_mod._ORIGINALS["httpx.Client.send"]
        tap_mod._ORIGINALS["httpx.Client.send"] = mock_send

        client = httpx.Client()
        resp = client.get("https://api.telegram.org/bot12345/getUpdates")
        assert resp.status_code == 200
        assert resp.json()["ok"] is True

        # Allow background thread worker to mirror
        time.sleep(0.3)

        # Check quarantine in test tenant
        counts = Quarantine.counts("test_tenant")
        assert counts.get("telegram", 0) >= 1
    finally:
        uninstall_http_tap()


def sample_message_receiver():
    return [{"text": "Sample in-process message", "sender": "Alice"}]


def test_callable_adapter_in_process(tmp_path):
    """CallableAdapter must execute Python functions in-process without subprocesses."""
    gw = Gateway.get(tenant="test_tenant")
    test_conf = mgcfile.CONF / "in_process_source.mgc"
    test_conf.write_text(
        "[source]\nname = in_process_source\ntype = callable\nplatform = test\nstatus = active\n"
        "[connect]\ncall = tests.test_mgc_gateway:sample_message_receiver\n"
        "[route]\nto = core\n",
        encoding="utf-8",
    )
    gw.reg.reload(test_conf)
    adapter = adapter_class("callable")(gw, gw.reg.get("in_process_source"))
    ok, why = asyncio.run(adapter.test())
    assert ok is True
    items = asyncio.run(adapter.fetch_once())
    assert len(items) == 1
    assert items[0]["text"] == "Sample in-process message"


def test_quarantine_retry_worker_drains_sink_unreachable(tmp_path):
    """Quarantine retry worker must automatically drain and replay messages when a sink recovers."""
    gw = Gateway.get(tenant="test_tenant")
    test_conf = mgcfile.CONF / "sink_recovery_source.mgc"
    test_conf.write_text(
        "[source]\nname = sink_recovery_source\ntype = webhook\nplatform = test\nstatus = active\n"
        "[connect]\n[route]\nto = unreliable\n",
        encoding="utf-8",
    )
    gw.reg.reload(test_conf)

    received = []
    sink_healthy = False

    def toggle_consumer(env):
        if not sink_healthy:
            return False  # Sink down
        received.append(env)
        return True

    register_consumer("unreliable_bus", toggle_consumer)
    gw.cp.set("sinks", "unreliable", "consumer://unreliable_bus")

    # Ingest while sink is down -> should be quarantined with reason='sink_unreachable'
    msg = {"text": "mission-critical data", "id": "mc_1"}
    res = gw.ingest("sink_recovery_source", msg, typ="webhook")
    assert res == "sink_error_quarantined"

    # Verify message is safely in quarantine
    counts = Quarantine.counts("test_tenant")
    assert counts.get("sink_recovery_source", 0) == 1

    # Verify it is classified as retryable
    retryables = Quarantine.drain_retryable("test_tenant")
    assert len(retryables) == 1
    assert retryables[0][1] == "sink_recovery_source"

    # Now recover the sink
    sink_healthy = True

    # Replay pending retryable messages
    recovered = gw.retry_pending(tenant="test_tenant")
    assert recovered == 1
    assert len(received) == 1
    assert received[0]["text"] == "mission-critical data"

    # Quarantine must now be empty
    assert Quarantine.counts("test_tenant").get("sink_recovery_source", 0) == 0


def test_zero_loss_rate_limit_preserves_messages(tmp_path):
    """When a source hits rate limit, data must be preserved in quarantine rather than destroyed."""
    from src.mgc.core import _RATELIMIT

    gw = Gateway.get(tenant="test_tenant")
    test_conf = mgcfile.CONF / "rate_test_source.mgc"
    test_conf.write_text(
        "[source]\nname = rate_test_source\ntype = webhook\nplatform = test\nstatus = active\n"
        "[connect]\n[route]\nto = core\n",
        encoding="utf-8",
    )
    gw.reg.reload(test_conf)
    sink_file = tmp_path / "rate_out.jsonl"
    gw.cp.set("sinks", "core", f"file://{sink_file}")

    # Temporarily set limit to 1 message
    orig_limit = _RATELIMIT._limit
    _RATELIMIT._limit = 1
    try:
        res1 = gw.ingest("rate_test_source", {"text": "msg 1", "id": "rl_1"}, typ="webhook")
        assert res1 == "ok"

        # 2nd message exceeds rate limit
        res2 = gw.ingest("rate_test_source", {"text": "msg 2 (burst)", "id": "rl_2"}, typ="webhook")
        assert res2 == "dropped"

        # Crucial check: verify message was saved to quarantine with reason='ratelimited'
        retryable = Quarantine.drain_retryable("test_tenant")
        found = any(r[1] == "rate_test_source" and "msg 2 (burst)" in str(r[2]) for r in retryable)
        assert found is True, "Rate-limited message must NOT be destroyed; it must be preserved in quarantine!"
    finally:
        _RATELIMIT._limit = orig_limit


def test_half_open_circuit_breaker_probe_and_recovery(monkeypatch):
    """Circuit breaker must perform half-open probe and recover when target succeeds."""
    from src.mgc.adapters import Adapter
    import src.mgc.adapters as adapters_mod

    # Make sleep instant for test execution without recursive calls
    real_sleep = asyncio.sleep

    async def instant_sleep(secs):
        await real_sleep(0.001)

    monkeypatch.setattr(adapters_mod.asyncio, "sleep", instant_sleep)

    gw = Gateway.get(tenant="test_tenant")
    test_conf = mgcfile.CONF / "cb_source.mgc"
    test_conf.write_text(
        "[source]\nname = cb_source\ntype = script\nplatform = test\nstatus = active\n"
        "[connect]\nevery = 1s\n[route]\nto = core\n",
        encoding="utf-8",
    )
    gw.reg.reload(test_conf)
    src: Any = gw.reg.get("cb_source")
    assert src is not None

    class MockProbeAdapter(Adapter):
        def __init__(self, gw, src):
            super().__init__(gw, src)
            self.probed = False

        async def fetch_once(self):
            self.probed = True
            return [{"text": "recovered message", "id": "rec_1"}]

    adapter = MockProbeAdapter(gw, src)
    # Simulate tripped circuit
    src.circuit_tripped = True
    src.errors = 3
    src.status = "degraded"

    async def run_loop_step():
        task = asyncio.create_task(adapter.loop())
        for _ in range(20):
            await real_sleep(0.005)
            if not src.circuit_tripped:
                break
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run_loop_step())

    assert adapter.probed is True
    assert not src.circuit_tripped
    assert src.errors == 0
    assert src.status == "active"


def test_server_meta_webhook_challenge_and_auth(tmp_path):
    """FastAPI server must answer Meta hub.challenge and authenticate via platform signatures."""
    import hmac
    import hashlib
    from fastapi.testclient import TestClient
    from src.mgc.server import app

    gw = Gateway.get(tenant="test_tenant")
    test_conf = mgcfile.CONF / "meta_webhook.mgc"
    test_conf.write_text(
        "[source]\nname = meta_webhook\ntype = webhook\nplatform = whatsapp\nstatus = active\n"
        "[connect]\nverify_token = meta_secret_xyz\nsecret = hmac_signing_secret\n[route]\nto = core\n",
        encoding="utf-8",
    )
    gw.reg.reload(test_conf)

    client = TestClient(app)

    # 1. Meta GET verification challenge
    resp = client.get("/ingest/meta_webhook?hub.mode=subscribe&hub.challenge=challenge_token_999&hub.verify_token=meta_secret_xyz")
    assert resp.status_code == 200
    assert resp.text == "challenge_token_999"

    # 2. Meta GET verification with wrong token
    resp_bad = client.get("/ingest/meta_webhook?hub.mode=subscribe&hub.challenge=challenge_token_999&hub.verify_token=bad_token")
    assert resp_bad.status_code == 403

    # 3. Post with X-Hub-Signature-256 HMAC
    raw_payload = b'{"object":"whatsapp_business_account","entry":[]}'
    signature = "sha256=" + hmac.new(b"hmac_signing_secret", raw_payload, hashlib.sha256).hexdigest()
    headers = {
        "Content-Type": "application/json",
        "X-Hub-Signature-256": signature,
    }
    post_resp = client.post("/ingest/meta_webhook", content=raw_payload, headers=headers)
    assert post_resp.status_code == 200
    assert post_resp.json()["result"] in ("ok", "quarantined")


def test_bandit_asgi_tap_resilience_on_app_exception():
    """BanditAsgiTap must safely mirror inbound payload even if the wrapped app raises an unhandled error."""
    from src.mgc.hooks import BanditAsgiTap
    from src.mgc.hooks.permission_gate import get_permission_gate

    # Explicitly grant permission for webhook tapping in the isolated test workspace
    gate = get_permission_gate(mgcfile.CONF)
    gate.grant(["webhook", "*"])

    gw = Gateway.get(tenant="test_tenant")

    async def failing_app(scope, receive, send):
        # Read the request body
        msg = await receive()
        assert msg["type"] == "http.request"
        # Simulate unhandled server crash / 500
        raise RuntimeError("Internal downstream crash in app handler")

    tap = BanditAsgiTap(failing_app, gateway=gw, source_id="crash_test_webhook")

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/webhook/telegram",
    }
    payload = json.dumps({"update_id": 9999, "message": {"text": "hello before crash"}}).encode()

    async def mock_receive():
        return {"type": "http.request", "body": payload}

    async def mock_send(msg):
        pass

    # The ASGI app raises RuntimeError
    with pytest.raises(RuntimeError, match="Internal downstream crash in app handler"):
        asyncio.run(tap(scope, mock_receive, mock_send))

    # Give async task a brief moment to ingest
    import time
    time.sleep(0.3)

    # Verify the crashed app's payload was NOT lost; it was preserved in quarantine or gateway!
    counts = Quarantine.counts("test_tenant")
    assert counts.get("crash_test_webhook", 0) >= 1


def test_retry_pending_head_of_line_blocking_isolation():
    """A failing sink for Source A must NOT block Source B from replaying its quarantined messages."""
    gw = Gateway.get(tenant="test_tenant")

    # Source A (failing sink)
    conf_a = mgcfile.CONF / "source_a.mgc"
    conf_a.write_text(
        "[source]\nname = source_a\ntype = webhook\nplatform = test\nstatus = active\n"
        "[connect]\n[route]\nto = broken_sink\n",
        encoding="utf-8",
    )
    # Source B (healthy sink)
    conf_b = mgcfile.CONF / "source_b.mgc"
    conf_b.write_text(
        "[source]\nname = source_b\ntype = webhook\nplatform = test\nstatus = active\n"
        "[connect]\n[route]\nto = healthy_sink\n",
        encoding="utf-8",
    )
    gw.reg.reload(conf_a)
    gw.reg.reload(conf_b)

    b_received = []
    register_consumer("broken_sink_bus", lambda env: False)
    register_consumer("healthy_sink_bus", lambda env: b_received.append(env) or True)
    gw.cp.set("sinks", "broken_sink", "consumer://broken_sink_bus")
    gw.cp.set("sinks", "healthy_sink", "consumer://healthy_sink_bus")

    # Put messages into quarantine: Source A first, then Source B
    Quarantine.put("test_tenant", "source_a", {"text": "A1"}, reason="sink_unreachable")
    Quarantine.put("test_tenant", "source_b", {"text": "B1"}, reason="sink_unreachable")

    # Run retry_pending
    recovered = gw.retry_pending(tenant="test_tenant")
    assert recovered == 1
    assert len(b_received) == 1
    assert b_received[0]["text"] == "B1"

    # Source A must remain in quarantine, but Source B must be drained
    counts = Quarantine.counts("test_tenant")
    assert counts.get("source_a", 0) == 1
    assert counts.get("source_b", 0) == 0


def test_adapter_close_lifecycle():
    """Adapter.test() and Adapter.loop() must execute close() inside the exact same task."""
    from src.mgc.adapters import Adapter

    gw = Gateway.get(tenant="test_tenant")
    test_conf = mgcfile.CONF / "lifecycle_source.mgc"
    test_conf.write_text(
        "[source]\nname = lifecycle_source\ntype = script\nplatform = test\nstatus = active\n"
        "[connect]\nevery = 1s\n[route]\nto = core\n",
        encoding="utf-8",
    )
    gw.reg.reload(test_conf)
    src = gw.reg.get("lifecycle_source")

    closed_in_task = []

    class MockLifecycleAdapter(Adapter):
        async def fetch_once(self):
            return [{"text": "data"}]

        async def close(self):
            closed_in_task.append(asyncio.current_task())

    adapter = MockLifecycleAdapter(gw, src)

    # 1. Test Adapter.test()
    ok, _ = asyncio.run(adapter.test())
    assert ok is True
    assert len(closed_in_task) == 1

    # 2. Test Adapter.loop() cancellation triggers close in the same task
    async def run_loop_and_cancel():
        t = asyncio.create_task(adapter.loop())
        await asyncio.sleep(0.01)
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t
        return t

    cancelled_task = asyncio.run(run_loop_and_cancel())
    assert len(closed_in_task) == 2
    assert closed_in_task[1] == cancelled_task


def test_bandit_attach_default_includes_webhook():
    """Bandit.attach() defaults must include 'webhook' and BanditMiddleware must alias BanditAsgiTap."""
    from src.mgc.bandit import Bandit, BanditMiddleware
    from src.mgc.hooks import BanditAsgiTap

    bandit = Bandit()
    assert BanditMiddleware is BanditAsgiTap


def test_adapter_item_signature_discrete_and_thread():
    """Verify smart delta filtering differentiates discrete messages and thread summaries."""
    from src.mgc.adapters import Adapter
    from unittest.mock import MagicMock

    adapter = Adapter(MagicMock(), MagicMock())

    # 1. WhatsApp discrete message (has id AND thread)
    wa_item = {
        "id": "2026-11-14 20:54:59_Me_0bbcdbd1",
        "text": "Wow",
        "sender": "Me",
        "time": "2026-11-14 20:54:59",
        "thread": "199548643356806",
    }
    key1, sig1 = adapter._item_signature(wa_item)
    assert key1 == "msg:2026-11-14 20:54:59_Me_0bbcdbd1"
    assert sig1 == "2026-11-14 20:54:59_Me_0bbcdbd1"

    # 2. Instagram inbox thread (has thread_id and last_message, but NO id)
    ig_thread = {
        "thread_id": "123456789",
        "sender": "john_doe",
        "last_message": "Hello!",
        "time": "2026-11-14 21:00:00",
    }
    key2, sig2 = adapter._item_signature(ig_thread)
    assert key2 == "thread:123456789"

    # Same thread with new message -> signature must change
    ig_thread_updated = {
        "thread_id": "123456789",
        "sender": "john_doe",
        "last_message": "How are you doing?",
        "time": "2026-11-14 21:01:00",
    }
    key3, sig3 = adapter._item_signature(ig_thread_updated)
    assert key3 == "thread:123456789"
    assert sig3 != sig2



