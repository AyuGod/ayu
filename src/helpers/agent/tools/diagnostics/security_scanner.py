"""
A.Y.U. Inline Write Security Guidance Scanner (write_safety_auditor.py).

Original AST + regex analyzer scanning newly written or patched source files
for high-risk patterns (`eval`/`exec`, unsafe `pickle`/`yaml.load`/`torch.load`,
`subprocess(..., shell=True)`, dynamic SQL string interpolation, JS `innerHTML`/
`child_process.exec`). Warn-only by default (`AYU_SECURITY_GUIDANCE_BLOCK=1`
enforces hard rejection; `AYU_SECURITY_GUIDANCE_DISABLE=1` disables scanning).
"""

from __future__ import annotations

import ast
import os
import re
from dataclasses import dataclass
from pathlib import Path

_MAX_SCAN_BYTES = 256 * 1024
_PY_EXTS = (".py", ".pyi")
_JS_EXTS = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")
_DOC_EXTS = (".md", ".mdx", ".txt", ".rst", ".json", ".yaml", ".yml", ".log")
_TRUTHY = frozenset({"1", "true", "yes", "on"})

_UNSAFE_DESERIAL_MODULES = frozenset({"pickle", "cpickle", "dill", "cloudpickle", "marshal", "shelve"})
_SQL_METHODS = frozenset({"execute", "executemany", "executescript"})


@dataclass(frozen=True)
class SecurityFinding:
    rule_id: str
    severity: str
    advice: str
    line: int = 0

    def render(self) -> str:
        loc = f" (L{self.line})" if self.line > 0 else ""
        return f"  • [{self.rule_id}]{loc}: {self.advice}"


