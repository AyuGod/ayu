"""
Consolidated Digest Store Re-Export
═════════════════════════════════
Canonical implementation resides in `brain.cognitive.arbitration.workspace`.
This module delegates directly to the unified `DigestStore` and `DigestItem`.
"""

from brain.cognitive.arbitration.workspace import DigestItem, DigestStore

__all__ = ["DigestItem", "DigestStore"]
