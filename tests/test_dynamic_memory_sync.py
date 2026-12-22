"""
Unit tests for Dynamic Memory & MEMORIES.md Auto-Evolution:
  1. New fact inserted into SemanticMemory as ACTIVE.
  2. Repeating same fact reinforces confidence without duplicating Markdown bullet.
  3. Changing a fact with USER_EXPLICIT immediately supersedes old fact,
     updates MEMORIES.md in place, and archives previous entry under Section 6.
  4. Fuzzy key normalization merges 'Workspace Root' and 'Workspace Root Path Update'.
  5. seed_semantic_facts_from_vault() imports active bullets cleanly.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
for p in (str(ROOT), str(SRC)):
    if p not in sys.path:
        sys.path.insert(0, p)

from brain.cognitive.memory.schema import init_database
from brain.cognitive.memory.semantic import SemanticMemoryManager
from brain.memory.manager.dynamic_sync import (
    seed_semantic_facts_from_vault,
    sync_memory_fact,
    update_markdown_vault_in_place,
)


def _make_sem() -> SemanticMemoryManager:
    conn = init_database(":memory:")
    return SemanticMemoryManager(conn)


def test_upsert_fact_reinforce_and_immediate_user_supersede():
    sem = _make_sem()

    r1 = sem.upsert_fact("operator", "favorite_editor", "Neovim", provenance="USER_EXPLICIT", now=100.0)
    assert r1["action"] == "inserted"
    assert r1["fact"].status == "ACTIVE"

    r2 = sem.upsert_fact("operator", "favorite_editor", "Neovim", provenance="USER_EXPLICIT", now=200.0)
    assert r2["action"] == "reinforced"
    assert r2["fact"].confidence >= r1["fact"].confidence

    r3 = sem.upsert_fact("operator", "favorite_editor", "Antigravity IDE", provenance="USER_EXPLICIT", now=300.0)
    assert r3["action"] == "superseded"
    assert r3["superseded_object"] == "Neovim"
    active = sem.get_active_facts()
    assert len(active) == 1
    assert active[0].object == "Antigravity IDE"


def test_markdown_vault_updates_in_place_and_archives(tmp_path: Path):
    md = tmp_path / "MEMORIES.md"
    r1 = update_markdown_vault_in_place(md, key="Workspace Root", value=r"Z:\A.Y.U.old", tag="SYSTEM", section="system", date_str="2026-12-21")
    assert r1["action"] == "inserted"

    # Fuzzy duplicate key + same value -> reinforced (no duplicate line)
    r2 = update_markdown_vault_in_place(md, key="Workspace Root Path Update", value=r"Z:\A.Y.U.old", tag="FACT", date_str="2026-12-21")
    assert r2["action"] == "reinforced"

    # Changed value -> replaced in place & old moved to Section 6 Archive
    r3 = update_markdown_vault_in_place(md, key="Workspace Root", value=r"Z:\A.Y.U.bkp", tag="SYSTEM", date_str="2026-12-21")
    assert r3["action"] == "superseded"
    assert r3["archived"] == r"Z:\A.Y.U.old"

    text = md.read_text(encoding="utf-8")
    assert "## 6. Archive / Superseded" in text
    active_part, archive_part = text.split("## 6. Archive / Superseded", 1)
    assert r"Z:\A.Y.U.bkp" in active_part
    assert r"Z:\A.Y.U.old" not in active_part
    assert r"Z:\A.Y.U.old" in archive_part


def test_sync_memory_fact_and_seed_vault(tmp_path: Path):
    md = tmp_path / "MEMORIES.md"
    sem = _make_sem()

    out1 = sync_memory_fact(
        key="Favorite Editor",
        value="Neovim",
        target="operator",
        section="operator",
        semantic_mgr=sem,
        vault_path=md,
    )
    assert out1["action"] == "inserted"

    out2 = sync_memory_fact(
        key="Favorite Editor",
        value="Antigravity IDE",
        target="operator",
        section="operator",
        semantic_mgr=sem,
        vault_path=md,
    )
    assert out2["action"] == "superseded"
    assert out2["superseded_object"] == "Neovim"

    # Fresh SemanticMemory seeded from vault skips archived Section 6 entry
    sem2 = _make_sem()
    seeded = seed_semantic_facts_from_vault(vault_path=md, semantic_mgr=sem2)
    assert seeded == 1
    active = sem2.get_active_facts()
    assert len(active) == 1
    assert active[0].object == "Antigravity IDE"
