"""
Cross-Agent Stale-Read & Per-Path Locking Coordinator (file_guard_state.py).

Prevents concurrent ReAct/voice/subagent loops from blindly overwriting external edits
or sibling writes on Windows (case-normalized resolved paths). Disabled cleanly when
``AYU_DISABLE_FILE_GUARD=1``.
"""

from __future__ import annotations

import os
import threading
import time
from collections import defaultdict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

# (mtime, read_ts, is_partial)
ReadStamp = tuple[float, float, bool]

_MAX_PATHS_PER_AGENT = 4096
_MAX_GLOBAL_WRITERS = 4096


def _is_disabled() -> bool:
    return os.environ.get("AYU_DISABLE_FILE_GUARD", "").strip() == "1"


def _norm_key(path_str: str) -> str:
    try:
        resolved = str(Path(path_str).resolve())
    except OSError:
        resolved = os.path.abspath(path_str)
    return os.path.normcase(resolved)


def _mtime_or_none(path_str: str) -> float | None:
    try:
        return os.path.getmtime(path_str)
    except OSError:
        return None


def _fmt_ts(ts: float) -> str:
    return time.strftime("%H:%M:%S", time.localtime(ts))


def _evict_oldest(mapping: dict, cap: int) -> None:
    while len(mapping) > cap:
        try:
            mapping.pop(next(iter(mapping)))
        except StopIteration:
            break


class WorkspaceFileGuard:
    """Thread-safe per-process coordinator tracking file read stamps and last writers."""

    def __init__(self) -> None:
        self._reads: dict[str, dict[str, ReadStamp]] = defaultdict(dict)
        self._last_writer: dict[str, tuple[str, float]] = {}
        self._path_locks: dict[str, threading.Lock] = {}
        self._path_lock_refs: dict[str, int] = {}
        self._meta_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._last_stamp: float = 0.0

    @contextmanager
    def lock_path(self, path_str: str) -> Iterator[None]:
        key = _norm_key(path_str)
        with self._meta_lock:
            lock = self._path_locks.setdefault(key, threading.Lock())
            self._path_lock_refs[key] = self._path_lock_refs.get(key, 0) + 1
        lock.acquire()
        try:
            yield
        finally:
            lock.release()
            with self._meta_lock:
                rem = self._path_lock_refs.get(key, 1) - 1
                if rem > 0:
                    self._path_lock_refs[key] = rem
                else:
                    self._path_lock_refs.pop(key, None)
                    self._path_locks.pop(key, None)

    def _next_ts(self) -> float:
        """Return a strictly increasing timestamp so same-tick Windows ops stay ordered."""
        ts = max(time.time(), self._last_stamp + 1e-6)
        self._last_stamp = ts
        return ts

    def _put_stamp(self, task_id: str, key: str, mtime: float, now: float, partial: bool) -> None:
        agent_reads = self._reads[task_id or "default"]
        agent_reads[key] = (float(mtime), now, bool(partial))
        _evict_oldest(agent_reads, _MAX_PATHS_PER_AGENT)

    def record_file_read(self, task_id: str, path_str: str, *, is_partial: bool = False) -> None:
        if _is_disabled():
            return
        key = _norm_key(path_str)
        mtime = _mtime_or_none(path_str)
        if mtime is None:
            return
        with self._state_lock:
            self._put_stamp(task_id, key, mtime, self._next_ts(), is_partial)

    def record_file_write(self, task_id: str, path_str: str) -> None:
        if _is_disabled():
            return
        key = _norm_key(path_str)
        mtime = _mtime_or_none(path_str)
        if mtime is None:
            return
        tid = task_id or "default"
        with self._state_lock:
            now = self._next_ts()
            self._last_writer[key] = (tid, now)
            _evict_oldest(self._last_writer, _MAX_GLOBAL_WRITERS)
            self._put_stamp(tid, key, mtime, now, False)

    def detect_stale_write(self, task_id: str, path_str: str, *, require_prior_read: bool = False) -> str | None:
        """Return a clear blocking warning if writing *path_str* would clobber unseen changes, else ``None``.

        Files with zero prior stamp/writer pass cleanly unless ``require_prior_read=True`` so
        single-shot tests and direct user writes never spuriously fail.
        """
        if _is_disabled():
            return None
        tid = task_id or "default"
        key = _norm_key(path_str)
        with self._state_lock:
            stamp = self._reads.get(tid, {}).get(key)
            last_writer = self._last_writer.get(key)

        if stamp is None and last_writer is None:
            return (
                f"{path_str} has not been read yet by task '{tid}'. "
                f'Action required: call read_file(path="{path_str}") with NO start_line/end_line before editing.'
                if require_prior_read and Path(path_str).is_file()
                else None
            )

        curr_mtime = _mtime_or_none(path_str)
        if curr_mtime is None:
            return None

        if last_writer is not None:
            w_tid, w_ts = last_writer
            if w_tid != tid:
                if stamp is None:
                    return (
                        f"{path_str} was written by another task ({w_tid!r}) at {_fmt_ts(w_ts)} "
                        "and has not been read by this task. "
                        f'Action required: call read_file(path="{path_str}") with NO start_line/end_line before editing.'
                    )
                if w_ts > stamp[1]:
                    return (
                        f"{path_str} was updated by another task ({w_tid!r}) at {_fmt_ts(w_ts)} "
                        f"after your last read at {_fmt_ts(stamp[1])}. "
                        f'Action required: call read_file(path="{path_str}") with NO start_line/end_line to refresh before editing.'
                    )

        if stamp is not None:
            read_mtime, _read_ts, was_partial = stamp
            if abs(curr_mtime - read_mtime) > 1e-6:
                return (
                    f"{path_str} changed on disk after your last read (external modification). "
                    f'Action required: call read_file(path="{path_str}") with NO start_line/end_line before writing.'
                )
            if was_partial:
                return (
                    f"{path_str} was previously read only partially (line slice). "
                    f'Action required: call read_file(path="{path_str}") with NO start_line/end_line to read the full file before calling edit_file or write_file.'
                )
        return None


