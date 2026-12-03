"""Editing, multi-file V4A patching, and stale-write guard helpers for ReAct dev tools."""

from helpers.agent.tools.editing.bundle_patcher import (
    FilePatchOp,
    PatchHunk,
    PatchOpKind,
    apply_patch_bundle,
    dry_run_patch_bundle,
    parse_patch_bundle,
)
from helpers.agent.tools.editing.concurrent_file_lock import (
    WorkspaceFileGuard,
    get_file_guard,
    run_guarded_write,
)
from helpers.agent.tools.editing.smart_replacer import (
    IDENTICAL_EDIT_ERROR,
    find_closest_sections,
    format_no_match_hint,
    is_edit_already_applied,
    surgical_replace,
)

__all__ = [
    "FilePatchOp",
    "IDENTICAL_EDIT_ERROR",
    "PatchHunk",
    "PatchOpKind",
    "WorkspaceFileGuard",
    "apply_patch_bundle",
    "dry_run_patch_bundle",
    "find_closest_sections",
    "format_no_match_hint",
    "get_file_guard",
    "is_edit_already_applied",
    "parse_patch_bundle",
    "run_guarded_write",
    "surgical_replace",
]

