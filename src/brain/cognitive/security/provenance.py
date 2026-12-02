"""
A.Y.U. Cognitive Engine v4.0 — Persistent Provenance Lattice & Security Firewall
═══════════════════════════════════════════════════════════════════════════════
Implements the totally ordered Provenance Lattice (P in {0, 1, 2, 3}) to permanently
prevent taint laundering across episodic, semantic, and prospective memory:

  Level 0: EXTERNAL_UNTRUSTED - Unknown sender, public web, OCR, scraped content
  Level 1: EXTERNAL_CONTACT   - Verified address-book contact, known sender
  Level 2: USER_IMPLICIT      - Derived from user's own outgoing actions, replies, files
  Level 3: USER_EXPLICIT      - Explicit user instruction, verified rule, user confirmation

Transitive Taint Law:
  P_derived = min_{i} P_i
No memory record with P < 2 (unless user_verified = True) can ever trigger L2/L3 tool
actions, spawn unconfirmed intentions, or inflate sender trust.
"""

from __future__ import annotations

import enum
from typing import Any, Iterable, Union


class Provenance(enum.IntEnum):
    """
    Totally ordered provenance lattice (L_P, <=).
    Higher values represent strictly higher trust and epistemic authority.
    """
    EXTERNAL_UNTRUSTED = 0
    EXTERNAL_CONTACT = 1
    USER_IMPLICIT = 2
    USER_EXPLICIT = 3

    @property
    def label(self) -> str:
        return self.name

    @classmethod
    def from_value(cls, val: Union[int, str, "Provenance"]) -> "Provenance":
        if isinstance(val, cls):
            return val
        if isinstance(val, int):
            try:
                return cls(val)
            except ValueError:
                return cls.EXTERNAL_UNTRUSTED
        if isinstance(val, str):
            val_clean = val.upper().strip()
            # Handle common string aliases
            aliases = {
                "0": cls.EXTERNAL_UNTRUSTED,
                "EXTERNAL_UNTRUSTED": cls.EXTERNAL_UNTRUSTED,
                "UNTRUSTED": cls.EXTERNAL_UNTRUSTED,
                "1": cls.EXTERNAL_CONTACT,
                "EXTERNAL_CONTACT": cls.EXTERNAL_CONTACT,
                "CONTACT": cls.EXTERNAL_CONTACT,
                "2": cls.USER_IMPLICIT,
                "USER_IMPLICIT": cls.USER_IMPLICIT,
                "IMPLICIT": cls.USER_IMPLICIT,
                "3": cls.USER_EXPLICIT,
                "USER_EXPLICIT": cls.USER_EXPLICIT,
                "EXPLICIT": cls.USER_EXPLICIT,
                "INTERNAL": cls.USER_EXPLICIT,
            }
            return aliases.get(val_clean, cls.EXTERNAL_UNTRUSTED)
        return cls.EXTERNAL_UNTRUSTED


def meet(*ps: Union[Prov, int, str, Iterable[Any]]) -> Prov:
    """Lattice meet on a total order: P(derived) = min_j P(r_j). Empty -> UNTRUSTED."""
    items = []
    for p in ps:
        if isinstance(p, (list, tuple, set)):
            items.extend(p)
        else:
            items.append(p)
    return Prov(min(int(Prov.from_value(x)) for x in items)) if items else Prov.EXTERNAL_UNTRUSTED


derive_provenance = meet



def can_execute_autonomous(provenance: Union[int, str, Provenance], user_verified: bool = False) -> bool:
    """
    Checks if a record's provenance is sufficiently trusted to permit autonomous L3 action.
    Requires USER_EXPLICIT (3) or explicit operator verification.
    """
    p = Provenance.from_value(provenance)
    if user_verified:
        return True
    return p == Provenance.USER_EXPLICIT


def cap_autonomy_level(
    proposed_level: int,
    provenance: Union[int, str, Provenance],
    user_verified: bool = False,
    is_tainted: bool = False,
    is_irreversible: bool = False,
) -> int:
    """
    Computes Effective Autonomy Level based on persistent provenance:
      - EXTERNAL_UNTRUSTED (0) & not verified: Capped at Level 1 (suggestion pill only)
      - Tainted, < USER_EXPLICIT, or irreversible: Capped at Level 2 (requires modal confirmation)
      - Level 3: Strictly requires USER_EXPLICIT (or user_verified), untainted, and reversible
    """
    p = Provenance.from_value(provenance)

    if p == Provenance.EXTERNAL_UNTRUSTED and not user_verified:
        cap = 1
    elif is_tainted or (p < Provenance.USER_EXPLICIT and not user_verified) or is_irreversible:
        cap = 2
    else:
        cap = 3

    return min(proposed_level, cap)

Prov = Provenance
meet = derive_provenance

__all__ = [
    "Provenance",
    "Prov",
    "derive_provenance",
    "meet",
    "can_execute_autonomous",
    "cap_autonomy_level",
]

