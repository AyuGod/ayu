"""Diagnostics, pre/post-edit type deltas, security scanning, and verification proof gates."""

from pathlib import Path
from typing import List, Optional, Tuple

from helpers.agent.tools.diagnostics.ast_delta_probe import (
    DiagnosticFinding,
    PrePostDiagnosticTracker,
    get_diagnostic_tracker,
)
from helpers.agent.tools.diagnostics.verification_ledger import (
    EditVerificationLedger,
    check_completion_readiness,
    get_verification_ledger,
)
from helpers.agent.tools.diagnostics.security_scanner import (
    CodeRiskScanner,
    inspect_written_content,
)


def finalize_edited_file_feedback(
    task_id: str,
    target_path: Path | str,
    *,
    workspace_root: Optional[Path | str] = None,
    diag_tracker: Optional[PrePostDiagnosticTracker] = None,
) -> Tuple[bool, List[str]]:
    """Collect post-write LSP/syntax deltas, inline security advisories, and proof state."""
    p = Path(target_path)
    notices: List[str] = []
    blocked = False

    tracker = diag_tracker or get_diagnostic_tracker()
    try:
        delta_msg = tracker.format_delta_notice(str(p))
        if delta_msg:
            notices.append(delta_msg)
    except Exception:
        pass

    try:
        written_text = p.read_text(encoding="utf-8", errors="replace") if p.is_file() else ""
        sec_blocked, sec_msg = inspect_written_content(str(p), written_text)
        if sec_msg:
            notices.append(sec_msg)
        if sec_blocked:
            blocked = True
    except Exception:
        pass

    try:
        get_verification_ledger().record_code_edit(task_id, str(p), workspace_root=workspace_root)
    except Exception:
        pass

    return blocked, notices


__all__ = [
    "CodeRiskScanner",
    "DiagnosticFinding",
    "EditVerificationLedger",
    "PrePostDiagnosticTracker",
    "check_completion_readiness",
    "finalize_edited_file_feedback",
    "get_diagnostic_tracker",
    "get_verification_ledger",
    "inspect_written_content",
]
