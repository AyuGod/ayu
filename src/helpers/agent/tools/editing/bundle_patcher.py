"""
V4A Multi-File Atomic Patch Parser & Applier (patch_applier.py).

Supports ``*** Begin Patch`` / ``*** End Patch`` bundles containing:
- ``*** Update File: <path>`` with ``@@ <hint> @@`` hunks
- ``*** Add File: <path>``
- ``*** Delete File: <path>``
- ``*** Move File: <src> -> <dst>``

Phase 1 validates every operation in-memory using sequential simulation and
``fuzzy_editor.surgical_replace()`` before any file on disk is touched.
Phase 2 writes files under ``WorkspaceFileGuard`` + ``WorkspaceCheckpointStore``
with automatic pre-write backup rollback if an I/O error interrupts multi-file writes.
"""

from __future__ import annotations

import difflib
import os
import re
import shutil
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from helpers.agent.tools.editing.smart_replacer import (
    format_no_match_hint,
    is_edit_already_applied,
    surgical_replace,
)


class PatchOpKind(Enum):
    ADD = "add"
    UPDATE = "update"
    DELETE = "delete"
    MOVE = "move"


@dataclass
class PatchHunk:
    context_hint: Optional[str] = None
    lines: List[Tuple[str, str]] = field(default_factory=list)  # (prefix ' '|'-'|'+', content)


@dataclass
class FilePatchOp:
    kind: PatchOpKind
    file_path: str
    new_path: Optional[str] = None
    hunks: List[PatchHunk] = field(default_factory=list)


_BEGIN_RX = re.compile(r"^\*\*\*\s*Begin\s+Patch\s*$")
_END_RX = re.compile(r"^\*\*\*\s*End\s+Patch\s*$")
_OP_PATTERNS: List[Tuple[PatchOpKind, re.Pattern[str]]] = [
    (PatchOpKind.UPDATE, re.compile(r"^\*\*\*\s*Update\s+File:\s*(.+)$")),
    (PatchOpKind.ADD, re.compile(r"^\*\*\*\s*Add\s+File:\s*(.+)$")),
    (PatchOpKind.DELETE, re.compile(r"^\*\*\*\s*Delete\s+File:\s*(.+)$")),
    (PatchOpKind.MOVE, re.compile(r"^\*\*\*\s*Move\s+File:\s*(.+?)\s*->\s*(.+)$")),
]
_HINT_RX = re.compile(r"^@@\s*(.+?)\s*@@")


def parse_patch_bundle(patch_text: str) -> Tuple[List[FilePatchOp], Optional[str]]:
    """Parse a V4A patch string into ``(operations, error_or_none)``."""
    lines = [ln[:-1] if ln.endswith("\r") else ln for ln in (patch_text or "").split("\n")]
    start_idx = -1
    end_idx = len(lines)
    for idx, ln in enumerate(lines):
        if _BEGIN_RX.match(ln):
            start_idx = idx
        elif _END_RX.match(ln):
            end_idx = idx
            break

    ops: List[FilePatchOp] = []
    curr_op: Optional[FilePatchOp] = None
    curr_hunk: Optional[PatchHunk] = None

    def _flush_hunk() -> None:
        if curr_op is not None and curr_hunk is not None and curr_hunk.lines:
            curr_op.hunks.append(curr_hunk)

    def _flush_op() -> None:
        if curr_op is not None:
            _flush_hunk()
            ops.append(curr_op)

    for ln in lines[start_idx + 1 : end_idx]:
        matched = next(((k, m) for k, rx in _OP_PATTERNS if (m := rx.match(ln))), None)
        if matched:
            kind, m = matched
            _flush_op()
            curr_op = FilePatchOp(
                kind=kind,
                file_path=m.group(1).strip(),
                new_path=m.group(2).strip() if kind is PatchOpKind.MOVE else None,
            )
            curr_hunk = PatchHunk() if kind is PatchOpKind.ADD else None
            if kind in (PatchOpKind.DELETE, PatchOpKind.MOVE):
                ops.append(curr_op)
                curr_op = None
        elif ln.startswith("@@"):
            if curr_op is not None:
                _flush_hunk()
                hm = _HINT_RX.match(ln)
                curr_hunk = PatchHunk(context_hint=hm.group(1) if hm else None)
        elif curr_op is not None and ln:
            if curr_hunk is None:
                curr_hunk = PatchHunk()
            if ln[0] in ("+", "-", " "):
                curr_hunk.lines.append((ln[0], ln[1:]))
            elif ln[0] != "\\":
                curr_hunk.lines.append((" ", ln))

    _flush_op()

    errors: List[str] = []
    for op in ops:
        if not op.file_path:
            errors.append("Operation has empty file path.")
        if op.kind is PatchOpKind.UPDATE and not op.hunks:
            errors.append(f"UPDATE {op.file_path!r}: no hunks provided.")
        if op.kind is PatchOpKind.MOVE and not op.new_path:
            errors.append(f"MOVE {op.file_path!r}: missing destination path.")
    if errors:
        return [], "Patch parse error: " + "; ".join(errors)
    return ops, None


