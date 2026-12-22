"""
Background Shell Process Execution & Continuous Monitoring (bg_process_registry.py).

Lets Voice AI and ReAct/Dev agents launch long-running shell commands/servers via
``bash__run_script(background=True)`` and inspect/control them without blocking:
- Rolling 200,000-character output buffer with incremental ``poll`` cursor + paged ``log``
- Windows Job Object tree registration & teardown via ``ProcessReaper``
- 3-layer ``watch_patterns`` rate-limit / strike / global-storm circuit breakers so chatty
  logs never flood Gemini Live turns
- Secret redaction on stored commands & logs + JSON checkpoint under ``.logs/.ayu/processes.json``
"""

from __future__ import annotations

import atexit
import codecs
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.config import AYU_DIR, PROJECT_ROOT
from tools.registry.runtime_utils import build_shell_command, redact_secrets

logger = logging.getLogger("AYU.Tools.BgProcess")

_IS_WINDOWS = sys.platform == "win32"

MAX_OUTPUT_CHARS = 200_000
FINISHED_TTL_SECONDS = 1800
MAX_PROCESSES = 64

WATCH_MIN_INTERVAL_SECONDS = 15.0
WATCH_STRIKE_LIMIT = 3
WATCH_LIFETIME_MAX_HITS = 8
WATCH_GLOBAL_MAX_PER_WINDOW = 15
WATCH_GLOBAL_WINDOW_SECONDS = 10.0
WATCH_GLOBAL_COOLDOWN_SECONDS = 30.0

PROCESS_CHECKPOINT_FILE = AYU_DIR / "processes.json"


