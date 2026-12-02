"""
Resilient SQLite Connector, WAL Guard & Highlighted Recovery Audit Trail.

Provides `open_resilient_sqlite()` for all A.Y.U. SQLite stores (`cognitive`,
`learning`, `mgc`, `dronzer`, `memory`, `instagram`):
1. Applies WAL + busy timeout cleanly with safe DELETE-mode fallback when WAL fails.
2. Runs fast `PRAGMA quick_check(1)` + integrity validation on open.
3. On corruption or broken WAL/SHM sidecars:
   - Bounds retries (`<= 3` per damaged file fingerprint) via a sidecar attempt ledger.
   - Archives raw forensic copies (capped at `3` `.malformed-backup-*` files) with
     disk headroom checks before mutating anything.
   - Runs staged scratch recovery: WAL discard -> REINDEX + FTS5 rebuild -> iterdump
     table salvage -> clean quarantine (`.corrupt-<ts>`) + fresh empty DB so A.Y.U.
     never crashes on startup.
4. Appends timestamped proof to `.logs/.ayu/logs/sqlite_recovery_audit.jsonl`,
   mirrors into `cognitive.jsonl` when available, and emits a highlighted warning banner.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from core.config import LOGS_DIR

logger = logging.getLogger("AYU.Core.SqliteSafe")

SQLITE_RECOVERY_AUDIT_LOG = LOGS_DIR / "sqlite_recovery_audit.jsonl"

_SIDECAR_SUFFIXES: Tuple[str, ...] = ("-wal", "-shm", "-journal")
_MAX_ATTEMPTS_PER_FINGERPRINT = 3
_MAX_BACKUP_RETENTION = 3
_MIN_HEADROOM_BYTES = 64 * 1024 * 1024
_PATH_LOCKS: Dict[str, threading.Lock] = {}
_PATH_LOCKS_GUARD = threading.Lock()


def _lock_for(db_file: Path) -> threading.Lock:
    key = os.path.normcase(str(db_file.resolve())) if db_file.exists() else os.path.normcase(str(db_file))
    with _PATH_LOCKS_GUARD:
        lk = _PATH_LOCKS.get(key)
        if lk is None:
            lk = threading.Lock()
            _PATH_LOCKS[key] = lk
        return lk


def _utc_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat()


def _emit_highlighted_audit(
    *,
    db_file: Path,
    label: str,
    symptom: str,
    action: str,
    outcome: str,
    backup_path: Optional[Path] = None,
    quarantine_path: Optional[Path] = None,
    rows_salvaged: int = 0,
    audit_log_path: Optional[Path] = None,
) -> None:
    """Persist timestamped proof and print a highlighted visibility banner."""
    ts = _utc_iso()
    record: Dict[str, Any] = {
        "timestamp": ts,
        "label": label,
        "db_path": str(db_file),
        "symptom": symptom[:400],
        "strategy_used": action,
        "backup_path": str(backup_path) if backup_path else None,
        "quarantine_path": str(quarantine_path) if quarantine_path else None,
        "rows_salvaged": rows_salvaged,
        "outcome": outcome,
    }
    target_log = audit_log_path or SQLITE_RECOVERY_AUDIT_LOG
    try:
        target_log.parent.mkdir(parents=True, exist_ok=True)
        with open(target_log, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception as exc:
        logger.debug("[SqliteSafe] Audit log write skipped: %s", exc)

    try:
        from brain.cognitive.watcher import get_cognitive_watcher
        get_cognitive_watcher().log("SQLITE_RECOVERY_AUDIT", record, level="WARNING")
    except Exception:
        pass

    banner = (
        f"\n[!!! SQLITE RECOVERY AUDIT @ {ts} !!!] "
        f"db={db_file.name} | strategy={action} | outcome={outcome} | rows={rows_salvaged}"
        + (f" | backup={backup_path.name}" if backup_path else "")
        + (f" | quarantine={quarantine_path.name}" if quarantine_path else "")
        + f" | symptom={symptom[:140]}\n"
    )
    logger.warning(banner.strip())


def _sample_fingerprint(db_file: Path) -> str:
    try:
        size = db_file.stat().st_size
        h = hashlib.sha256()
        h.update(str(size).encode("utf-8"))
        with open(db_file, "rb") as fh:
            head = bytearray(fh.read(4096))
            # Ignore SQLite change-counter bytes (24..28, 92..96) so normal commits stay stable
            if len(head) >= 96:
                head[24:28] = b"\x00\x00\x00\x00"
                head[92:96] = b"\x00\x00\x00\x00"
            h.update(head)
            if size > 8192:
                fh.seek(-4096, os.SEEK_END)
                h.update(fh.read(4096))
        return h.hexdigest()[:20]
    except OSError:
        return "unreadable"


def _sidecars(db_file: Path) -> List[Path]:
    return [db_file.with_name(db_file.name + sfx) for sfx in _SIDECAR_SUFFIXES]


def _remove_bundle(db_file: Path) -> None:
    for p in [db_file, *_sidecars(db_file)]:
        try:
            if p.exists():
                p.unlink()
        except OSError:
            pass


def _copy_bundle(src: Path, dst_base: Path) -> None:
    shutil.copy2(src, dst_base)
    for sfx in _SIDECAR_SUFFIXES:
        sc = src.with_name(src.name + sfx)
        if sc.is_file():
            shutil.copy2(sc, dst_base.with_name(dst_base.name + sfx))


def _prune_old_backups(db_file: Path, keep: int = _MAX_BACKUP_RETENTION) -> None:
    pattern = f"{db_file.name}.malformed-backup-*"
    candidates = sorted(
        [p for p in db_file.parent.glob(pattern) if not any(p.name.endswith(s) for s in _SIDECAR_SUFFIXES)],
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for stale in candidates[keep:]:
        _remove_bundle(stale)


def _create_forensic_backup(db_file: Path) -> Optional[Path]:
    if not db_file.is_file():
        return None
    try:
        usage = shutil.disk_usage(db_file.parent)
        needed = db_file.stat().st_size * 2 + _MIN_HEADROOM_BYTES
        if usage.free < needed:
            logger.warning("[SqliteSafe] Insufficient disk space for backup of %s (%d free)", db_file, usage.free)
            return None
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        backup_path = db_file.with_name(f"{db_file.name}.malformed-backup-{stamp}")
        _copy_bundle(db_file, backup_path)
        _prune_old_backups(db_file)
        return backup_path
    except Exception as exc:
        logger.debug("[SqliteSafe] Backup failed for %s: %s", db_file, exc)
        return None


def _attempt_ledger_path(db_file: Path) -> Path:
    return db_file.with_name(f"{db_file.name}.repair-attempts.json")


def _get_attempt_count(db_file: Path, fp: str) -> int:
    lp = _attempt_ledger_path(db_file)
    if not lp.is_file():
        return 0
    try:
        data = json.loads(lp.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("fingerprint") == fp:
            return int(data.get("attempts", 0))
    except Exception:
        pass
    return 0


def _record_attempt(db_file: Path, fp: str, *, success: bool) -> None:
    lp = _attempt_ledger_path(db_file)
    if success:
        try:
            if lp.exists():
                lp.unlink()
        except OSError:
            pass
        return
    count = _get_attempt_count(db_file, fp) + 1
    try:
        lp.write_text(json.dumps({"fingerprint": fp, "attempts": count, "ts": _utc_iso()}), encoding="utf-8")
    except OSError:
        pass


def _probe_connection(conn: sqlite3.Connection) -> Optional[str]:
    try:
        row = conn.execute("PRAGMA quick_check(1);").fetchone()
        if row and str(row[0]).lower() == "ok":
            return None
        return str(row[0]) if row else "quick_check_empty"
    except sqlite3.Error as exc:
        return str(exc)


def _configure_wal_or_fallback(conn: sqlite3.Connection, *, busy_timeout_ms: int = 10000) -> str:
    conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)};")
    try:
        row = conn.execute("PRAGMA journal_mode = WAL;").fetchone()
        mode = str(row[0]).lower() if row else "delete"
    except sqlite3.Error:
        try:
            conn.execute("PRAGMA journal_mode = DELETE;")
        except sqlite3.Error:
            pass
        mode = "delete"
    try:
        conn.execute("PRAGMA synchronous = NORMAL;")
    except sqlite3.Error:
        pass
    return mode


def _try_rebuild_fts_and_reindex(db_file: Path) -> bool:
    conn: Optional[sqlite3.Connection] = None
    try:
        conn = sqlite3.connect(str(db_file), timeout=5.0)
        conn.execute("REINDEX;")
        fts_tables = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND sql LIKE '%USING fts5%'"
        ).fetchall()
        for (tbl,) in fts_tables:
            safe_tbl = str(tbl).replace('"', '""')
            conn.execute(f'INSERT INTO "{safe_tbl}"("{safe_tbl}") VALUES(\'rebuild\');')
        conn.commit()
        return _probe_connection(conn) is None
    except sqlite3.Error:
        return False
    finally:
        if conn is not None:
            conn.close()


def _try_iterdump_salvage(src_file: Path, dst_file: Path) -> Tuple[bool, int]:
    src: Optional[sqlite3.Connection] = None
    dst: Optional[sqlite3.Connection] = None
    rows_hint = 0
    try:
        src = sqlite3.connect(str(src_file), timeout=5.0)
        dst = sqlite3.connect(str(dst_file), timeout=5.0)
        stmts = list(src.iterdump())
        for stmt in stmts:
            dst.execute(stmt)
            if stmt.lstrip().upper().startswith("INSERT "):
                rows_hint += 1
        dst.commit()
        return _probe_connection(dst) is None, rows_hint
    except sqlite3.Error:
        return False, 0
    finally:
        if src is not None:
            src.close()
        if dst is not None:
            dst.close()


def _repair_or_quarantine_db(
    db_file: Path,
    *,
    symptom: str,
    label: str,
    allow_quarantine: bool,
    audit_log_path: Optional[Path] = None,
) -> None:
    fp = _sample_fingerprint(db_file)
    attempts = _get_attempt_count(db_file, fp)
    backup_path = _create_forensic_backup(db_file)

    scratch = db_file.with_name(f"{db_file.name}.repair-scratch")
    salvaged_rows = 0

    if attempts < _MAX_ATTEMPTS_PER_FINGERPRINT:
        # Strategy A: Drop corrupt -wal/-shm sidecars on a scratch copy if base DB is valid
        _remove_bundle(scratch)
        try:
            shutil.copy2(db_file, scratch)
            conn_a = sqlite3.connect(str(scratch), timeout=5.0)
            ok_a = _probe_connection(conn_a) is None
            conn_a.close()
            if ok_a:
                for sc in (db_file.with_name(db_file.name + "-wal"), db_file.with_name(db_file.name + "-shm")):
                    if sc.exists():
                        sc.unlink()
                _remove_bundle(scratch)
                _record_attempt(db_file, fp, success=True)
                _emit_highlighted_audit(
                    db_file=db_file, label=label, symptom=symptom,
                    action="wal_sidecar_discard", outcome="repaired",
                    backup_path=backup_path, audit_log_path=audit_log_path,
                )
                return
        except Exception:
            pass

        # Strategy B: Scratch REINDEX + FTS5 rebuild
        _remove_bundle(scratch)
        try:
            _copy_bundle(db_file, scratch)
            if _try_rebuild_fts_and_reindex(scratch):
                os.replace(scratch, db_file)
                for sc in (db_file.with_name(db_file.name + "-wal"), db_file.with_name(db_file.name + "-shm")):
                    if sc.exists():
                        sc.unlink()
                _remove_bundle(scratch)
                _record_attempt(db_file, fp, success=True)
                _emit_highlighted_audit(
                    db_file=db_file, label=label, symptom=symptom,
                    action="reindex_fts_rebuild", outcome="repaired",
                    backup_path=backup_path, audit_log_path=audit_log_path,
                )
                return
        except Exception:
            pass

        # Strategy C: Full SQL iterdump salvage into clean DB
        salvaged = db_file.with_name(f"{db_file.name}.salvage-tmp")
        _remove_bundle(salvaged)
        try:
            ok_c, salvaged_rows = _try_iterdump_salvage(db_file, salvaged)
            if ok_c:
                _remove_bundle(db_file)
                os.replace(salvaged, db_file)
                _remove_bundle(scratch)
                _record_attempt(db_file, fp, success=True)
                _emit_highlighted_audit(
                    db_file=db_file, label=label, symptom=symptom,
                    action="iterdump_rebuild", outcome="repaired",
                    backup_path=backup_path, rows_salvaged=salvaged_rows,
                    audit_log_path=audit_log_path,
                )
                return
        except Exception:
            pass
        finally:
            _remove_bundle(salvaged)
            _remove_bundle(scratch)

        _record_attempt(db_file, fp, success=False)

    if not allow_quarantine:
        raise sqlite3.DatabaseError(f"[{label}] SQLite corruption unrecoverable and quarantine disabled: {symptom}")

    # Terminal fallback: quarantine unreadable DB bundle and let caller initialize a clean DB
    q_stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    quarantine_path = db_file.with_name(f"{db_file.name}.corrupt-{q_stamp}")
    try:
        for sc in _sidecars(db_file):
            if sc.exists():
                shutil.move(str(sc), str(quarantine_path.with_name(quarantine_path.name + sc.name[len(db_file.name):])))
        if db_file.exists():
            shutil.move(str(db_file), str(quarantine_path))
    except OSError:
        _remove_bundle(db_file)

    _emit_highlighted_audit(
        db_file=db_file, label=label, symptom=symptom,
        action="quarantined_recreated", outcome="quarantined",
        backup_path=backup_path, quarantine_path=quarantine_path,
        audit_log_path=audit_log_path,
    )


def open_resilient_sqlite(
    db_path: Any,
    *,
    timeout: float = 15.0,
    check_same_thread: bool = False,
    row_factory: Any = None,
    label: str = "state.db",
    allow_quarantine: bool = True,
    sqlcipher_key: Optional[str] = None,
    audit_log_path: Optional[Path] = None,
    wal_mode: bool = True,
) -> sqlite3.Connection:
    """Open SQLite safely with WAL fallback, quick integrity verification, and auto-repair/quarantine."""
    raw_str = str(db_path)
    if raw_str == ":memory:":
        conn = sqlite3.connect(":memory:", check_same_thread=check_same_thread)
        if row_factory is not None:
            conn.row_factory = row_factory
        return conn

    try:
        import sqlcipher3 as _sql  # type: ignore
    except ImportError:
        _sql = sqlite3

    db_file = Path(raw_str).expanduser()
    db_file.parent.mkdir(parents=True, exist_ok=True)

    with _lock_for(db_file):
        for attempt in range(2):
            conn: Optional[sqlite3.Connection] = None
            try:
                conn = _sql.connect(str(db_file), timeout=timeout, check_same_thread=check_same_thread)
                if sqlcipher_key and _sql is not sqlite3:
                    conn.execute("PRAGMA key = '%s'" % sqlcipher_key.replace("'", "''"))
                if row_factory is not None:
                    conn.row_factory = row_factory
                if wal_mode:
                    _configure_wal_or_fallback(conn)
                else:
                    conn.execute("PRAGMA busy_timeout = 10000;")
                err = _probe_connection(conn)
                if err is None:
                    return conn
                conn.close()
                conn = None
                if attempt == 0:
                    _repair_or_quarantine_db(
                        db_file,
                        symptom=err,
                        label=label,
                        allow_quarantine=allow_quarantine,
                        audit_log_path=audit_log_path,
                    )
                    continue
                raise sqlite3.DatabaseError(f"[{label}] SQLite integrity check failed after repair: {err}")
            except sqlite3.Error as exc:
                if conn is not None:
                    try:
                        conn.close()
                    except Exception:
                        pass
                if attempt == 0:
                    _repair_or_quarantine_db(
                        db_file,
                        symptom=str(exc),
                        label=label,
                        allow_quarantine=allow_quarantine,
                        audit_log_path=audit_log_path,
                    )
                    continue
                raise
        raise sqlite3.DatabaseError(f"[{label}] Unable to open SQLite database at {db_file}")


__all__ = ["SQLITE_RECOVERY_AUDIT_LOG", "open_resilient_sqlite"]

