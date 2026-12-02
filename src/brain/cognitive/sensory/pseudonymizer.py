"""
Consolidated Reversible Pseudonymizer Compatibility Layer
═════════════════════════════════════════════════════
Delegates permanent secret scrubbing (Luhn, Verhoeff, OTP, API keys) directly to
`brain.cognitive.security.pseudonymizer.scrub_secrets` instead of duplicating patterns,
while preserving Greek-token compatibility (`[PERSON_ALPHA]`) for legacy callers.
"""

from __future__ import annotations

import re
import threading
from typing import Dict, List, Optional

from brain.cognitive.security.pseudonymizer import scrub_secrets


class ReversiblePseudonymizer:
    """Thread-safe reversible session pseudonymizer backed by canonical security.pseudonymizer."""

    PHONETIC_GREEK = [
        "ALPHA", "BETA", "GAMMA", "DELTA", "EPSILON", "ZETA", "ETA",
        "THETA", "IOTA", "KAPPA", "LAMBDA", "MU", "NU", "XI", "OMICRON",
        "PI", "RHO", "SIGMA", "TAU", "UPSILON", "PHI", "CHI", "PSI", "OMEGA",
    ]

    def __init__(self) -> None:
        self._entity_to_anon: Dict[str, str] = {}
        self._anon_to_entity: Dict[str, str] = {}
        self._counts: Dict[str, int] = {"PERSON": 0, "PROJECT": 0, "ORG": 0}
        self._lock = threading.RLock()

    def register_known_entities(self, people: List[str], projects: List[str], orgs: Optional[List[str]] = None) -> None:
        with self._lock:
            for p in people:
                self._get_or_create_anon(p.strip(), "PERSON")
            for prj in projects:
                self._get_or_create_anon(prj.strip(), "PROJECT")
            if orgs:
                for o in orgs:
                    self._get_or_create_anon(o.strip(), "ORG")

    def _get_or_create_anon(self, name: str, entity_type: str) -> str:
        key = name.lower()
        if key in self._entity_to_anon:
            return self._entity_to_anon[key]
        idx = self._counts.get(entity_type, 0)
        greek = self.PHONETIC_GREEK[idx % len(self.PHONETIC_GREEK)]
        suffix = f"_{idx // len(self.PHONETIC_GREEK) + 1}" if idx >= len(self.PHONETIC_GREEK) else ""
        anon = f"[{entity_type}_{greek}{suffix}]"
        self._counts[entity_type] = idx + 1
        self._entity_to_anon[key] = anon
        self._anon_to_entity[anon] = name
        return anon

    def anonymize(self, text: str) -> str:
        if not text:
            return ""
        with self._lock:
            result, _ = scrub_secrets(text)
            result = result.replace("[SECRET_KEY]", "[API_KEY_PROTECTED]").replace("[SECRET_OTP]", "[OTP_MASKED]")
            for k in sorted(self._entity_to_anon.keys(), key=len, reverse=True):
                anon = self._entity_to_anon[k]
                result = re.compile(r"\b" + re.escape(k) + r"\b", re.IGNORECASE).sub(anon, result)
            return result

    def deanonymize(self, text: str) -> str:
        if not text:
            return ""
        with self._lock:
            result = text
            for anon, original in self._anon_to_entity.items():
                result = result.replace(anon, original)
            return result