@dataclass
class BackgroundProcessSession:
    """Tracked background shell process with rolling tail and incremental poll cursor."""

    id: str
    command: str
    cwd: str
    owner_task_id: str = "default"
    session_key: str = ""
    pid: int | None = None
    process: subprocess.Popen[bytes] | None = None
    started_at: float = 0.0
    exited: bool = False
    exit_code: int | None = None
    completion_reason: str = "running"  # running | exited | killed | failed_start
    output_buffer: str = ""
    poll_cursor: int = 0
    dropped_chars: int = 0
    notify_on_complete: bool = False
    watch_patterns: list[str] = field(default_factory=list)
    handoff_note: str = ""
    _compiled_watches: list[re.Pattern[str]] = field(default_factory=list, repr=False)
    _watch_hits: int = field(default=0, repr=False)
    _watch_suppressed: int = field(default=0, repr=False)
    _watch_disabled: bool = field(default=False, repr=False)
    _watch_cooldown_until: float = field(default=0.0, repr=False)
    _watch_consecutive_strikes: int = field(default=0, repr=False)
    _completion_event: threading.Event = field(default_factory=threading.Event, repr=False)
    _event_callback: Callable[[dict[str, Any]], None] | None = field(default=None, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def append_output(self, text: str) -> None:
        if not text:
            return
        with self._lock:
            self.output_buffer += text
            overflow = len(self.output_buffer) - MAX_OUTPUT_CHARS
            if overflow > 0:
                self.output_buffer = self.output_buffer[overflow:]
                self.dropped_chars += overflow
                self.poll_cursor = max(0, self.poll_cursor - overflow)


class BackgroundProcessRegistry:
    """Singleton thread-safe registry managing background shell processes."""

    def __init__(self) -> None:
        self._sessions: dict[str, BackgroundProcessSession] = {}
        self._lock = threading.Lock()
        self._global_watch_timestamps: deque[float] = deque()
        self._global_cooldown_until: float = 0.0

    def _evict_if_needed(self) -> None:
        now = time.monotonic()
        with self._lock:
            expired = [
                sid
                for sid, s in self._sessions.items()
                if s.exited and (now - s.started_at) > FINISHED_TTL_SECONDS
            ]
            for sid in expired:
                if len(self._sessions) > MAX_PROCESSES // 2:
                    self._sessions.pop(sid, None)
            while len(self._sessions) > MAX_PROCESSES:
                finished = [sid for sid, s in self._sessions.items() if s.exited]
                if finished:
                    self._sessions.pop(finished[0], None)
                else:
                    oldest = next(iter(self._sessions))
                    self._sessions.pop(oldest, None)

    def _persist_checkpoint(self) -> None:
        try:
            PROCESS_CHECKPOINT_FILE.parent.mkdir(parents=True, exist_ok=True)
            with self._lock:
                snapshot = [
                    {
                        "id": s.id,
                        "pid": s.pid,
                        "command": redact_secrets(s.command)[:300],
                        "cwd": s.cwd,
                        "owner_task_id": s.owner_task_id,
                        "exited": s.exited,
                        "exit_code": s.exit_code,
                        "completion_reason": s.completion_reason,
                        "started_at": s.started_at,
                    }
                    for s in self._sessions.values()
                ]
            tmp = PROCESS_CHECKPOINT_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(snapshot, indent=2), encoding="utf-8")
            os.replace(tmp, PROCESS_CHECKPOINT_FILE)
        except Exception as exc:
            logger.debug("[BgProcess] Checkpoint write skipped: %s", exc)

    def _resolve_session(self, session_id: str) -> BackgroundProcessSession | None:
        clean = (session_id or "").strip()
        if not clean:
            return None
        with self._lock:
            if clean in self._sessions:
                return self._sessions[clean]
            matches = [
                s for sid, s in self._sessions.items()
                if sid.startswith(clean) or sid.replace("proc_", "").startswith(clean)
            ]
            return matches[0] if len(matches) == 1 else None

    def _maybe_fire_watch(self, sess: BackgroundProcessSession, line: str) -> None:
        if sess._watch_disabled or not sess._compiled_watches:
            return
        if not any(rx.search(line) for rx in sess._compiled_watches):
            return
        now = time.monotonic()

        with self._lock:
            if now < self._global_cooldown_until:
                return
            while self._global_watch_timestamps and (now - self._global_watch_timestamps[0]) > WATCH_GLOBAL_WINDOW_SECONDS:
                self._global_watch_timestamps.popleft()
            if len(self._global_watch_timestamps) >= WATCH_GLOBAL_MAX_PER_WINDOW:
                self._global_cooldown_until = now + WATCH_GLOBAL_COOLDOWN_SECONDS
                return

        if sess._watch_hits >= WATCH_LIFETIME_MAX_HITS:
            sess._watch_disabled = True
            return

        if now < sess._watch_cooldown_until:
            sess._watch_suppressed += 1
            sess._watch_consecutive_strikes += 1
            if sess._watch_consecutive_strikes >= WATCH_STRIKE_LIMIT:
                sess._watch_disabled = True
            return

        sess._watch_consecutive_strikes = 0
        sess._watch_hits += 1
        sess._watch_cooldown_until = now + WATCH_MIN_INTERVAL_SECONDS
        with self._lock:
            self._global_watch_timestamps.append(now)

        if callable(sess._event_callback):
            try:
                sess._event_callback({
                    "type": "watch_match",
                    "session_id": sess.id,
                    "pid": sess.pid,
                    "line": redact_secrets(line.strip())[:400],
                    "command": redact_secrets(sess.command)[:120],
                })
            except Exception as exc:
                logger.debug("[BgProcess] watch callback failed: %s", exc)

    def _reader_worker(self, sess: BackgroundProcessSession) -> None:
        proc = sess.process
        if proc is None or proc.stdout is None:
            return
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        pending_line = ""
        try:
            fd = proc.stdout.fileno() if hasattr(proc.stdout, "fileno") else None
            while True:
                if fd is not None:
                    chunk = os.read(fd, 4096)
                elif hasattr(proc.stdout, "read1"):
                    chunk = proc.stdout.read1(4096)
                else:
                    chunk = proc.stdout.read(4096)
                if not chunk:
                    break
                text = decoder.decode(chunk, final=False)
                if text:
                    sess.append_output(text)
                    if sess._compiled_watches:
                        pending_line += text
                        while "\n" in pending_line:
                            line, pending_line = pending_line.split("\n", 1)
                            self._maybe_fire_watch(sess, line)
            tail = decoder.decode(b"", final=True)
            if tail:
                sess.append_output(tail)
                pending_line += tail
            if pending_line and sess._compiled_watches:
                self._maybe_fire_watch(sess, pending_line)
        except Exception as exc:
            logger.debug("[BgProcess] Reader error for %s: %s", sess.id, exc)
        finally:
            rc = proc.wait()
            with sess._lock:
                sess.exited = True
                if sess.completion_reason != "killed":
                    sess.exit_code = rc
                    sess.completion_reason = "exited"
                elif sess.exit_code is None:
                    sess.exit_code = rc
            sess._completion_event.set()
            if sess.pid is not None:
                try:
                    from tools.mcp.bridge.process_reaper import get_process_reaper
                    get_process_reaper().unregister(sess.pid)
                except Exception:
                    pass
            self._persist_checkpoint()
            has_cb = bool(sess.notify_on_complete and callable(sess._event_callback))
            if has_cb:
                try:
                    tail_txt = redact_secrets(sess.output_buffer[-1200:])
                    sess._event_callback({
                        "type": "process_completed",
                        "session_id": sess.id,
                        "pid": sess.pid,
                        "exit_code": sess.exit_code,
                        "reason": sess.completion_reason,
                        "command": redact_secrets(sess.command)[:120],
                        "output_tail": tail_txt,
                    })
                except Exception as exc:
                    logger.debug("[BgProcess] completion callback failed: %s", exc)
            else:
                # Only emit through SystemRuntimeSignals when no direct callback
                # is registered, preventing duplicate announcements for voice jobs.
                try:
                    from brain.awareness.proactive.system.runtime_signals import (
                        emit_job_completion_signal,
                    )
                    _cmd_preview = redact_secrets(sess.command)[:80]
                    _ok = (sess.exit_code == 0 and sess.completion_reason == "exited")
                    _lines = [ln.strip() for ln in redact_secrets(sess.output_buffer[-400:]).splitlines() if ln.strip()]
                    _last_line = f" | {_lines[-1][:100]}" if _lines else ""
                    emit_job_completion_signal(
                        f"bg:{_cmd_preview}",
                        f"Process {sess.id} {sess.completion_reason} (exit_code={sess.exit_code}){_last_line}",
                        success=_ok,
                    )
                except Exception:
                    pass

    def spawn(
        self,
        command: str,
        *,
        cwd: str | None = None,
        owner_task_id: str = "default",
        session_key: str = "",
        watch_patterns: list[str] | None = None,
        notify_on_complete: bool = False,
        event_callback: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        """Start *command* asynchronously in the background and return immediately with ``session_id``."""
        self._evict_if_needed()
        target_cwd = str(Path(cwd or PROJECT_ROOT).resolve())
        session_id = f"proc_{uuid.uuid4().hex[:12]}"

        compiled: list[re.Pattern[str]] = []
        raw_watches = [p for p in (watch_patterns or []) if p.strip()]
        for pat in raw_watches[:10]:
            try:
                compiled.append(re.compile(pat, re.IGNORECASE))
            except re.error:
                compiled.append(re.compile(re.escape(pat), re.IGNORECASE))

        shell_cmd = build_shell_command(command, text_stdin=True)

        try:
            proc = subprocess.Popen(
                shell_cmd,
                cwd=target_cwd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW if _IS_WINDOWS else 0,
                start_new_session=not _IS_WINDOWS,
            )
        except Exception as exc:
            return {
                "success": False,
                "status": "failed_start",
                "error": str(exc),
                "output": f"Failed to start background process: {exc}",
            }

        sess = BackgroundProcessSession(
            id=session_id,
            command=command,
            cwd=target_cwd,
            owner_task_id=owner_task_id or "default",
            session_key=session_key,
            pid=proc.pid,
            process=proc,
            started_at=time.monotonic(),
            notify_on_complete=notify_on_complete,
            watch_patterns=raw_watches,
            _compiled_watches=compiled,
            _event_callback=event_callback,
        )

        with self._lock:
            self._sessions[session_id] = sess

        try:
            from tools.mcp.bridge.process_reaper import get_process_reaper
            get_process_reaper().register(proc.pid, f"bg_{session_id}")
        except Exception:
            pass

        self._persist_checkpoint()
        threading.Thread(
            target=self._reader_worker,
            args=(sess,),
            name=f"ayu-bg-{session_id[:12]}",
            daemon=True,
        ).start()

        return {
            "success": True,
            "status": "running",
            "session_id": session_id,
            "pid": proc.pid,
            "cwd": target_cwd,
            "background": True,
            "output": (
                f"Background process started: session_id={session_id} (PID {proc.pid}). "
                "Use manage_process(action='poll'|'log'|'wait'|'kill', session_id=...) to monitor."
            ),
        }

    def list_sessions(self, owner_task_id: str | None = None) -> dict[str, Any]:
        with self._lock:
            sessions = list(self._sessions.values())
        items = []
        for s in sessions:
            if owner_task_id and s.owner_task_id != owner_task_id:
                continue
            with s._lock:
                items.append({
                    "session_id": s.id,
                    "pid": s.pid,
                    "command": redact_secrets(s.command)[:160],
                    "status": s.completion_reason,
                    "exited": s.exited,
                    "exit_code": s.exit_code,
                    "uptime_seconds": round(time.monotonic() - s.started_at, 1),
                    "buffered_chars": len(s.output_buffer),
                })
        return {"success": True, "processes": items, "output": json.dumps({"processes": items}, ensure_ascii=False)}

    def poll(self, session_id: str) -> dict[str, Any]:
        sess = self._resolve_session(session_id)
        if sess is None:
            return {"success": False, "error": f"Unknown background session '{session_id}'.", "output": f"Session '{session_id}' not found."}
        with sess._lock:
            new_out = redact_secrets(sess.output_buffer[sess.poll_cursor :])
            sess.poll_cursor = len(sess.output_buffer)
            return {
                "success": True,
                "session_id": sess.id,
                "pid": sess.pid,
                "status": sess.completion_reason,
                "exited": sess.exited,
                "exit_code": sess.exit_code,
                "output": new_out or f"[no new output; status={sess.completion_reason}]",
            }

    def read_log(self, session_id: str, offset: int | None = None, limit: int = 200) -> dict[str, Any]:
        sess = self._resolve_session(session_id)
        if sess is None:
            return {"success": False, "error": f"Unknown background session '{session_id}'.", "output": f"Session '{session_id}' not found."}
        with sess._lock:
            lines = redact_secrets(sess.output_buffer).splitlines()
            total = len(lines)
            lim = max(1, min(limit or 200, 2000))
            if offset is None:
                start = max(0, total - lim)
            else:
                start = max(0, offset)
            slice_lines = lines[start : start + lim]
            return {
                "success": True,
                "session_id": sess.id,
                "status": sess.completion_reason,
                "exited": sess.exited,
                "exit_code": sess.exit_code,
                "total_lines": total,
                "offset": start,
                "output": "\n".join(slice_lines) if slice_lines else "[log buffer is empty]",
            }

    def wait(self, session_id: str, timeout: float | None = 30.0) -> dict[str, Any]:
        sess = self._resolve_session(session_id)
        if sess is None:
            return {"success": False, "error": f"Unknown background session '{session_id}'.", "output": f"Session '{session_id}' not found."}
        wait_s = max(0.1, min(float(timeout or 30.0), 600.0))
        finished = sess._completion_event.wait(timeout=wait_s)
        with sess._lock:
            new_out = redact_secrets(sess.output_buffer[sess.poll_cursor :])
            sess.poll_cursor = len(sess.output_buffer)
            if not new_out and sess.output_buffer:
                new_out = redact_secrets(sess.output_buffer[-4000:])
            return {
                "success": True if (finished or not sess.exited) else False,
                "completed": finished,
                "session_id": sess.id,
                "status": sess.completion_reason,
                "exited": sess.exited,
                "exit_code": sess.exit_code,
                "output": new_out or f"[wait ended; completed={finished}, status={sess.completion_reason}]",
            }

    def kill_process(self, session_id: str) -> dict[str, Any]:
        sess = self._resolve_session(session_id)
        if sess is None:
            return {"success": False, "error": f"Unknown background session '{session_id}'.", "output": f"Session '{session_id}' not found."}
        with sess._lock:
            sess.completion_reason = "killed"
        proc = sess.process
        if proc is not None and proc.poll() is None:
            try:
                from tools.mcp.bridge.process_reaper import get_process_reaper
                get_process_reaper().terminate_tree(proc.pid)
            except Exception:
                pass
            if proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=2)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
        sess._completion_event.wait(timeout=2.0)
        self._persist_checkpoint()
        return {
            "success": True,
            "session_id": sess.id,
            "status": "killed",
            "exit_code": sess.exit_code,
            "output": f"Process '{sess.id}' (PID {sess.pid}) terminated.",
        }

    def write_stdin(self, session_id: str, data: str, *, submit: bool = False) -> dict[str, Any]:
        sess = self._resolve_session(session_id)
        if sess is None:
            return {"success": False, "error": f"Unknown background session '{session_id}'.", "output": f"Session '{session_id}' not found."}
        proc = sess.process
        if proc is None or proc.stdin is None or sess.exited:
            return {"success": False, "error": "Process stdin is unavailable or process has exited.", "output": "Cannot write to exited process."}
        payload = data + ("\r\n" if (_IS_WINDOWS and submit) else ("\n" if submit else ""))
        try:
            proc.stdin.write(payload.encode("utf-8"))
            proc.stdin.flush()
            return {"success": True, "session_id": sess.id, "bytes_written": len(payload), "output": f"Sent {len(payload)} chars to '{sess.id}'."}
        except Exception as exc:
            return {"success": False, "error": str(exc), "output": f"Failed writing stdin: {exc}"}

    def close_stdin(self, session_id: str) -> dict[str, Any]:
        sess = self._resolve_session(session_id)
        if sess is None:
            return {"success": False, "error": f"Unknown background session '{session_id}'.", "output": f"Session '{session_id}' not found."}
        proc = sess.process
        if proc is not None and proc.stdin is not None:
            try:
                proc.stdin.close()
            except Exception:
                pass
        return {"success": True, "session_id": sess.id, "output": f"Closed stdin on '{sess.id}'."}

    def handoff_process(self, session_id: str, to_owner: str, note: str = "") -> dict[str, Any]:
        sess = self._resolve_session(session_id)
        if sess is None:
            return {"success": False, "error": f"Unknown background session '{session_id}'.", "output": f"Session '{session_id}' not found."}
        with sess._lock:
            sess.owner_task_id = to_owner or "parent"
            sess.handoff_note = note
        return {
            "success": True,
            "session_id": sess.id,
            "new_owner": sess.owner_task_id,
            "note": note,
            "output": f"Handed off '{sess.id}' to owner '{sess.owner_task_id}'.",
        }

    def kill_all(self) -> None:
        with self._lock:
            sids = [sid for sid, s in self._sessions.items() if not s.exited]
        for sid in sids:
            try:
                self.kill_process(sid)
            except Exception:
                pass


