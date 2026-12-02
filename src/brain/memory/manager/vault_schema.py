"""
A.Y.U. Vault Schema Validation for Markdown Knowledge Files.
═════════════════════════════════════════════════════════════
Validates the heading structure of USER.md, SOUL.md, and MEMORIES.md
on startup to catch structural drift early.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional


@dataclass
class VaultFileSchema:
    """Expected heading structure for a vault Markdown file."""

    filename: str
    required_headings: List[str] = field(default_factory=list)
    optional_headings: List[str] = field(default_factory=list)


@dataclass
class ValidationResult:
    """Outcome of validating a single vault file against its schema."""

    file: str
    valid: bool
    missing_required: List[str] = field(default_factory=list)
    missing_optional: List[str] = field(default_factory=list)
    extra_headings: List[str] = field(default_factory=list)


# ── Schema Definitions ───────────────────────────────────────────────────────

VAULT_SCHEMAS: Dict[str, VaultFileSchema] = {
    "USER.md": VaultFileSchema(
        filename="USER.md",
        required_headings=[
            "## 1. Identity & Overview",
            "## 2. Technical Environment",
            "## 3. Communication & Style Preferences",
        ],
        optional_headings=[
            "## 4. Coding & Engineering Habits",
            "## 5. Active Projects & Context",
            "## 6. Constraints & Anti-Patterns",
            "## 7. Profile Changelog",
        ],
    ),
    "MEMORIES.md": VaultFileSchema(
        filename="MEMORIES.md",
        required_headings=[
            "## 1. Architectural Decisions & Conventions",
            "## 2. Solutions, Fixes & Troubleshooting History",
            "## 4. User-Directed Persistent Facts",
        ],
        optional_headings=[
            "## 3. System & Runtime Insights",
            "## 5. Active Objectives & Roadmap",
        ],
    ),
    "SOUL.md": VaultFileSchema(
        filename="SOUL.md",
        required_headings=[
            "## 1. Identity & Designation",
            "## 4. Foundational Directives & Operational Laws",
        ],
        optional_headings=[
            "## 2. Capabilities & Operational Limits",
            "## 3. Voice, Temperament & Tone",
            "## 5. Latency & Execution Protocols",
            "## 6. Execution & Memory Directives",
            "## 7. Tagged System Notifications",
            "## 8. Cognitive Architecture & Memory Protocols",
        ],
    ),
}


# ── Validation Logic ─────────────────────────────────────────────────────────

_HEADING_PATTERN = re.compile(r"^(#{1,6})\s+(.+)$", re.MULTILINE)


def _extract_headings(text: str, level: int = 2) -> List[str]:
    """Extracts all headings of a given level from Markdown text."""
    headings: List[str] = []
    for match in _HEADING_PATTERN.finditer(text):
        hashes = match.group(1)
        title = match.group(2).strip()
        if len(hashes) == level:
            headings.append(f"{'#' * level} {title}")
    return headings


def validate_vault_file(
    path: Path,
    schema: VaultFileSchema,
) -> ValidationResult:
    """Validates a single vault file against its expected schema.

    Args:
        path: Path to the Markdown file.
        schema: Expected heading structure.

    Returns:
        ValidationResult with details about missing/extra headings.
    """
    if not path.exists():
        return ValidationResult(
            file=schema.filename,
            valid=False,
            missing_required=list(schema.required_headings),
            missing_optional=list(schema.optional_headings),
        )

    try:
        text = path.read_text(encoding="utf-8")
    except Exception:
        return ValidationResult(
            file=schema.filename,
            valid=False,
            missing_required=list(schema.required_headings),
        )

    found = set(_extract_headings(text, level=2))
    all_known = set(schema.required_headings) | set(schema.optional_headings)

    missing_required = [h for h in schema.required_headings if h not in found]
    missing_optional = [h for h in schema.optional_headings if h not in found]
    extra_headings = [h for h in sorted(found) if h not in all_known]

    return ValidationResult(
        file=schema.filename,
        valid=len(missing_required) == 0,
        missing_required=missing_required,
        missing_optional=missing_optional,
        extra_headings=extra_headings,
    )


def validate_vault(
    vault_dir: Path,
    logger: Optional[logging.Logger] = None,
) -> List[ValidationResult]:
    """Validates all vault files and logs warnings for structural issues.

    Args:
        vault_dir: Path to the vault directory (raw/ subdirectory is checked automatically).
        logger: Optional logger for warning/info messages.

    Returns:
        List of ValidationResult for each schema-defined file.
    """
    # .md files live in vault/raw/
    raw_dir = vault_dir / "raw"
    results: List[ValidationResult] = []

    for filename, schema in VAULT_SCHEMAS.items():
        path = raw_dir / filename
        result = validate_vault_file(path, schema)
        results.append(result)

        if logger:
            if not path.exists():
                logger.warning(
                    "Vault file %s not found at %s", filename, raw_dir
                )
            elif not result.valid:
                logger.warning(
                    "Vault schema drift in %s: missing required headings: %s",
                    filename,
                    ", ".join(result.missing_required),
                )
            else:
                logger.debug("Vault file %s passed schema validation", filename)

    return results
