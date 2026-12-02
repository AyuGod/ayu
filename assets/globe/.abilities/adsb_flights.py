"""
assets/globe/.abilities/adsb_flights.py
Live ADS-B Aircraft Tracking via api.adsb.lol (no API key required) with 10s cache.
"""

from __future__ import annotations

import json
import math
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional

_USER_AGENT = "AYU-Globe-ADSB/1.0"
_CACHE_TTL_SEC = 10.0


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp * 0.5) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl * 0.5) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


class FlightTracker:
    """Fetches and caches live ADS-B aircraft near a geographic coordinate."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cache: Dict[str, tuple[float, List[Dict[str, Any]]]] = {}
        self._route_cache: Dict[str, tuple[float, Optional[Dict[str, Any]]]] = {}

    def get_flights(
        self,
        lat: float,
        lon: float,
        dist_nm: int = 220,
        limit: int = 120,
    ) -> Dict[str, Any]:
        dist_nm = max(25, min(250, int(dist_nm)))
        key = f"{round(lat, 1)}:{round(lon, 1)}:{dist_nm}"
        now = time.time()

        with self._lock:
            cached = self._cache.get(key)
            if cached and (now - cached[0]) < _CACHE_TTL_SEC:
                return {"ok": True, "cached": True, "count": len(cached[1]), "flights": cached[1][:limit]}

        url = f"https://api.adsb.lol/v2/lat/{lat:.4f}/lon/{lon:.4f}/dist/{dist_nm}"
        flights: List[Dict[str, Any]] = []
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": _USER_AGENT})
            with urllib.request.urlopen(req, timeout=8) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            for ac in payload.get("ac") or []:
                ac_lat = ac.get("lat")
                ac_lon = ac.get("lon")
                if ac_lat is None or ac_lon is None:
                    continue
                alt_raw = ac.get("alt_baro", ac.get("alt_geom", 0))
                try:
                    alt_ft = 0.0 if alt_raw == "ground" else float(alt_raw or 0)
                except (TypeError, ValueError):
                    alt_ft = 0.0
                callsign = str(ac.get("flight") or ac.get("r") or ac.get("hex") or "UNKNOWN").strip()
                flights.append({
                    "hex": str(ac.get("hex", "")).strip().lower(),
                    "callsign": callsign,
                    "lat": float(ac_lat),
                    "lon": float(ac_lon),
                    "alt_ft": round(alt_ft, 0),
                    "alt_km": round(alt_ft * 0.0003048, 2),
                    "speed_kts": round(float(ac.get("gs") or 0.0), 1),
                    "track_deg": float(ac.get("track") or 0.0),
                    "type": str(ac.get("t") or "").strip(),
                })
        except Exception as exc:
            with self._lock:
                if key in self._cache:
                    prev = self._cache[key][1]
                    return {"ok": True, "cached": True, "stale": True, "count": len(prev), "flights": prev[:limit]}
            return {"ok": False, "error": str(exc), "count": 0, "flights": []}

        with self._lock:
            self._cache[key] = (now, flights)

        return {"ok": True, "cached": False, "count": len(flights), "flights": flights[:limit]}

    def find_nearest_flight(
        self,
        lat: float,
        lon: float,
        dist_nm: int = 250,
        callsign_query: str = "",
    ) -> Optional[Dict[str, Any]]:
        res = self.get_flights(lat=lat, lon=lon, dist_nm=dist_nm, limit=250)
        flights = res.get("flights") or []
        if not flights:
            return None

        q = callsign_query.strip().lower()
        if q:
            matched = [f for f in flights if q in f["callsign"].lower() or q == f["hex"]]
            if matched:
                flights = matched

        best = min(flights, key=lambda f: _haversine_km(lat, lon, f["lat"], f["lon"]))
        return {
            **best,
            "distance_km": round(_haversine_km(lat, lon, best["lat"], best["lon"]), 1),
        }

    def get_flight_route(self, callsign: str) -> Optional[Dict[str, Any]]:
        """Look up origin/destination airports for a flight callsign via adsbdb.com (no key)."""
        cs = str(callsign or "").strip().upper()
        if not cs or cs == "UNKNOWN" or len(cs) < 3:
            return None

        now = time.time()
        with self._lock:
            cached = self._route_cache.get(cs)
            if cached and (now - cached[0]) < 1800.0:
                return cached[1]

        url = f"https://api.adsbdb.com/v0/callsign/{cs}"
        route_info: Optional[Dict[str, Any]] = None
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": _USER_AGENT})
            with urllib.request.urlopen(req, timeout=4) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            fr = (data.get("response") or {}).get("flightroute") or {}
            orig = fr.get("origin") or {}
            dest = fr.get("destination") or {}
            if orig.get("latitude") is not None and dest.get("latitude") is not None:
                route_info = {
                    "callsign": cs,
                    "airline": str((fr.get("airline") or {}).get("name") or ""),
                    "origin": {
                        "iata": str(orig.get("iata_code") or orig.get("icao_code") or ""),
                        "name": str(orig.get("name") or ""),
                        "city": str(orig.get("municipality") or ""),
                        "country": str(orig.get("country_name") or ""),
                        "lat": float(orig["latitude"]),
                        "lon": float(orig["longitude"]),
                    },
                    "destination": {
                        "iata": str(dest.get("iata_code") or dest.get("icao_code") or ""),
                        "name": str(dest.get("name") or ""),
                        "city": str(dest.get("municipality") or ""),
                        "country": str(dest.get("country_name") or ""),
                        "lat": float(dest["latitude"]),
                        "lon": float(dest["longitude"]),
                    },
                }
        except Exception:
            route_info = None

        with self._lock:
            self._route_cache[cs] = (now, route_info)
        return route_info

    def find_flights_matching(
        self,
        destination_query: str = "",
        origin_query: str = "",
        search_lat: float = 28.6139,
        search_lon: float = 77.2090,
        limit: int = 8,
    ) -> List[Dict[str, Any]]:
        """Find live flights in the target airspace matching destination and/or origin."""
        dq = str(destination_query or "").strip().lower()
        oq = str(origin_query or "").strip().lower()
        if not dq and not oq:
            return []
        res = self.get_flights(lat=search_lat, lon=search_lon, dist_nm=250, limit=50)
        flights = [f for f in (res.get("flights") or []) if f.get("callsign") and len(f["callsign"]) >= 4]
        if not flights:
            return []

        def _check(fl: Dict[str, Any]) -> Optional[Dict[str, Any]]:
            rt = self.get_flight_route(fl["callsign"])
            if not rt:
                return None
            dest = rt["destination"]
            orig = rt["origin"]
            dest_hay = f"{dest['iata']} {dest['city']} {dest['name']} {dest['country']}".lower()
            orig_hay = f"{orig['iata']} {orig['city']} {orig['name']} {orig['country']}".lower()
            if dq and dq not in dest_hay:
                return None
            if oq and oq not in orig_hay:
                return None
            return {"flight": fl, "route": rt}

        matches: List[Dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=8) as pool:
            for m in pool.map(_check, flights[:32]):
                if m is not None:
                    matches.append(m)
                    if len(matches) >= limit:
                        break
        return matches

    def find_flight_to_destination(
        self,
        destination_query: str,
        search_lat: float,
        search_lon: float,
    ) -> Optional[Dict[str, Any]]:
        matches = self.find_flights_matching(
            destination_query=destination_query,
            search_lat=search_lat,
            search_lon=search_lon,
            limit=1,
        )
        return matches[0] if matches else None

