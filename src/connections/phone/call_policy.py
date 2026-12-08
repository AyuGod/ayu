"""
Priority Call Policy & Zero-Cost Spam Filter (`calls.json`).
═══════════════════════════════════════════════════════════
Loads `.config/config/user/calls.json` (with mtime-based hot-reload) to:
  - Drop spam / telemarketer / blocked calls silently (`SILENT_RECORD`).
  - Route priority contacts (`family`, `friends`, `business`, `others`) to
    `URGENT_VOICE_INTERRUPT` so they speak immediately.
  - Route all other non-spam callers to `SOFT_VOICE_NUDGE`.
"""

from __future__ import annotations

import json
import logging
import random
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.config import PROJECT_ROOT

logger = logging.getLogger("AYU.Connections.Phone.CallPolicy")

DEFAULT_CALLS_CONFIG_PATH: Path = PROJECT_ROOT / ".config" / "config" / "user" / "calls.json"

_PRIORITY_CATEGORIES: tuple[str, ...] = ("family", "friends", "business", "others")
_DEFAULT_TELEMARKETER_PREFIXES: tuple[str, ...] = ("140", "160", "0140", "1800", "1860")
_DEFAULT_SPAM_KEYWORDS: tuple[str, ...] = (
    "suspected spam",
    "potential spam",
    "likely spam",
    "scam likely",
    "fraud",
    "telemarketer",
    "robocall",
    "spam",
)
_RE_DIGITS = re.compile(r"\D+")
_RE_REPEATED_DIGITS = re.compile(r"(\d)\1{5,}")


@dataclass(frozen=True)
class CallClassification:
    tier_name: str      # "SILENT_RECORD" | "SOFT_VOICE_NUDGE" | "URGENT_VOICE_INTERRUPT"
    category: str       # "spam" | "family" | "friends" | "business" | "others" | "unknown"
    is_spam: bool
    is_priority: bool
    reason: str
    display_name: str = ""


def normalize_phone_number(raw: str) -> str:
    """Strip non-digits and keep trailing 10 digits when longer than 10."""
    digits = _RE_DIGITS.sub("", raw or "")
    if len(digits) > 10:
        return digits[-10:]
    return digits


