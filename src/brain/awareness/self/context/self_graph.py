"""
A.Y.U. Codebase Self-Knowledge Graph (`src/brain/awareness/self/context/self_graph.py`).

Builds a fast, incrementally-cached AST & dependency graph of A.Y.U.'s entire
codebase (`src/`, `run_dts.py`, `src/packages/skills/sys/`), inspired by
`src/packages/skills/sys/graph/graph.tsx`, so A.Y.U. knows its own files,
exported symbols, module docstrings, inbound/outbound dependencies, hubs, and skills.
"""

from __future__ import annotations

import ast
import json
import re
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from core.config import AYU_DIR, PROJECT_ROOT

_IGNORE_DIRS = frozenset({
    "__pycache__",
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "compiled",
    ".logs",
    ".config",
    ".pytest_cache",
    ".ruff_cache",
    "dist",
    "build",
    "whatsapp-mcp",
    "windows-mcp",
})
_CODE_EXTS = frozenset({".py", ".ts", ".tsx", ".js", ".jsx"})
_RE_TS_EXPORT = re.compile(
    r"^\s*export\s+(?:default\s+)?(?:async\s+)?(?:function|class|const|interface|type|enum)\s+([A-Za-z_][A-Za-z0-9_]*)",
    re.MULTILINE,
)
_RE_TS_IMPORT = re.compile(
    r"""^\s*import\s+.*?\s+from\s+['"]([^'"]+)['"]""",
    re.MULTILINE,
)


@dataclass
class SelfGraphNode:
    """Single source file in A.Y.U.'s self-knowledge graph."""

    id: str  # Normalized forward-slash relative path from workspace root
    subsystem: str
    ext: str
    loc: int
    mtime: float
    docstring: str = ""
    exports: list[str] = field(default_factory=list)
    imports: list[str] = field(default_factory=list)
    outbound_deps: list[str] = field(default_factory=list)
    inbound_deps: list[str] = field(default_factory=list)


def _first_doc_line(doc: str | None) -> str:
    if not doc:
        return ""
    for line in doc.splitlines():
        clean = line.strip().strip("=").strip("-").strip()
        if clean and not clean.lower().startswith("src/"):
            return clean[:160]
    return ""


