"""
A.Y.U. MGC External Chat Source Listeners
═════════════════════════════════════════
Active polling and listener adapters for external messaging platforms:
  - WhatsApp: Actively tails the Go-bridge's `messages.db` in safe read-only mode.
  - Future Extensibility: Pluggable base adapters for Discord, Instagram, etc.

Whenever an external message hits disk or an event arrives, the source intercepts it,
normalizes it according to the MGC schema, and forwards it to `ChatGateway`.
"""

from __future__ import annotations

import abc
import logging
import os
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

logger = logging.getLogger("AYU.MGC.Sources")


def _resolve_wa_bridge_db(explicit: Optional[Path | str] = None) -> Optional[Path]:
    """Dynamically resolve WhatsApp / chat SQLite DB path via explicit arg, env, config, or schema discovery."""
    if explicit:
        return Path(explicit)
    env_val = os.environ.get("MGC_WA_BRIDGE_DB")
    if env_val:
        return Path(env_val)
    try:
        from . import mgcfile
        if mgcfile.GW_CONFIG.exists():
            cp = mgcfile.load(mgcfile.GW_CONFIG)
            if cp.has_section("whatsapp_bridge") and cp.has_option("whatsapp_bridge", "db_path"):
                val = mgcfile.resolve(cp.get("whatsapp_bridge", "db_path"))
                if val:
                    return Path(val)
        root = mgcfile.find_project_root()
        from .scan.detectors import discover_sqlite_chat_stores
        for item in discover_sqlite_chat_stores(root):
            if item.platform == "whatsapp":
                return item.file_path
    except Exception:
        pass
    return None


def parse_whatsapp_timestamp(ts: Any) -> float:
    """Robustly parse numeric epochs or formatted timestamps (incl. TZ abbreviations) to epoch float."""
    if not ts:
        return time.time()
    if isinstance(ts, (int, float)):
        return float(ts) / 1000.0 if float(ts) > 1e12 else float(ts)
    s = str(ts).strip()
    try:
        val = float(s)
        return val / 1000.0 if val > 1e12 else val
    except ValueError:
        pass
    parts = s.split()
    if len(parts) >= 3 and parts[-1].isalpha():
        s = " ".join(parts[:-1])

    for fmt in (
        "%Y-%m-%d %H:%M:%S %z",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%S",
    ):
        try:
            dt = datetime.strptime(s, fmt)
            return dt.timestamp()
        except Exception:
            continue
    return time.time()


class BaseChatSource(abc.ABC):
    """Abstract base class for all platform chat listeners."""

    def __init__(self, platform: str):
        self.platform = platform.lower().strip()
        self._running = False

    @abc.abstractmethod
    def start(self) -> None:
        pass

    @abc.abstractmethod
    def stop(self) -> None:
        pass

    @abc.abstractmethod
    def is_healthy(self) -> bool:
        pass


