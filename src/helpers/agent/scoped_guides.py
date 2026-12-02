"""
A.Y.U. Scoped Subdirectory Guide Loader (scoped_guides.py)
══════════════════════════════════════════════════════════
Discovers scoped instruction files (`AGENTS.override.md`, `AGENTS.md`, `CLAUDE.md`,
`.cursorrules`) when `DevAgent` accesses files inside workspace subdirectories:
1. Enforces workspace-root containment (`is_relative_to(workspace_root)`).
2. Reuses `IGNORED_WORKSPACE_DIRS` from `tools/registry/runtime_utils.py`.
3. Deduplicates by `(resolved_dir, sha256)` so each directory guide loads once.
4. Appends guides to trailing `role="tool"` output (prompt-cache safe).
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from tools.registry.runtime_utils import IGNORED_WORKSPACE_DIRS

GUIDE_FILENAMES: Tuple[str, ...] = (
    "AGENTS.override.md",
    "AGENTS.md",
    "CLAUDE.md",
    ".cursorrules",
)
GUIDE_ELIGIBLE_TOOLS = frozenset({
    "read_file",
    "write_file",
    "edit_file",
    "patch_files",
    "search_files",
})
_PATH_ARG_KEYS: Tuple[str, ...] = ("path", "file_path", "target_file")
_MAX_GUIDE_CHARS = 16_000


def _clamp_guide(text: str, max_chars: int) -> str:
    clean = text.strip()
    if len(clean) <= max_chars:
        return clean
    head = int(max_chars * 0.65)
    tail = max(200, max_chars - head - 80)
    return f"{clean[:head].rstrip()}\n\n...[guide middle elided]...\n\n{clean[-tail:].lstrip()}"


class DirectoryGuideLoader:
    """Discovers and deduplicates per-directory instruction files within `workspace_root`."""

    def __init__(
        self,
        workspace_root: Path,
        *,
        max_chars: int = _MAX_GUIDE_CHARS,
        max_ancestor_walk: int = 5,
    ) -> None:
        self.workspace_root = Path(workspace_root).resolve()
        self.max_chars = max(1_000, int(max_chars))
        self.max_ancestor_walk = max(1, int(max_ancestor_walk))
        self._seen: Set[Tuple[str, str]] = set()

    def reset(self) -> None:
        self._seen.clear()

    def _resolve_in_workspace(self, raw_path: str) -> Optional[Path]:
        if not raw_path or not isinstance(raw_path, str):
            return None
        try:
            candidate = Path(raw_path)
            if not candidate.is_absolute():
                candidate = self.workspace_root / candidate
            resolved = candidate.resolve()
            if not resolved.is_relative_to(self.workspace_root):
                return None
            return resolved
        except OSError:
            return None

    def _walk_ancestors(self, target: Path) -> Iterable[Path]:
        start = target if target.is_dir() else target.parent
        dirs: List[Path] = []
        cur = start
        steps = 0
        while steps < self.max_ancestor_walk and cur != self.workspace_root and cur.is_relative_to(self.workspace_root):
            if any(part in IGNORED_WORKSPACE_DIRS for part in cur.relative_to(self.workspace_root).parts):
                break
            dirs.append(cur)
            if cur.parent == cur:
                break
            cur = cur.parent
            steps += 1
        return reversed(dirs)

    def load_for_call(self, tool_name: str, args: Dict[str, Any]) -> str:
        """Return formatted subdirectory guides for `tool_name(args)`, or `""` if none."""
        if tool_name.strip().lower() not in GUIDE_ELIGIBLE_TOOLS or not isinstance(args, dict):
            return ""

        raw_paths: List[str] = []
        for k in _PATH_ARG_KEYS:
            val = args.get(k)
            if isinstance(val, str) and val.strip():
                raw_paths.append(val.strip())

        blocks: List[str] = []
        for raw_p in raw_paths:
            resolved = self._resolve_in_workspace(raw_p)
            if resolved is None:
                continue
            for directory in self._walk_ancestors(resolved):
                for fname in GUIDE_FILENAMES:
                    guide_file = directory / fname
                    if not guide_file.is_file():
                        continue
                    try:
                        content = guide_file.read_text(encoding="utf-8", errors="replace").strip()
                    except OSError:
                        continue
                    if not content:
                        continue
                    digest = hashlib.sha256(content.encode("utf-8", errors="replace")).hexdigest()[:16]
                    key = (str(directory).lower(), digest)
                    if key in self._seen:
                        break
                    self._seen.add(key)
                    rel = guide_file.relative_to(self.workspace_root)
                    blocks.append(f"[Scoped Guide: {rel}]\n{_clamp_guide(content, self.max_chars)}")
                    break

        return "\n\n".join(blocks)


__all__ = [
    "DirectoryGuideLoader",
    "GUIDE_ELIGIBLE_TOOLS",
    "GUIDE_FILENAMES",
]

