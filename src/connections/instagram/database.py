"""
connections/instagram/database.py
═══════════════════════════════════════════════════════════════════════════════
Thread-safe SQLite repository (InstagramDB -> insta.db) for Instagram messages,
watched/detected stories, story timeline events, and user profiles.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import logging
import re
import sqlite3
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from .config import INSTA_DB_PATH, logger


def _now_iso() -> str:
    return datetime.datetime.now().astimezone().isoformat()


class InstagramDB:
    """
    Thread-safe SQLite repository for Instagram messages, watched/detected stories,
    story timeline events, and user profiles (`insta.db`).
    """

    _instance: Optional["InstagramDB"] = None
    _singleton_lock = threading.RLock()

    @classmethod
    def get_instance(cls, db_path: Optional[Path] = None) -> "InstagramDB":
        with cls._singleton_lock:
            if cls._instance is None:
                cls._instance = cls(db_path=db_path)
            return cls._instance

    @classmethod
    def instance(cls) -> "InstagramDB":
        return cls.get_instance()

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path: Path = db_path or INSTA_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_db()

    def _get_connection(self) -> sqlite3.Connection:
        from core.sqlite_safe import open_resilient_sqlite

        conn = open_resilient_sqlite(
            self.db_path,
            check_same_thread=False,
            timeout=10.0,
            row_factory=sqlite3.Row,
            label="insta.db",
        )
        conn.execute("PRAGMA busy_timeout=5000;")
        return conn

    def _init_db(self) -> None:
        with self._lock:
            conn = self._get_connection()
            try:
                cur = conn.cursor()

                # 1. Messages table
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS messages (
                        id TEXT PRIMARY KEY,
                        thread_id TEXT,
                        sender TEXT NOT NULL,
                        sender_id TEXT,
                        recipient TEXT,
                        content TEXT,
                        message_type TEXT DEFAULT 'text',
                        direction TEXT DEFAULT 'incoming',
                        is_unread INTEGER DEFAULT 0,
                        timestamp REAL,
                        created_at TEXT,
                        metadata TEXT
                    );
                    """
                )

                # 2. Stories table
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS stories (
                        id TEXT PRIMARY KEY,
                        username TEXT NOT NULL,
                        user_id TEXT,
                        story_id TEXT,
                        story_url TEXT,
                        media_type TEXT DEFAULT 'image',
                        media_url TEXT,
                        caption TEXT,
                        has_story INTEGER DEFAULT 1,
                        detected_at REAL,
                        created_at TEXT,
                        metadata TEXT
                    );
                    """
                )

                # 3. Story Events table
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS story_events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        username TEXT NOT NULL,
                        story_id TEXT,
                        event_type TEXT DEFAULT 'story_posted',
                        timestamp REAL,
                        created_at TEXT,
                        details TEXT
                    );
                    """
                )

                # 4. User Profiles table
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS profiles (
                        username TEXT PRIMARY KEY,
                        full_name TEXT,
                        user_id TEXT,
                        bio TEXT,
                        followers_count INTEGER DEFAULT 0,
                        following_count INTEGER DEFAULT 0,
                        posts_count INTEGER DEFAULT 0,
                        is_verified INTEGER DEFAULT 0,
                        is_private INTEGER DEFAULT 0,
                        profile_pic_url TEXT,
                        url TEXT,
                        last_seen_at REAL,
                        updated_at TEXT,
                        metadata TEXT
                    );
                    """
                )

                # Indexes for fast lookups
                cur.execute(
                    "CREATE INDEX IF NOT EXISTS idx_messages_thread_ts ON messages(thread_id, timestamp);"
                )
                cur.execute(
                    "CREATE INDEX IF NOT EXISTS idx_messages_sender_ts ON messages(sender, timestamp);"
                )
                cur.execute(
                    "CREATE INDEX IF NOT EXISTS idx_messages_ts ON messages(timestamp);"
                )
                cur.execute(
                    "CREATE INDEX IF NOT EXISTS idx_stories_user_ts ON stories(username, detected_at);"
                )
                cur.execute(
                    "CREATE INDEX IF NOT EXISTS idx_story_events_user ON story_events(username, timestamp);"
                )

                # 5. Thread Watermarks table for persistent cursor tracking
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS thread_watermarks (
                        thread_id TEXT PRIMARY KEY,
                        last_msg_id TEXT,
                        last_timestamp REAL DEFAULT 0.0,
                        updated_at REAL DEFAULT 0.0,
                        metadata TEXT
                    );
                    """
                )
                cur.execute(
                    "CREATE INDEX IF NOT EXISTS idx_thread_watermarks_ts ON thread_watermarks(last_timestamp);"
                )

                # 6. Threads identity cache (maps numeric thread_id to username and full_name)
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS threads (
                        thread_id TEXT PRIMARY KEY,
                        username TEXT NOT NULL,
                        full_name TEXT,
                        user_id TEXT,
                        is_group INTEGER DEFAULT 0,
                        updated_at REAL
                    );
                    """
                )
                cur.execute(
                    "CREATE INDEX IF NOT EXISTS idx_threads_user ON threads(username);"
                )

                conn.commit()
            finally:
                conn.close()

    # ── Messages API ──────────────────────────────────────────────────────────

    def record_message(
        self,
        sender: str,
        content: str,
        message_id: Optional[str] = None,
        thread_id: Optional[str] = None,
        sender_id: Optional[str] = None,
        recipient: Optional[str] = "me",
        message_type: str = "text",
        direction: str = "incoming",
        is_unread: bool = False,
        timestamp: Optional[float] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Records an incoming or outgoing Instagram DM into `insta.db`."""
        ts = float(timestamp or time.time())
        iso_str = _now_iso()
        clean_sender = str(sender or "Unknown").lstrip("@").strip()
        clean_tid = str(thread_id or f"user_{clean_sender.lower()}")
        clean_content = str(content or "").strip()

        if not message_id:
            msg_hash = hashlib.sha1(
                f"{clean_sender}_{ts}_{clean_content}".encode("utf-8", errors="replace")
            ).hexdigest()[:12]
            mid = f"ig_msg_{int(ts)}_{msg_hash}"
        else:
            mid = str(message_id)

        meta_json = json.dumps(metadata or {}, ensure_ascii=False)

        with self._lock:
            conn = self._get_connection()
            try:
                cur = conn.cursor()
                cur.execute(
                    """
                    INSERT OR REPLACE INTO messages (
                        id, thread_id, sender, sender_id, recipient, content,
                        message_type, direction, is_unread, timestamp, created_at, metadata
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        mid,
                        clean_tid,
                        clean_sender,
                        sender_id or "",
                        recipient or "me",
                        clean_content,
                        message_type,
                        direction,
                        1 if is_unread else 0,
                        ts,
                        iso_str,
                        meta_json,
                    ),
                )
                conn.commit()
            except Exception as exc:
                logger.error(f"[InstaDB] Error recording message: {exc}")
            finally:
                conn.close()

        return {
            "id": mid,
            "thread_id": clean_tid,
            "sender": clean_sender,
            "recipient": recipient,
            "content": clean_content,
            "direction": direction,
            "timestamp": ts,
            "created_at": iso_str,
        }

    def is_message_recorded(
        self,
        sender: str,
        content: str,
        thread_id: Optional[str] = None,
    ) -> bool:
        """Checks if a message with this sender and content already exists in `insta.db`."""
        clean_sender = str(sender or "").lstrip("@").strip().lower()
        clean_content = str(content or "").strip()
        if not clean_content:
            return False

        with self._lock:
            conn = self._get_connection()
            try:
                cur = conn.cursor()
                query = "SELECT 1 FROM messages WHERE LOWER(sender) = ? AND content = ?"
                params: List[Any] = [clean_sender, clean_content]
                if thread_id:
                    query += " AND thread_id = ?"
                    params.append(str(thread_id))
                query += " LIMIT 1"
                row = cur.execute(query, params).fetchone()
                return row is not None
            finally:
                conn.close()

    def get_known_message_hashes(self, thread_id: Optional[str] = None) -> Set[str]:
        """Returns a fast lookup set of normalized `sender:content` pairs already in `insta.db`."""
        with self._lock:
            conn = self._get_connection()
            try:
                cur = conn.cursor()
                if thread_id:
                    rows = cur.execute(
                        "SELECT sender, content, thread_id FROM messages WHERE thread_id = ?",
                        (str(thread_id),),
                    ).fetchall()
                else:
                    rows = cur.execute(
                        "SELECT sender, content, thread_id FROM messages"
                    ).fetchall()

                hashes: Set[str] = set()
                for r in rows:
                    raw_sender = str(r[0] or "").strip()
                    content = str(r[1] or "").strip()
                    tid = str(r[2] or "").strip()
                    if not content:
                        continue

                    s_lower = raw_sender.lower()
                    hashes.add(f"{s_lower}:{content}")
                    hashes.add(f"{raw_sender}:{content}")

                    clean_s = re.sub(r"[\s\u200b-\u200f\ufeff]+", "", s_lower).lstrip("@")
                    hashes.add(f"{clean_s}:{content}")

                    alpha_s = re.sub(r"[^a-zA-Z0-9_\u0900-\u097F]", "", s_lower)
                    if alpha_s:
                        hashes.add(f"{alpha_s}:{content}")

                    if tid:
                        hashes.add(f"{tid}:{content}")
                        hashes.add(f"{tid.lower()}:{content}")

                return hashes
            finally:
                conn.close()

    def record_messages_batch(self, messages: List[Dict[str, Any]]) -> int:
        """Records multiple messages in a single transaction. Returns count of inserted rows."""
        if not messages:
            return 0
        inserted = 0
        now_ts = time.time()
        iso_str = _now_iso()

        with self._lock:
            conn = self._get_connection()
            try:
                cur = conn.cursor()
                for m in messages:
                    sender = str(m.get("sender") or "Unknown").lstrip("@").strip()
                    content = str(m.get("content") or m.get("text") or "").strip()
                    if not content:
                        continue
                    direction = m.get("direction") or (
                        "outgoing" if m.get("sent_by_me") else "incoming"
                    )
                    tid = str(m.get("thread_id") or f"user_{sender.lower()}")
                    ts = float(m.get("timestamp") or now_ts)
                    mid = m.get("message_id")
                    if not mid:
                        msg_hash = hashlib.sha1(
                            f"{tid}_{sender.lower()}_{content}".encode(
                                "utf-8", errors="replace"
                            )
                        ).hexdigest()[:12]
                        mid = f"ig_msg_{int(ts)}_{msg_hash}"

                    meta = json.dumps(m.get("metadata") or {}, ensure_ascii=False)
                    cur.execute(
                        """
                        INSERT OR REPLACE INTO messages (
                            id, thread_id, sender, sender_id, recipient, content,
                            message_type, direction, is_unread, timestamp, created_at, metadata
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            mid,
                            tid,
                            sender,
                            str(m.get("sender_id") or ""),
                            str(m.get("recipient") or "me"),
                            content,
                            m.get("message_type") or "text",
                            direction,
                            1 if m.get("is_unread") else 0,
                            ts,
                            iso_str,
                            meta,
                        ),
                    )
                    inserted += 1
                conn.commit()
            except Exception as exc:
                logger.error(f"[InstaDB] Batch record error: {exc}")
            finally:
                conn.close()
        return inserted

    # ── Thread Watermarks API ──────────────────────────────────────────────────

    def get_thread_watermark(self, thread_id: str) -> Tuple[Optional[str], float]:
        """Returns (last_msg_id, last_timestamp) recorded for the given thread_id."""
        clean_tid = str(thread_id or "").strip()
        if not clean_tid:
            return (None, 0.0)
        with self._lock:
            conn = self._get_connection()
            try:
                cur = conn.cursor()
                row = cur.execute(
                    "SELECT last_msg_id, last_timestamp FROM thread_watermarks WHERE thread_id = ?",
                    (clean_tid,),
                ).fetchone()
                if row:
                    return (str(row[0]) if row[0] else None, float(row[1] or 0.0))
                return (None, 0.0)
            finally:
                conn.close()

    def set_thread_watermark(
        self,
        thread_id: str,
        last_msg_id: Optional[str],
        last_timestamp: float = 0.0,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Persists the high-watermark (last processed message ID and timestamp) for a thread."""
        clean_tid = str(thread_id or "").strip()
        if not clean_tid:
            return
        now_ts = time.time()
        mid = str(last_msg_id or "").strip() or None
        ts = float(last_timestamp or 0.0)
        meta_json = json.dumps(metadata or {}, ensure_ascii=False)
        with self._lock:
            conn = self._get_connection()
            try:
                cur = conn.cursor()
                cur.execute(
                    """
                    INSERT OR REPLACE INTO thread_watermarks (
                        thread_id, last_msg_id, last_timestamp, updated_at, metadata
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (clean_tid, mid, ts, now_ts, meta_json),
                )
                conn.commit()
            except Exception as exc:
                logger.error(f"[InstaDB] Error saving thread watermark: {exc}")
            finally:
                conn.close()

    # ── Thread Identity Cache API ─────────────────────────────────────────────

    def record_thread(
        self,
        thread_id: str,
        username: str,
        full_name: Optional[str] = None,
        user_id: Optional[str] = None,
        is_group: bool = False,
    ) -> None:
        """Records or updates thread identity mapping (thread_id <-> username <-> full_name)."""
        clean_tid = str(thread_id or "").strip()
        clean_u = str(username or "").lstrip("@").strip().lower()
        if not clean_tid or not clean_u:
            return
        now_ts = time.time()
        fn = str(full_name or "").strip() or None
        uid = str(user_id or "").strip() or None
        with self._lock:
            conn = self._get_connection()
            try:
                cur = conn.cursor()
                cur.execute(
                    """
                    INSERT OR REPLACE INTO threads (
                        thread_id, username, full_name, user_id, is_group, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (clean_tid, clean_u, fn, uid, 1 if is_group else 0, now_ts),
                )
                conn.commit()
            except Exception as exc:
                logger.error(f"[InstaDB] Error recording thread {clean_tid}: {exc}")
            finally:
                conn.close()

    def get_thread_by_id(self, thread_id: str) -> Optional[Dict[str, Any]]:
        """Finds thread info by numeric thread_id."""
        clean_tid = str(thread_id or "").strip()
        if not clean_tid:
            return None
        with self._lock:
            conn = self._get_connection()
            try:
                cur = conn.cursor()
                row = cur.execute(
                    "SELECT thread_id, username, full_name, user_id, is_group, updated_at FROM threads WHERE thread_id = ?",
                    (clean_tid,),
                ).fetchone()
                return dict(row) if row else None
            finally:
                conn.close()

    def get_thread_by_user(self, username: str) -> Optional[Dict[str, Any]]:
        """Finds thread info by username or full_name."""
        clean_u = str(username or "").lstrip("@").strip().lower()
        if not clean_u:
            return None
        with self._lock:
            conn = self._get_connection()
            try:
                cur = conn.cursor()
                row = cur.execute(
                    "SELECT thread_id, username, full_name, user_id, is_group, updated_at FROM threads WHERE LOWER(username) = ? ORDER BY updated_at DESC LIMIT 1",
                    (clean_u,),
                ).fetchone()
                if row:
                    return dict(row)
                row = cur.execute(
                    "SELECT thread_id, username, full_name, user_id, is_group, updated_at FROM threads WHERE LOWER(full_name) = ? ORDER BY updated_at DESC LIMIT 1",
                    (clean_u,),
                ).fetchone()
                return dict(row) if row else None
            finally:
                conn.close()

    def get_all_threads(self) -> List[Dict[str, Any]]:
        """Returns all cached thread identities."""
        with self._lock:
            conn = self._get_connection()
            try:
                cur = conn.cursor()
                rows = cur.execute(
                    "SELECT thread_id, username, full_name, user_id, is_group, updated_at FROM threads ORDER BY updated_at DESC"
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    # ── Stories API ───────────────────────────────────────────────────────────

    def record_story(
        self,
        username: str,
        story_id: Optional[str] = None,
        story_url: Optional[str] = None,
        media_type: str = "image",
        media_url: Optional[str] = None,
        caption: Optional[str] = None,
        has_story: bool = True,
        detected_at: Optional[float] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Records a detected Instagram story and appends a story timeline event."""
        ts = float(detected_at or time.time())
        iso_str = _now_iso()
        clean_user = str(username or "unknown").lstrip("@").strip().lower()
        sid = str(story_id or f"story_{int(ts)}")
        row_id = f"{clean_user}_{sid}"
        url = str(story_url or f"https://www.instagram.com/stories/{clean_user}/")
        meta_json = json.dumps(metadata or {}, ensure_ascii=False)

        with self._lock:
            conn = self._get_connection()
            try:
                cur = conn.cursor()
                cur.execute(
                    """
                    INSERT OR REPLACE INTO stories (
                        id, username, user_id, story_id, story_url, media_type,
                        media_url, caption, has_story, detected_at, created_at, metadata
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        row_id,
                        clean_user,
                        (metadata or {}).get("user_id", ""),
                        sid,
                        url,
                        media_type,
                        media_url or "",
                        caption or "",
                        1 if has_story else 0,
                        ts,
                        iso_str,
                        meta_json,
                    ),
                )

                cur.execute(
                    """
                    INSERT INTO story_events (
                        username, story_id, event_type, timestamp, created_at, details
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        clean_user,
                        sid,
                        "story_posted",
                        ts,
                        iso_str,
                        f"User @{clean_user} posted story: {url}",
                    ),
                )

                conn.commit()
            finally:
                conn.close()

        return {
            "id": row_id,
            "username": clean_user,
            "story_id": sid,
            "story_url": url,
            "detected_at": ts,
            "created_at": iso_str,
        }

    # ── Profiles API ──────────────────────────────────────────────────────────

    def record_profile(
        self,
        username: str,
        full_name: Optional[str] = None,
        user_id: Optional[str] = None,
        bio: Optional[str] = None,
        followers_count: int = 0,
        following_count: int = 0,
        posts_count: int = 0,
        is_verified: bool = False,
        is_private: bool = False,
        profile_pic_url: Optional[str] = None,
        url: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Records or updates an Instagram user profile in `insta.db`."""
        clean_user = str(username or "unknown").lstrip("@").strip().lower()
        now_ts = time.time()
        iso_str = _now_iso()
        profile_url = url or f"https://www.instagram.com/{clean_user}/"
        meta_json = json.dumps(metadata or {}, ensure_ascii=False)

        with self._lock:
            conn = self._get_connection()
            try:
                cur = conn.cursor()
                cur.execute(
                    """
                    INSERT OR REPLACE INTO profiles (
                        username, full_name, user_id, bio, followers_count,
                        following_count, posts_count, is_verified, is_private,
                        profile_pic_url, url, last_seen_at, updated_at, metadata
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        clean_user,
                        full_name or "",
                        str(user_id or ""),
                        bio or "",
                        int(followers_count or 0),
                        int(following_count or 0),
                        int(posts_count or 0),
                        1 if is_verified else 0,
                        1 if is_private else 0,
                        profile_pic_url or "",
                        profile_url,
                        now_ts,
                        iso_str,
                        meta_json,
                    ),
                )
                conn.commit()
            except Exception as exc:
                logger.error(f"[InstaDB] Error recording profile: {exc}")
            finally:
                conn.close()

        return {
            "username": clean_user,
            "full_name": full_name,
            "followers": followers_count,
            "url": profile_url,
            "updated_at": iso_str,
        }

    # ── Queries ───────────────────────────────────────────────────────────────

    def get_recent_messages(
        self,
        limit: int = 50,
        minutes: Optional[float] = None,
        sender: Optional[str] = None,
        thread_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Retrieves recent messages from `insta.db`, optionally filtered by timeframe, sender, or thread."""
        query = "SELECT * FROM messages WHERE 1=1"
        params: List[Any] = []

        if minutes is not None:
            cutoff = time.time() - (minutes * 60.0)
            query += " AND timestamp >= ?"
            params.append(cutoff)

        if sender:
            clean_s = sender.lstrip("@").strip().lower()
            t_row = self.get_thread_by_user(clean_s)
            cand_tid = t_row.get("thread_id") if t_row else None
            cand_fn = (t_row.get("full_name") or "").lower() if t_row else None
            cand_un = (t_row.get("username") or "").lower() if t_row else None

            match_conditions = ["LOWER(sender) = ?", "LOWER(recipient) = ?"]
            params.extend([clean_s, clean_s])

            if cand_tid:
                match_conditions.append("thread_id = ?")
                params.append(cand_tid)
            if cand_un and cand_un != clean_s:
                match_conditions.extend(["LOWER(sender) = ?", "LOWER(recipient) = ?"])
                params.extend([cand_un, cand_un])
            if cand_fn:
                match_conditions.extend(["LOWER(sender) = ?", "LOWER(recipient) = ?"])
                params.extend([cand_fn, cand_fn])

            query += f" AND ({' OR '.join(match_conditions)})"

        if thread_id:
            query += " AND thread_id = ?"
            params.append(thread_id)

        query += " ORDER BY timestamp DESC LIMIT ?"
        params.append(limit)

        with self._lock:
            conn = self._get_connection()
            try:
                cur = conn.cursor()
                rows = cur.execute(query, params).fetchall()
                results: List[Dict[str, Any]] = []
                for r in rows:
                    item = dict(r)
                    if item.get("metadata"):
                        try:
                            item["metadata"] = json.loads(item["metadata"])
                        except Exception:
                            pass
                    results.append(item)
                return results
            finally:
                conn.close()

    def get_recent_stories(
        self,
        limit: int = 30,
        minutes: Optional[float] = None,
        username: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Retrieves recent detected stories from `insta.db`."""
        query = "SELECT * FROM stories WHERE 1=1"
        params: List[Any] = []

        if minutes is not None:
            cutoff = time.time() - (minutes * 60.0)
            query += " AND detected_at >= ?"
            params.append(cutoff)

        if username:
            query += " AND LOWER(username) = LOWER(?)"
            params.append(username.lstrip("@").strip())

        query += " ORDER BY detected_at DESC LIMIT ?"
        params.append(limit)

        with self._lock:
            conn = self._get_connection()
            try:
                cur = conn.cursor()
                rows = cur.execute(query, params).fetchall()
                results: List[Dict[str, Any]] = []
                for r in rows:
                    item = dict(r)
                    if item.get("metadata"):
                        try:
                            item["metadata"] = json.loads(item["metadata"])
                        except Exception:
                            pass
                    results.append(item)
                return results
            finally:
                conn.close()

    def get_all_story_posters(self, since_hours: float = 24.0) -> List[Dict[str, Any]]:
        """Returns distinct users who posted stories in the last N hours."""
        cutoff = time.time() - (since_hours * 3600.0)
        with self._lock:
            conn = self._get_connection()
            try:
                cur = conn.cursor()
                rows = cur.execute(
                    """
                    SELECT username, COUNT(*) as story_count, MAX(detected_at) as last_detected
                    FROM stories
                    WHERE detected_at >= ?
                    GROUP BY username
                    ORDER BY last_detected DESC
                    """,
                    (cutoff,),
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def search_messages(self, query: str, limit: int = 20) -> List[Dict[str, Any]]:
        """Full-text search across stored Instagram messages."""
        q = f"%{query.strip()}%"
        with self._lock:
            conn = self._get_connection()
            try:
                cur = conn.cursor()
                rows = cur.execute(
                    """
                    SELECT * FROM messages
                    WHERE content LIKE ? OR sender LIKE ?
                    ORDER BY timestamp DESC LIMIT ?
                    """,
                    (q, q, limit),
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()


# Database Helper Functions
def get_insta_db() -> InstagramDB:
    return InstagramDB.get_instance()


def record_insta_message(**kwargs: Any) -> Dict[str, Any]:
    return get_insta_db().record_message(**kwargs)


def record_messages_batch(messages: List[Dict[str, Any]]) -> int:
    return get_insta_db().record_messages_batch(messages)


def record_insta_messages_batch(messages: List[Dict[str, Any]]) -> int:
    return get_insta_db().record_messages_batch(messages)


def record_insta_story(**kwargs: Any) -> Dict[str, Any]:
    return get_insta_db().record_story(**kwargs)


def record_insta_profile(**kwargs: Any) -> Dict[str, Any]:
    return get_insta_db().record_profile(**kwargs)


def is_insta_message_recorded(
    sender: str, content: str, thread_id: Optional[str] = None
) -> bool:
    return get_insta_db().is_message_recorded(
        sender=sender, content=content, thread_id=thread_id
    )


def get_known_insta_message_hashes(thread_id: Optional[str] = None) -> Set[str]:
    return get_insta_db().get_known_message_hashes(thread_id=thread_id)


def normalize_msg_keys(
    sender: str, content: str, thread_id: Optional[str] = None
) -> Set[str]:
    c = str(content or "").strip()
    s = str(sender or "").strip()
    s_lower = s.lower()
    clean_s = re.sub(r"[\s\u200b-\u200f\ufeff]+", "", s_lower).lstrip("@")
    alpha_s = re.sub(r"[^a-zA-Z0-9_\u0900-\u097F]", "", s_lower)

    keys: Set[str] = {
        f"{s_lower}:{c}",
        f"{clean_s}:{c}",
    }
    if alpha_s:
        keys.add(f"{alpha_s}:{c}")
    if thread_id:
        tid = str(thread_id).strip()
        keys.add(f"{tid}:{c}")
        keys.add(f"{tid.lower()}:{c}")
    return keys


def get_thread_watermark(thread_id: str) -> Tuple[Optional[str], float]:
    """Returns (last_msg_id, last_timestamp) for a given thread from `insta.db`."""
    return get_insta_db().get_thread_watermark(thread_id)


def set_thread_watermark(
    thread_id: str,
    last_msg_id: Optional[str],
    last_timestamp: float = 0.0,
    metadata: Optional[Dict[str, Any]] = None,
) -> None:
    """Updates the high-watermark for a given thread in `insta.db`."""
    get_insta_db().set_thread_watermark(
        thread_id=thread_id,
        last_msg_id=last_msg_id,
        last_timestamp=last_timestamp,
        metadata=metadata,
    )


def record_thread(
    thread_id: str,
    username: str,
    full_name: Optional[str] = None,
    user_id: Optional[str] = None,
    is_group: bool = False,
) -> None:
    """Records thread mapping (thread_id <-> username <-> full_name) into `insta.db`."""
    get_insta_db().record_thread(thread_id, username, full_name, user_id, is_group)


def get_thread_by_id(thread_id: str) -> Optional[Dict[str, Any]]:
    """Finds cached thread info by numeric thread_id."""
    return get_insta_db().get_thread_by_id(thread_id)


def get_thread_by_user(username: str) -> Optional[Dict[str, Any]]:
    """Finds cached thread info by username or full_name."""
    return get_insta_db().get_thread_by_user(username)


def get_all_threads() -> List[Dict[str, Any]]:
    """Returns all cached threads."""
    return get_insta_db().get_all_threads()


# Register virtual module alias so any external module importing `memory.insta_db`
# automatically resolves to this implementation.
sys.modules.setdefault("memory.insta_db", sys.modules[__name__])