class SqliteBridgeSource(BaseChatSource):
    """
    Generic, zero-hardcoding read-only (?mode=ro) SQLite chat bridge watcher.
    Works across ANY codebase SQLite chat schema discovered by SqliteChatStoreDetector
    and routes every message cleanly through `Gateway.ingest_envelope()` + `run_chain()`.
    """

    def __init__(
        self,
        platform: str = "bridge",
        db_path: Optional[Path | str] = None,
        *,
        table: str = "messages",
        id_col: str = "id",
        chat_col: str = "chat_jid",
        sender_col: str = "sender",
        text_col: str = "content",
        ts_col: str = "timestamp",
        from_me_col: str = "",
        direction_col: str = "",
        chats_table: str = "",
        media_type_col: str = "media_type",
        filename_col: str = "filename",
        poll_interval_sec: float = 1.2,
        owner_aliases: Iterable[str] = ("owner", "me", "user", "self"),
    ):
        super().__init__(platform=platform)
        self.db_path = Path(db_path) if db_path else None
        self.table = table
        self.id_col = id_col
        self.chat_col = chat_col
        self.sender_col = sender_col
        self.text_col = text_col
        self.ts_col = ts_col
        self.from_me_col = from_me_col
        self.direction_col = direction_col
        self.chats_table = chats_table
        self.media_type_col = media_type_col
        self.filename_col = filename_col
        self.poll_interval = poll_interval_sec
        self.owner_aliases = tuple(owner_aliases) or ("owner",)
        self._thread: Optional[threading.Thread] = None
        self._last_seen_ts: Any = ""
        self._seen_ids: set[str] = set()
        self._table_cols: set[str] = set()

    def is_healthy(self) -> bool:
        return bool(self.db_path and self.db_path.exists())

    def start(self) -> None:
        if self._running:
            return
        if not self.db_path or not self.db_path.exists():
            logger.debug("[%sSource] Bridge DB unavailable at %s (poller idle).", self.platform, self.db_path)
            return

        self._running = True
        self._initialize_watermark()
        self._thread = threading.Thread(
            target=self._poll_loop,
            daemon=True,
            name=f"MGC-{self.platform}-Watcher",
        )
        self._thread.start()
        logger.info("[%sSource] Active SQLite watcher running on %s (%.1fs).", self.platform, self.db_path.name, self.poll_interval)

    def stop(self) -> None:
        self._running = False
        if self._thread and self._thread.is_alive():
            try:
                self._thread.join(timeout=1.0)
            except Exception:
                pass

    def _initialize_watermark(self) -> None:
        if not self.db_path or not self.db_path.exists():
            self._last_seen_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            return
        try:
            uri = f"file:{self.db_path.as_posix()}?mode=ro"
            conn = sqlite3.connect(uri, uri=True, timeout=5.0)
            conn.row_factory = sqlite3.Row
            self._table_cols = {
                r[1] for r in conn.execute(f'PRAGMA table_info("{self.table}")').fetchall()
            }
            where_clause = f'WHERE "{self.chat_col}" != \'status@broadcast\'' if self.chat_col in self._table_cols else ""
            row = conn.execute(
                f'SELECT "{self.id_col}" AS _id, "{self.ts_col}" AS _ts FROM "{self.table}" {where_clause} ORDER BY "{self.ts_col}" DESC LIMIT 1'
            ).fetchone()
            if row:
                self._last_seen_ts = row["_ts"]
                self._seen_ids.add(str(row["_id"]))
            else:
                self._last_seen_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            conn.close()
            logger.info("[%sSource] Watermark anchored at: %r", self.platform, self._last_seen_ts)
        except Exception as e:
            logger.warning("[%sSource] Failed to initialize watermark: %s", self.platform, e)
            self._last_seen_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def _poll_loop(self) -> None:
        while self._running:
            try:
                time.sleep(self.poll_interval)
                self._poll_once()
            except Exception as e:
                logger.debug("[%sSource] Polling exception: %s", self.platform, e)

    def _poll_once(self) -> None:
        if not self.db_path or not self.db_path.exists():
            return

        from .core import Gateway
        gw = Gateway.get()
        owner_name = gw.owner_aliases()[0]

        uri = f"file:{self.db_path.as_posix()}?mode=ro"
        conn = None
        try:
            conn = sqlite3.connect(uri, uri=True, timeout=4.0)
            conn.row_factory = sqlite3.Row
            if not self._table_cols:
                self._table_cols = {
                    r[1] for r in conn.execute(f'PRAGMA table_info("{self.table}")').fetchall()
                }

            select_cols = [
                f'm."{self.id_col}" AS _id',
                f'm."{self.chat_col}" AS _chat',
                f'm."{self.sender_col}" AS _sender',
                f'm."{self.text_col}" AS _text',
                f'm."{self.ts_col}" AS _ts',
            ]
            if self.from_me_col and self.from_me_col in self._table_cols:
                select_cols.append(f'm."{self.from_me_col}" AS _from_me')
            if self.direction_col and self.direction_col in self._table_cols:
                select_cols.append(f'm."{self.direction_col}" AS _direction')
            if self.media_type_col and self.media_type_col in self._table_cols:
                select_cols.append(f'm."{self.media_type_col}" AS _media_type')
            if self.filename_col and self.filename_col in self._table_cols:
                select_cols.append(f'm."{self.filename_col}" AS _filename')

            join_sql = ""
            if self.chats_table and self.chat_col in self._table_cols:
                chat_cols = {
                    c[1].lower(): c[1]
                    for c in conn.execute(f'PRAGMA table_info("{self.chats_table}")').fetchall()
                }
                c_key = next((chat_cols[k] for k in ("jid", "chat_jid", "id", "chat_id", "thread_id") if k in chat_cols), None)
                c_name = next((chat_cols[k] for k in ("name", "title", "display_name") if k in chat_cols), None)
                if c_key and c_name:
                    select_cols.append(f'c."{c_name}" AS _chat_name')
                    join_sql = f'LEFT JOIN "{self.chats_table}" c ON m."{self.chat_col}" = c."{c_key}"'

            broadcast_filter = f'AND m."{self.chat_col}" != \'status@broadcast\'' if self.chat_col in self._table_cols else ""
            query = (
                f'SELECT {", ".join(select_cols)} '
                f'FROM "{self.table}" m {join_sql} '
                f'WHERE m."{self.ts_col}" >= ? {broadcast_filter} '
                f'ORDER BY m."{self.ts_col}" ASC LIMIT 50'
            )
            rows = conn.execute(query, (self._last_seen_ts,)).fetchall()
            if not rows:
                return

            for r in rows:
                msg_id = str(r["_id"])
                if msg_id in self._seen_ids:
                    continue
                self._seen_ids.add(msg_id)
                if len(self._seen_ids) > 1000:
                    self._seen_ids = set(sorted(self._seen_ids)[-500:])

                self._last_seen_ts = r["_ts"]
                keys = r.keys()
                raw_dir = str(r["_direction"] or "").lower().strip() if "_direction" in keys else ""
                is_from_me = bool(r["_from_me"]) if "_from_me" in keys else (raw_dir == "outgoing")

                chat_name = str(r["_chat_name"] or "").strip() if "_chat_name" in keys else ""
                sender_raw = str(r["_sender"] or "").split("@")[0].strip()
                chat_id = str(r["_chat"] or "").strip() or sender_raw or "general"

                if is_from_me:
                    direction = "outgoing"
                    sender = owner_name
                    recipient = chat_name or sender_raw or chat_id
                else:
                    direction = "incoming"
                    sender = chat_name or sender_raw or chat_id
                    recipient = owner_name

                content = str(r["_text"] or "").strip()
                media_type = str(r["_media_type"] or "").strip() if "_media_type" in keys else ""
                filename = str(r["_filename"] or "").strip() if "_filename" in keys else ""
                if not content and media_type:
                    content = f"[{media_type.upper()}] {filename}".strip()
                if not content:
                    continue

                epoch_ts = parse_whatsapp_timestamp(r["_ts"])
                metadata = {
                    "external_msg_id": msg_id,
                    "bridge_type": "sqlite_bridge",
                    "chat_jid": chat_id,
                    "sender_jid": str(r["_sender"] or ""),
                    "media_type": media_type,
                    "filename": filename,
                    "chat_name": chat_name,
                    "raw_timestamp": str(r["_ts"]),
                }

                gw.ingest_envelope({
                    "platform": self.platform,
                    "source": f"{self.platform}_bridge",
                    "channel_id": chat_id,
                    "thread": chat_id,
                    "sender": sender,
                    "recipient": recipient,
                    "content": content,
                    "direction": direction,
                    "ts": epoch_ts,
                    "metadata": metadata,
                })
                logger.info(
                    "[%sSource] ⚡ Intercepted [%s] %s -> %s: '%s'",
                    self.platform, direction, sender, recipient, content[:60],
                )
        except sqlite3.OperationalError as oe:
            logger.debug("[%sSource] Read-only busy retry: %s", self.platform, oe)
        except Exception as e:
            logger.warning("[%sSource] Error parsing new rows: %s", self.platform, e)
        finally:
            if conn:
                try:
                    conn.close()
                except Exception:
                    pass