def _parse_python_file(text: str) -> tuple[str, list[str], list[str]]:
    """Extract (docstring_summary, top_level_exports, raw_import_modules) via Python AST."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return "", [], []

    doc = _first_doc_line(ast.get_docstring(tree))
    exports: list[str] = []
    imports: list[str] = []

    for node in tree.body:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if not node.name.startswith("_"):
                exports.append(node.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                imports.append(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.append(node.module)

    return doc, exports[:24], imports


def _parse_ts_file(text: str) -> tuple[str, list[str], list[str]]:
    exports = _RE_TS_EXPORT.findall(text)[:24]
    imports = _RE_TS_IMPORT.findall(text)
    return "", exports, imports


def _classify_subsystem(rel_id: str) -> str:
    parts = rel_id.split("/")
    if parts[0] == "src" and len(parts) >= 2:
        if parts[1] == "packages" and len(parts) >= 4 and parts[2] == "skills":
            return "skills"
        if parts[1] == "brain" and len(parts) >= 3:
            return f"brain/{parts[2]}"
        return parts[1]
    return "root"


class AyuSelfGraph:
    """Indexed, incrementally cached AST & dependency graph of A.Y.U.'s codebase."""

    def __init__(self, workspace_root: Path | None = None, cache_path: Path | None = None) -> None:
        self.root = Path(workspace_root or PROJECT_ROOT).resolve()
        self.cache_path = Path(cache_path) if cache_path else (AYU_DIR / "self_graph.json")
        self._lock = threading.RLock()
        self.nodes: dict[str, SelfGraphNode] = {}
        self._module_index: dict[str, str] = {}
        self._last_scan_ts: float = 0.0
        self._load_cache()

    def _load_cache(self) -> None:
        if not self.cache_path.is_file():
            return
        try:
            raw = json.loads(self.cache_path.read_text(encoding="utf-8"))
            for nid, ndata in (raw.get("nodes") or {}).items():
                self.nodes[nid] = SelfGraphNode(**ndata)
            self._rebuild_module_index()
        except Exception:
            self.nodes.clear()

    def _save_cache(self) -> None:
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "root": str(self.root),
                "updated_at": time.time(),
                "nodes": {nid: asdict(n) for nid, n in self.nodes.items()},
            }
            self.cache_path.write_text(json.dumps(payload), encoding="utf-8")
        except Exception:
            pass

    def _rebuild_module_index(self) -> None:
        idx: dict[str, str] = {}
        for nid in self.nodes:
            if nid.startswith("src/") and nid.endswith(".py"):
                mod = nid[4:-3].replace("/", ".")
                if mod.endswith(".__init__"):
                    idx[mod[:-9]] = nid
                idx[mod] = nid
        self._module_index = idx

    def _iter_source_files(self) -> list[Path]:
        files: list[Path] = []
        run_dts = self.root / "run_dts.py"
        if run_dts.is_file():
            files.append(run_dts)
        src_dir = self.root / "src"
        if not src_dir.is_dir():
            return files

        def _walk(d: Path) -> None:
            for entry in sorted(d.iterdir(), key=lambda p: p.name):
                if entry.name.startswith(".") and entry.name != ".launcher":
                    continue
                if entry.is_dir():
                    if entry.name in _IGNORE_DIRS:
                        continue
                    _walk(entry)
                elif entry.is_file() and entry.suffix.lower() in _CODE_EXTS:
                    files.append(entry)

        _walk(src_dir)
        return files

    def refresh(self, *, force: bool = False, min_interval_s: float = 30.0) -> int:
        """Incrementally parse new/modified files and recompute dependency edges."""
        with self._lock:
            now = time.monotonic()
            if not force and self.nodes and (now - self._last_scan_ts) < min_interval_s:
                return len(self.nodes)

            disk_files = self._iter_source_files()
            seen_ids: set[str] = set()
            changed = False

            for fpath in disk_files:
                rel = fpath.relative_to(self.root).as_posix()
                seen_ids.add(rel)
                try:
                    st = fpath.stat()
                except OSError:
                    continue
                existing = self.nodes.get(rel)
                if not force and existing is not None and abs(existing.mtime - st.st_mtime) < 1e-3:
                    continue
                try:
                    text = fpath.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                ext = fpath.suffix.lower()
                if ext == ".py":
                    doc, exports, imports = _parse_python_file(text)
                else:
                    doc, exports, imports = _parse_ts_file(text)

                self.nodes[rel] = SelfGraphNode(
                    id=rel,
                    subsystem=_classify_subsystem(rel),
                    ext=ext,
                    loc=text.count("\n") + 1,
                    mtime=st.st_mtime,
                    docstring=doc,
                    exports=exports,
                    imports=imports,
                )
                changed = True

            # Drop deleted files
            for old_id in list(self.nodes.keys()):
                if old_id not in seen_ids:
                    self.nodes.pop(old_id, None)
                    changed = True

            if changed or force:
                self._rebuild_module_index()
                self._resolve_edges()
                self._save_cache()

            self._last_scan_ts = now
            return len(self.nodes)

    def _resolve_edges(self) -> None:
        inbound: dict[str, list[str]] = {nid: [] for nid in self.nodes}
        for nid, node in self.nodes.items():
            out_deps: list[str] = []
            for imp in node.imports:
                target = self._module_index.get(imp)
                if not target and imp.startswith("src."):
                    target = self._module_index.get(imp[4:])
                if target and target != nid and target not in out_deps:
                    out_deps.append(target)
                    inbound.setdefault(target, []).append(nid)
            node.outbound_deps = out_deps
        for nid, node in self.nodes.items():
            node.inbound_deps = inbound.get(nid, [])

    def list_skills(self) -> list[dict[str, str]]:
        self.refresh()
        skills: list[dict[str, str]] = []
        for nid, node in sorted(self.nodes.items()):
            if node.ext != ".py":
                continue
            if nid.startswith("src/packages/skills/sys/"):
                kind = "sys"
            elif nid.startswith("src/packages/skills/created/"):
                kind = "created"
            else:
                continue
            skills.append({
                "name": Path(nid).stem,
                "path": nid,
                "kind": kind,
                "summary": node.docstring or "(no docstring)",
            })
        return skills

    def top_hubs(self, limit: int = 8) -> list[tuple[str, int]]:
        self.refresh()
        ranked = sorted(self.nodes.values(), key=lambda n: len(n.inbound_deps), reverse=True)
        return [(n.id, len(n.inbound_deps)) for n in ranked[:limit] if n.inbound_deps]

    def lookup(self, query: str, *, limit: int = 8) -> list[dict[str, Any]]:
        self.refresh()
        q = (query or "").strip().lower()
        if not q:
            return []
        tokens = [t for t in re.split(r"[\s_/.-]+", q) if t]
        scored: list[tuple[int, SelfGraphNode]] = []
        for node in self.nodes.values():
            score = 0
            low_id = node.id.lower()
            low_doc = node.docstring.lower()
            if q in low_id:
                score += 10
            for sym in node.exports:
                low_sym = sym.lower()
                if q == low_sym:
                    score += 15
                elif q in low_sym:
                    score += 7
            for tok in tokens:
                if tok in low_id:
                    score += 3
                if tok in low_doc:
                    score += 2
                if any(tok in s.lower() for s in node.exports):
                    score += 3
            if score > 0:
                scored.append((score, node))
        scored.sort(key=lambda item: (-item[0], item[1].id))
        return [
            {
                "path": n.id,
                "subsystem": n.subsystem,
                "loc": n.loc,
                "docstring": n.docstring,
                "exports": n.exports[:10],
                "imported_by_count": len(n.inbound_deps),
            }
            for _, n in scored[:max(1, limit)]
        ]

    def inspect_file(self, path: str) -> dict[str, Any] | None:
        self.refresh()
        norm = (path or "").replace("\\", "/").lstrip("./")
        node = self.nodes.get(norm)
        if node is None:
            hits = [n for nid, n in self.nodes.items() if nid.endswith(norm)]
            node = hits[0] if hits else None
        if node is None:
            return None
        return {
            "path": node.id,
            "subsystem": node.subsystem,
            "loc": node.loc,
            "docstring": node.docstring,
            "exports": node.exports,
            "outbound_deps": node.outbound_deps,
            "inbound_deps": node.inbound_deps,
        }

    def render_prompt_digest(self, *, max_chars: int = 2200) -> str:
        """Render a compact architectural self-knowledge block for the system prompt."""
        self.refresh()
        total_files = len(self.nodes)
        total_loc = sum(n.loc for n in self.nodes.values())
        by_sub: dict[str, int] = {}
        for n in self.nodes.values():
            by_sub[n.subsystem] = by_sub.get(n.subsystem, 0) + 1
        top_subs = ", ".join(
            f"{k}({v})" for k, v in sorted(by_sub.items(), key=lambda kv: -kv[1])[:10]
        )
        hubs = ", ".join(f"{p.removeprefix('src/')}({cnt})" for p, cnt in self.top_hubs(6))
        skills = self.list_skills()
        sys_skills = ", ".join(s["name"] for s in skills if s.get("kind") == "sys") or "none"
        created_skills = ", ".join(s["name"] for s in skills if s.get("kind") == "created") or "none"
        lines = [
            f"- Self-Graph Index: {total_files} source files, {total_loc:,} LOC across {top_subs}.",
            f"- Core Architecture Hubs (most-imported): {hubs or 'initializing'}.",
            f"- System Skills (`src/packages/skills/sys/`): {sys_skills}.",
            f"- Created Skills (`src/packages/skills/created/`): {created_skills}.",
            "- Self-Inspection: Use `self_inspect(action='lookup'|'deps'|'summary', query=..., path=...)` for exact symbols, files, and dependency edges.",
        ]
        out = "\n".join(lines)
        return out[:max_chars]


_GRAPH_CACHE: dict[str, AyuSelfGraph] = {}
_GRAPH_LOCK = threading.Lock()


def get_self_graph(workspace_root: Path | None = None) -> AyuSelfGraph:
    root = str(Path(workspace_root or PROJECT_ROOT).resolve())
    with _GRAPH_LOCK:
        g = _GRAPH_CACHE.get(root)
        if g is None:
            g = AyuSelfGraph(workspace_root=Path(root))
            _GRAPH_CACHE[root] = g
        return g

