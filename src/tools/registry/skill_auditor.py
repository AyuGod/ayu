"""
AYU Static Skill AST Security Auditor (skill_auditor.py).

Inspects generated or imported Python skill modules using Python's `ast` before
saving them to `src/packages/skills/sys/` to catch dangerous execution primitives,
shell injection (`shell=True`), or obfuscated payloads.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field


@dataclass(frozen=True)
class SkillAuditReport:
    """Result of static AST security analysis on a Python skill."""

    safe: bool
    risk_level: str  # "safe" | "warning" | "blocked"
    findings: list[str] = field(default_factory=list)


_BLOCKED_BUILTINS = frozenset({"eval", "exec", "__import__", "compile"})
_BLOCKED_ATTRS = frozenset({
    "os.system",
    "os.popen",
    "os.spawnl",
    "os.spawnv",
    "pty.spawn",
})
_WARN_ATTRS = frozenset({
    "base64.b64decode",
    "zlib.decompress",
    "marshal.loads",
    "pickle.loads",
})


def _attr_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = _attr_name(node.value)
        return f"{parent}.{node.attr}" if parent else node.attr
    return ""


class SkillAstAuditor:
    """Static AST auditor for Python skill files."""

    @staticmethod
    def audit_source(source: str) -> SkillAuditReport:
        try:
            tree = ast.parse(source)
        except SyntaxError as exc:
            return SkillAuditReport(safe=False, risk_level="blocked", findings=[f"SyntaxError: {exc}"])

        blocked: list[str] = []
        warnings: list[str] = []

        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fn = _attr_name(node.func)
                if fn in _BLOCKED_BUILTINS:
                    blocked.append(f"Line {node.lineno}: forbidden builtin call `{fn}()`")
                elif fn in _BLOCKED_ATTRS:
                    blocked.append(f"Line {node.lineno}: forbidden shell/exec call `{fn}()`")
                elif fn in _WARN_ATTRS:
                    warnings.append(f"Line {node.lineno}: potentially obfuscated/unsafe call `{fn}()`")

                if fn.startswith("subprocess."):
                    for kw in node.keywords:
                        if (
                            kw.arg == "shell"
                            and isinstance(kw.value, ast.Constant)
                            and kw.value.value is True
                        ):
                            blocked.append(f"Line {node.lineno}: `{fn}(..., shell=True)` is not allowed")

        if blocked:
            return SkillAuditReport(safe=False, risk_level="blocked", findings=blocked + warnings)
        if warnings:
            return SkillAuditReport(safe=True, risk_level="warning", findings=warnings)
        return SkillAuditReport(safe=True, risk_level="safe", findings=[])