def _split_hunk(hunk: PatchHunk) -> Tuple[List[str], List[str]]:
    search = [txt for pfx, txt in hunk.lines if pfx != "+"]
    replace = [txt for pfx, txt in hunk.lines if pfx != "-"]
    return search, replace


def _resolve_target(rel_or_abs: str, workspace_root: Path) -> Path:
    p = Path(rel_or_abs)
    return p.resolve() if p.is_absolute() else (workspace_root / p).resolve()


def _hint_occurrences(text: str, hint: str) -> int:
    return sum(1 for i in range(len(text) + 1) if text.startswith(hint, i))


def _insert_addition_only(content: str, hunk: PatchHunk, insertion: str) -> Tuple[Optional[str], Optional[str]]:
    if hunk.context_hint:
        hits = _hint_occurrences(content, hunk.context_hint)
        if hits > 1:
            return None, f"Addition-only hunk context hint '{hunk.context_hint}' is ambiguous ({hits} matches)."
        if hits == 1:
            eol = content.find("\n", content.find(hunk.context_hint))
            if eol == -1:
                return content + "\n" + insertion, None
            return content[: eol + 1] + insertion + "\n" + content[eol + 1 :], None
    return content.rstrip("\n") + "\n" + insertion + "\n", None


def _apply_hunk_list(
    content: str,
    hunks: List[PatchHunk],
    *,
    file_label: str,
) -> Tuple[Optional[str], Optional[str]]:
    simulated = content
    for idx, hunk in enumerate(hunks, start=1):
        search_lines, replace_lines = _split_hunk(hunk)
        if search_lines and search_lines == replace_lines:
            continue
        if not search_lines:
            if hunk.context_hint:
                hits = _hint_occurrences(simulated, hunk.context_hint)
                if hits == 0:
                    return None, f"{file_label}: hunk {idx} hint '{hunk.context_hint}' not found."
            simulated, add_err = _insert_addition_only(simulated, hunk, "\n".join(replace_lines))
            if add_err or simulated is None:
                return None, f"{file_label}: hunk {idx}: {add_err}"
            continue

        pattern = "\n".join(search_lines)
        replacement = "\n".join(replace_lines)
        updated, count, _strat, match_err = surgical_replace(simulated, pattern, replacement, replace_all=False)
        if count > 0:
            simulated = updated
            continue

        if hunk.context_hint and hunk.context_hint in simulated:
            pos = simulated.find(hunk.context_hint)
            w_start, w_end = max(0, pos - 500), min(len(simulated), pos + 2000)
            w_updated, w_cnt, _, w_err = surgical_replace(
                simulated[w_start:w_end], pattern, replacement, replace_all=False
            )
            if w_cnt > 0:
                simulated = simulated[:w_start] + w_updated + simulated[w_end:]
                continue
            match_err = w_err or match_err

        if is_edit_already_applied(simulated, pattern, replacement):
            continue

        hint = format_no_match_hint(match_err, 0, pattern, simulated)
        label = f"'{hunk.context_hint}'" if hunk.context_hint else "(no hint)"
        return None, f"{file_label}: hunk {idx} {label} failed — {match_err}{hint}"

    return simulated, None


