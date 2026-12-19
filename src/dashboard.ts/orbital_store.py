"""
Thread-safe Orbital Memory Card Store for A.Y.U. Dashboard.
Manages 3D orbital cards (logs, images, telemetry) and bridges updates/summons
to the WebGL2 frontend via DashWindow / LiveSessionWorker.
"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

MAX_ORBITAL_CARDS = 36

_REPO_ROOT = Path(__file__).resolve().parents[2]
_DRONZER_LOG_PATH = _REPO_ROOT / "src" / "server" / "dronzer" / "logs" / "dronzer.log"


class OrbitalCardStore:
    """In-memory store for 3D Holographic Orbital Memory Cards."""

    _instance: OrbitalCardStore | None = None
    _init_lock = threading.Lock()

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._cards: dict[str, dict[str, Any]] = {}
        self._order: list[str] = []
        self._emitters: list[Callable[[str, dict[str, Any]], None]] = []
        self._seeded = False

    @classmethod
    def get_instance(cls) -> OrbitalCardStore:
        with cls._init_lock:
            existing = getattr(sys, "_ayu_orbital_card_store", None)
            if existing is not None:
                cls._instance = existing
                return existing
            if cls._instance is None:
                cls._instance = cls()
                cls._instance.seed_defaults()
            setattr(sys, "_ayu_orbital_card_store", cls._instance)
            return cls._instance

    def register_emitter(self, fn: Callable[[str, dict[str, Any]], None]) -> None:
        with self._lock:
            if fn not in self._emitters:
                self._emitters.append(fn)

    def unregister_emitter(self, fn: Callable[[str, dict[str, Any]], None]) -> None:
        with self._lock:
            self._emitters = [e for e in self._emitters if e is not fn]

    def _broadcast(self, event_type: str, payload: dict[str, Any]) -> None:
        with self._lock:
            emitters = list(self._emitters)
        for fn in emitters:
            try:
                fn(event_type, payload)
            except Exception:
                pass

    def emit_event(self, event_type: str, payload: dict[str, Any]) -> None:
        """Public helper to broadcast an event (e.g. hud_control, hud_terminal) to connected dashboards."""
        self._broadcast(event_type, payload)

    def seed_defaults(self) -> None:
        with self._lock:
            if self._seeded:
                return
            self._seeded = True

        # 1. Seed Dronzer log card if log file exists
        dronzer_lines: list[str] = []
        try:
            if _DRONZER_LOG_PATH.exists():
                raw = _DRONZER_LOG_PATH.read_text(encoding="utf-8", errors="replace")
                dronzer_lines = [ln for ln in raw.splitlines() if ln.strip()][-80:]
        except Exception:
            pass

        if not dronzer_lines:
            dronzer_lines = [
                "[INFO] DRONZER Fleet Gateway initialized",
                "[INFO] Waiting for device telemetry or media fetch...",
            ]

        self.upsert_card(
            {
                "id": "dronzer-logs",
                "kind": "log",
                "title": "DRONZER LOGS",
                "subtitle": "src/server/dronzer/logs/dronzer.log",
                "source": "dronzer",
                "pinned": True,
                "content": {"lines": dronzer_lines},
            },
            broadcast=False,
        )

        # 2. Seed AYU Live Core Telemetry card
        self.upsert_card(
            {
                "id": "ayu-system-telemetry",
                "kind": "telemetry",
                "title": "AYU NEURAL CORE",
                "subtitle": "Live Subsystem Status",
                "source": "ayu",
                "pinned": True,
                "content": {
                    "format": "kv",
                    "body": {
                        "Engine": "Helios Dyson-Iris Core (ayu.tsx)",
                        "Bridge": "PyWebView2 + HTTP IPC",
                        "Orbital Slots": f"{MAX_ORBITAL_CARDS} Holographic Nodes",
                        "Dronzer Router": "Ready",
                    },
                },
            },
            broadcast=False,
        )

        # 3. Seed AYU Live Activity Log card
        self.upsert_card(
            {
                "id": "ayu-live-logs",
                "kind": "log",
                "title": "AYU STREAM LOGS",
                "subtitle": "Speech & Tool Pipeline",
                "source": "ayu",
                "pinned": True,
                "content": {"lines": ["[SYS] Orbital Memory Matrix online."]},
            },
            broadcast=False,
        )

    def upsert_card(self, card: dict[str, Any], broadcast: bool = True) -> dict[str, Any]:
        card_id = str(card.get("id") or f"card-{int(time.time() * 1000)}").strip()
        kind = str(card.get("kind") or "telemetry").lower()
        if kind not in ("log", "image", "telemetry", "dev_agent"):
            kind = "telemetry"

        normalized: dict[str, Any] = {
            "id": card_id,
            "kind": kind,
            "title": str(card.get("title") or card_id.upper()),
            "subtitle": str(card.get("subtitle") or ""),
            "source": str(card.get("source") or "ayu"),
            "pinned": bool(card.get("pinned", False)),
            "content": card.get("content") if isinstance(card.get("content"), dict) else {},
            "updatedAt": int(card.get("updatedAt") or time.time() * 1000),
        }

        with self._lock:
            if card_id not in self._cards:
                if len(self._order) >= MAX_ORBITAL_CARDS:
                    # Evict oldest non-pinned card
                    evict_idx = next(
                        (i for i, cid in enumerate(self._order) if not self._cards.get(cid, {}).get("pinned")),
                        0,
                    )
                    evict_id = self._order.pop(evict_idx)
                    self._cards.pop(evict_id, None)
                self._order.append(card_id)
            self._cards[card_id] = normalized

        if broadcast:
            self._broadcast("orbital_card", normalized)
        return normalized

    def append_log_line(
        self,
        card_id: str,
        line: str,
        *,
        title: str | None = None,
        subtitle: str | None = None,
        source: str = "ayu",
        max_lines: int = 250,
    ) -> dict[str, Any]:
        clean = str(line).rstrip()
        with self._lock:
            existing = self._cards.get(card_id)
            if existing and isinstance(existing.get("content"), dict):
                lines = list(existing["content"].get("lines") or [])
            else:
                lines = []
            if clean:
                lines.append(clean)
            if len(lines) > max_lines:
                lines = lines[-max_lines:]

            card = {
                "id": card_id,
                "kind": "log",
                "title": title or (existing["title"] if existing else card_id.upper()),
                "subtitle": subtitle or (existing["subtitle"] if existing else source),
                "source": source,
                "pinned": bool(existing.get("pinned", True)) if existing else True,
                "content": {"lines": lines},
            }
        return self.upsert_card(card, broadcast=True)

    def list_cards(self) -> list[dict[str, Any]]:
        with self._lock:
            return [self._cards[cid] for cid in self._order if cid in self._cards]

    def find_card(self, id_or_query: str) -> dict[str, Any] | None:
        q = str(id_or_query or "").strip().lower()
        if not q:
            return None
        with self._lock:
            if q in self._cards:
                return self._cards[q]
            # Exact case-insensitive id
            for cid, card in self._cards.items():
                if cid.lower() == q:
                    return card
            # 1. Exact phrase match across all cards first
            for cid in reversed(self._order):
                card = self._cards[cid]
                haystack = " ".join([
                    cid.lower(),
                    str(card.get("title", "")).lower(),
                    str(card.get("subtitle", "")).lower(),
                    str(card.get("source", "")).lower(),
                    str(card.get("kind", "")).lower(),
                ])
                if q in haystack:
                    return card

            # 2. Score-based token match
            best_card: dict[str, Any] | None = None
            best_score = 0
            tokens = [t for t in q.replace("_", " ").replace("-", " ").split() if t]
            for cid in reversed(self._order):
                card = self._cards[cid]
                haystack = " ".join([
                    cid.lower(),
                    str(card.get("title", "")).lower(),
                    str(card.get("subtitle", "")).lower(),
                    str(card.get("source", "")).lower(),
                    str(card.get("kind", "")).lower(),
                ])
                score = sum(1 for tok in tokens if tok in haystack)
                if score > best_score:
                    best_score = score
                    best_card = card
            return best_card

    def summon(self, id_or_query: str, *, focus_window: bool = False) -> dict[str, Any] | None:
        # Refresh dronzer.log if summoning dronzer logs
        q_low = str(id_or_query or "").lower()
        if "dronzer" in q_low and "log" in q_low and _DRONZER_LOG_PATH.exists():
            try:
                raw = _DRONZER_LOG_PATH.read_text(encoding="utf-8", errors="replace")
                lines = [ln for ln in raw.splitlines() if ln.strip()][-120:]
                if lines:
                    self.upsert_card(
                        {
                            "id": "dronzer-logs",
                            "kind": "log",
                            "title": "DRONZER LOGS",
                            "subtitle": "src/server/dronzer/logs/dronzer.log",
                            "source": "dronzer",
                            "pinned": True,
                            "content": {"lines": lines},
                        },
                        broadcast=True,
                    )
            except Exception:
                pass

        card = self.find_card(id_or_query)
        if not card:
            return None
        if focus_window:
            self._broadcast("focus_window", {"id": card["id"]})
        self._broadcast("summon_orbital_card", {"id": card["id"], "query": id_or_query})
        return card

    def dismiss(self, card_id: str | None = None) -> None:
        payload = {"id": card_id} if card_id else {}
        self._broadcast("dismiss_orbital_card", payload)


def get_orbital_store() -> OrbitalCardStore:
    return OrbitalCardStore.get_instance()
