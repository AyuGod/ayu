"""
A.Y.U. Cognitive Engine v3.0 — Decoupled Async Database Batch Flusher
════════════════════════════════════════════════════════════════════
Eliminates SQLite WAL write contention and Python GIL audio stuttering.
Sensory events and decision logs are enqueued in-memory and flushed to disk
in atomic batches every 30 seconds or upon queue saturation.
"""

from __future__ import annotations

import json
import logging
import queue
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional

logger = logging.getLogger("AYU.Cognitive.DBFlusher")


class AsyncBatchDatabaseFlusher:
    """
    Decoupled background worker that batches SQLite inserts into single atomic
    transactions (BEGIN IMMEDIATE ... COMMIT), completely freeing real-time
    voice and awareness loops from database I/O latency.
    """

    def __init__(
        self,
        db_path: str,
        flush_interval_sec: float = 30.0,
        batch_size_threshold: int = 100,
    ):
        self.db_path = db_path
        self.flush_interval = flush_interval_sec
        self.batch_size = batch_size_threshold

        self._queue: queue.Queue[Dict[str, Any]] = queue.Queue(maxsize=10000)
        self._running = False
        self._worker_thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._total_flushed = 0

    def start(self):
        with self._lock:
            if self._running:
                return
            self._running = True
            self._worker_thread = threading.Thread(
                target=self._flush_loop,
                name="AYU-AsyncDBFlusher",
                daemon=True,
            )
            self._worker_thread.start()
            logger.info("[DBFlusher] Background batch flusher started (interval=%.1fs).", self.flush_interval)

    def stop(self, wait_drain: bool = True):
        with self._lock:
            if not self._running:
                return
            self._running = False

        if wait_drain and self._worker_thread:
            self._worker_thread.join(timeout=5.0)

    def enqueue_event(self, source: str, kind: str, content: str, metadata: Optional[Dict[str, Any]] = None, timestamp: Optional[float] = None):
        """Non-blocking push of sensory event into flush queue."""
        item = {
            "table": "events_telemetry",
            "source": source,
            "kind": kind,
            "content": content[:500] if content else "",
            "metadata_json": json.dumps(metadata or {}),
            "ts": timestamp if timestamp is not None else time.time(),
        }
        try:
            self._queue.put_nowait(item)
        except queue.Full:
            logger.warning("[DBFlusher] In-memory flush queue saturated! Dropping event.")

    def enqueue_decision(self, decision_id: str, proposal_id: str, action: str, propensity: float, features: Dict[str, Any], timestamp: Optional[float] = None):
        """Non-blocking push of decision record with propensity."""
        item = {
            "table": "decision_log",
            "id": decision_id,
            "proposal_id": proposal_id,
            "action": action,
            "propensity": float(propensity),
            "context_json": json.dumps(features),
            "ts": timestamp if timestamp is not None else time.time(),
        }
        try:
            self._queue.put_nowait(item)
        except queue.Full:
            logger.warning("[DBFlusher] In-memory flush queue saturated! Dropping decision record.")

    def flush_now(self):
        """Synchronously forces an immediate flush of all pending items."""
        items = []
        while not self._queue.empty():
            try:
                items.append(self._queue.get_nowait())
            except queue.Empty:
                break
        if items:
            self._execute_batch(items)

    def _flush_loop(self):
        last_flush = time.time()
        batch_buffer: List[Dict[str, Any]] = []

        while self._running:
            try:
                item = self._queue.get(timeout=1.0)
                batch_buffer.append(item)
            except queue.Empty:
                pass

            now = time.time()
            time_due = (now - last_flush >= self.flush_interval)
            size_due = (len(batch_buffer) >= self.batch_size)

            if (time_due or size_due) and batch_buffer:
                self._execute_batch(batch_buffer)
                batch_buffer.clear()
                last_flush = now

        # Drain remaining on shutdown
        if batch_buffer:
            self._execute_batch(batch_buffer)

    def _execute_batch(self, items: List[Dict[str, Any]]):
        """Commits all buffered items in a single immediate transaction."""
        try:
            from core.sqlite_safe import open_resilient_sqlite

            conn = open_resilient_sqlite(self.db_path, timeout=10.0, label="learning_flusher.db")

            # Ensure tables exist
            conn.execute("""
                CREATE TABLE IF NOT EXISTS events_telemetry (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source TEXT,
                    kind TEXT,
                    content TEXT,
                    metadata_json TEXT,
                    ts REAL
                );
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS decision_log (
                    id TEXT PRIMARY KEY,
                    proposal_id TEXT,
                    action TEXT,
                    propensity REAL,
                    context_json TEXT,
                    ts REAL,
                    reward REAL DEFAULT NULL,
                    feedback_status TEXT DEFAULT 'PENDING'
                );
            """)

            with conn:
                conn.execute("BEGIN IMMEDIATE;")
                for it in items:
                    if it["table"] == "events_telemetry":
                        conn.execute("""
                            INSERT INTO events_telemetry (source, kind, content, metadata_json, ts)
                            VALUES (?, ?, ?, ?, ?)
                        """, (it["source"], it["kind"], it["content"], it["metadata_json"], it["ts"]))
                    elif it["table"] == "decision_log":
                        conn.execute("""
                            INSERT OR REPLACE INTO decision_log (id, proposal_id, action, propensity, context_json, ts)
                            VALUES (?, ?, ?, ?, ?, ?)
                        """, (it["id"], it["proposal_id"], it["action"], it["propensity"], it["context_json"], it["ts"]))

            conn.close()
            self._total_flushed += len(items)
            logger.debug("[DBFlusher] Successfully flushed %d items to SQLite.", len(items))
        except sqlite3.OperationalError as e:
            logger.warning("[DBFlusher] Database locked during batch flush (%s). Will retry next cycle.", e)
            # Re-enqueue items to prevent data loss
            for it in items:
                try:
                    self._queue.put_nowait(it)
                except queue.Full:
                    break
        except Exception as e:
            logger.error("[DBFlusher] Unexpected error during batch flush: %s", e)

