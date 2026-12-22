"""
A.Y.U. Dynamic Memory Sync — Unified Dedup, Supersede & Vault Markdown Sync
═══════════════════════════════════════════════════════════════════════════
Connects `cognitive.db` (`SemanticMemory` facts table) with `MEMORIES.md` / `USER.md`:
  1. Upserts facts into `SemanticMemory` with Bayesian confidence & instant
     `USER_EXPLICIT` superseding.
  2. Deduplicates near-identical keys (e.g. "Workspace Root" vs
     "Workspace Root Path Update") before creating duplicate bullets.
  3. Updates `MEMORIES.md` / `USER.md` **in place**, archiving superseded
     entries under `## 6. Archive / Superseded` instead of polluting active context.
  4. Provides `seed_semantic_facts_from_vault()` to bootstrap an empty `facts`
     table from existing Markdown bullets.
"""

from __future__ import annotations

import datetime
import logging
import math
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger("AYU.Memory.DynamicSync")

_BULLET_RE = re.compile(
    r"^\s*-\s*\[(\d{4}-\d{2}-\d{2})\]\s*\[([A-Za-z0-9_/-]+)\]\s*([^:]+):\s*(.+?)\s*$"
)
_ARCHIVE_HEADER = "## 6. Archive / Superseded"
_DEFAULT_SECTION_HEADER = "## 4. User-Directed Persistent Facts"

_KEY_NOISE_WORDS = frozenset({"update", "updated", "path", "new", "current", "info", "value", "note"})


def _normalize_key(key: str) -> str:
    """Normalize a memory key/title for fuzzy duplicate matching."""
    toks = [
        t for t in re.findall(r"[a-z0-9]+", (key or "").lower())
        if t not in _KEY_NOISE_WORDS
    ]
    return " ".join(toks) or (key or "").strip().lower()


def _cosine_sim(a: Any, b: Any) -> float:
    try:
        dot = sum(float(x) * float(y) for x, y in zip(a, b, strict=False))
        na = math.sqrt(sum(float(x) * float(x) for x in a))
        nb = math.sqrt(sum(float(y) * float(y) for y in b))
        if na == 0.0 or nb == 0.0:
            return 0.0
        return dot / (na * nb)
    except Exception:
        return 0.0


def _ensure_archive_section(lines: list[str]) -> int:
    """Return index right after `## 6. Archive / Superseded`, creating it if missing."""
    for idx, line in enumerate(lines):
        if line.strip().lower().startswith("## 6.") or "archive / superseded" in line.lower():
            return idx + 1
    if lines and lines[-1].strip():
        lines.append("")
    lines.append(_ARCHIVE_HEADER)
    lines.append("<!-- Automatically archived superseded memory entries -->")
    return len(lines)


def _find_section_insert_index(lines: list[str], section_hint: str = "") -> int:
    hint_low = (section_hint or "").lower()
    target_headers = {
        "architecture": "## 1.",
        "bugfix": "## 2.",
        "solution": "## 2.",
        "system": "## 3.",
        "environment": "## 3.",
        "runtime": "## 3.",
    }
    prefix = "## 4."
    for kw, hdr in target_headers.items():
        if kw in hint_low:
            prefix = hdr
            break

    start_idx = -1
    for idx, line in enumerate(lines):
        if line.strip().startswith(prefix):
            start_idx = idx
            break
    if start_idx < 0:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(_DEFAULT_SECTION_HEADER)
        return len(lines)

    for idx in range(start_idx + 1, len(lines)):
        if lines[idx].strip().startswith("## "):
            return idx
    return len(lines)


def update_markdown_vault_in_place(
    vault_path: Path,
    *,
    key: str,
    value: str,
    tag: str = "FACT",
    section: str = "",
    date_str: str | None = None,
) -> dict[str, Any]:
    """
    Update a bullet matching `key` in place inside `MEMORIES.md` / `USER.md`.
    If the value changed, archives the previous bullet under `## 6. Archive / Superseded`.
    Never duplicates an existing key.
    """
    today = date_str or datetime.date.today().isoformat()
    clean_key = " ".join((key or "").split()).strip()
    clean_val = " ".join((value or "").split()).strip()
    clean_tag = (tag or "FACT").strip().upper()
    norm_key = _normalize_key(clean_key)
    new_line = f"- [{today}] [{clean_tag}] {clean_key}: {clean_val}"

    if not vault_path.exists():
        vault_path.parent.mkdir(parents=True, exist_ok=True)
        vault_path.write_text(f"# Long-Term Knowledge & Semantic Memories\n\n{_DEFAULT_SECTION_HEADER}\n{new_line}\n", encoding="utf-8")
        return {"action": "inserted", "archived": None, "path": str(vault_path)}

    text = vault_path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()

    # Locate existing active bullet (skip lines inside Section 6 archive)
    in_archive = False
    match_idx = -1
    old_val = ""
    old_line = ""
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("## "):
            in_archive = stripped.lower().startswith("## 6.") or "archive / superseded" in stripped.lower()
            continue
        if in_archive:
            continue
        m = _BULLET_RE.match(line)
        if m:
            existing_key = m.group(3).strip()
            existing_val = m.group(4).strip()
            if _normalize_key(existing_key) == norm_key:
                match_idx = idx
                old_val = existing_val
                old_line = line.strip()
                break

    if match_idx >= 0:
        if old_val.lower() == clean_val.lower():
            return {"action": "reinforced", "archived": None, "path": str(vault_path)}
        lines[match_idx] = new_line
        arch_idx = _ensure_archive_section(lines)
        archived_entry = f"- [{today}] [SUPERSEDED] {old_line.lstrip('- ').strip()}"
        lines.insert(arch_idx, archived_entry)
        vault_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
        return {"action": "superseded", "archived": old_val, "path": str(vault_path)}

    insert_idx = _find_section_insert_index(lines, section or tag)
    lines.insert(insert_idx, new_line)
    vault_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return {"action": "inserted", "archived": None, "path": str(vault_path)}


