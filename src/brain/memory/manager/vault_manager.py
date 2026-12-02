"""
A.Y.U. Markdown Vault Manager for Long-Term Semantic Knowledge.
═══════════════════════════════════════════════════════════════
Manages reading, parsing, and updating the Markdown vault files:
  - SOUL.md:     Assistant identity, core laws, and voice register.
  - USER.md:     Human user profile, technical environment, and preferences.
  - MEMORIES.md: Distilled architectural decisions, solutions, and milestones.
"""

from __future__ import annotations

import datetime
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from core.config import MEMORY_VAULT_DIR as _DEFAULT_VAULT_DIR
from brain.memory.manager.memory_map import (
    get_default_map_path,
    get_system_section_map,
    get_user_section_map,
)
from brain.memory.manager.structured_logger import get_logger
from brain.memory.manager.vault_schema import validate_vault

logger = get_logger("VaultManager")


def get_default_vault_dir() -> Path:
    """Returns the default Markdown vault directory."""
    return _DEFAULT_VAULT_DIR


class VaultManager:
    """Manages reading, parsing, and updating Markdown vault files."""

    def __init__(
        self,
        vault_dir: Optional[Union[str, Path]] = None,
        map_path: Optional[Union[str, Path]] = None,
    ):
        self.vault_dir = Path(vault_dir) if vault_dir else get_default_vault_dir()
        self.map_path = Path(map_path) if map_path else get_default_map_path()
        self._lock = threading.RLock()
        self.raw_dir = self.vault_dir / "raw"
        self.user_file = self.raw_dir / "USER.md"
        self.soul_file = self.raw_dir / "SOUL.md"
        self.memories_file = self.raw_dir / "MEMORIES.md"
        self._ensure_vault_exists()
        self._validate_on_startup()

    def _ensure_vault_exists(self) -> None:
        """Ensures the vault and raw directories exist on disk."""
        self.vault_dir.mkdir(parents=True, exist_ok=True)
        self.raw_dir.mkdir(parents=True, exist_ok=True)

    def _validate_on_startup(self) -> None:
        """Validates vault file heading structure on initialization."""
        results = validate_vault(self.vault_dir, logger=logger)
        for r in results:
            if not r.valid and r.missing_required:
                logger.warning(
                    "Vault %s is missing required headings: %s",
                    r.file,
                    ", ".join(r.missing_required),
                )

    def get_vault_status(self) -> Dict[str, Any]:
        """Returns health and status of the vault files."""
        return {
            "vault_dir": str(self.vault_dir),
            "exists": self.vault_dir.exists(),
            "files": {
                "USER.md": {
                    "path": str(self.user_file),
                    "exists": self.user_file.exists(),
                    "size": (
                        self.user_file.stat().st_size
                        if self.user_file.exists()
                        else 0
                    ),
                },
                "SOUL.md": {
                    "path": str(self.soul_file),
                    "exists": self.soul_file.exists(),
                    "size": (
                        self.soul_file.stat().st_size
                        if self.soul_file.exists()
                        else 0
                    ),
                },
                "MEMORIES.md": {
                    "path": str(self.memories_file),
                    "exists": self.memories_file.exists(),
                    "size": (
                        self.memories_file.stat().st_size
                        if self.memories_file.exists()
                        else 0
                    ),
                },
            },
        }

    def read_file(self, target: str) -> str:
        """Reads raw content of a vault document ('user', 'soul', or 'memories', with or without .md)."""
        target_norm = target.lower().strip()
        if target_norm.endswith(".md"):
            target_norm = target_norm[:-3]
        file_map = {
            "user": self.user_file,
            "soul": self.soul_file,
            "memories": self.memories_file,
        }
        path = file_map.get(target_norm)
        if not path or not path.exists():
            return ""
        with self._lock:
            try:
                return path.read_text(encoding="utf-8")
            except Exception as err:
                logger.error("Error reading %s: %s", path.name, err)
                return ""

    def read_soul(self) -> str:
        """Reads SOUL.md directives."""
        return self.read_file("soul")

    def read_user(self) -> str:
        """Reads USER.md profile."""
        return self.read_file("user")

    def read_memories(self) -> str:
        """Reads MEMORIES.md knowledge vault."""
        return self.read_file("memories")

    # ── Memory Appending & Synthesis ──────────────────────────────────────────

    def append_memory(
        self,
        *args: Any,
        title: Optional[str] = None,
        content: Optional[str] = None,
        section: Optional[str] = None,
        tag: Optional[str] = None,
        category: Optional[str] = None,
    ) -> bool:
        """Appends a new distilled memory into MEMORIES.md under the target section.

        Supports both:
        - Self-routing call: append_memory(title="...", content="...", section="architecture", tag="ARCHITECTURE")
        - Legacy positional call: append_memory(category, title, content, tag=None)
        Format: - [YYYY-MM-DD] [TAG] Title: Content
        """
        if not self.memories_file.exists():
            return False

        # Resolve arguments supporting both positional and keyword calling
        actual_title = title
        actual_content = content
        actual_section = section
        actual_tag = tag
        actual_category = category

        if len(args) == 4:
            actual_category = actual_category or args[0]
            actual_title = actual_title or args[1]
            actual_content = actual_content or args[2]
            actual_tag = actual_tag or args[3]
        elif len(args) == 3:
            actual_category = actual_category or args[0]
            actual_title = actual_title or args[1]
            actual_content = actual_content or args[2]
        elif len(args) == 2:
            actual_title = actual_title or args[0]
            actual_content = actual_content or args[1]
        elif len(args) == 1 and not actual_title:
            actual_title = args[0]

        actual_title = str(actual_title or "").strip()
        actual_content = str(actual_content or "").strip()

        if not actual_title or not actual_content:
            return False

        today_str = datetime.date.today().isoformat()
        display_title = (
            actual_title.replace("_", " ").strip().title()
            if "_" in actual_title
            else actual_title.strip()
        )

        target_section_key = (
            (actual_section or actual_category or "").strip().lower()
        )
        sys_map, default_sys_pair = get_system_section_map(self.map_path)
        if target_section_key.startswith("##"):
            section_heading = target_section_key
            default_tag = "FACT"
        elif target_section_key in sys_map:
            section_heading, default_tag = sys_map[target_section_key]
        else:
            section_heading, default_tag = default_sys_pair

        tag_str = actual_tag.upper().strip() if actual_tag else default_tag
        formatted_entry = (
            f"- [{today_str}] [{tag_str}] {display_title}: "
            f"{actual_content.strip()}\n"
        )

        with self._lock:
            try:
                text = self.memories_file.read_text(encoding="utf-8")

                # Check if exact title already exists; if so, replace it
                existing_pattern = (
                    rf"- \[[0-9\-]+\] \[[A-Z_]+\] "
                    rf"{re.escape(display_title)}:[^\n]*\n"
                )
                if re.search(existing_pattern, text):
                    new_text = re.sub(existing_pattern, formatted_entry, text)
                    self.memories_file.write_text(new_text, encoding="utf-8")
                    return True

                if section_heading in text:
                    pattern = (
                        re.escape(section_heading) + r"(?:\s*<!--.*?-->)?"
                    )
                    match = re.search(pattern, text, re.DOTALL)
                    if match:
                        insert_pos = match.end()
                        new_text = (
                            text[:insert_pos]
                            + "\n"
                            + formatted_entry
                            + text[insert_pos:]
                        )
                        self.memories_file.write_text(
                            new_text, encoding="utf-8"
                        )
                        return True

                # Fallback: append at the end
                new_text = text.rstrip() + "\n\n" + formatted_entry
                self.memories_file.write_text(new_text, encoding="utf-8")
                return True

            except Exception as err:
                logger.error(
                    "Failed to append memory to MEMORIES.md: %s", err
                )
                return False

    # ── User Preference Updating ──────────────────────────────────────────────

    def update_user_preference(
        self,
        *args: Any,
        key: Optional[str] = None,
        value: Optional[str] = None,
        section: Optional[str] = None,
        category: Optional[str] = None,
    ) -> bool:
        """Updates or adds an Operator preference or trait to USER.md and logs to changelog.

        Supports both:
        - Self-routing call: update_user_preference(key="...", value="...", section="preferences")
        - Legacy positional call: update_user_preference(category, key, value)
        """
        if not self.user_file.exists():
            return False

        actual_key = key
        actual_value = value
        actual_section = section
        actual_category = category

        if len(args) == 3:
            actual_category = actual_category or args[0]
            actual_key = actual_key or args[1]
            actual_value = actual_value or args[2]
        elif len(args) == 2:
            actual_key = actual_key or args[0]
            actual_value = actual_value or args[1]
        elif len(args) == 1 and not actual_key:
            actual_key = args[0]

        actual_key = str(actual_key or "").strip()
        actual_value = str(actual_value or "").strip()

        if not actual_key or not actual_value:
            return False

        today_str = datetime.date.today().isoformat()
        display_key = (
            actual_key.replace("_", " ").strip().title()
            if "_" in actual_key
            else actual_key.strip()
        )
        bullet_entry = f"- **{display_key}**: {actual_value.strip()}\n"
        changelog_row = (
            f"| {today_str} | Updated {display_key}: "
            f"{actual_value.strip()} | Operator Voice/Command |\n"
        )

        target_section_key = (
            (actual_section or actual_category or "").strip().lower()
        )
        user_map, default_user_sec = get_user_section_map(self.map_path)
        if target_section_key.startswith("##"):
            section_heading = target_section_key
        elif target_section_key in user_map:
            section_heading = user_map[target_section_key]
        else:
            section_heading = default_user_sec

        with self._lock:
            try:
                text = self.user_file.read_text(encoding="utf-8")

                # If key already exists in USER.md, update in-place
                key_pattern = (
                    rf"- \*\*(?:{re.escape(actual_key)}"
                    rf"|{re.escape(display_key)})\*\*:[^\n]*\n"
                )
                if re.search(key_pattern, text, re.IGNORECASE):
                    text = re.sub(
                        key_pattern,
                        bullet_entry,
                        text,
                        flags=re.IGNORECASE,
                    )
                else:
                    if section_heading in text:
                        pattern = (
                            re.escape(section_heading)
                            + r"(?:\s*<!--.*?-->)?"
                        )
                        match = re.search(pattern, text, re.DOTALL)
                        if match:
                            insert_pos = match.end()
                            text = (
                                text[:insert_pos]
                                + "\n"
                                + bullet_entry
                                + text[insert_pos:]
                            )
                    else:
                        text = text.rstrip() + "\n\n" + bullet_entry

                # Update Changelog table if present
                if (
                    "## 7. Profile Changelog" in text
                    and changelog_row not in text
                ):
                    text = text.rstrip() + "\n" + changelog_row

                self.user_file.write_text(text, encoding="utf-8")
                return True

            except Exception as err:
                logger.error("Failed to update USER.md: %s", err)
                return False

    # ── Vault Semantic Search ─────────────────────────────────────────────────

    def search_vault(
        self, query: str, limit: int = 5
    ) -> List[Dict[str, str]]:
        """Searches across USER.md, SOUL.md, and MEMORIES.md for text matches."""
        q_norm = query.strip().lower()
        if not q_norm:
            return []

        hits: List[Dict[str, str]] = []
        for name, path in [
            ("USER", self.user_file),
            ("MEMORIES", self.memories_file),
            ("SOUL", self.soul_file),
        ]:
            if not path.exists():
                continue
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
                current_section = "General"
                for line in lines:
                    stripped = line.strip()
                    if stripped.startswith("#"):
                        current_section = stripped.lstrip("#").strip()
                        continue
                    if (
                        not stripped
                        or stripped.startswith("<!--")
                        or stripped.endswith("-->")
                    ):
                        continue
                    if q_norm in stripped.lower():
                        hits.append(
                            {
                                "source": f"{name} ({current_section})",
                                "snippet": stripped.lstrip("-* ").strip(),
                            }
                        )
                        if len(hits) >= limit:
                            return hits
            except Exception:
                continue

        return hits

