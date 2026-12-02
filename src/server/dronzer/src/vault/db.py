"""
SQLite Database Manager for DRONZER C2.
Stores command outputs, text logs, device registry, and media upload metadata.
"""

import sqlite3
import threading
from typing import List, Dict, Any, Optional
from datetime import datetime, timezone
try:
    from src.core.config import DB_PATH
except (ImportError, ModuleNotFoundError):
    from core.config import DB_PATH  # type: ignore

_lock = threading.Lock()

def get_connection() -> sqlite3.Connection:
    from core.sqlite_safe import open_resilient_sqlite

    return open_resilient_sqlite(
        DB_PATH,
        timeout=15.0,
        check_same_thread=False,
        row_factory=sqlite3.Row,
        label="dronzer.db",
    )

def init_db():
    """Initialize database tables and indexes."""
    with _lock:
        conn = get_connection()
        cursor = conn.cursor()
        
        # Devices table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS devices (
                device_id TEXT PRIMARY KEY,
                model TEXT,
                brand TEXT,
                manufacturer TEXT,
                android_version TEXT,
                sdk_int INTEGER,
                battery_level INTEGER,
                is_charging INTEGER,
                first_seen TEXT,
                last_seen TEXT,
                ip_address TEXT,
                status TEXT DEFAULT 'online'
            )
        """)

        # Command Outputs & Text Logs table (.txt content stored here)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS command_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                dispatch_id TEXT,
                device_id TEXT,
                command TEXT,
                category TEXT,
                status TEXT,
                output_type TEXT,
                output_text TEXT,
                media_path TEXT,
                file_name TEXT,
                file_size_bytes INTEGER,
                timestamp TEXT,
                FOREIGN KEY (device_id) REFERENCES devices(device_id)
            )
        """)

        # Media uploads table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS media_uploads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                device_id TEXT,
                command TEXT,
                media_type TEXT,
                file_name TEXT,
                file_path TEXT,
                file_size_bytes INTEGER,
                timestamp TEXT,
                FOREIGN KEY (device_id) REFERENCES devices(device_id)
            )
        """)

        # HTTP dispatch receipts history
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS http_history (
                dispatch_id TEXT PRIMARY KEY,
                command TEXT,
                target_url TEXT,
                http_status INTEGER,
                success INTEGER,
                elapsed_ms REAL,
                response_body TEXT,
                error TEXT,
                timestamp TEXT
            )
        """)

        cursor.execute("CREATE INDEX IF NOT EXISTS idx_cmd_device ON command_logs(device_id)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_cmd_time ON command_logs(timestamp)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_media_device ON media_uploads(device_id)")

        conn.commit()
        conn.close()

# Initialize on import
init_db()


def upsert_device(device_info: Dict[str, Any], ip_address: Optional[str] = None):
    """Registers or updates device telemetry in SQLite DB."""
    device_id = device_info.get("device_id", "UNKNOWN-DEV")
    status = device_info.get("status", "online")
    now = datetime.now(timezone.utc).isoformat()
    with _lock:
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO devices (
                device_id, model, brand, manufacturer, android_version, sdk_int,
                battery_level, is_charging, first_seen, last_seen, ip_address, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(device_id) DO UPDATE SET
                model = COALESCE(excluded.model, devices.model),
                brand = COALESCE(excluded.brand, devices.brand),
                manufacturer = COALESCE(excluded.manufacturer, devices.manufacturer),
                android_version = COALESCE(excluded.android_version, devices.android_version),
                sdk_int = COALESCE(excluded.sdk_int, devices.sdk_int),
                battery_level = COALESCE(excluded.battery_level, devices.battery_level),
                is_charging = COALESCE(excluded.is_charging, devices.is_charging),
                last_seen = excluded.last_seen,
                ip_address = COALESCE(excluded.ip_address, devices.ip_address),
                status = excluded.status
        """, (
            device_id,
            device_info.get("model", "Android Device"),
            device_info.get("brand"),
            device_info.get("manufacturer"),
            device_info.get("android_version"),
            device_info.get("sdk_int"),
            device_info.get("battery_level"),
            1 if device_info.get("is_charging") else 0,
            now,
            now,
            ip_address,
            status
        ))
        conn.commit()
        conn.close()


def set_device_status(device_id: str, status: str):
    """Sets a device's online/offline status."""
    now = datetime.now(timezone.utc).isoformat()
    with _lock:
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("UPDATE devices SET status = ?, last_seen = ? WHERE device_id = ?", (status, now, device_id))
        conn.commit()
        conn.close()


# Compatibility alias
update_device_status = set_device_status


def log_command_output(
    dispatch_id: str,
    device_id: str,
    command: str,
    category: str,
    status: str,
    output_type: str,
    output_text: Optional[str] = None,
    media_path: Optional[str] = None,
    file_name: Optional[str] = None,
    file_size_bytes: Optional[int] = None,
    timestamp: Optional[str] = None
):
    """Logs command output and text content to the SQLite database."""
    ts = timestamp or datetime.now(timezone.utc).isoformat()
    with _lock:
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO command_logs (
                dispatch_id, device_id, command, category, status,
                output_type, output_text, media_path, file_name, file_size_bytes, timestamp
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            dispatch_id,
            device_id,
            command,
            category,
            status,
            output_type,
            output_text,
            media_path,
            file_name,
            file_size_bytes,
            ts
        ))
        conn.commit()
        conn.close()


