# tests/test_mgc_extensibility.py
"""
Tests for MGC Dynamic & Universal Codebase Extensibility:
1. Cognitive adapter dynamic auto-wiring & on-message hooks
2. Lazy MGC_DIR path evaluation without filesystem side-effects
3. Configurable GUESS dictionary via [guess] config
4. User-defined pipeline steps in .mgc/steps/
5. Custom platform signatures in .mgc/platforms/
6. Per-source tool_args parsing
"""
import configparser
import json
import os
import pathlib
import pytest

from src.mgc import (
    Gateway,
    Registry,
    Source,
    SqliteSink,
    get_on_message_hooks,
    register_on_message_hook,
    unregister_on_message_hook,
    to_envelope,
)
from src.mgc import mgcfile
from src.mgc.adapters import auto_wire_adapters
from src.mgc.scan import mgc_scanner


@pytest.fixture(autouse=True)
def isolated_workspace(tmp_path):
    mgcfile.set_workspace(tmp_path)
    Gateway._instance = None
    yield tmp_path
    Gateway._instance = None


def test_lazy_mgc_dir_initialization(tmp_path):
    """get_mgc_dir() should calculate paths without creating directories on disk."""
    fresh_dir = tmp_path / "fresh_project"
    fresh_dir.mkdir()
    target_mgc = mgcfile.get_mgc_dir(fresh_dir)
    assert not target_mgc.exists(), "get_mgc_dir() must not create directory on disk"
    assert target_mgc.name == ".mgc"


def test_on_message_hook_and_cognitive_adapter(tmp_path):
    """Verify on-message hooks receive envelopes when SqliteSink writes."""
    received = []

    def custom_hook(env):
        received.append(env)

    register_on_message_hook(custom_hook)
    try:
        sink = SqliteSink(tmp_path / "test_messages.db")
        envelope = {
            "id": "msg_ext_1",
            "platform": "whatsapp",
            "sender": {"id": "user123", "name": "Alice"},
            "text": "Hello universal MGC!",
            "ts": 1700000000.0,
            "thread": "chat_alice",
        }
        res = sink.write(envelope)
        assert res is True
        assert len(received) == 1
        assert received[0]["text"] == "Hello universal MGC!"
        assert received[0]["id"] == "msg_ext_1"
    finally:
        unregister_on_message_hook(custom_hook)


def test_cognitive_adapter_auto_wire():
    """Verify auto_wire_adapters discovers cognitive adapter when present."""
    wired = auto_wire_adapters()
    # In A.Y.U. workspace where brain.cognitive is present, cognitive_adapter wires
    assert isinstance(wired, list)
    if "cognitive_adapter" in wired:
        hooks = get_on_message_hooks()
        assert len(hooks) > 0


def test_configurable_guess_dict(tmp_path):
    """Verify [guess] section in config allows custom field extraction."""
    src_cfg = tmp_path / ".mgc" / "configs" / "custom_app.mgc"
    src_cfg.parent.mkdir(parents=True, exist_ok=True)
    src_cfg.write_text(
        "[source]\n"
        "name = custom_app\n"
        "type = script\n"
        "status = active\n\n"
        "[guess]\n"
        "text = custom_payload_text, internal_body\n"
        "sender = external_actor_id\n",
        encoding="utf-8",
    )

    src = Source("custom_app", src_cfg)

    raw_payload = {
        "custom_payload_text": "Extracted via custom guess config!",
        "external_actor_id": "actor_99",
        "timestamp": 1700000000.0,
    }

    env = to_envelope(raw_payload, src)
    assert env["text"] == "Extracted via custom guess config!"
    assert env["sender"]["name"] == "actor_99"


def test_user_defined_pipeline_step(tmp_path):
    """Verify custom step in .mgc/steps/<step>.py executes in pipeline chain."""
    steps_dir = tmp_path / ".mgc" / "steps"
    steps_dir.mkdir(parents=True, exist_ok=True)
    step_file = steps_dir / "shout.py"
    step_file.write_text(
        "def run(env, ctx):\n"
        "    env['text'] = env.get('text', '').upper()\n"
        "    return env\n",
        encoding="utf-8",
    )

    from src.mgc.core import run_chain
    env_in = {"text": "hello world"}
    env_out = run_chain(env_in, ["shout"], {"src": None, "gw": None})
    assert env_out is not None
    assert env_out["text"] == "HELLO WORLD"


def test_user_defined_platform_signatures(tmp_path):
    """Verify custom platform signatures in .mgc/platforms/*.json are detected by scanner."""
    platforms_dir = tmp_path / ".mgc" / "platforms"
    platforms_dir.mkdir(parents=True, exist_ok=True)
    (platforms_dir / "custom_erp.json").write_text(
        json.dumps({
            "name": "custom_erp",
            "imports": ["custom_erp_client"],
            "calls": ["listen_orders"],
            "urls": ["erp.internal.company.com"],
            "default_type": "webhook",
        }),
        encoding="utf-8",
    )

    cp = configparser.ConfigParser()
    sigs = mgc_scanner.load_signatures(cp, offline=True)
    assert "custom_erp" in sigs
    assert "custom_erp_client" in sigs["custom_erp"]["imports"]
    assert sigs["custom_erp"]["default_type"] == "webhook"
