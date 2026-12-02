"""
A.Y.U. Verification Evidence Ledger & Stop-Gate (proof_tracker.py).

Tracks modified code paths per `(task_id, workspace_root)` and records real command
verification outcomes (`pytest`, `unittest`, `pyrefly`, `pyright`, `mypy`, `ruff`,
`tsc`, `py_compile`, `npm test`). Used by `ReActAgent` to hold premature `[GOAL_ACHIEVED]`
replies when code changed with zero passing verification afterward.
"""

from __future__ import annotations

import os
import re
import shlex
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

_NON_CODE_EXTS = frozenset({
    ".md", ".markdown", ".mdx", ".rst", ".txt", ".text", ".log", ".csv", ".tsv", ".json", ".yaml", ".yml",
})
_NON_CODE_NAMES = frozenset({"license", "licence", "readme", "changelog", "authors", "notice"})

_VERIFY_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("test", re.compile(r"\b(?:pytest|py\.test|unittest|vitest|jest|mocha|cargo\s+test|go\s+test|npm\s+test|pnpm\s+test)\b", re.I)),
    ("typecheck", re.compile(r"\b(?:pyrefly|pyright|mypy|tsc)\b", re.I)),
    ("lint", re.compile(r"\b(?:ruff\s+check|flake8|eslint|pylint)\b", re.I)),
    ("compile", re.compile(r"\b(?:py_compile|compileall)\b", re.I)),
)


def is_code_path(raw_path: str) -> bool:
    """Return True if *raw_path* points to verifiable source/config code rather than docs."""
    p = Path(str(raw_path))
    sfx = p.suffix.lower()
    if sfx in _NON_CODE_EXTS:
        return False
    if not sfx and p.name.lower() in _NON_CODE_NAMES:
        return False
    return True


def _split_top_level_segments(command: str) -> List[Tuple[str, Optional[str]]]:
    """Split shell command strings cleanly into `(segment_text, trailing_operator)`."""
    segments: List[Tuple[str, Optional[str]]] = []
    start = 0
    quote: Optional[str] = None
    i = 0
    n = len(command)
    while i < n:
        ch = command[i]
        if quote:
            if ch == "\\" and quote != "'" and i + 1 < n:
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            i += 1
            continue
        op: Optional[str] = None
        if command.startswith(("&&", "||"), i):
            op = command[i : i + 2]
        elif ch in (";", "|", "\n"):
            op = ";" if ch == "\n" else ch
        elif ch == "&" and not (i > 0 and command[i - 1] in "<>"):
            op = ch
        if op is not None:
            seg = command[start:i].strip()
            if seg:
                segments.append((seg, op))
            i += len(op)
            start = i
            continue
        i += 1
    tail = command[start:].strip()
    if tail:
        segments.append((tail, None))
    return segments


def _classify_command(command: str, exit_code: int) -> Optional[str]:
    """Return verification kind (`test`/`typecheck`/`lint`/`compile`) only when exit status proves it passed."""
    segs = _split_top_level_segments(command or "")
    if not segs:
        return None
    # Reject backgrounded commands (`&`) or masked failures (`|| true` / piped `| head`)
    if any(op in ("&", "|", "||") for _, op in segs[:-1]) or segs[-1][1] == "&":
        return None
    if int(exit_code) != 0:
        return None
    for seg_text, _ in segs:
        for kind, rx in _VERIFY_PATTERNS:
            if rx.search(seg_text):
                return kind
    return None


@dataclass
class TaskProofState:
    dirty_code_paths: Dict[str, float] = field(default_factory=dict)
    last_edit_ts: float = 0.0
    last_pass_ts: float = 0.0
    last_pass_kind: str = ""
    last_pass_command: str = ""
    last_fail_ts: float = 0.0
    last_fail_command: str = ""
    stop_nudges_sent: int = 0