_BG_REGISTRY: BackgroundProcessRegistry | None = None
_BG_LOCK = threading.Lock()


def get_bg_process_registry() -> BackgroundProcessRegistry:
    global _BG_REGISTRY
    with _BG_LOCK:
        if _BG_REGISTRY is None:
            _BG_REGISTRY = BackgroundProcessRegistry()
            atexit.register(_BG_REGISTRY.kill_all)
        return _BG_REGISTRY


def execute_manage_process(
    args: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Unified dispatcher handler for ``manage_process``."""
    ctx = context or {}
    reg = get_bg_process_registry()
    action = str(args.get("action") or "list").strip().lower()
    session_id = str(args.get("session_id") or "").strip()

    if action == "list":
        return reg.list_sessions(owner_task_id=args.get("owner_task_id"))
    if not session_id:
        return {
            "success": False,
            "error": f"'session_id' is required for action='{action}'.",
            "output": f"Error: 'session_id' is required for manage_process(action='{action}').",
        }

    if action == "poll":
        return reg.poll(session_id)
    if action == "log":
        return reg.read_log(session_id, offset=args.get("offset"), limit=int(args.get("limit", 200) or 200))
    if action == "wait":
        return reg.wait(session_id, timeout=args.get("timeout"))
    if action == "kill":
        return reg.kill_process(session_id)
    if action == "write":
        return reg.write_stdin(session_id, str(args.get("data", "")), submit=False)
    if action == "submit":
        return reg.write_stdin(session_id, str(args.get("data", "")), submit=True)
    if action == "close":
        return reg.close_stdin(session_id)
    if action == "handoff":
        return reg.handoff_process(
            session_id,
            to_owner=str(ctx.get("parent_task_id") or "parent"),
            note=str(args.get("data") or ""),
        )

    return {
        "success": False,
        "error": f"Unknown manage_process action '{action}'.",
        "output": f"Error: Unsupported action '{action}'. Expected: list, poll, log, wait, kill, write, submit, close, handoff.",
    }


__all__ = [
    "MAX_OUTPUT_CHARS",
    "BackgroundProcessSession",
    "BackgroundProcessRegistry",
    "get_bg_process_registry",
    "execute_manage_process",
]