def dry_run_patch_bundle(
    ops: List[FilePatchOp],
    workspace_root: Path,
) -> Tuple[List[str], Dict[str, Optional[str]]]:
    """Validate every operation atomically in memory before touching disk.

    Returns ``(errors, staged_final_texts)`` where ``staged_final_texts[abs_path]`` is the
    resulting file string (or ``None`` if deleted).
    """
    errors: List[str] = []
    overlay: Dict[str, str] = {}
    removed: Set[str] = set()
    real_changes = 0

    def _read_overlay(raw_path: str) -> Tuple[Optional[str], Optional[str]]:
        abs_p = str(_resolve_target(raw_path, workspace_root))
        if abs_p in overlay:
            return overlay[abs_p], None
        if abs_p in removed:
            return None, "file deleted by earlier op in patch"
        p = Path(abs_p)
        if not p.is_file():
            return None, f"file not found ({raw_path})"
        try:
            return p.read_bytes().decode("utf-8", errors="replace"), None
        except OSError as exc:
            return None, str(exc)

    for op in ops:
        abs_src = str(_resolve_target(op.file_path, workspace_root))
        if op.kind is PatchOpKind.ADD:
            real_changes += 1
            add_lines = [txt for hunk in op.hunks for pfx, txt in hunk.lines if pfx == "+"]
            overlay[abs_src] = "\n".join(add_lines)
            removed.discard(abs_src)
        elif op.kind is PatchOpKind.UPDATE:
            real_changes += 1
            text, read_err = _read_overlay(op.file_path)
            if read_err or text is None:
                errors.append(f"{op.file_path}: {read_err}")
                continue
            updated, err = _apply_hunk_list(text, op.hunks, file_label=op.file_path)
            if err or updated is None:
                errors.append(err or f"{op.file_path}: update failed")
                continue
            overlay[abs_src] = updated
        elif op.kind is PatchOpKind.DELETE:
            real_changes += 1
            _, read_err = _read_overlay(op.file_path)
            if read_err:
                errors.append(f"{op.file_path}: {read_err}")
                continue
            removed.add(abs_src)
            overlay.pop(abs_src, None)
        elif op.kind is PatchOpKind.MOVE:
            real_changes += 1
            if not op.new_path:
                errors.append(f"{op.file_path}: MOVE missing destination.")
                continue
            abs_dst = str(_resolve_target(op.new_path, workspace_root))
            src_text, src_err = _read_overlay(op.file_path)
            if src_err or src_text is None:
                errors.append(f"{op.file_path}: {src_err}")
                continue
            if _resolve_target(op.new_path, workspace_root).exists() and abs_dst not in removed:
                errors.append(f"{op.new_path}: destination already exists.")
                continue
            overlay[abs_dst] = src_text
            removed.add(abs_src)
            overlay.pop(abs_src, None)

    if not errors and real_changes == 0:
        errors.append("Patch contains no file mutations.")

    staged: Dict[str, Optional[str]] = {p: txt for p, txt in overlay.items()}
    for p in removed:
        staged[p] = None
    return errors, staged


