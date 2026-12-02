"""
src/actions/globe_satellites.py
═══════════════════════════════════════════════════════════════════════════════
A.Y.U. AI Action for Real-Time NASA Satellite Viewing & Tracking on the 3D/2D Globe.
Handles satellite catalog lookup, fuzzy name matching, and live position tracking (max 5).
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, List, Union

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_SRC_DIR = _PROJECT_ROOT / "src"
for _p in (str(_PROJECT_ROOT), str(_SRC_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from core.config import GLOBE_DIR  # noqa: E402

if str(GLOBE_DIR) not in sys.path:
    sys.path.insert(0, str(GLOBE_DIR))

from satellite_tracker import MAX_ACTIVE_SATELLITES, SatelliteTracker  # type: ignore[import-not-found]

_tracker: SatelliteTracker | None = None


def _get_tracker() -> SatelliteTracker:
    global _tracker
    if _tracker is None:
        _tracker = SatelliteTracker()
    return _tracker


def list_satellites(query: str = "") -> Dict[str, Any]:
    """List or search active NASA SSC satellites from `GLOBE_SATELLITES_JSON`."""
    tracker = _get_tracker()
    catalog = tracker.get_catalog()
    sats = catalog["satellites"]
    q = query.strip().lower()
    if q:
        sats = [
            s for s in sats
            if q in str(s.get("id", "")).lower() or q in str(s.get("name", "")).lower()
        ]
    return {
        "total": catalog["count"],
        "matched": len(sats),
        "max_tracked": MAX_ACTIVE_SATELLITES,
        "satellites": [{"id": s["id"], "name": s["name"]} for s in sats],
    }


def track_satellites(names: Union[str, List[str]]) -> Dict[str, Any]:
    """
    Resolve up to 5 spoken/typed satellite names against `GLOBE_SATELLITES_JSON`,
    update active satellites for the Globe view, and return real-time NASA SSC positions.
    """
    tracker = _get_tracker()
    if isinstance(names, str):
        raw_list = [part.strip() for part in names.replace(" and ", ",").split(",") if part.strip()]
    else:
        raw_list = [str(x).strip() for x in names if str(x).strip()]

    resolved_ids = tracker.resolve_names(raw_list)
    if not resolved_ids:
        return {
            "ok": False,
            "error": "No matching active satellites found in catalogs/satellites.json.",
            "requested": raw_list,
        }

    active_ids = tracker.set_active_ids(resolved_ids)
    tracks = tracker.get_tracks(active_ids)

    return {
        "ok": True,
        "max_tracked": MAX_ACTIVE_SATELLITES,
        "truncated": len(raw_list) > MAX_ACTIVE_SATELLITES,
        "active_ids": active_ids,
        "satellites": [
            {
                "id": s["id"],
                "name": s["name"],
                "lat": round(s["current"]["lat"], 4),
                "lon": round(s["current"]["lon"], 4),
                "alt_km": round(s["current"]["alt_km"], 1),
            }
            for s in tracks.get("satellites", [])
        ],
    }


def focus_satellite(name: str) -> Dict[str, Any]:
    """
    Validate and resolve a single satellite name against `GLOBE_SATELLITES_JSON`,
    ensure it is in the active tracked list (max 5), and return its live position.
    """
    raw = str(name or "").strip()
    if not raw:
        return {
            "ok": False,
            "error": "missing_satellite",
            "output": "Please specify a satellite name to focus on.",
        }

    tracker = _get_tracker()
    resolved = tracker.resolve_names([raw])
    if not resolved:
        return {
            "ok": False,
            "error": "satellite_not_found",
            "requested": raw,
            "output": f"Satellite '{raw}' does not exist in the NASA SSC catalog.",
        }

    target_id = resolved[0]
    active_ids = tracker.get_active_ids()
    replaced_id: str | None = None
    if target_id not in active_ids:
        if len(active_ids) >= MAX_ACTIVE_SATELLITES:
            replaced_id = active_ids[0]
            active_ids = active_ids[1:] + [target_id]
        else:
            active_ids = active_ids + [target_id]
        tracker.set_active_ids(active_ids)

    tracks = tracker.get_tracks(active_ids)
    target_sat = next((s for s in tracks.get("satellites", []) if s["id"] == target_id), None)
    if not target_sat or "current" not in target_sat:
        return {
            "ok": False,
            "error": "position_unavailable",
            "satellite_id": target_id,
            "output": f"Live position for '{target_id}' is currently unavailable from NASA SSC.",
        }

    cur = target_sat["current"]
    return {
        "ok": True,
        "satellite_id": target_sat["id"],
        "name": target_sat["name"],
        "lat": round(float(cur["lat"]), 4),
        "lon": round(float(cur["lon"]), 4),
        "alt_km": round(float(cur["alt_km"]), 1),
        "active_ids": active_ids,
        "replaced_id": replaced_id,
    }


def find_night_hemisphere_satellite(list_all: bool = False) -> Dict[str, Any]:
    """
    Search active satellites and LEO catalog candidates for satellites currently
    over Earth's night hemisphere (dot(sat_dir, sun_dir) < -0.05).
    If list_all=True, returns all matching night-hemisphere satellites; otherwise tracks & returns the best one.
    """
    import math
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    day_of_year = now.timetuple().tm_yday
    sun_lat = -23.44 * math.cos((2.0 * math.pi / 365.0) * (day_of_year + 10))
    utc_hours = now.hour + now.minute / 60.0 + now.second / 3600.0
    sun_lon = ((12.0 - utc_hours) * 15.0 + 540.0) % 360.0 - 180.0

    def _to_unit(lat: float, lon: float) -> tuple[float, float, float]:
        p, t = math.radians(lat), math.radians(lon)
        return (math.cos(p) * math.cos(t), math.sin(p), -math.cos(p) * math.sin(t))

    sx, sy, sz = _to_unit(sun_lat, sun_lon)

    tracker = _get_tracker()
    active_ids = tracker.get_active_ids()
    leo_candidates = [
        "iss", "aqua", "aura", "landsat8", "landsat9", "noaa20", "suominpp",
        "terra", "jason3", "sentinel6a", "cryosat2", "swot", "icesat2", "metopb", "metopc",
    ]
    catalog_ids = {str(s["id"]).lower() for s in tracker.get_catalog().get("satellites", [])}
    pool = list(dict.fromkeys(active_ids + [c for c in leo_candidates if c in catalog_ids]))

    night_matches: List[Dict[str, Any]] = []
    best_sat = None
    best_score = 999.0

    for i in range(0, len(pool), MAX_ACTIVE_SATELLITES):
        batch = pool[i : i + MAX_ACTIVE_SATELLITES]
        tracks = tracker.get_tracks(batch)
        for sat in tracks.get("satellites", []):
            cur = sat.get("current") or {}
            lat, lon = float(cur.get("lat", 0.0)), float(cur.get("lon", 0.0))
            alt_km = float(cur.get("alt_km", 500.0))
            ux, uy, uz = _to_unit(lat, lon)
            dot = ux * sx + uy * sy + uz * sz
            if dot < -0.05:
                night_matches.append({
                    "id": sat["id"],
                    "name": sat["name"],
                    "lat": round(lat, 4),
                    "lon": round(lon, 4),
                    "alt_km": round(alt_km, 1),
                    "night_depth": round(-dot, 3),
                })
                score = dot + (0.15 if alt_km > 3000 else 0.0)
                if score < best_score:
                    best_score = score
                    best_sat = sat
        if not list_all and best_sat and best_score < -0.25:
            break

    if list_all:
        night_matches.sort(key=lambda s: s["night_depth"], reverse=True)
        return {
            "ok": len(night_matches) > 0,
            "hemisphere": "night",
            "count": len(night_matches),
            "satellites": night_matches,
        }

    if not best_sat:
        return {
            "ok": False,
            "error": "no_night_satellite",
            "output": "Could not find an active LEO satellite in the night hemisphere right now.",
        }

    return focus_satellite(best_sat["id"])


def find_satellites_near_location(
    location: str,
    satellites: Union[str, List[str], None] = None,
) -> Dict[str, Any]:
    """
    Find LEO satellites currently near or approaching a city/country (e.g. 'India'),
    or predict when specific satellite(s) will pass closest to that location.
    Uses NASA SSC future track points to compute closest approach distance and ETA.
    """
    import math
    import time
    from datetime import datetime, timezone

    if str(GLOBE_DIR) not in sys.path:
        sys.path.insert(0, str(GLOBE_DIR))
    from tile_cache import TileCacheManager  # type: ignore[import-not-found]

    geo = TileCacheManager().geocode(location)
    results = (geo or {}).get("results") or []
    if not results:
        return {"ok": False, "error": f"Could not resolve location '{location}'."}

    t_lat = float(results[0]["lat"])
    t_lon = float(results[0]["lon"])
    t_name = str(results[0].get("name", location))

    def _hav_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
        r = 6371.0
        p1, p2 = math.radians(lat1), math.radians(lat2)
        dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
        a = math.sin(dp * 0.5) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl * 0.5) ** 2
        return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))

    tracker = _get_tracker()
    requested_list = [satellites] if isinstance(satellites, str) else list(satellites or [])
    if requested_list:
        pool = tracker.resolve_names(requested_list)
        if not pool:
            return {"ok": False, "error": f"No matching satellites found for {requested_list}."}
    else:
        leo_pool = [
            "iss", "aqua", "aura", "landsat8", "landsat9", "noaa20", "suominpp",
            "terra", "jason3", "sentinel6a", "cryosat2", "swot", "icesat2", "metopb", "metopc",
        ]
        catalog_ids = {str(s["id"]).lower() for s in tracker.get_catalog().get("satellites", [])}
        pool = list(dict.fromkeys(tracker.get_active_ids() + [c for c in leo_pool if c in catalog_ids]))

    now_ts = time.time()
    evaluated: List[Dict[str, Any]] = []
    for i in range(0, len(pool), MAX_ACTIVE_SATELLITES):
        batch = pool[i : i + MAX_ACTIVE_SATELLITES]
        tracks = tracker.get_tracks(batch)
        for sat in tracks.get("satellites", []):
            cur = sat.get("current") or {}
            c_lat, c_lon = float(cur.get("lat", 0.0)), float(cur.get("lon", 0.0))
            d_now = _hav_km(c_lat, c_lon, t_lat, t_lon)
            pts = sat.get("track") or []
            future_pts = [p for p in pts if float(p.get("ts", 0.0)) >= now_ts]
            if not future_pts and len(pts) > 4:
                future_pts = pts[len(pts) // 2 :]

            min_future_d = d_now
            best_p: Dict[str, Any] | None = None
            for p in future_pts:
                df = _hav_km(float(p["lat"]), float(p["lon"]), t_lat, t_lon)
                if df < min_future_d:
                    min_future_d = df
                    best_p = p

            eta_min = 0.0
            eta_local = ""
            eta_utc = ""
            best_lat = c_lat
            best_lon = c_lon
            if best_p is not None:
                b_ts = float(best_p.get("ts", now_ts))
                eta_min = round(max(0.0, (b_ts - now_ts) / 60.0), 1)
                eta_local = datetime.fromtimestamp(b_ts).strftime("%H:%M")
                eta_utc = datetime.fromtimestamp(b_ts, tz=timezone.utc).strftime("%H:%M UTC")
                best_lat = float(best_p.get("lat", c_lat))
                best_lon = float(best_p.get("lon", c_lon))

            passes_over = min_future_d <= 1500.0
            approaching = (min_future_d < d_now - 100.0) and (min_future_d <= 2500.0 or d_now <= 3500.0)

            evaluated.append({
                "id": sat["id"],
                "name": sat["name"],
                "lat": round(c_lat, 4),
                "lon": round(c_lon, 4),
                "alt_km": round(float(cur.get("alt_km", 0.0)), 1),
                "distance_km": round(d_now, 0),
                "closest_upcoming_km": round(min_future_d, 0),
                "closest_lat": round(best_lat, 2),
                "closest_lon": round(best_lon, 2),
                "eta_min": eta_min,
                "eta_local": eta_local,
                "eta_utc": eta_utc,
                "passes_over": passes_over,
                "approaching": approaching,
            })

    approaching_list = sorted([s for s in evaluated if s["approaching"]], key=lambda s: s["closest_upcoming_km"])
    nearest_list = sorted(evaluated, key=lambda s: s["closest_upcoming_km"])
    top = (approaching_list or nearest_list)[:5]
    return {
        "ok": True,
        "location": t_name,
        "approaching_count": len(approaching_list),
        "satellites": top,
    }
