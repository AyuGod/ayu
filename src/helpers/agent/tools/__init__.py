"""
Categorized Dev Agent Tool Suite (`helpers.agent.tools`).

Organized into cohesive subpackages:
- ``editing``     : Surgical 9-strategy editing, V4A atomic patching, and stale-write guards
- ``execution``   : Persistent stateful Python kernel (``ayu_exec_code``) & ``ayu_tools`` RPC stubs
- ``checkpoints`` : Isolated shadow bare-git snapshots & user-preserving rollback
- ``workspace_ops``: Workspace file read/write/edit, grep search, web search, and ``clarify``
"""

from helpers.agent.tools.checkpoints import (
    DEFAULT_CHECKPOINT_EXCLUDES,
    WorkspaceCheckpointStore,
    execute_workspace_checkpoint,
    get_checkpoint_store,
)
from helpers.agent.tools.editing import (
    PatchHunk,
    PatchOpKind,
    FilePatchOp,
    WorkspaceFileGuard,
    apply_patch_bundle,
    dry_run_patch_bundle,
    format_no_match_hint,
    get_file_guard,
    parse_patch_bundle,
    run_guarded_write,
    surgical_replace,
)
from helpers.agent.tools.execution import (
    PythonKernelPool,
    SessionPythonKernel,
    execute_in_ayu_kernel,
    generate_ayu_tools_module,
    map_sandbox_failure_hint,
)
from helpers.agent.tools.file_workspace import (
    execute_clarify,
    execute_edit_file,
    execute_read_file,
    execute_search_files,
    execute_search_web,
    execute_write_file,
)

__all__ = [
    "DEFAULT_CHECKPOINT_EXCLUDES",
    "FilePatchOp",
    "PatchHunk",
    "PatchOpKind",
    "PythonKernelPool",
    "SessionPythonKernel",
    "WorkspaceCheckpointStore",
    "WorkspaceFileGuard",
    "apply_patch_bundle",
    "dry_run_patch_bundle",
    "execute_clarify",
    "execute_edit_file",
    "execute_in_ayu_kernel",
    "execute_read_file",
    "execute_search_files",
    "execute_search_web",
    "execute_workspace_checkpoint",
    "execute_write_file",
    "format_no_match_hint",
    "generate_ayu_tools_module",
    "get_checkpoint_store",
    "get_file_guard",
    "map_sandbox_failure_hint",
    "parse_patch_bundle",
    "run_guarded_write",
    "surgical_replace",
]

