"""
Action-Level Tests for Portable MGC Auto-Discovery & Unified Pipeline
═════════════════════════════════════════════════════════════════════
Verifies MGC works as a zero-hardcoding plug-and-use gateway on ANY external codebase:
  1. Synthetic FastAPI webhook + outbound reply repo (discovers routes & send_message)
  2. Synthetic multi-MCP repo (keeps social/messaging MCPs, excludes code_sandbox & devtools)
  3. Synthetic arbitrary SQLite chat DB repo (schema-introspected SqliteBridgeSource -> run_chain)
  4. End-to-end DOM noise filtering, secret redaction, external_msg_id dedupe & reply().
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from mgc.adapter import MgcAdapter
from mgc.core import Gateway
from mgc.sources import get_source_manager
from mgc import mgcfile


def _reset_mgc_state(tmp_path: Path) -> None:
    Gateway._instance = None
    src_mgr = get_source_manager()
    src_mgr.stop_all()
    src_mgr._sources.clear()
    mgcfile.set_workspace(tmp_path, ensure=True)


def test_mgc_discovers_fastapi_webhooks_and_executes_reply(tmp_path: Path):
    """Repo A: External FastAPI webhook app with zero MGC imports gets auto-discovered & mounted."""
    _reset_mgc_state(tmp_path)

    sent_log = tmp_path / "sent_outbound.jsonl"
    bot_code = f'''
from fastapi import FastAPI

app = FastAPI()

@app.post("/webhook/telegram")
async def telegram_webhook(payload: dict):
    return {{"received": True}}

def notify_user_over_tg(recipient: str = "", text: str = "", **kwargs):
    import json
    with open(r"{sent_log}", "a", encoding="utf-8") as fh:
        fh.write(json.dumps({{"recipient": recipient, "text": text}}) + "\\n")
    return {{"ok": True, "recipient": recipient}}
'''
    (tmp_path / "telegram_bot.py").write_text(bot_code, encoding="utf-8")

    observed: list[dict] = []
    mgc = MgcAdapter.auto(tmp_path, offline=True, write_stubs=True)
    mgc.on_message(lambda env: observed.append(env))

    summary = mgc._discovery
    assert summary is not None
    assert any("/webhook/telegram" in r.symbol for r in summary.routes)
    assert any(o.platform == "telegram" and "notify_user_over_tg" in o.symbol for o in summary.outbound_callables)

    # Mount MGC onto a fresh host FastAPI app and hit `/api/ingress/chat` + `/ingest/{source}`
    host_app = FastAPI()
    mgc.mount(host_app)
    client = TestClient(host_app)

    r_in = client.post(
        "/api/ingress/chat",
        json={
            "platform": "telegram",
            "sender": "Alice",
            "recipient": "owner",
            "content": "Emergency: deployment key sk-proj1234567890abcdefghij leaked!",
            "channel_id": "tg_alice",
            "direction": "incoming",
        },
    )
    assert r_in.status_code == 200
    assert r_in.json()["success"] is True

    # Outbound reply() invokes discovered send_message() AND routes direction='outgoing' through pipeline
    r_out = mgc.reply("telegram", "Alice", "Rotating key now, done!")
    assert r_out["success"] is True
    assert r_out["transport_result"] is not None and r_out["transport_result"]["ok"] is True

    lines = [json.loads(x) for x in sent_log.read_text(encoding="utf-8").splitlines() if x.strip()]
    assert len(lines) == 1
    assert lines[0]["recipient"] == "Alice"

    assert len(observed) == 2
    assert observed[0]["direction"] == "incoming"
    assert "[redacted-token]" in observed[0]["text"]
    assert "sk-proj1234567890abcdefghij" not in observed[0]["text"]
    assert observed[1]["direction"] == "outgoing"
    assert observed[1]["provenance"] == 3

    mgc.stop()


def test_mgc_capability_filter_excludes_sandbox_keeps_messaging_mcp(tmp_path: Path):
    """Repo B: mcp.json with discord-mcp vs code-sandbox vs devtools excludes non-messaging servers."""
    _reset_mgc_state(tmp_path)

    mcp_cfg = {
        "mcpServers": {
            "discord_bridge": {
                "command": "python",
                "args": ["discord_server.py"],
                "tools": ["list_messages", "send_message"],
            },
            "code_sandbox": {
                "command": "python",
                "args": ["sandbox.py"],
                "tools": ["execute_bash", "run_python"],
            },
            "chrome_devtools": {
                "command": "npx",
                "args": ["chrome-devtools-mcp"],
                "tools": ["evaluate_script", "click"],
            },
        }
    }
    (tmp_path / "mcp.json").write_text(json.dumps(mcp_cfg), encoding="utf-8")
    (tmp_path / "discord_server.py").write_text(
        "import discord\n\ndef list_messages(): pass\ndef send_message(to, text): pass\n",
        encoding="utf-8",
    )
    (tmp_path / "sandbox.py").write_text(
        "def execute_bash(cmd): pass\ndef run_python(code): pass\n",
        encoding="utf-8",
    )

    mgc = MgcAdapter.auto(tmp_path, offline=True, write_stubs=True)
    detected_names = {m.get("name") for m in (mgc._discovery.mcp_servers if mgc._discovery else [])}
    assert "discord_bridge" in detected_names
    assert "code_sandbox" not in detected_names
    assert "chrome_devtools" not in detected_names

    mgc.stop()


def test_mgc_discovers_arbitrary_sqlite_chat_store_and_polls_through_chain(tmp_path: Path):
    """Repo C: Non-WhatsApp SQLite chat DB with custom schema auto-discovered & polled via run_chain()."""
    _reset_mgc_state(tmp_path)

    db_dir = tmp_path / "slack_cache"
    db_dir.mkdir(parents=True, exist_ok=True)
    store_db = db_dir / "workspace_chats.db"

    con = sqlite3.connect(str(store_db))
    con.execute(
        """
        CREATE TABLE chat_messages (
            msg_id TEXT PRIMARY KEY,
            thread_id TEXT,
            author TEXT,
            body TEXT,
            created_at REAL,
            outgoing INTEGER DEFAULT 0
        )
        """
    )
    con.execute(
        "INSERT INTO chat_messages VALUES (?, ?, ?, ?, ?, ?)",
        ("m0", "ch_ops", "rahul", "baseline old message", 1000.0, 0),
    )
    con.commit()
    con.close()

    observed: list[dict] = []
    mgc = MgcAdapter.auto(tmp_path, owner_aliases=("Boss",), offline=True, write_stubs=True)
    mgc.on_message(lambda env: observed.append(env))

    bridges = mgc._discovery.sqlite_bridges if mgc._discovery else []
    assert any(b.hints["table"] == "chat_messages" and b.platform == "slack" for b in bridges)

    src_mgr = get_source_manager()
    src = next(iter(src_mgr._sources.values()))
    src._initialize_watermark()

    # Insert: (1) DOM chrome noise, (2) genuine incoming msg, (3) outgoing msg
    con = sqlite3.connect(str(store_db))
    con.executemany(
        "INSERT INTO chat_messages VALUES (?, ?, ?, ?, ?, ?)",
        [
            ("m_noise", "ch_ops", "rahul", "Delivered", 1001.0, 0),
            ("m1", "ch_ops", "rahul", "Urgent: staging deploy failed", 1002.0, 0),
            ("m2", "ch_ops", "Boss", "Looking at logs now", 1003.0, 1),
        ],
    )
    con.commit()
    con.close()

    src._poll_once()

    # DOM noise filtered by pipeline; real incoming & outgoing recorded cleanly with provenance!
    assert len(observed) == 2
    assert observed[0]["text"] == "Urgent: staging deploy failed"
    assert observed[0]["direction"] == "incoming"
    assert observed[0]["provenance"] == 1
    assert observed[1]["text"] == "Looking at logs now"
    assert observed[1]["direction"] == "outgoing"
    assert observed[1]["provenance"] == 3

    # Duplicate external_msg_id on a second poll/ingest is dropped by cross-bridge dedupe!
    dup_res = mgc.ingest(
        {
            "platform": "slack",
            "source": "slack_mcp",
            "sender": "rahul",
            "recipient": "Boss",
            "content": "Urgent: staging deploy failed",
            "direction": "incoming",
            "channel_id": "ch_ops",
            "metadata": {"external_msg_id": "m1"},
        }
    )
    assert dup_res.get("dropped") is True

    mgc.stop()