class CodeRiskScanner:
    """Inspects file content for hazardous patterns using AST (Python) + scoped regex."""

    _JS_RULES: tuple[tuple[str, re.Pattern[str], str], ...] = (
        (
            "js-child-exec",
            re.compile(r"\bchild_process\b[^\n]*\bexec\s*\(|\bexecSync\s*\("),
            "Prefer execFile / spawn with an argument array instead of invoking a shell command string.",
        ),
        (
            "js-dom-xss",
            re.compile(r"\.innerHTML\s*=|\bdangerouslySetInnerHTML\b"),
            "Sanitize untrusted strings or use textContent before injecting markup into DOM/React.",
        ),
    )

    _GENERIC_EXEC_RE = re.compile(r"\b(?:eval|exec)\s*\(")

    def scan_python_ast(self, content: str) -> list[SecurityFinding]:
        """Structural Python AST check avoiding false positives in comments and strings."""
        findings: list[SecurityFinding] = []
        seen: set[str] = set()
        try:
            tree = ast.parse(content)
        except SyntaxError:
            return findings

        def _add(rule: str, advice: str, node: ast.AST) -> None:
            if rule in seen:
                return
            seen.add(rule)
            findings.append(SecurityFinding(rule, "WARN", advice, int(getattr(node, "lineno", 0))))

        module_aliases: dict[str, str] = {}
        from_aliases: dict[str, tuple[str, str]] = {}
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                for alias in n.names:
                    local = alias.asname or alias.name.split(".")[0]
                    module_aliases[local] = alias.name
            elif isinstance(n, ast.ImportFrom) and n.module:
                for alias in n.names:
                    local = alias.asname or alias.name
                    from_aliases[local] = (n.module, alias.name)

        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue

            fn_name = ""
            attr_name = ""
            root_name = ""
            if isinstance(node.func, ast.Name):
                fn_name = node.func.id
                if fn_name in from_aliases:
                    root_name, attr_name = from_aliases[fn_name]
            elif isinstance(node.func, ast.Attribute):
                attr_name = node.func.attr
                if isinstance(node.func.value, ast.Name):
                    raw_root = node.func.value.id
                    root_name = module_aliases.get(raw_root, raw_root)

            if fn_name in ("eval", "exec"):
                _add(
                    f"py-dynamic-{fn_name}",
                    f"Avoid `{fn_name}()` on untrusted input; use `ast.literal_eval()` or explicit dispatch.",
                    node,
                )

            if root_name.lower() in _UNSAFE_DESERIAL_MODULES and attr_name in ("load", "loads", "Unpickler"):
                _add(
                    "py-unsafe-pickle",
                    f"`{root_name}.{attr_name}()` executes arbitrary Python objects. Prefer JSON or schema-validated data.",
                    node,
                )

            if root_name == "yaml" and attr_name in ("load", "unsafe_load"):
                has_safe = any(
                    kw.arg == "Loader" and "Safe" in ast.unparse(kw.value)
                    for kw in node.keywords
                    if hasattr(ast, "unparse")
                )
                if not has_safe:
                    _add(
                        "py-unsafe-yaml",
                        "Use `yaml.safe_load()` instead of `yaml.load()` / `unsafe_load()`.",
                        node,
                    )

            if root_name == "torch" and attr_name == "load":
                safe_weights = any(
                    kw.arg == "weights_only"
                    and isinstance(kw.value, ast.Constant)
                    and kw.value.value is True
                    for kw in node.keywords
                )
                if not safe_weights:
                    _add(
                        "py-torch-load",
                        "Pass `weights_only=True` to `torch.load()` to prevent arbitrary pickle code execution.",
                        node,
                    )

            if (
                attr_name in ("run", "Popen", "call", "check_output", "check_call")
                or (root_name == "os" and attr_name == "system")
                or fn_name == "system"
            ):
                shell_true = any(
                    kw.arg == "shell"
                    and isinstance(kw.value, ast.Constant)
                    and kw.value.value is True
                    for kw in node.keywords
                )
                if shell_true or (root_name == "os" and attr_name == "system") or fn_name == "system":
                    _add(
                        "py-shell-injection",
                        "Pass an argv list without `shell=True` (and avoid `os.system`) to prevent command injection.",
                        node,
                    )

            if attr_name in _SQL_METHODS and node.args:
                sql_arg = node.args[0]
                is_dynamic = isinstance(sql_arg, ast.JoinedStr) or (
                    isinstance(sql_arg, ast.BinOp) and isinstance(sql_arg.op, (ast.Add, ast.Mod))
                )
                if is_dynamic:
                    _add(
                        "py-sql-interpolation",
                        "Use parameterized SQL placeholders (`?` / `:name`) instead of f-string or `+`/`%` string formatting.",
                        node,
                    )

        return findings

    def scan(self, path: str, content: str) -> list[SecurityFinding]:
        if os.environ.get("AYU_SECURITY_GUIDANCE_DISABLE", "").lower() in _TRUTHY:
            return []
        if not content or len(content.encode("utf-8", errors="replace")) > _MAX_SCAN_BYTES:
            return []
        low = (path or "").lower()
        if low.endswith(_DOC_EXTS):
            return []
        if low.endswith(_PY_EXTS):
            return self.scan_python_ast(content)
        if low.endswith(_JS_EXTS):
            def _strip_js_comments(src: str) -> str:
                src = re.sub(r"/\*[\s\S]*?\*/", lambda mm: "\n" * mm.group(0).count("\n"), src)
                return re.sub(r"//[^\n]*", "", src)

            stripped = _strip_js_comments(content)
            out: list[SecurityFinding] = []
            for rule_id, rx, advice in self._JS_RULES:
                m = rx.search(stripped)
                if m:
                    line_no = stripped[: m.start()].count("\n") + 1
                    out.append(SecurityFinding(rule_id, "WARN", advice, line_no))
            em = self._GENERIC_EXEC_RE.search(stripped)
            if em:
                eval_line = stripped[: em.start()].count("\n") + 1
                out.append(SecurityFinding("js-eval", "WARN", "Avoid `eval()` on dynamic strings.", eval_line))
            return out
        return []


_SCANNER = CodeRiskScanner()


def inspect_written_content(path: str, content: str) -> tuple[bool, str]:
    """
    Audit written code content and return `(blocked, advisory_block)`.
    Default behavior is warn-only (`blocked=False`); set `AYU_SECURITY_GUIDANCE_BLOCK=1` to block.
    """
    findings = _SCANNER.scan(path, content)
    if not findings:
        return False, ""
    lines = [
        f"[SECURITY GUIDANCE — {len(findings)} pattern(s) flagged in {Path(path).name}]",
        *[f.render() for f in findings],
        "Review if untrusted input reaches these paths; fix unsafe patterns or document safety clearly.",
    ]
    block_mode = os.environ.get("AYU_SECURITY_GUIDANCE_BLOCK", "").lower() in _TRUTHY
    return block_mode, "\n".join(lines)


__all__ = ["CodeRiskScanner", "SecurityFinding", "inspect_written_content"]

