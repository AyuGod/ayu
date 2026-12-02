#!/usr/bin/env python3
"""
A.Y.U. Windows Safety & Subprocess Stdin Static Auditor (audit_win32_safety.py).

Catches cross-platform pitfalls that hang or corrupt state silently on Windows:
1. Text-mode `open()` or `os.fdopen()` missing explicit `encoding=`.
2. Hazardous POSIX-only calls (`os.kill(pid, 0)`, unguarded `os.setsid`, `os.killpg`,
   `os.fork`, `os.getuid`/`geteuid`/`getgid`, bare `signal.SIGKILL`/`SIGPIPE`/`SIGHUP`).
3. Subprocess launches (`subprocess.run`/`Popen`/`call`/`check_output`/`check_call`,
   `os.system`) missing an explicit `stdin=` keyword inside daemon/registry/ReAct/MGC dirs.
"""

from __future__ import annotations

import ast
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional, Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_AUDIT_DIRS: tuple[str, ...] = (
    "src/core",
    "src/tools/registry",
    "src/helpers/ReAct",
    "src/mgc",
    "src/routers",
    "src/providers",
)

_SKIP_DIR_NAMES = frozenset({".git", ".venv", "venv", "__pycache__", "node_modules", ".pytest_cache", "packages"})
_SUPPRESS_WIN_RE = re.compile(r"#\s*win32-safe\s*:\s*ok\b", re.IGNORECASE)
_SUPPRESS_STDIN_RE = re.compile(r"#\s*noqa\s*:\s*subprocess-stdin\b", re.IGNORECASE)

_HAZARD_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("os_kill_zero", re.compile(r"\bos\.kill\s*\([^,]+,\s*0\s*\)")),
    ("bare_os_setsid", re.compile(r"(?<!hasattr\()\bos\.setsid\b")),
    ("bare_os_killpg", re.compile(r"\bos\.killpg\b")),
    ("bare_os_fork", re.compile(r"(?<!hasattr\()\bos\.fork\s*\(")),
    ("bare_posix_uid", re.compile(r"\bos\.(?:getuid|geteuid|getgid|getegid)\b")),
    ("bare_posix_signal", re.compile(r"\bsignal\.(?:SIGKILL|SIGPIPE|SIGHUP|SIGUSR1|SIGUSR2|SIGALRM)\b")),
)


@dataclass(frozen=True)
class AuditFinding:
    file_path: str
    line: int
    kind: str
    detail: str


def _iter_python_files(root: Path, dirs: Sequence[str]) -> Iterable[Path]:
    for rel in dirs:
        base = root / rel
        if not base.exists():
            continue
        if base.is_file() and base.suffix == ".py":
            yield base
            continue
        for p in sorted(base.rglob("*.py")):
            if any(part in _SKIP_DIR_NAMES for part in p.parts):
                continue
            yield p


def _const_str(node: Optional[ast.AST]) -> Optional[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _scan_ast_calls(py_file: Path, source: str, rel_str: str, lines: List[str]) -> List[AuditFinding]:
    findings: List[AuditFinding] = []
    try:
        tree = ast.parse(source, filename=rel_str)
    except SyntaxError:
        return findings

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        line_no = int(getattr(node, "lineno", 1))
        src_line = lines[line_no - 1] if 0 < line_no <= len(lines) else ""
        kw_names = {kw.arg for kw in node.keywords if kw.arg is not None}
        has_star_kwargs = any(kw.arg is None for kw in node.keywords)

        fn_name = ""
        mod_name = ""
        if isinstance(node.func, ast.Name):
            fn_name = node.func.id
        elif isinstance(node.func, ast.Attribute):
            fn_name = node.func.attr
            if isinstance(node.func.value, ast.Name):
                mod_name = node.func.value.id

        # 1. open() / os.fdopen() missing encoding= on text mode
        if ((mod_name == "" and fn_name == "open") or (mod_name == "os" and fn_name == "fdopen")):
            if _SUPPRESS_WIN_RE.search(src_line) or "encoding" in kw_names or has_star_kwargs:
                continue
            mode = _const_str(node.args[1]) if len(node.args) >= 2 else _const_str(
                next((kw.value for kw in node.keywords if kw.arg == "mode"), None)
            )
            if mode is not None and "b" in mode:
                continue
            findings.append(
                AuditFinding(rel_str, line_no, "missing_open_encoding", "Text open()/fdopen() missing explicit encoding='utf-8'")
            )

        # 2. subprocess.* / os.system() missing explicit stdin=
        is_subproc = mod_name == "subprocess" and fn_name in ("run", "Popen", "call", "check_output", "check_call")
        is_os_sys = mod_name == "os" and fn_name == "system"
        if is_subproc or is_os_sys:
            if _SUPPRESS_STDIN_RE.search(src_line):
                continue
            if is_subproc and ("stdin" in kw_names or "input" in kw_names or has_star_kwargs):
                continue
            findings.append(
                AuditFinding(
                    rel_str,
                    line_no,
                    "missing_subprocess_stdin",
                    f"{mod_name}.{fn_name}() missing explicit stdin= (e.g. stdin=subprocess.DEVNULL)",
                )
            )

    return findings


def audit_repository(
    repo_root: Path = REPO_ROOT,
    dirs: Sequence[str] = DEFAULT_AUDIT_DIRS,
) -> List[AuditFinding]:
    """Scan specified directories under `repo_root` and return all unsuppressed Win32/stdin issues."""
    findings: List[AuditFinding] = []
    for py_file in _iter_python_files(repo_root, dirs):
        rel_str = str(py_file.relative_to(repo_root)).replace("\\", "/")
        try:
            source = py_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        lines = source.splitlines()

        findings.extend(_scan_ast_calls(py_file, source, rel_str, lines))

        for idx, line in enumerate(lines, 1):
            stripped = line.lstrip()
            if not stripped or stripped.startswith("#") or _SUPPRESS_WIN_RE.search(line):
                continue
            if 'sys.platform' in line or 'platform.system()' in line or 'getattr(' in line:
                continue
            for kind, rx in _HAZARD_PATTERNS:
                if rx.search(line):
                    findings.append(AuditFinding(rel_str, idx, kind, line.strip()[:120]))

    return findings


def main(argv: Optional[Sequence[str]] = None) -> int:
    dirs = tuple(argv) if argv else DEFAULT_AUDIT_DIRS
    issues = audit_repository(REPO_ROOT, dirs)
    if not issues:
        print(f"[audit_win32_safety] OK: 0 issues across {', '.join(dirs)}")
        return 0
    for it in issues:
        print(f"{it.file_path}:{it.line} [{it.kind}] {it.detail}")
    print(f"[audit_win32_safety] FAILED: {len(issues)} issue(s) found.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