class WhatsAppBridgeSource(SqliteBridgeSource):
    """WhatsApp Go-bridge specialization over generic SqliteBridgeSource."""

    def __init__(
        self,
        db_path: Optional[Path | str] = None,
        poll_interval_sec: float = 1.2,
    ):
        resolved = _resolve_wa_bridge_db(db_path)
        super().__init__(
            platform="whatsapp",
            db_path=resolved,
            table="messages",
            id_col="id",
            chat_col="chat_jid",
            sender_col="sender",
            text_col="content",
            ts_col="timestamp",
            from_me_col="is_from_me",
            chats_table="chats",
            poll_interval_sec=poll_interval_sec,
        )


class DiscordSource(BaseChatSource):
    """Pluggable adapter for future Discord MCP / Gateway bot."""

    def __init__(self):
        super().__init__(platform="discord")

    def is_healthy(self) -> bool:
        return False

    def start(self) -> None:
        logger.info("[DiscordSource] Standby: Ready for Discord MCP integration.")

    def stop(self) -> None:
        pass


class InstagramSource(BaseChatSource):
    """Pluggable adapter for future Instagram MCP / Webhook integration."""

    def __init__(self):
        super().__init__(platform="instagram")

    def is_healthy(self) -> bool:
        return False

    def start(self) -> None:
        logger.info("[InstagramSource] Standby: Ready for Instagram MCP integration.")

    def stop(self) -> None:
        pass