class EditVerificationLedger:
    """Thread-safe proof ledger keyed by `(task_id, workspace_root)`."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._states: Dict[Tuple[str, str], TaskProofState] = {}

    @staticmethod
    def _key(task_id: str, workspace_root: Optional[Path | str]) -> Tuple[str, str]:
        root_str = os.path.normcase(str(Path(workspace_root).resolve())) if workspace_root else ""
        return (str(task_id or "default"), root_str)

    def reset_task(self, task_id: str, workspace_root: Optional[Path | str] = None) -> None:
        key = self._key(task_id, workspace_root)
        with self._lock:
            self._states.pop(key, None)

    def record_code_edit(self, task_id: str, file_path: str, workspace_root: Optional[Path | str] = None) -> None:
        if not is_code_path(file_path):
            return
        now = time.time()
        norm_p = os.path.normcase(str(Path(file_path)))
        key = self._key(task_id, workspace_root)
        with self._lock:
            st = self._states.setdefault(key, TaskProofState())
            st.dirty_code_paths[norm_p] = now
            st.last_edit_ts = now
            st.stop_nudges_sent = 0

    def observe_command_run(
        self,
        task_id: str,
        command: str,
        *,
        exit_code: int,
        workspace_root: Optional[Path | str] = None,
    ) -> Optional[str]:
        """Inspect executed verification commands and clear stale dirty state on proven pass."""
        if not command:
            return None
        now = time.time()
        kind = _classify_command(command, exit_code)
        key = self._key(task_id, workspace_root)
        with self._lock:
            st = self._states.setdefault(key, TaskProofState())
            if kind is not None:
                st.last_pass_ts = now
                st.last_pass_kind = kind
                st.last_pass_command = command.strip()[:180]
                return kind
            if int(exit_code) != 0 and any(rx.search(command) for _, rx in _VERIFY_PATTERNS):
                st.last_fail_ts = now
                st.last_fail_command = command.strip()[:180]
        return None

    def check_completion(
        self,
        task_id: str,
        workspace_root: Optional[Path | str] = None,
        *,
        max_nudges: int = 2,
    ) -> Tuple[bool, Optional[str]]:
        """
        Return `(ready_to_finish, advisory_nudge)`.
        Blocks `[GOAL_ACHIEVED]` up to `max_nudges` times if code files changed with zero passing
        verification run AFTER `last_edit_ts`.
        """
        key = self._key(task_id, workspace_root)
        with self._lock:
            st = self._states.get(key)
            if st is None or not st.dirty_code_paths:
                return True, None
            if st.last_pass_ts >= st.last_edit_ts and st.last_pass_ts > 0.0:
                return True, None
            if st.stop_nudges_sent >= max_nudges:
                return True, None
            st.stop_nudges_sent += 1
            paths_preview = ", ".join(Path(p).name for p in list(st.dirty_code_paths.keys())[:5])
            fail_hint = (
                f" Last verification failed (`{st.last_fail_command}`)."
                if st.last_fail_ts >= st.last_edit_ts and st.last_fail_command
                else ""
            )
            nudge = (
                f"[VERIFICATION STOP-GATE] You modified code files ({paths_preview}) without a passing "
                f"test, typecheck, lint, or compile check after your last edit.{fail_hint} "
                "Run a targeted verification command via `bash__run_script` (or `ayu_exec_code`) before emitting `[GOAL_ACHIEVED]`."
            )
            return False, nudge


_LEDGER: Optional[EditVerificationLedger] = None
_LEDGER_LOCK = threading.Lock()


def get_verification_ledger() -> EditVerificationLedger:
    global _LEDGER
    with _LEDGER_LOCK:
        if _LEDGER is None:
            _LEDGER = EditVerificationLedger()
        return _LEDGER


def check_completion_readiness(
    task_id: str,
    workspace_root: Optional[Path | str] = None,
    *,
    enabled: bool = True,
    max_nudges: int = 2,
) -> Tuple[bool, Optional[str]]:
    if not enabled:
        return True, None
    return get_verification_ledger().check_completion(
        task_id, workspace_root, max_nudges=max_nudges
    )


__all__ = [
    "EditVerificationLedger",
    "TaskProofState",
    "check_completion_readiness",
    "get_verification_ledger",
    "is_code_path",
]

