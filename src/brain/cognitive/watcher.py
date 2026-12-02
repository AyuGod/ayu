"""
A.Y.U. Cognitive Engine — Real-Time JSONL Watcher & Event Stream Logger
══════════════════════════════════════════════════════════════════════
Centralized, thread-safe append-only logger recording every cognitive event
and decision directly to `.ayu/logs/cognitive.jsonl`:
  - INGRESS_RECEIVED: Inbound raw and scrubbed event metadata
  - SALIENCE_EVALUATED: Lexical features, trust, urgency, stakes, Platt calibrated posterior
  - QUARANTINE_CHECK: Scam warnings, trust gates, emergency triage routing
  - TOM_EVALUATED: Screen dwell, knowledge absorption (Kd), seen watermark, redundancy
  - SITUATION_ASSIGNED: Situation cluster ID, DDM leaky accumulator, fire decisions
  - ARBITRATION_TICK: 3-lane knapsack, seqlock hardware veto, optimal stopping timing
  - COMMITMENT_ACTION: Clause classification, deadline extraction, self-promises
  - ACTION_GATE_CHECK: Provenance lattice (P0-P3), autonomy cap, execution verdicts
  - PROACTIVE_TRIGGER: Hawkes absence anomalies, due SLA escalations, proactive prompts
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

def _resolve_default_log_path() -> Path:
    env_path = os.environ.get("AYU_COGNITIVE_LOG_PATH", "").strip()
    if env_path:
        return Path(env_path)
    from brain.cognitive.core.config import get_cognitive_config
    cfg = get_cognitive_config()
    return cfg.log_path or (cfg.data_dir / "logs" / "cognitive.jsonl")


class CognitiveWatcher:
    """Thread-safe, append-only JSONL logger with immediate flushing for live tailing."""

    def __init__(self, log_path: Optional[str | Path] = None):
        self.path = Path(log_path) if log_path else _resolve_default_log_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def log(self, event_type: str, data: Dict[str, Any], level: str = "INFO") -> None:
        """Appends a structured JSON object to cognitive.jsonl with timestamp and flush."""
        now_ts = time.time()
        try:
            from brain.cognitive.core.config import get_cognitive_config
            tz = ZoneInfo(get_cognitive_config().timezone)
        except Exception:
            tz = ZoneInfo("UTC")
        iso_str = datetime.fromtimestamp(now_ts, tz=tz).isoformat()

        record = {
            "ts": now_ts,
            "datetime": iso_str,
            "level": level,
            "event": event_type,
            "data": data,
        }

        line = json.dumps(record, ensure_ascii=False, default=str) + "\n"

        with self._lock:
            try:
                with open(self.path, "a", encoding="utf-8") as fh:
                    fh.write(line)
                    fh.flush()
            except Exception as e:
                # Never crash the host engine on logger I/O failures
                sys.stderr.write(f"[CognitiveWatcher] Write failed: {e}\n")

    def tail(self, n: int = 20) -> List[Dict[str, Any]]:
        """Reads the last N events from cognitive.jsonl."""
        if not self.path.exists():
            return []
        lines: List[str] = []
        with self._lock:
            try:
                with open(self.path, "r", encoding="utf-8", errors="ignore") as fh:
                    lines = fh.readlines()
            except Exception:
                return []

        out = []
        for line in lines[-n:]:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except Exception:
                continue
        return out

    def stream_cli(self, follow: bool = True) -> None:
        """Interactive terminal stream viewer for cognitive.jsonl."""
        print(f"Streaming Cognitive Events from {self.path} (Ctrl+C to stop)...")
        if not self.path.exists():
            print(f"Awaiting first event to write to {self.path}...")

        last_pos = 0
        if self.path.exists():
            last_pos = self.path.stat().st_size

        try:
            while True:
                if self.path.exists():
                    current_size = self.path.stat().st_size
                    if current_size > last_pos:
                        with open(self.path, "r", encoding="utf-8", errors="ignore") as fh:
                            fh.seek(last_pos)
                            for line in fh:
                                line = line.strip()
                                if not line:
                                    continue
                                try:
                                    rec = json.loads(line)
                                    ts_str = rec.get("datetime", "")[11:19]
                                    ev = rec.get("event", "EVENT")
                                    data = rec.get("data", {})
                                    print(f"[{ts_str}] \033[1m{ev}\033[0m: {data}")
                                except Exception:
                                    print(line)
                            last_pos = fh.tell()
                if not follow:
                    break
                time.sleep(0.25)
        except KeyboardInterrupt:
            print("\nStream stopped.")


# Singleton instance
_GLOBAL_WATCHER: Optional[CognitiveWatcher] = None
_WATCHER_LOCK = threading.Lock()


def get_cognitive_watcher(log_path: Optional[str | Path] = None) -> CognitiveWatcher:
    """Returns singleton instance of CognitiveWatcher."""
    global _GLOBAL_WATCHER
    with _WATCHER_LOCK:
        if _GLOBAL_WATCHER is None or log_path is not None:
            _GLOBAL_WATCHER = CognitiveWatcher(log_path)
        return _GLOBAL_WATCHER


if __name__ == "__main__":
    watcher = get_cognitive_watcher()
    follow_flag = "--no-follow" not in sys.argv
    watcher.stream_cli(follow=follow_flag)
