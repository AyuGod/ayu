"""
assets/globe/.abilities/hazards.py
Live USGS Earthquakes (M4.5+ last 24h) & NASA EONET Active Wildfires (free, no API key).
"""

from __future__ import annotations

import json
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Dict, List

_USER_AGENT = "AYU-Globe-Hazards/1.0"
_EQ_TTL_SEC = 120.0
_WF_TTL_SEC = 180.0


class HazardTracker:
    """Fetches and caches live global earthquake and wildfire events."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._eq_cache: tuple[float, List[Dict[str, Any]]] | None = None
        self._wf_cache: tuple[float, List[Dict[str, Any]]] | None = None
        self._cy_cache: tuple[float, List[Dict[str, Any]]] | None = None
        self._vo_cache: tuple[float, List[Dict[str, Any]]] | None = None

    def get_earthquakes(self) -> List[Dict[str, Any]]:
        now = time.time()
        with self._lock:
            if self._eq_cache and (now - self._eq_cache[0]) < _EQ_TTL_SEC:
                return self._eq_cache[1]

        url = "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/4.5_day.geojson"
        events: List[Dict[str, Any]] = []
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": _USER_AGENT})
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            for feat in data.get("features") or []:
                props = feat.get("properties") or {}
                coords = (feat.get("geometry") or {}).get("coordinates") or []
                if len(coords) < 2:
                    continue
                ts_ms = props.get("time") or 0
                t_utc = datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc).strftime("%H:%M UTC") if ts_ms else ""
                mag = float(props.get("mag") or 4.5)
                events.append({
                    "id": str(feat.get("id", "")),
                    "category": "earthquake",
                    "title": str(props.get("title") or f"M{mag:.1f} Earthquake"),
                    "place": str(props.get("place") or "Unknown region"),
                    "mag": round(mag, 1),
                    "depth_km": round(float(coords[2]) if len(coords) > 2 else 10.0, 1),
                    "lon": float(coords[0]),
                    "lat": float(coords[1]),
                    "time_utc": t_utc,
                })
        except Exception:
            with self._lock:
                if self._eq_cache:
                    return self._eq_cache[1]
            return []

        events.sort(key=lambda e: e["mag"], reverse=True)
        with self._lock:
            self._eq_cache = (now, events)
        return events

    def get_wildfires(self) -> List[Dict[str, Any]]:
        now = time.time()
        with self._lock:
            if self._wf_cache and (now - self._wf_cache[0]) < _WF_TTL_SEC:
                return self._wf_cache[1]

        url = "https://eonet.gsfc.nasa.gov/api/v3/events?status=open&category=wildfires&limit=50"
        events: List[Dict[str, Any]] = []
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": _USER_AGENT})
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            for ev in data.get("events") or []:
                geom_list = ev.get("geometry") or []
                if not geom_list:
                    continue
                latest = geom_list[-1]
                coords = latest.get("coordinates") or []
                if len(coords) < 2 or not isinstance(coords[0], (int, float)):
                    continue
                events.append({
                    "id": str(ev.get("id", "")),
                    "category": "wildfire",
                    "title": str(ev.get("title") or "Active Wildfire"),
                    "place": str(ev.get("title") or "Active Wildfire"),
                    "mag": 1.0,
                    "lon": float(coords[0]),
                    "lat": float(coords[1]),
                    "time_utc": str(latest.get("date", ""))[:16].replace("T", " "),
                })
        except Exception:
            with self._lock:
                if self._wf_cache:
                    return self._wf_cache[1]
            return []

        with self._lock:
            self._wf_cache = (now, events)
        return events

    def _get_eonet_category(self, category_slug: str, label: str, cache_attr: str) -> List[Dict[str, Any]]:
        now = time.time()
        with self._lock:
            cached = getattr(self, cache_attr, None)
            if cached and (now - cached[0]) < _WF_TTL_SEC:
                return cached[1]

        url = f"https://eonet.gsfc.nasa.gov/api/v3/events?status=open&category={category_slug}&limit=30"
        events: List[Dict[str, Any]] = []
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": _USER_AGENT})
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            for ev in data.get("events") or []:
                geom_list = ev.get("geometry") or []
                if not geom_list:
                    continue
                latest = geom_list[-1]
                coords = latest.get("coordinates") or []
                if len(coords) < 2 or not isinstance(coords[0], (int, float)):
                    continue
                events.append({
                    "id": str(ev.get("id", "")),
                    "category": label,
                    "title": str(ev.get("title") or f"Active {label.title()}"),
                    "place": str(ev.get("title") or f"Active {label.title()}"),
                    "mag": 1.0,
                    "lon": float(coords[0]),
                    "lat": float(coords[1]),
                    "time_utc": str(latest.get("date", ""))[:16].replace("T", " "),
                })
        except Exception:
            with self._lock:
                cached = getattr(self, cache_attr, None)
                if cached:
                    return cached[1]
            return []

        with self._lock:
            setattr(self, cache_attr, (now, events))
        return events

    def get_cyclones(self) -> List[Dict[str, Any]]:
        return self._get_eonet_category("severeStorms", "cyclone", "_cy_cache")

    def get_volcanoes(self) -> List[Dict[str, Any]]:
        return self._get_eonet_category("volcanoes", "volcano", "_vo_cache")

    def get_all(self, kind: str = "") -> Dict[str, Any]:
        k = str(kind or "").strip().lower()
        if k in ("earthquake", "earthquakes"):
            eq = self.get_earthquakes()
            return {"ok": True, "earthquakes": eq, "counts": {"earthquakes": len(eq)}}
        if k in ("wildfire", "wildfires"):
            wf = self.get_wildfires()
            return {"ok": True, "wildfires": wf, "counts": {"wildfires": len(wf)}}
        if k in ("cyclone", "cyclones"):
            cy = self.get_cyclones()
            return {"ok": True, "cyclones": cy, "counts": {"cyclones": len(cy)}}
        if k in ("volcano", "volcanoes"):
            vo = self.get_volcanoes()
            return {"ok": True, "volcanoes": vo, "counts": {"volcanoes": len(vo)}}

        with ThreadPoolExecutor(max_workers=4) as pool:
            f_eq = pool.submit(self.get_earthquakes)
            f_wf = pool.submit(self.get_wildfires)
            f_cy = pool.submit(self.get_cyclones)
            f_vo = pool.submit(self.get_volcanoes)
            eq, wf, cy, vo = f_eq.result(), f_wf.result(), f_cy.result(), f_vo.result()
        return {
            "ok": True,
            "earthquakes": eq,
            "wildfires": wf,
            "cyclones": cy,
            "volcanoes": vo,
            "counts": {
                "earthquakes": len(eq),
                "wildfires": len(wf),
                "cyclones": len(cy),
                "volcanoes": len(vo),
            },
        }

