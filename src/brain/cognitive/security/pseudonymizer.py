"""
A.Y.U. Cognitive Engine v4.1 — Gazetteer-First Reversible Pseudonymizer (P-14)
══════════════════════════════════════════════════════════════════════════════
Implements hard secret scrubbing and reversible session-scoped contact pseudonymization:
  1. Irreversible Hard Secret Scrubbing:
     - Luhn-validated credit cards -> [SECRET_CARD]
     - Verhoeff-validated 12-digit Aadhaar -> [SECRET_AADHAAR]
     - Income Tax PAN cards -> [SECRET_PAN]
     - UPI Virtual Payment Addresses -> [SECRET_UPI]
     - Indian phone numbers -> [PHONE]
     - Contextual 4-8 digit OTPs / PINs -> [SECRET_OTP]
     - Private API / SSH / Cloud keys -> [SECRET_KEY]
  2. Synchronous Contact Gazetteer (< 2 ms):
     - Matches contact names, nicknames, and Romanized Indic variants (e.g. "Rahul bhai", "R. Sharma")
     - Jaro-Winkler similarity (>= 0.92)
     - Maps matches to session-scoped tokens: [PERSON_1], [PERSON_2], ...
     - Colliding / ambiguous names mapped to [PERSON_AMBIG] (fail-closed)
  3. Reversible Vault Mapping:
     - scrub(text) / restore(text)
     - scrub_and_pseudonymize(text) / detokenize(text)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Tuple, Union

from brain.cognitive.security.provenance import Prov


# =============================================================================
# 1. VALIDATORS (Luhn & Verhoeff)
# =============================================================================
def luhn_ok(digits: str) -> bool:
    """Verifies a credit card number using the Luhn mod-10 algorithm."""
    s, alt = 0, False
    for ch in reversed(digits):
        if not ch.isdigit():
            continue
        d = int(ch)
        if alt:
            d *= 2
            d = d - 9 if d > 9 else d
        s += d
        alt = not alt
    return s % 10 == 0


# Backward compatibility alias
luhn_verify = luhn_ok

_VD = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 2, 3, 4, 0, 6, 7, 8, 9, 5],
    [2, 3, 4, 0, 1, 7, 8, 9, 5, 6], [3, 4, 0, 1, 2, 8, 9, 5, 6, 7],
    [4, 0, 1, 2, 3, 9, 5, 6, 7, 8], [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
    [6, 5, 9, 8, 7, 1, 0, 4, 3, 2], [7, 6, 5, 9, 8, 2, 1, 0, 4, 3],
    [8, 7, 6, 5, 9, 3, 2, 1, 0, 4], [9, 8, 7, 6, 5, 4, 3, 2, 1, 0]
]
_VP = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 5, 7, 6, 2, 8, 3, 0, 9, 4],
    [5, 8, 0, 3, 7, 9, 6, 1, 4, 2], [8, 9, 1, 6, 0, 4, 3, 5, 2, 7],
    [9, 4, 5, 3, 1, 2, 6, 8, 7, 0], [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
    [2, 7, 9, 3, 8, 0, 6, 4, 1, 5], [7, 0, 4, 6, 9, 1, 3, 2, 5, 8]
]
_VINV = [0, 4, 3, 2, 1, 5, 6, 7, 8, 9]


def verhoeff_ok(digits: str) -> bool:
    """Verifies a 12-digit Indian Aadhaar number using the Verhoeff algorithm."""
    c = 0
    clean = re.sub(r"\D", "", digits)
    for i, ch in enumerate(reversed(clean)):
        c = _VD[c][_VP[i % 8][int(ch)]]
    return c == 0


def verhoeff_check_digit(body: str) -> str:
    """Computes the Verhoeff check digit for an 11-digit Aadhaar prefix."""
    c = 0
    clean = re.sub(r"\D", "", body)
    for i, ch in enumerate(reversed(clean)):
        c = _VD[c][_VP[(i + 1) % 8][int(ch)]]
    return str(_VINV[c])


# =============================================================================
# 2. STRING SIMILARITY (Jaro-Winkler)
# =============================================================================
def jaro_winkler(a: str, b: str, p: float = 0.1) -> float:
    """Calculates Jaro-Winkler similarity: JW = J + l*p*(1-J)."""
    a, b = a.lower(), b.lower()
    if a == b:
        return 1.0
    la, lb = len(a), len(b)
    if not la or not lb:
        return 0.0
    md = max(0, max(la, lb) // 2 - 1)
    ma, mb, m = [False] * la, [False] * lb, 0
    for i, c in enumerate(a):
        for j in range(max(0, i - md), min(i + md + 1, lb)):
            if not mb[j] and b[j] == c:
                ma[i] = mb[j] = True
                m += 1
                break
    if m == 0:
        return 0.0
    t, k = 0, 0
    for i in range(la):
        if ma[i]:
            while not mb[k]:
                k += 1
            if a[i] != b[k]:
                t += 1
            k += 1
    t = t / 2.0
    j = (m / la + m / lb + (m - t) / m) / 3.0
    l = 0
    for x, y in zip(a[:4], b[:4]):
        if x != y:
            break
        l += 1
    return j + l * p * (1.0 - j)


# Backward compatibility alias
jaro_winkler_similarity = jaro_winkler


# =============================================================================
# 3. SECRET SCRUBBING
# =============================================================================
_RE_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
_RE_KEY = re.compile(r"\b(?:(?:sk|pk|rk)-[A-Za-z0-9\-_]{16,}|AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{30,}|[A-Za-z0-9+/_=-]{40,})\b")
_RE_CARD = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")
_RE_AADHAAR = re.compile(r"(?<!\d)[2-9]\d{3}[ -]?\d{4}[ -]?\d{4}(?!\d)")
_RE_PAN = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")
_RE_OTP_A = re.compile(r"(?i)\b(otp|code|passcode|verification|pin|cvv)\b([^\d\n]{0,25})(\d{4,8})\b")
_RE_OTP_B = re.compile(r"(?i)\b(\d{4,8})\b(\s+(?:is|as)\s+(?:your|the)\s+(?:otp|code|passcode|pin))")
_RE_VPA = re.compile(r"\b[\w.\-]{2,}@[a-zA-Z]{2,15}\b(?!\.[a-zA-Z])")
_RE_PHONE = re.compile(r"(?<!\d)(?:\+91[\s-]?|0)?[6-9]\d{9}(?!\d)")


def scrub_secrets(text: str) -> Tuple[str, Dict[str, int]]:
    """
    Irreversible removal of secrets with Luhn/Verhoeff validators to minimize false positives.
    Returns: (scrubbed_text, count_by_tag)
    """
    counts: Dict[str, int] = {}

    def bump(k: str) -> None:
        counts[k] = counts.get(k, 0) + 1

    def sub_validated(rx: re.Pattern, s: str, tag: str, ok_fn) -> str:
        def f(m: re.Match) -> str:
            d = re.sub(r"\D", "", m.group(0))
            if ok_fn(d):
                bump(tag)
                return f"[SECRET_{tag}]"
            return m.group(0)
        return rx.sub(f, s)

    t = text
    t = _RE_EMAIL.sub(lambda m: (bump("EMAIL"), "[EMAIL]")[1], t)
    t = _RE_KEY.sub(lambda m: (bump("KEY"), "[SECRET_KEY]")[1], t)
    t = sub_validated(_RE_CARD, t, "CARD", lambda d: 13 <= len(d) <= 19 and luhn_ok(d))
    t = sub_validated(_RE_AADHAAR, t, "AADHAAR", lambda d: len(d) == 12 and verhoeff_ok(d))
    t = _RE_PAN.sub(lambda m: (bump("PAN"), "[SECRET_PAN]")[1], t)
    t = _RE_OTP_A.sub(lambda m: (bump("OTP"), f"{m.group(1)}{m.group(2)}[SECRET_OTP]")[1], t)
    t = _RE_OTP_B.sub(lambda m: (bump("OTP"), f"[SECRET_OTP]{m.group(2)}")[1], t)
    t = _RE_VPA.sub(lambda m: (bump("UPI"), "[SECRET_UPI]")[1], t)
    t = _RE_PHONE.sub(lambda m: (bump("PHONE"), "[PHONE]")[1], t)
    return t, counts


# =============================================================================
# 4. CONTACT GAZETTEER & REVERSIBLE PSEUDONYMIZER
# =============================================================================
@dataclass
class ContactProfile:
    contact_id: str
    primary_name: str
    aliases: List[str] = field(default_factory=list)


class ContactGazetteer:
    """In-memory gazetteer for rapid (< 2ms) contact alias matching."""
    def __init__(self, similarity_threshold: float = 0.92):
        self.similarity_threshold = similarity_threshold
        self.profiles: Dict[str, ContactProfile] = {}
        self._all_alias_lookup: Dict[str, str] = {}

    def register_contact(self, contact_id: str, primary_name: str, aliases: Optional[List[str]] = None) -> None:
        alias_list = aliases or []
        profile = ContactProfile(contact_id=contact_id, primary_name=primary_name, aliases=alias_list)
        self.profiles[contact_id] = profile
        for name in [primary_name] + alias_list:
            norm = name.strip().lower()
            if norm:
                self._all_alias_lookup[norm] = contact_id

    def match_entity(self, text_token: str) -> Optional[str]:
        norm = text_token.strip().lower()
        if not norm or len(norm) < 3:
            return None
        if norm in self._all_alias_lookup:
            return self._all_alias_lookup[norm]
        best_match: Optional[str] = None
        best_score = 0.0
        for alias, cid in self._all_alias_lookup.items():
            score = jaro_winkler(norm, alias)
            if score > best_score:
                best_score = score
                best_match = cid
        if best_score >= self.similarity_threshold and best_match:
            return best_match
        return None


class Pseudonymizer:
    """
    Unified hard-secret scrubber and reversible gazetteer token vault (P-14).
    Supports initialization with either an alias dictionary or ContactGazetteer.
    """
    def __init__(
        self,
        aliases_or_gazetteer: Optional[Union[Dict[str, List[str]], ContactGazetteer]] = None,
        jw_threshold: float = 0.92,
        *,
        gazetteer: Optional[ContactGazetteer] = None,
    ):
        source_arg = gazetteer if gazetteer is not None else aliases_or_gazetteer
        self.jw = jw_threshold
        self.vault: Dict[str, str] = {}
        self._tok_of: Dict[str, str] = {}

        if isinstance(source_arg, ContactGazetteer):
            self.gazetteer = source_arg
            raw_aliases: Dict[str, List[str]] = {}
            for cid, prof in source_arg.profiles.items():
                raw_aliases[cid] = [prof.primary_name] + prof.aliases
            self.aliases = raw_aliases
        elif isinstance(source_arg, dict):
            self.aliases = source_arg
            self.gazetteer = ContactGazetteer(similarity_threshold=jw_threshold)
            for cid, names in source_arg.items():
                if names:
                    self.gazetteer.register_contact(cid, names[0], names[1:])
        else:
            self.aliases = {}
            self.gazetteer = ContactGazetteer(similarity_threshold=jw_threshold)

        flat = sorted(((a, c) for c, al in self.aliases.items() for a in al), key=lambda x: -len(x[0]))
        self._flat = flat
        self._rx = re.compile(r"(?i)(?<!\w)(?:%s)(?!\w)" % "|".join(re.escape(a) for a, _ in flat)) if flat else None
        self._alias_cid = {a.lower(): c for a, c in flat}

    def _token(self, cid: str, surface: str) -> str:
        if cid not in self._tok_of:
            self._tok_of[cid] = f"[PERSON_{len(self._tok_of) + 1}]"
        tok = self._tok_of[cid]
        self.vault.setdefault(tok, surface)
        return tok

    def scrub(self, text: str) -> str:
        """Scrubs text using exact gazetteer and fuzzy Jaro-Winkler with ambiguity tokens."""
        t, _ = scrub_secrets(text)
        if self._rx:
            t = self._rx.sub(lambda m: self._token(self._alias_cid[m.group(0).lower()], m.group(0)), t)

        def fuzzy(m: re.Match) -> str:
            w = m.group(0)
            if len(w) < 5 or w.startswith("[") or (m.start() > 0 and t[m.start() - 1] == "[") or w.lower() in self._alias_cid:
                return w
            hits = {c for a, c in self._flat if jaro_winkler(w, a) >= self.jw}
            if len(hits) == 1:
                return self._token(next(iter(hits)), w)
            if len(hits) == 0 and getattr(self, "gazetteer", None) is not None:
                cid = self.gazetteer.match_entity(w)
                if cid:
                    return self._token(cid, w)
            return "[PERSON_AMBIG]" if len(hits) > 1 else w

        return re.sub(r"[A-Za-z][A-Za-z']{4,}", fuzzy, t)

    def restore(self, text: str) -> str:
        """Restores session tokens to original entity names."""
        for tok, surface in self.vault.items():
            text = text.replace(tok, surface)
        return text

    def scrub_hard_secrets(self, text: str) -> str:
        t, _ = scrub_secrets(text)
        return t

    def scrub_and_pseudonymize(
        self, text: str, existing_vault: Optional[Dict[str, str]] = None
    ) -> Tuple[str, Dict[str, str]]:
        if existing_vault:
            self.vault.update(existing_vault)
        out = self.scrub(text)
        return out, dict(self.vault)

    @staticmethod
    def detokenize(scrubbed_text: str, vault_map: Dict[str, str]) -> str:
        res = scrubbed_text
        for token, original in vault_map.items():
            res = res.replace(token, original)
        return res


@dataclass(frozen=True)
class Identity:
    """Channel-bound identity. `key` is an E.164 number / e-mail / platform id,
    NEVER a display name (display names are attacker-controlled)."""
    channel: str
    key: str

    @staticmethod
    def make(channel: str, key: str) -> "Identity":
        k = key.strip().lower()
        if re.fullmatch(r"\+?[\d\s\-()]{7,}", k):
            k = "+" + re.sub(r"\D", "", k) if k.startswith("+") else re.sub(r"\D", "", k)
        return Identity(channel, k)


class AddressBook:
    """Channel-bound contact directory with cryptographic and verified provenance mappings."""
    def __init__(self) -> None:
        self._bound: Dict[Tuple[str, str], Tuple[str, bool]] = {}
        self.aliases: Dict[str, List[str]] = {}

    def bind(self, contact_id: str, ident: Identity, verified: bool = True, aliases: Iterable[str] = ()) -> None:
        self._bound[(ident.channel, ident.key)] = (contact_id, verified)
        self.aliases.setdefault(contact_id, [])
        for a in aliases:
            if a not in self.aliases[contact_id]:
                self.aliases[contact_id].append(a)

    def contact_for(self, ident: Identity) -> Optional[str]:
        hit = self._bound.get((ident.channel, ident.key))
        return hit[0] if hit else None

    def provenance_for(self, ident: Identity) -> Prov:
        hit = self._bound.get((ident.channel, ident.key))
        return Prov.EXTERNAL_CONTACT if hit and hit[1] else Prov.EXTERNAL_UNTRUSTED