def apply_patch_bundle(
    patch_text: str,
    *,
    workspace_root: Path,
    task_id: str = "default",
    checkpoint_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Validate and apply a multi-file V4A patch safely with checkpoint + rollback."""
    ops, parse_err = parse_patch_bundle(patch_text)
    if parse_err:
        return {"success": False, "error": parse_err, "output": f"Error: {parse_err}"}
    if not ops:
        return {"success": False, "error": "Empty patch.", "output": "Error: Empty patch provided."}

    errors, staged = dry_run_patch_bundle(ops, workspace_root)
    if errors:
        msg = "Patch validation failed (no files modified):\n" + "\n".join(f"  • {e}" for e in errors)
        return {"success": False, "error": msg, "output": msg}

    # Check cross-agent stale reads before mutating existing files
    from helpers.agent.tools.editing.concurrent_file_lock import get_file_guard
    guard = get_file_guard()
    for abs_path in staged:
        p_obj = Path(abs_path)
        if p_obj.is_file():
            stale = guard.detect_stale_write(task_id, str(p_obj))
            if stale:
                return {"success": False, "error": stale, "output": f"[Stale Write Blocked] {stale}"}

    # Capture pre-patch workspace snapshot if enabled
    try:
        from helpers.agent.tools.checkpoints.git_snapshot import get_checkpoint_store
        store = get_checkpoint_store()
        store.ensure_checkpoint(str(checkpoint_dir or workspace_root), reason="pre-patch_files")
    except Exception:
        store = None

    # Save in-memory backups + pre-patch diagnostic baselines
    backups: Dict[str, Optional[bytes]] = {}
    diag_tracker = None
    try:
        from helpers.agent.tools.diagnostics.ast_delta_probe import get_diagnostic_tracker
        diag_tracker = get_diagnostic_tracker()
    except Exception:
        diag_tracker = None

    for abs_path in staged:
        p = Path(abs_path)
        backups[abs_path] = p.read_bytes() if p.is_file() else None
        if diag_tracker is not None:
            try:
                diag_tracker.capture_baseline(abs_path)
            except Exception:
                pass

    diffs: List[str] = []
    modified: List[str] = []
    created: List[str] = []
    deleted: List[str] = []

    try:
        for abs_path, new_text in staged.items():
            p = Path(abs_path)
            with guard.lock_path(str(p)):
                raw_bak = backups[abs_path]
                old_str = raw_bak.decode("utf-8", errors="replace") if raw_bak is not None else ""
                if new_text is None:
                    if p.is_file():
                        p.unlink()
                    deleted.append(str(p))
                    diffs.append(
                        "".join(difflib.unified_diff(old_str.splitlines(keepends=True), [], fromfile=f"a/{p.name}", tofile="/dev/null"))
                        or f"# Deleted: {p}"
                    )
                else:
                    existed = raw_bak is not None
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_bytes(new_text.encode("utf-8"))
                    guard.record_file_write(task_id, str(p))
                    if store is not None:
                        store.record_agent_write(str(p), working_dir=str(checkpoint_dir or workspace_root))
                    if existed:
                        modified.append(str(p))
                    else:
                        created.append(str(p))
                    diffs.append(
                        "".join(
                            difflib.unified_diff(
                                old_str.splitlines(keepends=True),
                                new_text.splitlines(keepends=True),
                                fromfile=f"a/{p.name}" if existed else "/dev/null",
                                tofile=f"b/{p.name}",
                            )
                        )
                    )
    except Exception as exc:
        # Roll back partial disk writes cleanly
        for abs_path, orig_bytes in backups.items():
            p = Path(abs_path)
            try:
                if orig_bytes is None:
                    if p.is_file():
                        p.unlink()
                else:
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_bytes(orig_bytes)
            except OSError:
                pass
        return {
            "success": False,
            "error": f"Patch apply failed and rolled back cleanly: {exc}",
            "output": f"Error: Patch failed during write and was rolled back: {exc}",
        }

    summary = f"Patch applied: {len(modified)} modified, {len(created)} created, {len(deleted)} deleted."
    post_notices: List[str] = []
    try:
        from helpers.agent.tools.diagnostics import finalize_edited_file_feedback
        for changed_p in modified + created:
            _, file_notices = finalize_edited_file_feedback(
                task_id,
                changed_p,
                workspace_root=workspace_root,
                diag_tracker=diag_tracker,
            )
            post_notices.extend(file_notices)
    except Exception:
        pass

    full_out = summary if not post_notices else f"{summary}\n\n" + "\n\n".join(post_notices)
    return {
        "success": True,
        "files_modified": modified,
        "files_created": created,
        "files_deleted": deleted,
        "diff": "\n".join(d for d in diffs if d),
        "output": full_out,
    }


__all__ = [
    "PatchOpKind",
    "PatchHunk",
    "FilePatchOp",
    "parse_patch_bundle",
    "dry_run_patch_bundle",
    "apply_patch_bundle",
]

