"""Tests for Windows footguns/stdin= audit and resilient SQLite WAL auto-repair."""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
for p in (str(ROOT), str(SRC)):
    if p not in sys.path:
        sys.path.insert(0, p)


def test_audit_win32_safety_clean_across_core_runtime():
    from scripts.audit_win32_safety import audit_repository

    issues = audit_repository(ROOT)
    assert issues == [], "Win32 / stdin= audit violations:\n" + "\n".join(
        f"{it.file_path}:{it.line} [{it.kind}] {it.detail}" for it in issues
    )


def test_sqlite_resilient_open_handles_corrupt_wal_and_writes_audit_log(tmp_path):
    from core.sqlite_safe import open_resilient_sqlite

    db_path = tmp_path / "sample.db"
    audit_log = tmp_path / "sqlite_recovery_audit.jsonl"

    # 1. Create healthy DB with data in WAL mode
    conn = open_resilient_sqlite(db_path, label="test_wal.db", audit_log_path=audit_log)
    conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, val TEXT);")
    conn.execute("INSERT INTO items (val) VALUES ('preserved_row');")
    conn.commit()
    conn.close()

    # 2. Corrupt -wal sidecar cleanly (base DB stays salvageable via wal_sidecar_discard or iterdump)
    wal_path = tmp_path / "sample.db-wal"
    wal_path.write_bytes(b"\xff\x00CORRUPTED_WAL_GARBAGE" * 64)

    conn2 = open_resilient_sqlite(db_path, label="test_wal.db", audit_log_path=audit_log)
    rows = conn2.execute("SELECT val FROM items;").fetchall()
    conn2.close()
    assert [r[0] for r in rows] == ["preserved_row"]

    # 3. Total binary corruption triggers backup + quarantine + recreated empty DB + audit proof
    corrupt_db = tmp_path / "broken.db"
    corrupt_db.write_bytes(b"NOT A SQLITE DATABASE AT ALL \x00\xff\xfe" * 100)

    conn3 = open_resilient_sqlite(corrupt_db, label="broken.db", audit_log_path=audit_log)
    conn3.execute("CREATE TABLE ok (x INTEGER);")
    conn3.commit()
    conn3.close()

    assert list(tmp_path.glob("broken.db.malformed-backup-*"))
    assert list(tmp_path.glob("broken.db.corrupt-*"))
    assert audit_log.is_file()

    audit_rows = [json.loads(ln) for ln in audit_log.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(audit_rows) >= 1
    latest = audit_rows[-1]
    assert latest["strategy_used"] == "quarantined_recreated"
    assert latest["outcome"] == "quarantined"
    assert latest["timestamp"]
    assert latest["quarantine_path"]

