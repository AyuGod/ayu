"""
A.Y.U. Pre/Post-Edit Code Delta Diagnostic Tracker (code_delta_checker.py).

Captures a pre-write diagnostic baseline before an edit and reports ONLY
newly introduced errors/warnings immediately after the write completes:
1. Instant AST syntax check (`ast.parse`) for Python edits (< 1 ms).
2. Optional single-file Pyright LSP (`pyright-langserver --stdio`) or local
   `.venv/Scripts/pyrefly.exe check <file>` diffing (timeout-bounded).
"""

from __future__ import annotations

import ast
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger("AYU.ReAct.DeltaDiagnostics")

_DIAG_TIMEOUT_S = 4.0
_PY_EXTENSIONS = frozenset({".py", ".pyi"})
_PYREFLY_LINE_RE = re.compile(r"^\s*(ERROR|WARNING)\s+(.*)$")


@dataclass(frozen=True)
class DiagnosticFinding:
    """Normalized diagnostic record independent of transient line shifts."""

    severity: str
    message: str
    line: int = 0
    source: str = "ast"

    def delta_key(self) -> tuple[str, str]:
        return (self.severity.upper(), self.message.strip())

    def format_line(self) -> str:
        loc = f"L{self.line} " if self.line > 0 else ""
        return f"  - [{self.severity.upper()} {self.source}] {loc}{self.message}"


class PrePostDiagnosticTracker:
    """Maintains pre-edit baselines per file path and computes post-edit deltas."""

    def __init__(self, *, enable_typechecker: bool | None = None) -> None:
        self._lock = threading.Lock()
        self._baselines: dict[str, set[tuple[str, str]]] = {}
        if enable_typechecker is None:
            flag = os.environ.get("AYU_ENABLE_EDIT_TYPECHECK", "1").strip().lower()
            self.enable_typechecker = flag not in ("0", "false", "no", "off")
        else:
            self.enable_typechecker = enable_typechecker
        self._checker_cmd: list[str] | None = self._discover_checker()

    @staticmethod
    def _discover_checker() -> list[str] | None:
        # Prefer repo-local pyrefly inside .venv; fallback to global pyright CLI
        pyrefly_venv = Path(sys.executable).parent / ("pyrefly.exe" if sys.platform == "win32" else "pyrefly")
        if pyrefly_venv.is_file():
            return [str(pyrefly_venv), "check"]
        for cand in ("pyright", "pyrefly"):
            exe = shutil.which(cand)
            if exe:
                return [exe] if cand == "pyright" else [exe, "check"]
        return None

    def _run_checks(self, file_path: Path, content: str | None = None) -> list[DiagnosticFinding]:
        if file_path.suffix.lower() not in _PY_EXTENSIONS:
            return []

        src_text = content
        if src_text is None:
            if not file_path.is_file():
                return []
            try:
                src_text = file_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                return []

        findings: list[DiagnosticFinding] = []
        try:
            ast.parse(src_text, filename=str(file_path))
        except SyntaxError as exc:
            findings.append(
                DiagnosticFinding(
                    severity="ERROR",
                    message=f"SyntaxError: {exc.msg}",
                    line=int(exc.lineno or 0),
                    source="python-ast",
                )
            )
            return findings

        if self.enable_typechecker and self._checker_cmd and content is None and file_path.is_file():
            try:
                res = subprocess.run(
                    [*self._checker_cmd, str(file_path)],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=_DIAG_TIMEOUT_S,
                )
                if res.returncode != 0:
                    combined = f"{res.stdout}\n{res.stderr}"
                    last_line_no = 0
                    loc_rx = re.compile(r":(\d+):\d+")
                    for raw_line in combined.splitlines():
                        loc_m = loc_rx.search(raw_line)
                        if loc_m:
                            try:
                                last_line_no = int(loc_m.group(1))
                            except ValueError:
                                pass
                        m = _PYREFLY_LINE_RE.match(raw_line)
                        if m:
                            findings.append(
                                DiagnosticFinding(
                                    severity=m.group(1).upper(),
                                    message=m.group(2).strip()[:220],
                                    line=last_line_no,
                                    source=Path(self._checker_cmd[0]).stem,
                                )
                            )
                        elif " - error: " in raw_line.lower():
                            findings.append(
                                DiagnosticFinding(
                                    severity="ERROR",
                                    message=raw_line.strip()[:220],
                                    line=last_line_no,
                                    source=Path(self._checker_cmd[0]).stem,
                                )
                            )
            except Exception as exc:
                logger.debug("[DeltaDiag] External typecheck skipped for %s: %s", file_path.name, exc)

        return findings[:15]

    def capture_baseline(self, file_path: str) -> None:
        """Record pre-edit diagnostics so unchanged repo issues are filtered out."""
        p = Path(file_path)
        norm_key = os.path.normcase(str(p.resolve())) if p.exists() else os.path.normcase(str(p))
        existing = self._run_checks(p) if p.is_file() else []
        with self._lock:
            self._baselines[norm_key] = {d.delta_key() for d in existing}

    def compute_new_diagnostics(self, file_path: str, *, content: str | None = None) -> list[DiagnosticFinding]:
        """Return ONLY newly introduced diagnostics after writing `file_path`."""
        p = Path(file_path)
        norm_key = os.path.normcase(str(p.resolve())) if p.exists() else os.path.normcase(str(p))
        with self._lock:
            baseline = self._baselines.pop(norm_key, set())
        current = self._run_checks(p, content=content)
        return [d for d in current if d.delta_key() not in baseline]

    def format_delta_notice(self, file_path: str, *, content: str | None = None) -> str:
        """Return formatted `[CODE DIAGNOSTICS]` block or empty string when clean."""
        new_diags = self.compute_new_diagnostics(file_path, content=content)
        if not new_diags:
            return ""
        lines = [f"[CODE DIAGNOSTICS DELTA for {Path(file_path).name}]"]
        for d in new_diags[:8]:
            lines.append(d.format_line())
        if len(new_diags) > 8:
            lines.append(f"  - ... and {len(new_diags) - 8} more diagnostics")
        return "\n".join(lines)


_TRACKER: PrePostDiagnosticTracker | None = None
_TRACKER_LOCK = threading.Lock()


def get_diagnostic_tracker() -> PrePostDiagnosticTracker:
    global _TRACKER
    with _TRACKER_LOCK:
        if _TRACKER is None:
            _TRACKER = PrePostDiagnosticTracker()
        return _TRACKER


__all__ = [
    "DiagnosticFinding",
    "PrePostDiagnosticTracker",
    "get_diagnostic_tracker",
]