_FILE_GUARD: WorkspaceFileGuard | None = None
_GUARD_LOCK = threading.Lock()


def get_file_guard() -> WorkspaceFileGuard:
    global _FILE_GUARD
    with _GUARD_LOCK:
        if _FILE_GUARD is None:
            _FILE_GUARD = WorkspaceFileGuard()
        return _FILE_GUARD


def run_guarded_write(
    target_path: Path,
    writer_fn: Callable[[], dict],
    *,
    task_id: str = "default",
    checkpoint_root: str | None = None,
    reason: str = "pre-write",
    check_stale: bool = True,
) -> dict:
    """Coordinate stale-read check, security audit, LSP delta baseline, checkpoint, and proof tracking."""
    guard = get_file_guard()
    if check_stale and target_path.is_file():
        stale = guard.detect_stale_write(task_id, str(target_path))
        if stale:
            return {
                "success": False,
                "error": stale,
                "output": f"[Stale Write Blocked] {stale}",
            }

    cp_store = None
    try:
        from helpers.agent.tools.checkpoints.git_snapshot import get_checkpoint_store
        cp_store = get_checkpoint_store()
    except Exception:
        pass

    diag_tracker = None
    try:
        from helpers.agent.tools.diagnostics.ast_delta_probe import get_diagnostic_tracker
        diag_tracker = get_diagnostic_tracker()
        diag_tracker.capture_baseline(str(target_path))
    except Exception:
        diag_tracker = None

    with guard.lock_path(str(target_path)):
        if cp_store is not None and checkpoint_root:
            cp_store.ensure_checkpoint(str(checkpoint_root), reason=reason)
        res = writer_fn()
        if res.pop("_skip_checkpoint_write", False) or not res.get("success"):
            return res
        guard.record_file_write(task_id, str(target_path))
        if cp_store is not None and checkpoint_root:
            cp_store.record_agent_write(str(target_path), working_dir=str(checkpoint_root))

        # Attach pre/post delta diagnostics + inline security warnings via shared helper
        try:
            from helpers.agent.tools.diagnostics import finalize_edited_file_feedback
            blocked, notices = finalize_edited_file_feedback(
                task_id,
                target_path,
                workspace_root=checkpoint_root,
                diag_tracker=diag_tracker,
            )
            if blocked:
                res["success"] = False
                res["security_blocked"] = True
            if notices:
                base_out = str(res.get("output") or "")
                joined = "\n\n".join(notices)
                res["output"] = f"{base_out}\n\n{joined}".strip() if base_out else joined
        except Exception:
            pass
        return res


__all__ = [
    "WorkspaceFileGuard",
    "get_file_guard",
    "run_guarded_write",
]

