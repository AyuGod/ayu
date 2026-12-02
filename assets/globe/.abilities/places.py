"""
assets/globe/.abilities/places.py
Persists user-marked coordinate bookmarks (e.g. Home, Office) for voice/UI navigation.
"""

from __future__ import annotations

import difflib
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

_ROOT = Path(__file__).resolve().parents[3]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from src.core.config import GLOBE_SAVED_PLACES_JSON as SAVED_PLACES_JSON, load_json_config, save_json_config  # noqa: E402


class SavedPlacesManager:
    """Manages persistent named coordinate pins marked on the Globe."""

    def __init__(self) -> None:
        self._lock = threading.Lock()

    def _load(self) -> List[Dict[str, Any]]:
        data = load_json_config(SAVED_PLACES_JSON, default={})
        if isinstance(data, dict) and isinstance(data.get("places"), list):
            return list(data["places"])
        return []

    def _save(self, places: List[Dict[str, Any]]) -> None:
        save_json_config(SAVED_PLACES_JSON, {"places": places, "updated_at": time.time()})

    def list_places(self) -> List[Dict[str, Any]]:
        with self._lock:
            return self._load()

    def save_place(self, name: str, lat: float, lon: float, zoom: float = 16.5) -> Dict[str, Any]:
        clean = str(name or "").strip()
        if not clean:
            return {"ok": False, "error": "Place name cannot be empty."}
        key = clean.lower()
        entry = {
            "id": key.replace(" ", "_"),
            "name": clean,
            "lat": round(float(lat), 6),
            "lon": round(float(lon), 6),
            "zoom": float(zoom),
            "updated_at": time.time(),
        }
        with self._lock:
            places = [p for p in self._load() if str(p.get("name", "")).strip().lower() != key]
            places.append(entry)
            self._save(places)
        return {"ok": True, "place": entry, "places": places}

    def delete_place(self, name: str) -> Dict[str, Any]:
        key = str(name or "").strip().lower()
        with self._lock:
            places = self._load()
            next_places = [
                p for p in places
                if str(p.get("name", "")).strip().lower() != key and str(p.get("id", "")).lower() != key
            ]
            removed = len(next_places) != len(places)
            if removed:
                self._save(next_places)
        return {"ok": True, "removed": removed, "places": next_places}

    def resolve_place(self, query: str) -> Optional[Dict[str, Any]]:
        q = str(query or "").strip().lower()
        if not q:
            return None
        places = self.list_places()
        if not places:
            return None

        for p in places:
            pname = str(p.get("name", "")).strip().lower()
            if pname == q or str(p.get("id", "")).lower() == q:
                return p
        for p in places:
            pname = str(p.get("name", "")).strip().lower()
            if q in pname or (pname and pname in q):
                return p

        names = [str(p.get("name", "")).strip().lower() for p in places]
        best = difflib.get_close_matches(q, names, n=1, cutoff=0.6)
        if best:
            for p in places:
                if str(p.get("name", "")).strip().lower() == best[0]:
                    return p
        return None

