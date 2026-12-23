"""AST-backed symbol definition & reference lookup plugin for DevAgent.

Provides fast zero-dependency Python symbol lookup (`find_definitions`,
`find_references`) as an immediate alternative when no external LSP server is running.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

_SKIP_DIRS = frozenset({".git", ".venv", "venv", "__pycache__", "node_modules", "compiled", ".pytest_cache"})


def _iter_py_files(root: Path) -> list[Path]:
    out: list[Path] = []
    for path in root.rglob("*.py"):
        if any(part in _SKIP_DIRS for part in path.parts):
            continue
        out.append(path)
    return out


def find_definitions(workspace_root: Path, symbol: str, *, limit: int = 15) -> list[dict[str, Any]]:
    """Locate Python class/function definitions matching `symbol`."""
    root = Path(workspace_root).resolve()
    target = symbol.strip()
    if not target:
        return []
    hits: list[dict[str, Any]] = []
    for py_file in _iter_py_files(root):
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8", errors="replace"))
        except (OSError, SyntaxError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == target:
                rel = py_file.relative_to(root).as_posix()
                hits.append({
                    "path": rel,
                    "line": node.lineno,
                    "kind": "class" if isinstance(node, ast.ClassDef) else "function",
                    "symbol": node.name,
                })
                if len(hits) >= limit:
                    return hits
    return hits


def find_references(workspace_root: Path, symbol: str, *, limit: int = 30) -> list[dict[str, Any]]:
    """Locate word-boundary references to `symbol` across Python files."""
    root = Path(workspace_root).resolve()
    target = symbol.strip()
    if not target:
        return []
    rx = re.compile(rf"\b{re.escape(target)}\b")
    hits: list[dict[str, Any]] = []
    for py_file in _iter_py_files(root):
        try:
            lines = py_file.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        rel = py_file.relative_to(root).as_posix()
        for idx, line in enumerate(lines, start=1):
            if rx.search(line):
                hits.append({"path": rel, "line": idx, "text": line.strip()[:160]})
                if len(hits) >= limit:
                    return hits
    return hits