def record_media_upload(
    device_id: str,
    command: str,
    media_type: str,
    file_name: str,
    file_path: str,
    file_size_bytes: int,
    timestamp: Optional[str] = None
):
    """Records media metadata into the database."""
    ts = timestamp or datetime.now(timezone.utc).isoformat()
    with _lock:
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO media_uploads (
                device_id, command, media_type, file_name, file_path, file_size_bytes, timestamp
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            device_id,
            command,
            media_type,
            file_name,
            file_path,
            file_size_bytes,
            ts
        ))
        conn.commit()
        conn.close()


def record_http_receipt(receipt: Dict[str, Any]):
    """Records HTTP dispatch receipts into the database."""
    with _lock:
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO http_history (
                dispatch_id, command, target_url, http_status, success,
                elapsed_ms, response_body, error, timestamp
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(dispatch_id) DO UPDATE SET
                http_status = excluded.http_status,
                success = excluded.success,
                elapsed_ms = excluded.elapsed_ms,
                response_body = excluded.response_body,
                error = excluded.error
        """, (
            receipt.get("dispatch_id"),
            receipt.get("command"),
            receipt.get("target_url"),
            receipt.get("http_status"),
            1 if receipt.get("success") else 0,
            receipt.get("elapsed_ms"),
            receipt.get("response_body"),
            receipt.get("error"),
            receipt.get("timestamp") or datetime.now(timezone.utc).isoformat()
        ))
        conn.commit()
        conn.close()


def get_all_devices() -> List[Dict[str, Any]]:
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM devices ORDER BY last_seen DESC")
    rows = cursor.fetchall()
    conn.close()
    return [dict(row) for row in rows]


def get_device_logs(device_id: str, limit: int = 100) -> List[Dict[str, Any]]:
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT * FROM command_logs WHERE device_id = ? ORDER BY id DESC LIMIT ?",
        (device_id, limit)
    )
    rows = cursor.fetchall()
    conn.close()
    return [dict(row) for row in rows]


def get_device_media(device_id: str, limit: int = 100) -> List[Dict[str, Any]]:
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT * FROM media_uploads WHERE device_id = ? ORDER BY id DESC LIMIT ?",
        (device_id, limit)
    )
    rows = cursor.fetchall()
    conn.close()
    return [dict(row) for row in rows]


def get_recent_http_history(limit: int = 50) -> List[Dict[str, Any]]:
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM http_history ORDER BY timestamp DESC LIMIT ?", (limit,))
    rows = cursor.fetchall()
    conn.close()
    return [dict(row) for row in rows]


def get_device_latest_outputs(device_id: str) -> Dict[str, Any]:
    """Retrieves the most recent command output for each command executed on this device."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT * FROM command_logs
        WHERE id IN (
            SELECT MAX(id) FROM command_logs WHERE device_id = ? GROUP BY command
        )
        ORDER BY timestamp DESC
    """, (device_id,))
    rows = cursor.fetchall()
    conn.close()
    result = {}
    for r in rows:
        d = dict(r)
        result[d["command"]] = d
    return result


def checkpoint_db():
    """Flushes SQLite WAL journal to the primary database file for clean shutdown."""
    with _lock:
        try:
            conn = get_connection()
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            conn.close()
        except Exception:
            pass