class SourceManager:
    """Manages active chat source watchers across all platforms."""

    _instance: Optional["SourceManager"] = None
    _lock = threading.Lock()

    @classmethod
    def get_instance(cls) -> "SourceManager":
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls()
            return cls._instance

    def __init__(self, auto_discover: bool = True):
        self._sources: Dict[str, BaseChatSource] = {}
        if auto_discover:
            self.discover_and_register()

    def discover_and_register(self, root_path: Optional[Path | str] = None) -> None:
        """Dynamically discovers active SQLite bridges without hardcoding platform paths."""
        seen_paths: set[str] = {
            str(Path(s.db_path).resolve())
            for s in self._sources.values()
            if getattr(s, "db_path", None)
        }
        try:
            from . import mgcfile
            from .scan.detectors import discover_sqlite_chat_stores
            root = Path(root_path).resolve() if root_path else mgcfile.find_project_root()
            for item in discover_sqlite_chat_stores(root):
                key = str(item.file_path.resolve())
                if key in seen_paths:
                    continue
                seen_paths.add(key)
                h = item.hints
                self._sources[item.name] = SqliteBridgeSource(
                    platform=item.platform,
                    db_path=item.file_path,
                    table=h["table"],
                    id_col=h["id_col"],
                    chat_col=h["chat_col"],
                    sender_col=h["sender_col"],
                    text_col=h["text_col"],
                    ts_col=h["ts_col"],
                    from_me_col=h.get("from_me_col", ""),
                    direction_col=h.get("direction_col", ""),
                    chats_table=h.get("chats_table", ""),
                )
        except Exception as exc:
            logger.debug("[SourceManager] Auto-discovery skipped: %s", exc)

    def register_source(self, name: str, source: BaseChatSource) -> None:
        self._sources[name.lower().strip()] = source

    def start_all(self) -> None:
        """Start all configured source listeners."""
        for name, src in self._sources.items():
            try:
                src.start()
            except Exception as e:
                logger.error("[SourceManager] Failed starting source '%s': %s", name, e)

    def stop_all(self) -> None:
        """Stop all listeners."""
        for name, src in self._sources.items():
            try:
                src.stop()
            except Exception as e:
                logger.debug("[SourceManager] Error stopping source '%s': %s", name, e)

    def get_source(self, name: str) -> Optional[BaseChatSource]:
        return self._sources.get(name.lower().strip())


def get_source_manager() -> SourceManager:
    return SourceManager.get_instance()


def start_active_chat_sources() -> SourceManager:
    """Convenience helper to start all available platform watchers."""
    mgr = get_source_manager()
    mgr.start_all()
    return mgr