class CallPolicyEvaluator:
    """Hot-reloading evaluator for `.config/config/user/calls.json`."""

    def __init__(self, config_path: Path | None = None) -> None:
        self.config_path = Path(config_path) if config_path else DEFAULT_CALLS_CONFIG_PATH
        self._cached_mtime: float = -1.0
        self._config: dict[str, Any] = {}
        self._lock = threading.RLock()
        self._last_caller: dict[str, Any] | None = None

    def record_last_caller(self, sender_title: str, text_body: str = "", app_pkg: str = "") -> None:
        with self._lock:
            self._last_caller = {
                "sender_title": (sender_title or "").strip(),
                "text_body": (text_body or "").strip(),
                "app_pkg": (app_pkg or "").strip(),
                "ts": time.time(),
            }

    def get_last_caller(self) -> dict[str, Any] | None:
        with self._lock:
            return dict(self._last_caller) if self._last_caller else None

    def _default_config_skeleton(self) -> dict[str, Any]:
        return {
            "categories": {cat: [] for cat in _PRIORITY_CATEGORIES},
            "spam": {
                "ignore_suspected_spam": True,
                "ignore_telemarketer_prefixes": list(_DEFAULT_TELEMARKETER_PREFIXES),
                "blocked_numbers": [],
                "spam_keywords": list(_DEFAULT_SPAM_KEYWORDS),
            },
        }

    def _save_config(self, cfg: dict[str, Any]) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.config_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(self.config_path)
        self._config = cfg
        try:
            self._cached_mtime = self.config_path.stat().st_mtime
        except Exception:
            self._cached_mtime = -1.0

    def add_priority_contact(
        self,
        category: str,
        name: str,
        aliases: list[str] | None = None,
        numbers: list[str] | None = None,
    ) -> dict[str, Any]:
        cat = (category or "").strip().lower()
        if cat not in _PRIORITY_CATEGORIES:
            raise ValueError(f"Invalid category '{category}'. Must be one of {_PRIORITY_CATEGORIES}.")
        clean_name = (name or "").strip()
        if not clean_name:
            raise ValueError("Contact name or number is required.")

        clean_aliases = [str(a).strip() for a in (aliases or []) if str(a).strip()]
        clean_numbers = [str(n).strip() for n in (numbers or []) if str(n).strip()]
        if self._is_raw_phone_number(clean_name) and clean_name not in clean_numbers:
            clean_numbers.append(clean_name)

        with self._lock:
            cfg = self._load_if_changed() or self._default_config_skeleton()
            cats = cfg.setdefault("categories", {})
            for c in _PRIORITY_CATEGORIES:
                if not isinstance(cats.get(c), list):
                    cats[c] = []

            target_norms = {normalize_phone_number(n) for n in clean_numbers if normalize_phone_number(n)}
            name_low = clean_name.lower()

            # Remove from other categories if moving, or merge if already in target category
            existing_entry: dict[str, Any] | None = None
            for c in _PRIORITY_CATEGORIES:
                kept: list[Any] = []
                for item in cats[c]:
                    item_name = item.strip() if isinstance(item, str) else str((item or {}).get("name", "")).strip()
                    item_nums = (
                        {normalize_phone_number(str(x)) for x in (item.get("numbers") or []) if normalize_phone_number(str(x))}
                        if isinstance(item, dict)
                        else set()
                    )
                    matched = (item_name.lower() == name_low) or bool(target_norms & item_nums)
                    if matched:
                        if existing_entry is None:
                            existing_entry = (
                                {"name": item_name, "aliases": [], "numbers": []}
                                if isinstance(item, str)
                                else dict(item)
                            )
                        continue
                    kept.append(item)
                cats[c] = kept

            if existing_entry is None:
                existing_entry = {"name": clean_name, "aliases": [], "numbers": []}
            else:
                if clean_name and not self._is_raw_phone_number(clean_name):
                    existing_entry["name"] = clean_name

            cur_aliases = [str(a).strip() for a in (existing_entry.get("aliases") or []) if str(a).strip()]
            for a in clean_aliases:
                if a.lower() not in {x.lower() for x in cur_aliases}:
                    cur_aliases.append(a)
            existing_entry["aliases"] = cur_aliases

            cur_nums = [str(n).strip() for n in (existing_entry.get("numbers") or []) if str(n).strip()]
            cur_norms = {normalize_phone_number(n) for n in cur_nums if normalize_phone_number(n)}
            for n in clean_numbers:
                nn = normalize_phone_number(n)
                if nn and nn not in cur_norms:
                    cur_nums.append(n)
                    cur_norms.add(nn)
            existing_entry["numbers"] = cur_nums

            if existing_entry not in cats[cat]:
                cats[cat].append(existing_entry)

            self._save_config(cfg)
            return dict(existing_entry)

    def remove_priority_contact(self, name_or_number: str) -> bool:
        target = (name_or_number or "").strip()
        if not target:
            return False
        t_low = target.lower()
        t_norm = normalize_phone_number(target)
        removed = False
        with self._lock:
            cfg = self._load_if_changed()
            cats = cfg.get("categories") if isinstance(cfg.get("categories"), dict) else {}
            for c in _PRIORITY_CATEGORIES:
                entries = cats.get(c)
                if not isinstance(entries, list):
                    continue
                kept: list[Any] = []
                for item in entries:
                    if self._matches_contact(item, t_low, t_low, {t_norm} if t_norm else set()):
                        removed = True
                        continue
                    kept.append(item)
                cats[c] = kept
            if removed:
                self._save_config(cfg)
        return removed

    def block_spam_caller(self, identifier: str) -> str:
        ident = (identifier or "").strip()
        if not ident:
            raise ValueError("Caller name or number is required.")
        with self._lock:
            cfg = self._load_if_changed() or self._default_config_skeleton()
            spam = cfg.setdefault("spam", {})
            if self._is_raw_phone_number(ident):
                blocked = spam.setdefault("blocked_numbers", [])
                norm = normalize_phone_number(ident)
                if norm and norm not in {normalize_phone_number(str(b)) for b in blocked}:
                    blocked.append(ident)
                mode = "blocked_numbers"
            else:
                kws = spam.setdefault("spam_keywords", list(_DEFAULT_SPAM_KEYWORDS))
                if ident.lower() not in {str(k).strip().lower() for k in kws}:
                    kws.append(ident.lower())
                mode = "spam_keywords"
            self._save_config(cfg)
            return mode

    def list_contacts(self) -> dict[str, Any]:
        with self._lock:
            cfg = self._load_if_changed()
            cats = cfg.get("categories") if isinstance(cfg.get("categories"), dict) else {}
            return {c: list(cats.get(c) or []) for c in _PRIORITY_CATEGORIES}

    def _load_if_changed(self) -> dict[str, Any]:
        try:
            if not self.config_path.is_file():
                self._config = {}
                self._cached_mtime = -1.0
                return self._config
            mtime = self.config_path.stat().st_mtime
            if mtime != self._cached_mtime:
                data = json.loads(self.config_path.read_text(encoding="utf-8"))
                self._config = data if isinstance(data, dict) else {}
                self._cached_mtime = mtime
        except Exception as exc:
            logger.debug("[CallPolicy] Failed to load %s: %s", self.config_path, exc)
        return self._config

    @staticmethod
    def _is_raw_phone_number(text: str) -> bool:
        t = (text or "").strip()
        if not t:
            return False
        return not any(ch.isalpha() for ch in t) and len(_RE_DIGITS.sub("", t)) >= 5

    @staticmethod
    def _entry_alias_or_name(entry: Any) -> str:
        if isinstance(entry, str):
            return entry.strip()
        if isinstance(entry, dict):
            aliases = [
                str(a).strip()
                for a in (entry.get("aliases") or [])
                if isinstance(a, str) and a.strip()
            ]
            if aliases:
                return random.choice(aliases)
            raw_name = entry.get("name")
            if isinstance(raw_name, str) and raw_name.strip():
                return raw_name.strip()
        return ""

    @staticmethod
    def _extract_raw_numbers(text: str) -> list[str]:
        candidates = re.findall(r"[+\d][\d\s\-()]{4,}\d", text or "")
        return [c.strip() for c in candidates if len(_RE_DIGITS.sub("", c)) >= 5]

    @staticmethod
    def _matches_contact(entry: Any, sender_lower: str, body_lower: str, caller_nums: set[str]) -> bool:
        if isinstance(entry, str):
            tok = entry.strip().lower()
            if not tok:
                return False
            return tok in sender_lower or tok in body_lower

        if not isinstance(entry, dict):
            return False

        names: list[str] = []
        raw_name = entry.get("name")
        if isinstance(raw_name, str) and raw_name.strip():
            names.append(raw_name.strip().lower())
        aliases = entry.get("aliases") or []
        if isinstance(aliases, list):
            for a in aliases:
                if isinstance(a, str) and a.strip():
                    names.append(a.strip().lower())

        for n in names:
            if n in sender_lower or n in body_lower:
                return True

        numbers = entry.get("numbers") or []
        if isinstance(numbers, list) and caller_nums:
            for num in numbers:
                norm = normalize_phone_number(str(num))
                if norm and norm in caller_nums:
                    return True
        return False

    def classify(self, sender_title: str, text_body: str = "") -> CallClassification:
        cfg = self._load_if_changed()
        sender = (sender_title or "").strip()
        body = (text_body or "").strip()
        sender_lower = sender.lower()
        body_lower = body.lower()
        combined_lower = f"{sender_lower} {body_lower}".strip()

        raw_nums = self._extract_raw_numbers(f"{sender} {body}")
        caller_nums = {normalize_phone_number(n) for n in raw_nums if normalize_phone_number(n)}
        raw_digit_strs = [_RE_DIGITS.sub("", n) for n in raw_nums]

        # 1. Spam & telemarketer checks (highest precedence)
        spam_cfg = cfg.get("spam") if isinstance(cfg.get("spam"), dict) else {}
        ignore_spam = bool(spam_cfg.get("ignore_suspected_spam", True))
        if ignore_spam:
            keywords = spam_cfg.get("spam_keywords") or _DEFAULT_SPAM_KEYWORDS
            for kw in keywords:
                k = str(kw).strip().lower()
                if k and k in combined_lower:
                    return CallClassification(
                        tier_name="SILENT_RECORD",
                        category="spam",
                        is_spam=True,
                        is_priority=False,
                        reason=f"spam_keyword:{k}",
                    )

            prefixes = spam_cfg.get("ignore_telemarketer_prefixes") or _DEFAULT_TELEMARKETER_PREFIXES
            for digits in raw_digit_strs:
                stripped = digits.lstrip("0")
                norm = normalize_phone_number(digits)
                for pfx in prefixes:
                    p = str(pfx).strip()
                    if p and (digits.startswith(p) or stripped.startswith(p) or norm.startswith(p)):
                        return CallClassification(
                            tier_name="SILENT_RECORD",
                            category="spam",
                            is_spam=True,
                            is_priority=False,
                            reason=f"telemarketer_prefix:{p}",
                        )
                if _RE_REPEATED_DIGITS.search(digits):
                    return CallClassification(
                        tier_name="SILENT_RECORD",
                        category="spam",
                        is_spam=True,
                        is_priority=False,
                        reason="repeated_digit_pattern",
                    )

        blocked = spam_cfg.get("blocked_numbers") or []
        if isinstance(blocked, list) and caller_nums:
            for b in blocked:
                bn = normalize_phone_number(str(b))
                if bn and bn in caller_nums:
                    return CallClassification(
                        tier_name="SILENT_RECORD",
                        category="spam",
                        is_spam=True,
                        is_priority=False,
                        reason="blocked_number",
                    )

        # 2. Priority categories (family, friends, business, others)
        categories = cfg.get("categories") if isinstance(cfg.get("categories"), dict) else {}
        for cat in _PRIORITY_CATEGORIES:
            entries = categories.get(cat) or []
            if not isinstance(entries, list):
                continue
            for entry in entries:
                if self._matches_contact(entry, sender_lower, body_lower, caller_nums):
                    disp = self._entry_alias_or_name(entry) or sender
                    return CallClassification(
                        tier_name="URGENT_VOICE_INTERRUPT",
                        category=cat,
                        is_spam=False,
                        is_priority=True,
                        reason=f"priority_{cat}",
                        display_name=disp,
                    )

        # 3. Default non-priority, non-spam caller
        return CallClassification(
            tier_name="SOFT_VOICE_NUDGE",
            category="unknown",
            is_spam=False,
            is_priority=False,
            reason="non_priority",
            display_name=sender,
        )


_default_evaluator: CallPolicyEvaluator | None = None


def get_call_policy_evaluator() -> CallPolicyEvaluator:
    global _default_evaluator
    if _default_evaluator is None:
        _default_evaluator = CallPolicyEvaluator()
    return _default_evaluator


def classify_call(sender_title: str, text_body: str = "") -> CallClassification:
    """Classify an incoming call using `.config/config/user/calls.json`."""
    return get_call_policy_evaluator().classify(sender_title, text_body)


def record_last_caller(sender_title: str, text_body: str = "", app_pkg: str = "") -> None:
    """Record the most recent incoming caller for 'add this contact' voice commands."""
    get_call_policy_evaluator().record_last_caller(sender_title, text_body, app_pkg)


def get_last_caller() -> dict[str, Any] | None:
    """Return the most recent incoming caller metadata, if any."""
    return get_call_policy_evaluator().get_last_caller()
