"""Lazy SKILL.md catalog and loader plugin for DevAgent.

Discovers skill frontmatter (`name`, `description`) under a skills directory so
only a tiny catalog enters the system prompt; full skill bodies load on demand.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

_FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?", re.DOTALL)


@dataclass
class SkillMetadata:
    name: str
    description: str
    path: Path


def _parse_frontmatter(text: str) -> dict[str, str]:
    m = _FRONTMATTER_RE.match(text)
    if not m:
        return {}
    meta: dict[str, str] = {}
    for line in m.group(1).splitlines():
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        meta[k.strip().lower()] = v.strip().strip('"').strip("'")
    return meta


class LazySkillCatalog:
    """Discovers and lazily loads `SKILL.md` files."""

    def __init__(self, skills_root: Path | None = None) -> None:
        self.skills_root = (
            Path(skills_root)
            if skills_root is not None
            else Path(__file__).resolve().parents[1] / "rules" / "skills"
        )
        self._index: dict[str, SkillMetadata] = {}

    def discover(self) -> list[SkillMetadata]:
        self._index.clear()
        if not self.skills_root.is_dir():
            return []
        for skill_md in sorted(self.skills_root.glob("*/SKILL.md")):
            try:
                text = skill_md.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            meta = _parse_frontmatter(text)
            name = meta.get("name") or skill_md.parent.name
            desc = meta.get("description") or "(no description)"
            self._index[name] = SkillMetadata(name=name, description=desc, path=skill_md)
        return list(self._index.values())

    def render_catalog(self) -> str:
        if not self._index:
            self.discover()
        if not self._index:
            return "No skills available."
        return "\n".join(f"- `{s.name}`: {s.description}" for s in self._index.values())

    def load(self, name: str) -> str | None:
        if not self._index:
            self.discover()
        entry = self._index.get(name)
        if entry is None or not entry.path.is_file():
            return None
        return entry.path.read_text(encoding="utf-8", errors="replace")

