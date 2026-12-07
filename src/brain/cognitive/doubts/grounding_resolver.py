"""
src/brain/cognitive/doubts/grounding_resolver.py
═══════════════════════════════════════════════════════════════════════════════
Dynamic, Multi-Domain Grounding Engine for A.Y.U.
Resolves and verifies entities across Filesystem, Applications, Devices,
Contacts, and Commands.

Guarantees:
- Never executes blind unverified assumptions.
- Differentiates "Container Missing" from "File Missing".
- High Confidence (>= 0.88) -> Auto-Correct.
- Doubt Band (0.45 <= C < 0.88) or Multiple Matches -> Triggers Spoken Clarification.
- Low Confidence (< 0.45) -> Honest Not-Found reporting.
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import difflib
import enum
import ipaddress
import logging
import os
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from helpers.ai.learning.mistake_vault import MistakeVault

logger = logging.getLogger("AYU.Cognitive.Doubts.Grounding")

_GENERIC_DEVICE_ALIASES: frozenset[str] = frozenset({
    "phone",
    "my phone",
    "android",
    "mobile",
    "device",
    "default",
    "handset",
})


class GroundingDecision(enum.Enum):
    EXACT_MATCH = "EXACT_MATCH"
    AUTO_CORRECT = "AUTO_CORRECT"
    DOUBT = "DOUBT"
    NOT_FOUND = "NOT_FOUND"


class GroundingResult:
    decision: GroundingDecision
    original_target: str
    resolved_target: str
    confidence: float
    entity_type: str
    candidates: list[tuple[str, float]]
    explanation: str

    def __init__(
        self,
        decision: GroundingDecision,
        original_target: str,
        resolved_target: str,
        confidence: float,
        entity_type: str,
        candidates: list[tuple[str, float]] | None = None,
        explanation: str = "",
    ):
        self.decision = decision
        self.original_target = original_target
        self.resolved_target = resolved_target
        self.confidence = confidence
        self.entity_type = entity_type
        self.candidates = candidates or []
        self.explanation = explanation

    def __repr__(self) -> str:
        return (
            f"<GroundingResult decision={self.decision.value} "
            f"original='{self.original_target}' resolved='{self.resolved_target}' "
            f"conf={self.confidence:.2f} candidates={len(self.candidates)}>"
        )


_SLUG_TRANS = str.maketrans("", "", "-_. \t\r\n")
_SPLIT_TRANS = str.maketrans("-_.", "   ")
_PHONE_STRIP_TRANS = str.maketrans("", "", " -()\t")


def _split_tokens(text: str) -> list[str]:
    return [t for t in (text or "").lower().translate(_SPLIT_TRANS).split() if t]


def normalize_slug(text: str) -> str:
    """Strips hyphens, underscores, spaces, dots, and lowercases for exact structural match."""
    return (text or "").translate(_SLUG_TRANS).lower()


def _semantic_similarity_if_loaded(c1: str, c2: str) -> float:
    """Optional cross-lingual cosine similarity using already-loaded multilingual-e5-small (0ms if unloaded)."""
    try:
        from brain.cognitive.memory import embedder as _emb_mod

        inst = getattr(_emb_mod, "_DEFAULT_EMBEDDER", None)
        if inst is None:
            return 0.0
        v1 = inst.embed(c1)
        v2 = inst.embed(c2)
        if v1 is None or v2 is None:
            return 0.0
        dot = float(sum(a * b for a, b in zip(v1, v2)))
        return max(0.0, min(1.0, (dot + 1.0) * 0.5))
    except Exception:
        return 0.0


def compute_similarity(s1: str, s2: str) -> float:
    """
    Computes a composite dynamic similarity score between two strings:
    - Exact character case-insensitive match: 1.0
    - Exact normalized slug match (delimiters differ): 1.0
    - Dotted acronym vs bare word (e.g. 'A.Y.U' vs 'ayu'): 0.82 (DOUBT band, avoids blind auto-rewrite)
    - Token sort match: 0.95
    - Levenshtein ratio + cross-lingual semantic blend: 0.0 - 1.0
    """
    c1 = (s1 or "").strip()
    c2 = (s2 or "").strip()
    if not c1 or not c2:
        return 0.0

    if c1.lower() == c2.lower():
        return 1.0

    n1 = normalize_slug(c1)
    n2 = normalize_slug(c2)
    if n1 == n2:
        # Check if one is a dotted acronym and the other is a bare word (e.g. 'A.Y.U' vs 'ayu')
        if ("." in c1) != ("." in c2) and len(n1) <= 4 and (c1.count(".") >= 2 or c2.count(".") >= 2):
            return 0.82
        return 1.0

    # Token sort comparison (e.g. "youtube video" vs "video_youtube")
    tokens1 = sorted(_split_tokens(c1))
    tokens2 = sorted(_split_tokens(c2))
    if tokens1 and tokens1 == tokens2:
        return 0.95

    # Levenshtein sequence matcher ratio
    seq_ratio = difflib.SequenceMatcher(None, n1, n2).ratio()
    if seq_ratio < 0.55 and (not c1.isascii() or not c2.isascii()):
        sem = _semantic_similarity_if_loaded(c1, c2)
        if sem > seq_ratio:
            seq_ratio = sem
    return round(seq_ratio, 3)


# ── Pluggable Domain Grounding Providers ──────────────────────────────────────

class GroundingProvider(Protocol):
    def can_ground(self, target: str, entity_type: str | None = None) -> bool: ...
    def ground(self, target: str, entity_type: str | None = None) -> GroundingResult: ...


class PathGroundingProvider:
    """Dynamic Filesystem and Directory Grounding Provider."""

    def can_ground(self, target: str, entity_type: str | None = None) -> bool:
        if (entity_type or "").upper().strip() in ("DIRECTORY", "FILE", "PATH"):
            return True
        clean = (target or "").strip()
        is_win_drive = len(clean) >= 3 and clean[0].isalpha() and clean[1] == ":" and clean[2] in ("/", "\\")
        if is_win_drive or "/" in clean or "\\" in clean:
            return True
        return False

    def ground(self, target: str, entity_type: str | None = None) -> GroundingResult:
        raw_target = (target or "").strip()
        raw_path = Path(raw_target)
        etype = (entity_type or "").upper().strip() or None

        # 1. Exact physical check (respecting requested entity type)
        if raw_path.exists():
            if etype == "DIRECTORY" and not raw_path.is_dir():
                parent = raw_path.parent
                missing_parts = [raw_path.name]
            elif etype == "FILE" and not raw_path.is_file():
                parent = raw_path.parent
                missing_parts = [raw_path.name]
            else:
                return GroundingResult(
                    decision=GroundingDecision.EXACT_MATCH,
                    original_target=raw_target,
                    resolved_target=str(raw_path.resolve()),
                    confidence=1.0,
                    entity_type="DIRECTORY" if raw_path.is_dir() else "FILE",
                    explanation="Physical path verified on filesystem.",
                )
        else:
            # 2. Dynamic Ancestor Walking: Find nearest valid parent directory
            parent = raw_path.parent
            missing_parts = [raw_path.name]
            while not parent.exists() and parent != parent.parent:
                missing_parts.insert(0, parent.name)
                parent = parent.parent

        if not parent.exists():
            return GroundingResult(
                decision=GroundingDecision.NOT_FOUND,
                original_target=raw_target,
                resolved_target=raw_target,
                confidence=0.0,
                entity_type="PATH",
                explanation=f"Ancestor path '{parent}' does not exist on this drive.",
            )

        # 3. Step through missing parts from existing parent
        current_dir = parent
        accumulated_confidence = 1.0
        final_candidates: list[tuple[str, float]] = []

        for part in missing_parts:
            try:
                all_entries = list(current_dir.iterdir())
                if etype == "DIRECTORY":
                    candidates = [p.name for p in all_entries if p.is_dir()]
                    if not candidates:
                        candidates = [p.name for p in all_entries]
                elif etype == "FILE":
                    candidates = [p.name for p in all_entries if p.is_file()]
                    if not candidates:
                        candidates = [p.name for p in all_entries]
                else:
                    candidates = [p.name for p in all_entries]
            except Exception as e:
                return GroundingResult(
                    decision=GroundingDecision.NOT_FOUND,
                    original_target=raw_target,
                    resolved_target=str(current_dir),
                    confidence=0.0,
                    entity_type="PATH",
                    explanation=f"Cannot read directory contents of '{current_dir}': {e}",
                )

            if not candidates:
                return GroundingResult(
                    decision=GroundingDecision.NOT_FOUND,
                    original_target=raw_target,
                    resolved_target=str(current_dir),
                    confidence=0.0,
                    entity_type="PATH",
                    explanation=f"Directory '{current_dir}' is completely empty.",
                )

            scored = [(c, compute_similarity(part, c)) for c in candidates]
            scored.sort(key=lambda x: x[1], reverse=True)
            best_cand, best_score = scored[0]
            final_candidates = [(str(current_dir / c), s) for c, s in scored[:5]]

            # Content Liveness Probe: Check if candidate is an empty directory husk
            cand_path = current_dir / best_cand
            is_empty_husk = False
            if cand_path.is_dir():
                try:
                    with os.scandir(cand_path) as it:
                        item_count = sum(1 for e in it if not e.name.startswith("."))
                    if item_count == 0:
                        is_empty_husk = True
                except OSError:
                    pass

            if (
                is_empty_husk
                and best_score >= 0.88
                and (normalize_slug(part) != normalize_slug(best_cand) or best_score < 0.95)
            ):
                best_score = 0.82

            if best_score >= 0.88:
                current_dir = current_dir / best_cand
                accumulated_confidence = min(accumulated_confidence, best_score)
            elif 0.45 <= best_score < 0.88:
                return GroundingResult(
                    decision=GroundingDecision.DOUBT,
                    original_target=raw_target,
                    resolved_target=str(current_dir / best_cand),
                    confidence=best_score,
                    entity_type="DIRECTORY" if (current_dir / best_cand).is_dir() else "FILE",
                    candidates=final_candidates,
                    explanation=(
                        f"Found close matches for '{part}' in '{current_dir}' (note: target is empty husk)."
                        if is_empty_husk
                        else f"Found close matches for '{part}' in '{current_dir}'."
                    ),
                )
            else:
                return GroundingResult(
                    decision=GroundingDecision.NOT_FOUND,
                    original_target=raw_target,
                    resolved_target=str(current_dir),
                    confidence=best_score,
                    entity_type="PATH",
                    candidates=final_candidates,
                    explanation=f"No matching entry found for '{part}' in '{current_dir}'.",
                )

        resolved_str = str(current_dir.resolve())
        return GroundingResult(
            decision=GroundingDecision.AUTO_CORRECT,
            original_target=raw_target,
            resolved_target=resolved_str,
            confidence=accumulated_confidence,
            entity_type="DIRECTORY" if current_dir.is_dir() else "FILE",
            candidates=final_candidates,
            explanation=f"Auto-grounded to '{resolved_str}' based on structural match.",
        )


class AppGroundingProvider:
    """Dynamic Application, Process, and Executable Grounding Provider."""

    def can_ground(self, target: str, entity_type: str | None = None) -> bool:
        if (entity_type or "").upper().strip() in ("APP", "PROCESS", "EXECUTABLE"):
            return True
        if entity_type is not None and (entity_type or "").upper().strip() not in ("", "GENERAL"):
            return False
        clean = (target or "").strip().lower()
        if "/" not in clean and "\\" not in clean and (clean.endswith(".exe") or len(clean.split()) <= 3):
            return True
        return False

    def ground(self, target: str, entity_type: str | None = None) -> GroundingResult:
        raw_target = (target or "").strip()
        clean = raw_target.lower()
        if clean.endswith(".exe"):
            clean = clean[:-4]

        known_apps = {
            "code": "Code.exe",
            "vscode": "Code.exe",
            "visual studio code": "Code.exe",
            "chrome": "chrome.exe",
            "google chrome": "chrome.exe",
            "spotify": "Spotify.exe",
            "notepad": "notepad.exe",
            "calc": "calc.exe",
            "calculator": "calc.exe",
            "terminal": "wt.exe",
            "powershell": "powershell.exe",
            "cmd": "cmd.exe",
        }

        if clean in known_apps:
            return GroundingResult(
                decision=GroundingDecision.AUTO_CORRECT,
                original_target=raw_target,
                resolved_target=known_apps[clean],
                confidence=1.0,
                entity_type="APP",
                explanation=f"Resolved known application '{raw_target}' to '{known_apps[clean]}'.",
            )

        scored = [(app_name, exe, compute_similarity(clean, app_name)) for app_name, exe in known_apps.items()]
        scored.sort(key=lambda x: x[2], reverse=True)
        _, best_exe, best_score = scored[0]

        candidates = [(exe, score) for _, exe, score in scored[:3]]

        if best_score >= 0.88:
            return GroundingResult(
                decision=GroundingDecision.AUTO_CORRECT,
                original_target=raw_target,
                resolved_target=best_exe,
                confidence=best_score,
                entity_type="APP",
                candidates=candidates,
                explanation=f"Auto-grounded app '{raw_target}' to '{best_exe}'.",
            )
        elif 0.45 <= best_score < 0.88:
            return GroundingResult(
                decision=GroundingDecision.DOUBT,
                original_target=raw_target,
                resolved_target=best_exe,
                confidence=best_score,
                entity_type="APP",
                candidates=candidates,
                explanation=f"Ambiguous application match for '{raw_target}'.",
            )
        else:
            return GroundingResult(
                decision=GroundingDecision.NOT_FOUND,
                original_target=raw_target,
                resolved_target=raw_target,
                confidence=best_score,
                entity_type="APP",
                candidates=candidates,
                explanation=f"Could not find matching application for '{raw_target}'.",
            )


class DeviceGroundingProvider:
    """Dynamic Local ADB Device Grounding Provider."""

    _DEVICE_TYPES: frozenset[str] = frozenset({"DEVICE", "PHONE", "ADB_DEVICE", "SERIAL"})

    def __init__(
        self,
        adb_timeout_s: float = 1.5,
        list_devices_fn: Callable[[], list[dict[str, Any]]] | None = None,
    ):
        self.adb_timeout_s = max(0.2, float(adb_timeout_s))
        self._list_devices_fn = list_devices_fn

    def can_ground(self, target: str, entity_type: str | None = None) -> bool:
        etype = (entity_type or "").upper().strip()
        if etype in self._DEVICE_TYPES:
            return True
        if etype and etype not in ("GENERAL",):
            return False
        clean = (target or "").strip()
        if ":" in clean:
            host, _, port = clean.rpartition(":")
            if port.isdigit():
                try:
                    ipaddress.ip_address(host.strip("[]"))
                    return True
                except ValueError:
                    pass
        low = clean.lower()
        if low.startswith("emulator-") and low[len("emulator-"):].isdigit():
            return True
        if low.startswith("adb:"):
            return True
        return False

    @staticmethod
    def _parse_adb_devices_output(stdout: str) -> list[dict[str, Any]]:
        devices: list[dict[str, Any]] = []
        for raw_line in (stdout or "").splitlines():
            line = raw_line.strip()
            if not line or line.lower().startswith("list of devices"):
                continue
            parts = line.split()
            if len(parts) < 2 or parts[1] != "device":
                continue
            serial = parts[0]
            labels: list[str] = [serial]
            for token in parts[2:]:
                if ":" in token:
                    k, v = token.split(":", 1)
                    if k in ("model", "device", "product") and v:
                        labels.append(v)
                        spaced = v.replace("_", " ").strip()
                        if spaced and spaced not in labels:
                            labels.append(spaced)
            devices.append({"serial": serial, "labels": labels})
        return devices

    def _list_adb_devices(self) -> list[dict[str, Any]]:
        if self._list_devices_fn is not None:
            try:
                raw = self._list_devices_fn() or []
                norm: list[dict[str, Any]] = []
                for item in raw:
                    if isinstance(item, str):
                        norm.append({"serial": item, "labels": [item]})
                    elif isinstance(item, dict) and item.get("serial"):
                        serial = str(item["serial"])
                        labels = list(item.get("labels") or [serial])
                        if serial not in labels:
                            labels.insert(0, serial)
                        if item.get("model"):
                            m = str(item["model"])
                            labels.extend([m, m.replace("_", " ")])
                        norm.append({"serial": serial, "labels": labels})
                return norm
            except Exception as exc:
                logger.debug("[DeviceGrounding] Custom device lister failed: %s", exc)
                return []

        try:
            from brain.cognitive.sensory import adb_phone_daemon

            adb_bin = adb_phone_daemon.resolve_adb_binary()
        except Exception as exc:
            logger.debug("[DeviceGrounding] resolve_adb_binary error: %s", exc)
            return []

        if not adb_bin:
            return []

        try:
            res = subprocess.run(
                [adb_bin, "devices", "-l"],
                capture_output=True,
                text=True,
                timeout=self.adb_timeout_s,
                shell=False,
            )
            if res.returncode != 0:
                return []
            return self._parse_adb_devices_output(res.stdout)
        except Exception as exc:
            logger.debug("[DeviceGrounding] adb devices query failed: %s", exc)
            return []

    def ground(self, target: str, entity_type: str | None = None) -> GroundingResult:
        raw_target = (target or "").strip()
        if raw_target.lower().startswith("adb:"):
            raw_target = raw_target[4:].strip()

        devices = self._list_adb_devices()
        if not devices:
            return GroundingResult(
                decision=GroundingDecision.NOT_FOUND,
                original_target=target,
                resolved_target=raw_target,
                confidence=0.0,
                entity_type="DEVICE",
                explanation="No online local ADB devices found.",
            )

        # Generic alias ("phone", "my phone", "device", etc.)
        if raw_target.lower() in _GENERIC_DEVICE_ALIASES:
            if len(devices) == 1:
                serial = devices[0]["serial"]
                return GroundingResult(
                    decision=GroundingDecision.AUTO_CORRECT,
                    original_target=target,
                    resolved_target=serial,
                    confidence=0.92,
                    entity_type="DEVICE",
                    candidates=[(serial, 0.92)],
                    explanation=f"Resolved '{raw_target}' to sole online ADB device '{serial}'.",
                )
            cands = [(d["serial"], 0.65) for d in devices[:5]]
            return GroundingResult(
                decision=GroundingDecision.DOUBT,
                original_target=target,
                resolved_target=devices[0]["serial"],
                confidence=0.65,
                entity_type="DEVICE",
                candidates=cands,
                explanation=f"Multiple online ADB devices found ({len(devices)}); clarification needed.",
            )

        # Exact serial check
        for dev in devices:
            if raw_target.lower() == dev["serial"].lower():
                return GroundingResult(
                    decision=GroundingDecision.EXACT_MATCH,
                    original_target=target,
                    resolved_target=dev["serial"],
                    confidence=1.0,
                    entity_type="DEVICE",
                    candidates=[(dev["serial"], 1.0)],
                    explanation=f"Verified online ADB device '{dev['serial']}'.",
                )

        # Score against serials and model/device labels
        q_slug = normalize_slug(raw_target)
        scored: list[tuple[str, float]] = []
        for dev in devices:
            best_lbl_score = 0.0
            for lbl in dev["labels"]:
                sc = compute_similarity(raw_target, lbl)
                lbl_slug = normalize_slug(lbl)
                if len(q_slug) >= 3 and q_slug in lbl_slug and sc < 0.72:
                    sc = 0.72
                if sc > best_lbl_score:
                    best_lbl_score = sc
            scored.append((dev["serial"], round(best_lbl_score, 3)))

        scored.sort(key=lambda x: x[1], reverse=True)
        best_serial, best_score = scored[0]
        top_candidates = scored[:5]

        # Ambiguous if multiple devices match closely
        if len(scored) >= 2 and scored[1][1] >= 0.45 and (best_score - scored[1][1]) <= 0.10:
            return GroundingResult(
                decision=GroundingDecision.DOUBT,
                original_target=target,
                resolved_target=best_serial,
                confidence=min(best_score, 0.80),
                entity_type="DEVICE",
                candidates=top_candidates,
                explanation=f"Multiple ADB devices match '{raw_target}'.",
            )

        if best_score >= 0.88:
            return GroundingResult(
                decision=GroundingDecision.AUTO_CORRECT,
                original_target=target,
                resolved_target=best_serial,
                confidence=best_score,
                entity_type="DEVICE",
                candidates=top_candidates,
                explanation=f"Auto-grounded device '{raw_target}' to online ADB serial '{best_serial}'.",
            )
        if 0.45 <= best_score < 0.88:
            return GroundingResult(
                decision=GroundingDecision.DOUBT,
                original_target=target,
                resolved_target=best_serial,
                confidence=best_score,
                entity_type="DEVICE",
                candidates=top_candidates,
                explanation=f"Ambiguous ADB device match for '{raw_target}'.",
            )
        return GroundingResult(
            decision=GroundingDecision.NOT_FOUND,
            original_target=target,
            resolved_target=raw_target,
            confidence=best_score,
            entity_type="DEVICE",
            candidates=top_candidates,
            explanation=f"No online ADB device matched '{raw_target}'.",
        )


@dataclass
class _ContactRecord:
    canonical: str
    aliases: set[str] = field(default_factory=set)
    identity_keys: set[str] = field(default_factory=set)


class ContactGroundingProvider:
    """Dynamic Contact Grounding Provider backed by Cognitive AddressBook and MGC contacts."""

    _CONTACT_TYPES: frozenset[str] = frozenset({"CONTACT", "RECIPIENT", "PERSON", "SENDER"})

    def __init__(
        self,
        address_book: Any | None = None,
        contacts: list[dict[str, Any]] | dict[str, list[str]] | None = None,
        cognitive_db_path: str | Path | None = None,
        mgc_db_path: str | Path | None = None,
        contacts_loader: Callable[[], list[dict[str, Any]]] | None = None,
    ):
        self._address_book = address_book
        self._contacts = contacts
        self._cognitive_db_path = Path(cognitive_db_path) if cognitive_db_path else None
        self._mgc_db_path = Path(mgc_db_path) if mgc_db_path else None
        self._contacts_loader = contacts_loader

    def can_ground(self, target: str, entity_type: str | None = None) -> bool:
        etype = (entity_type or "").upper().strip()
        if etype in self._CONTACT_TYPES:
            return True
        if etype and etype not in ("GENERAL",):
            return False
        clean = (target or "").strip()
        if "@" in clean and "." in clean and " " not in clean:
            return True
        compact = clean.translate(_PHONE_STRIP_TRANS)
        if compact.startswith("+") and compact[1:].isdigit() and 7 <= len(compact[1:]) <= 15:
            return True
        return False

    @staticmethod
    def _merge_contact(
        bucket: dict[str, _ContactRecord],
        canonical: str,
        aliases: list[str] | None = None,
        identity_keys: list[str] | None = None,
    ) -> None:
        c = (canonical or "").strip()
        if not c:
            return
        k = c.lower()
        entry = bucket.get(k)
        if entry is None:
            entry = _ContactRecord(canonical=c)
            bucket[k] = entry
        for a in aliases or ():
            a_s = str(a).strip()
            if a_s and a_s.lower() != k:
                entry.aliases.add(a_s)
        for ik in identity_keys or ():
            ik_s = str(ik).strip()
            if ik_s:
                entry.identity_keys.add(ik_s)
                if ik_s.lower() != k:
                    entry.aliases.add(ik_s)

    def _ingest_address_book(self, bucket: dict[str, _ContactRecord], book: Any) -> None:
        if book is None:
            return
        aliases_map = getattr(book, "aliases", None)
        if isinstance(aliases_map, dict):
            for cid, al_list in aliases_map.items():
                self._merge_contact(bucket, str(cid), aliases=list(al_list or ()))
        bound_map = getattr(book, "_bound", None)
        if isinstance(bound_map, dict):
            for (_chan, ident_key), val in bound_map.items():
                cid = val[0] if isinstance(val, (tuple, list)) and val else str(val)
                self._merge_contact(bucket, str(cid), identity_keys=[str(ident_key)])

    def _resolve_cognitive_db_path(self) -> Path | None:
        if self._cognitive_db_path is not None:
            return self._cognitive_db_path
        try:
            from brain.cognitive.core.config import get_cognitive_config

            cfg = get_cognitive_config()
            if getattr(cfg, "db_path", None):
                p = Path(str(cfg.db_path))
                if str(p) != ":memory:" and p.is_file():
                    return p
        except Exception:
            pass
        fallback = Path(__file__).resolve().parents[1] / "cognitive.db"
        return fallback if fallback.is_file() else None

    def _resolve_mgc_db_path(self) -> Path | None:
        if self._mgc_db_path is not None:
            return self._mgc_db_path
        try:
            from mgc import mgcfile

            p = mgcfile.get_mgc_dir() / "messages.db"
            if p.is_file():
                return p
        except Exception:
            pass
        return None

    def _load_contacts(self) -> list[_ContactRecord]:
        bucket: dict[str, _ContactRecord] = {}

        # 1. Explicit loader callback
        if self._contacts_loader is not None:
            try:
                for item in self._contacts_loader() or ():
                    if isinstance(item, dict):
                        canon = str(item.get("canonical") or item.get("contact_id") or item.get("name") or "")
                        aliases = list(item.get("aliases") or ())
                        ikeys = [str(item["identity_key"])] if item.get("identity_key") else []
                        if item.get("key"):
                            ikeys.append(str(item["key"]))
                        self._merge_contact(bucket, canon, aliases=aliases, identity_keys=ikeys)
            except Exception as exc:
                logger.debug("[ContactGrounding] contacts_loader failed: %s", exc)

        # 2. Explicit static contacts config
        if isinstance(self._contacts, dict):
            for cid, al in self._contacts.items():
                self._merge_contact(bucket, str(cid), aliases=list(al or ()))
        elif isinstance(self._contacts, list):
            for item in self._contacts:
                if isinstance(item, str):
                    self._merge_contact(bucket, item)
                elif isinstance(item, dict):
                    canon = str(item.get("canonical") or item.get("contact_id") or item.get("name") or "")
                    aliases = list(item.get("aliases") or ())
                    ikeys = [str(item["identity_key"])] if item.get("identity_key") else []
                    if item.get("key"):
                        ikeys.append(str(item["key"]))
                    self._merge_contact(bucket, canon, aliases=aliases, identity_keys=ikeys)

        # 3. Explicit or already-active Cognitive AddressBook
        self._ingest_address_book(bucket, self._address_book)
        bridge_mod = sys.modules.get("core.cognitive_bridge")
        bridge_inst = getattr(bridge_mod, "_BRIDGE_INSTANCE", None) if bridge_mod else None
        if bridge_inst is not None:
            cog = getattr(bridge_inst, "cognitive", None)
            eng = getattr(cog, "engine", None)
            self._ingest_address_book(bucket, getattr(eng, "book", None))
        eng_mod = sys.modules.get("brain.cognitive.core.engine")
        eng_inst = getattr(eng_mod, "_COGNITIVE_ENGINE_INSTANCE", None) if eng_mod else None
        if eng_inst is not None:
            self._ingest_address_book(bucket, getattr(eng_inst, "book", None))

        # 4. Cognitive DB known_contacts (read-only, non-creating)
        cog_db = self._resolve_cognitive_db_path()
        if cog_db is not None and cog_db.is_file():
            try:
                conn = sqlite3.connect(f"file:{cog_db}?mode=ro", uri=True, timeout=0.4)
                try:
                    rows = conn.execute(
                        "SELECT identity_key, contact_id FROM known_contacts LIMIT 500"
                    ).fetchall()
                    for ikey, cid in rows:
                        self._merge_contact(bucket, str(cid), identity_keys=[str(ikey)])
                finally:
                    conn.close()
            except Exception as exc:
                logger.debug("[ContactGrounding] cognitive.db read note: %s", exc)

        # 5. MGC messages.db distinct senders (read-only, non-creating)
        mgc_db = self._resolve_mgc_db_path()
        if mgc_db is not None and mgc_db.is_file():
            try:
                conn = sqlite3.connect(f"file:{mgc_db}?mode=ro", uri=True, timeout=0.4)
                try:
                    rows = conn.execute(
                        "SELECT DISTINCT sender_name, sender_id FROM messages WHERE sender_name != '' LIMIT 500"
                    ).fetchall()
                    for sname, sid in rows:
                        ikeys = [str(sid)] if sid else []
                        self._merge_contact(bucket, str(sname), identity_keys=ikeys)
                finally:
                    conn.close()
            except Exception as exc:
                logger.debug("[ContactGrounding] mgc messages.db read note: %s", exc)

        return list(bucket.values())

    def ground(self, target: str, entity_type: str | None = None) -> GroundingResult:
        raw_target = (target or "").strip()
        if not raw_target:
            return GroundingResult(
                decision=GroundingDecision.NOT_FOUND,
                original_target=target,
                resolved_target="",
                confidence=0.0,
                entity_type="CONTACT",
                explanation="Empty contact target.",
            )

        contacts = self._load_contacts()
        if not contacts:
            return GroundingResult(
                decision=GroundingDecision.NOT_FOUND,
                original_target=target,
                resolved_target=raw_target,
                confidence=0.0,
                entity_type="CONTACT",
                explanation="No contacts found in Cognitive AddressBook or MGC.",
            )

        q_low = raw_target.lower()
        q_slug = normalize_slug(raw_target)

        # Exact identity key check (phone number / email / platform id already valid)
        for entry in contacts:
            for ik in entry.identity_keys:
                if q_low == ik.lower():
                    return GroundingResult(
                        decision=GroundingDecision.EXACT_MATCH,
                        original_target=target,
                        resolved_target=raw_target,
                        confidence=1.0,
                        entity_type="CONTACT",
                        candidates=[(entry.canonical, 1.0)],
                        explanation=f"Verified contact identity '{raw_target}' ({entry.canonical}).",
                    )

        # Exact canonical name check
        exact_canon_hits = [e for e in contacts if e.canonical.lower() == q_low]
        if len(exact_canon_hits) == 1:
            canon = exact_canon_hits[0].canonical
            return GroundingResult(
                decision=GroundingDecision.EXACT_MATCH,
                original_target=target,
                resolved_target=canon,
                confidence=1.0,
                entity_type="CONTACT",
                candidates=[(canon, 1.0)],
                explanation=f"Exact contact match '{canon}'.",
            )

        # Score all contacts across canonical name + aliases
        scored: list[tuple[str, float, bool]] = []
        for entry in contacts:
            canon = entry.canonical
            all_names = [canon] + sorted(entry.aliases)
            best_sc = 0.0
            exact_alias = False
            for name in all_names:
                if name.lower() == q_low:
                    best_sc = 1.0
                    exact_alias = True
                    break
                sc = compute_similarity(raw_target, name)
                name_tokens = _split_tokens(name)
                if q_slug and q_low in name_tokens and sc < 0.78:
                    sc = 0.78
                if sc > best_sc:
                    best_sc = sc
            scored.append((canon, round(best_sc, 3), exact_alias))

        scored.sort(key=lambda x: x[1], reverse=True)
        best_canon, best_score, best_exact_alias = scored[0]
        top_candidates = [(c, s) for c, s, _ in scored[:5]]

        # Check ambiguity: multiple exact alias matches or close fuzzy matches
        if len(scored) >= 2 and scored[1][1] >= 0.45:
            if (best_exact_alias and scored[1][2]) or (best_score - scored[1][1] <= 0.12 and best_score < 1.0):
                return GroundingResult(
                    decision=GroundingDecision.DOUBT,
                    original_target=target,
                    resolved_target=best_canon,
                    confidence=min(best_score, 0.80),
                    entity_type="CONTACT",
                    candidates=top_candidates,
                    explanation=f"Multiple contacts match '{raw_target}'.",
                )

        if best_score >= 0.88:
            return GroundingResult(
                decision=GroundingDecision.AUTO_CORRECT,
                original_target=target,
                resolved_target=best_canon,
                confidence=best_score,
                entity_type="CONTACT",
                candidates=top_candidates,
                explanation=f"Auto-grounded contact '{raw_target}' to '{best_canon}'.",
            )
        if 0.45 <= best_score < 0.88:
            return GroundingResult(
                decision=GroundingDecision.DOUBT,
                original_target=target,
                resolved_target=best_canon,
                confidence=best_score,
                entity_type="CONTACT",
                candidates=top_candidates,
                explanation=f"Ambiguous contact match for '{raw_target}'.",
            )
        return GroundingResult(
            decision=GroundingDecision.NOT_FOUND,
            original_target=target,
            resolved_target=raw_target,
            confidence=best_score,
            entity_type="CONTACT",
            candidates=top_candidates,
            explanation=f"No matching contact found for '{raw_target}'.",
        )


# ── Unified Grounding Resolver ────────────────────────────────────────────────

class GroundingResolver:
    """Master Grounding Coordinator with pluggable domain providers and vault cache."""

    def __init__(self, vault: MistakeVault | None = None):
        self.vault = vault or MistakeVault()
        self.providers: list[GroundingProvider] = [
            PathGroundingProvider(),
            DeviceGroundingProvider(),
            ContactGroundingProvider(),
            AppGroundingProvider(),
        ]

    def register_provider(self, provider: GroundingProvider) -> None:
        """Extends the resolver with new domain-specific providers."""
        self.providers.insert(0, provider)

    def resolve(
        self,
        raw_target: str,
        entity_type: str | None = None,
    ) -> GroundingResult:
        """
        Main entry point for resolving any target entity:
        1. Fast check in MistakeVault for vaccinated/known aliases.
        2. Query registered GroundingProviders.
        3. Return GroundingResult with decision, confidence, and candidates.
        """
        clean_target = (raw_target or "").strip()
        if not clean_target:
            return GroundingResult(
                decision=GroundingDecision.NOT_FOUND,
                original_target="",
                resolved_target="",
                confidence=0.0,
                entity_type="UNKNOWN",
                explanation="Empty target provided.",
            )

        etype_norm = (entity_type or "").upper().strip()
        skip_vault_for_live_device = (
            etype_norm in ("DEVICE", "PHONE", "ADB_DEVICE", "SERIAL")
            and clean_target.lower() in _GENERIC_DEVICE_ALIASES
        )

        # 1. Vaccine Vault Lookup (< 1ms)
        if not skip_vault_for_live_device:
            cached = self.vault.lookup_alias(clean_target, entity_type=entity_type)
            if cached:
                return GroundingResult(
                    decision=GroundingDecision.AUTO_CORRECT,
                    original_target=clean_target,
                    resolved_target=cached.canonical_value,
                    confidence=cached.confidence,
                    entity_type=cached.entity_type,
                    explanation=f"Resolved via vaccinated alias in learning.db (source: {cached.source}, tier: {cached.trust_tier}).",
                )

        # 2. Delegate to appropriate Grounding Provider
        for provider in self.providers:
            if provider.can_ground(clean_target, entity_type=entity_type):
                result = provider.ground(clean_target, entity_type=entity_type)
                if result.decision == GroundingDecision.AUTO_CORRECT and not skip_vault_for_live_device:
                    try:
                        self.vault.record_alias(
                            raw_alias=clean_target,
                            canonical_value=result.resolved_target,
                            entity_type=result.entity_type,
                            source="AUTONOMOUS_GROUNDING",
                            confidence=min(result.confidence, 0.80),
                            trust_tier="PROVISIONAL",
                        )
                    except Exception as e:
                        logger.debug("[GroundingResolver] Could not cache auto-grounded alias: %s", e)
                return result

        return GroundingResult(
            decision=GroundingDecision.NOT_FOUND,
            original_target=clean_target,
            resolved_target=clean_target,
            confidence=0.0,
            entity_type=entity_type or "GENERIC",
            explanation=f"No grounding provider available for target '{clean_target}'.",
        )


__all__ = [
    "AppGroundingProvider",
    "ContactGroundingProvider",
    "DeviceGroundingProvider",
    "GroundingDecision",
    "GroundingProvider",
    "GroundingResolver",
    "GroundingResult",
    "PathGroundingProvider",
    "compute_similarity",
    "normalize_slug",
]
