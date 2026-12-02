"""
Action-Level Tests for Standalone CognitiveAdapter & Real ONNX Semantic Embeddings
══════════════════════════════════════════════════════════════════════════════════
Uses the real local ONNX `intfloat/multilingual-e5-small` model in `.config/models`
inside an isolated temporary workspace to verify:
  1. Cross-lingual EN <-> Hinglish semantic cosine similarity & real ColdArchive recall.
  2. `reindex_embeddings()` upgrading legacy hash vectors to ONNX in SQLite.
  3. Zero A.Y.U. repo hardcoding (runs from any `tmp_path` directory).
  4. Real HMAC TOCTOU rejection + untrusted provenance L1 demotion (`authorize_tool`).
  5. Full SQLite persistence across restarts (commitments, facts, situations, ToM, feedback).
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from brain.cognitive.adapter import CognitiveAdapter
from brain.cognitive.core.config import CognitiveConfig, EmbedderSpec
from brain.cognitive.core.knobs import UserKnobs
from brain.cognitive.memory.embedder import HashingEmbedder, OnnxTextEmbedder
from brain.cognitive.memory.episodic import quantize_int8
from brain.cognitive.security.provenance import Prov

MODEL_DIR = Path(__file__).resolve().parent.parent / ".config" / "models" / "multilingual-e5-small"


def _make_isolated_config(tmp_path: Path) -> CognitiveConfig:
    spec = EmbedderSpec.from_dir(MODEL_DIR) if MODEL_DIR.is_dir() else EmbedderSpec(provider="auto")
    return CognitiveConfig(
        data_dir=tmp_path / "cog_data",
        db_path=tmp_path / "cog_data" / "cognitive.db",
        journal_path=tmp_path / "cog_data" / "journal.jsonl",
        log_path=tmp_path / "cog_data" / "events.jsonl",
        config_file=tmp_path / "cog_data" / "knobs.json",
        owner_aliases=("owner", "Boss"),
        embedder=spec,
    )


@pytest.mark.skipif(not MODEL_DIR.is_dir(), reason="multilingual-e5-small ONNX model not installed")
def test_onnx_e5_semantic_cross_lingual_retrieval_and_reindex(tmp_path: Path):
    """Real ONNX E5 model ranks EN query to Hinglish passage & reindex upgrades hash rows."""
    cfg = _make_isolated_config(tmp_path)
    adapter = CognitiveAdapter(config=cfg)

    assert isinstance(adapter.embedder, OnnxTextEmbedder)
    assert adapter.embedder.dim == 384
    assert "multilingual-e5-small" in adapter.embedder.model_version

    q = adapter.embedder.embed("when will you send the project budget report", mode="query")
    p_match = adapter.embedder.embed("kal subah project budget report bhej dunga", mode="passage")
    p_unrelated = adapter.embedder.embed("pizza delivery arrived at the front gate", mode="passage")

    cos_match = float(q @ p_match)
    cos_unrel = float(q @ p_unrelated)
    assert cos_match > cos_unrel + 0.05

    # Seed one legacy hashing row in SQLite + one ONNX event
    legacy_hash = HashingEmbedder(dim=384).embed("quarterly finance audit due Friday")
    cur = adapter.db_conn.execute(
        """
        INSERT INTO events(id, dedupe_key, ts, source, actor, thread_id, content, content_mode, sensitivity, provenance, salience, importance, stability_s, last_access_ts)
        VALUES (?, ?, ?, ?, ?, ?, ?, 'FULL', 0.0, 1, 0.7, 0.7, 259200, ?)
        """,
        ("legacy_1", "k_leg_1", time.time(), "slack", "rahul", "th_fin", "quarterly finance audit due Friday", time.time()),
    )
    rid = cur.lastrowid
    adapter.db_conn.execute(
        "INSERT INTO embeddings(rid, model_version, dim, vec_int8) VALUES (?, ?, ?, ?)",
        (rid, "hashing-stub-384", 384, quantize_int8(legacy_hash)),
    )
    adapter.db_conn.commit()

    upgraded = adapter.reindex_embeddings(batch_size=10)
    assert upgraded == 1
    row = adapter.db_conn.execute("SELECT model_version FROM embeddings WHERE rid=?", (rid,)).fetchone()
    assert row is not None and row[0] == adapter.embedder.model_version

    # Recall cross-lingually from archive
    adapter.archive.add_event("hinglish_1", time.time(), "whatsapp", "rahul", "th_rep", "kal subah project report bhej dunga", 2, 0.8, 0.8)
    hits = adapter.archive.search("project report delivery timing", k=3)
    assert any("project report bhej dunga" in h["content"] for h in hits)

    adapter.close()


def test_cognitive_adapter_hmac_toctou_and_provenance_gating(tmp_path: Path):
    """ActionGate + ConfirmationAuthority rejects TOCTOU arg tampering & caps untrusted inputs at L1."""
    cfg = _make_isolated_config(tmp_path)
    issued_tokens: list[tuple[str, dict, str]] = []

    def confirm_cb(action_type, args, reason, why_card=None, token=None) -> bool:
        issued_tokens.append((action_type, dict(args), token or ""))
        return action_type == "send_email" and args.get("to") == "rahul@example.com"

    adapter = CognitiveAdapter(config=cfg, confirmation=confirm_cb)

    # 1. Untrusted input NEVER prompts confirmation modal (P-28 modal fatigue shield)
    untrusted = adapter.authorize_tool(
        "send_email",
        {"to": "evil@attacker.com", "body": "secrets"},
        context_provenance=Prov.EXTERNAL_UNTRUSTED,
        proposed_level=2,
        user_verified_rule=False,
    )
    assert untrusted.allowed is False
    assert untrusted.verdict == "SUGGEST_PILL_ONLY"
    assert len(issued_tokens) == 0  # never popped a modal

    # 2. Trusted L2 action mints valid HMAC token for exact args -> succeeds & captures token
    ok_res = adapter.authorize_tool(
        "send_email",
        {"to": "rahul@example.com", "body": "Q4 deck"},
        context_provenance=Prov.USER_EXPLICIT,
        proposed_level=2,
        user_verified_rule=True,
    )
    assert ok_res.allowed is True
    assert ok_res.token is not None

    # 3. TOCTOU attack: reuse captured token with altered args OR replay same token -> BLOCKED
    tampered = adapter._authority.verify(
        ok_res.token,
        adapter._authority.action_hash("send_email", {"to": "attacker@evil.com", "body": "Q4 deck"}),
        time.time(),
    )
    assert tampered is False

    replay = adapter._authority.verify(
        ok_res.token,
        adapter._authority.action_hash("send_email", {"to": "rahul@example.com", "body": "Q4 deck"}),
        time.time(),
    )
    assert replay is False

    adapter.close()


def test_cognitive_adapter_full_sqlite_persistence_across_restart(tmp_path: Path):
    """Commitments, situations, sender trust, ToM, facts + feedback survive process restart."""
    cfg = _make_isolated_config(tmp_path)
    deliveries: list[dict] = []
    now = 1_700_000_000.0

    a1 = CognitiveAdapter(config=cfg)
    a1.mount(
        delivery=lambda p: deliveries.append(p),
        trusted_contacts={"rahul": {"channel": "whatsapp", "key": "rahul", "aliases": ["Rahul"]}},
    )
    a1.configure_knobs(UserKnobs(focus_strictness=0.40, hourly_budget_max=5))

    # Incoming request from bound contact + deferred outgoing reply spawning SELF_PROMISE
    r_in = a1.on_message({
        "platform": "whatsapp",
        "sender": "Rahul",
        "recipient": "owner",
        "channel_id": "wa_rahul",
        "text": "Urgent: please share the architecture diagram by 6 PM today",
        "direction": "incoming",
        "provenance": int(Prov.EXTERNAL_CONTACT),
        "ts": now,
    })
    assert r_in["provenance"] == int(Prov.EXTERNAL_CONTACT)

    r_out = a1.on_message({
        "platform": "whatsapp",
        "sender": "owner",
        "recipient": "Rahul",
        "channel_id": "wa_rahul",
        "text": "On a call right now, I'll send it tomorrow morning",
        "direction": "outgoing",
        "ts": now + 30.0,
    })
    assert r_out["kind"] == "OUTGOING_RESOLVED"
    assert len(r_out["commitments_spawned"]) == 1
    cid = r_out["commitments_spawned"][0]

    # Store semantic fact linked to archived event + record ToM dwell
    ev_row = a1.db_conn.execute("SELECT id FROM events LIMIT 1").fetchone()
    a1.semantic.add_or_update_fact("Rahul", "owns", "architecture review", evidence_id=ev_row[0] if ev_row else None, now=now)
    a1.tom_model.observe_visual_exposure("wa_rahul", dwell_seconds=12.0, now=now + 60.0)

    # Record feedback in DualController + decision_log
    dlog_row = a1.db_conn.execute("SELECT id FROM decision_log LIMIT 1").fetchone()
    if dlog_row:
        fb = a1.record_feedback(dlog_row[0], "ACTED", now=now + 90.0)
        assert fb["feedback"] == "ACTED"

    a1.close()

    # Reboot fresh adapter from the exact same sqlite DB & config file
    a2 = CognitiveAdapter(config=cfg)
    assert cid in a2.engine.ledger.items
    assert a2.engine.ledger.items[cid].status == "OPEN"
    assert a2.knobs.hourly_budget_max == 5
    assert len(a2.semantic.query_facts(subject="Rahul")) == 1
    assert a2.tom_model.get_knowledge("wa_rahul", now=now + 70.0) >= 0.80
    assert a2.engine.stats["rahul"].replies >= 1

    # Verify DB tables populated cleanly
    assert a2.db_conn.execute("SELECT COUNT(*) FROM commitments").fetchone()[0] >= 1
    assert a2.db_conn.execute("SELECT COUNT(*) FROM situations").fetchone()[0] >= 1
    assert a2.db_conn.execute("SELECT COUNT(*) FROM decision_log").fetchone()[0] >= 1
    assert a2.db_conn.execute("SELECT COUNT(*) FROM arrival_baselines").fetchone()[0] >= 1

    a2.close()