def sync_memory_fact(
    *,
    key: str,
    value: str,
    target: str = "operator",
    section: str = "",
    semantic_mgr: Any | None = None,
    embedder: Any | None = None,
    vault_path: Path | None = None,
    provenance: int | str | None = None,
    dedup_sim_threshold: float = 0.88,
) -> dict[str, Any]:
    """
    Unified write gate:
      1. Optional semantic dedup against active facts in `SemanticMemory`.
      2. Bayesian / immediate-override upsert into `cognitive.db` `facts`.
      3. In-place Markdown update (archiving superseded value to Section 6).
    """
    from brain.cognitive.security.provenance import Provenance

    subject = (target or "operator").strip()
    predicate = (key or "").strip()
    obj = (value or "").strip()
    prov = Provenance.USER_EXPLICIT if provenance is None else Provenance.from_value(provenance)

    db_action = "skipped"
    superseded_obj: str | None = None
    canonical_predicate = predicate

    if semantic_mgr is not None and hasattr(semantic_mgr, "upsert_fact"):
        # Optional near-duplicate key merge via embedder
        if embedder is not None and hasattr(embedder, "embed") and hasattr(semantic_mgr, "get_active_facts"):
            try:
                new_vec = embedder.embed(f"{subject} {predicate} {obj}", mode="passage")
                for f in semantic_mgr.get_active_facts():
                    if f.subject.lower() == subject.lower():
                        cand_vec = embedder.embed(f"{f.subject} {f.predicate} {f.object}", mode="passage")
                        if _cosine_sim(new_vec, cand_vec) >= dedup_sim_threshold:
                            canonical_predicate = f.predicate
                            break
            except Exception as exc:
                logger.debug("[DynamicSync] Semantic dedup check skipped: %s", exc)

        res = semantic_mgr.upsert_fact(
            subject=subject,
            predicate=canonical_predicate,
            object_=obj,
            initial_confidence=0.90 if prov >= Provenance.USER_EXPLICIT else 0.75,
            provenance=prov,
            user_verified=(prov >= Provenance.USER_EXPLICIT),
            force_supersede=(prov >= Provenance.USER_EXPLICIT),
        )
        db_action = str(res.get("action") or "inserted")
        superseded_obj = res.get("superseded_object")

    md_res: dict[str, Any] = {}
    if vault_path is not None:
        tag = (section or target or "FACT").strip().upper()
        md_res = update_markdown_vault_in_place(
            Path(vault_path),
            key=canonical_predicate,
            value=obj,
            tag=tag,
            section=section,
        )

    return {
        "action": db_action if db_action != "skipped" else md_res.get("action", "inserted"),
        "db_action": db_action,
        "md_action": md_res.get("action", "skipped"),
        "canonical_key": canonical_predicate,
        "superseded_object": superseded_obj or md_res.get("archived"),
    }


def seed_semantic_facts_from_vault(
    *,
    vault_path: Path,
    semantic_mgr: Any,
    default_subject: str = "operator",
) -> int:
    """Import active bullets from `MEMORIES.md` / `USER.md` into an empty `SemanticMemory`."""
    if not vault_path.exists() or semantic_mgr is None:
        return 0
    count = 0
    in_archive = False
    for line in vault_path.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if stripped.startswith("## "):
            in_archive = stripped.lower().startswith("## 6.") or "archive / superseded" in stripped.lower()
            continue
        if in_archive:
            continue
        m = _BULLET_RE.match(line)
        if not m:
            continue
        tag, raw_key, raw_val = m.group(2).strip(), m.group(3).strip(), m.group(4).strip()
        if not raw_key or not raw_val:
            continue
        subj = default_subject if tag.upper() in ("OPERATOR", "FACT") else tag.lower()
        semantic_mgr.add_or_update_fact(
            subject=subj,
            predicate=raw_key,
            object_=raw_val,
            initial_confidence=0.85,
            provenance="USER_EXPLICIT",
            user_verified=True,
        )
        count += 1
    return count


__all__ = [
    "seed_semantic_facts_from_vault",
    "sync_memory_fact",
    "update_markdown_vault_in_place",
]

