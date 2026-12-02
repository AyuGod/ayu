"""
Real-Time NASA SSCWeb Satellite Tracker for A.Y.U. Globe.

Features:
  - Loads all active satellites from `assets/globe/catalogs/satellites.json`.
  - Fuzzy-matches user/AI satellite names to NASA SSC IDs.
  - Enforces a strict maximum of 5 concurrently tracked satellites.
  - Fetches 90-minute orbital tracks (now - 45m .. now + 45m) from NASA SSCWeb v2
    with a 60-second in-memory cache and real-time linear interpolation.
  - Shares active satellite selection via `assets/globe/.caches/active_satellites.json`
    so A.Y.U. AI voice/text actions and the Globe HUD stay synchronized.
"""

from __future__ import annotations

import difflib
import json
import logging
import math
import sys
import threading
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("AYU.Globe.Satellites")

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_SRC_DIR = _PROJECT_ROOT / "src"
for _p in (str(_PROJECT_ROOT), str(_SRC_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

try:
    from core.config import (  # type: ignore[import-not-found]
        GLOBE_ACTIVE_SATELLITES_JSON as ACTIVE_STATE_PATH,
        GLOBE_DIR,
        GLOBE_SATELLITES_JSON as CATALOG_PATH,
    )
except ImportError:
    GLOBE_DIR = Path(__file__).resolve().parent
    CATALOG_PATH = GLOBE_DIR / "catalogs" / "satellites.json"
    ACTIVE_STATE_PATH = GLOBE_DIR / ".caches" / "active_satellites.json"

MAX_ACTIVE_SATELLITES = 5
EARTH_RADIUS_KM = 6371.0
_CACHE_TTL_SEC = 60.0
_USER_AGENT = "AYU-Globe-WebGL2/1.0"

_SATELLITE_PALETTE = [
    "#22d3ee",  # Cyan
    "#f472b6",  # Pink
    "#a3e635",  # Lime
    "#fbbf24",  # Amber
    "#c084fc",  # Violet
]


def _parse_iso_ts(s: str) -> float:
    s = s.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    return datetime.fromisoformat(s).timestamp()


class SatelliteTracker:
    """Manages catalog lookup, active selection (max 5), and live NASA SSC tracks."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._catalog: List[Dict[str, Any]] = []
        self._by_id: Dict[str, Dict[str, Any]] = {}
        self._track_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
        self._load_catalog()

    def _load_catalog(self) -> None:
        if not CATALOG_PATH.is_file():
            logger.warning("Satellite catalog not found at %s", CATALOG_PATH)
            return
        try:
            payload = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
            self._catalog = list(payload.get("satellites") or [])
            self._by_id = {str(s["id"]).lower(): s for s in self._catalog if s.get("id")}
        except Exception as exc:
            logger.error("Failed to load satellite catalog: %s", exc)

    def get_catalog(self) -> Dict[str, Any]:
        return {
            "count": len(self._catalog),
            "max_tracked": MAX_ACTIVE_SATELLITES,
            "satellites": self._catalog,
        }

    def resolve_names(self, queries: List[str]) -> List[str]:
        """Fuzzy-match spoken/typed satellite names to valid SSC IDs (max 5)."""
        resolved: List[str] = []
        all_names = {str(s["name"]).lower(): str(s["id"]) for s in self._catalog if s.get("id") and s.get("name")}
        all_keys = list(self._by_id.keys()) + list(all_names.keys())

        for raw in queries:
            q = raw.strip().lower()
            if not q:
                continue
            q_norm = q.replace("-", "").replace(" ", "")
            matched_id: Optional[str] = None

            if q in self._by_id:
                matched_id = q
            elif q in all_names:
                matched_id = all_names[q]
            else:
                # Substring / normalized match
                for sat in self._catalog:
                    sid = str(sat.get("id", "")).lower()
                    sname = str(sat.get("name", "")).lower()
                    if (
                        q_norm == sid.replace("-", "")
                        or q_norm == sname.replace("-", "").replace(" ", "")
                        or q in sname
                    ):
                        matched_id = sid
                        break
                # Difflib fallback
                if not matched_id and all_keys:
                    best = difflib.get_close_matches(q, all_keys, n=1, cutoff=0.55)
                    if best:
                        k = best[0]
                        matched_id = k if k in self._by_id else all_names.get(k)

            if matched_id and matched_id not in resolved:
                resolved.append(matched_id)
            if len(resolved) >= MAX_ACTIVE_SATELLITES:
                break
        return resolved[:MAX_ACTIVE_SATELLITES]

    def get_active_ids(self) -> List[str]:
        if not ACTIVE_STATE_PATH.is_file():
            return []
        try:
            data = json.loads(ACTIVE_STATE_PATH.read_text(encoding="utf-8"))
            ids = [str(x).lower() for x in (data.get("ids") or []) if str(x).lower() in self._by_id]
            return ids[:MAX_ACTIVE_SATELLITES]
        except Exception:
            return []

    def set_active_ids(self, ids: List[str]) -> List[str]:
        clean: List[str] = []
        for raw in ids:
            sid = str(raw).strip().lower()
            if sid in self._by_id and sid not in clean:
                clean.append(sid)
            if len(clean) >= MAX_ACTIVE_SATELLITES:
                break
        ACTIVE_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        ACTIVE_STATE_PATH.write_text(
            json.dumps({"ids": clean, "updated_utc": datetime.now(timezone.utc).isoformat()}, indent=2),
            encoding="utf-8",
        )
        return clean

    def _fetch_ssc_tracks(self, ids: List[str]) -> Dict[str, Dict[str, Any]]:
        if not ids:
            return {}

        now = datetime.now(timezone.utc)
        start_dt = now - timedelta(minutes=45)
        end_dt = now + timedelta(minutes=45)
        start_str = start_dt.strftime("%Y%m%dT%H%M%SZ")
        end_str = end_dt.strftime("%Y%m%dT%H%M%SZ")
        ids_param = ",".join(urllib.parse.quote(i) for i in ids)
        url = f"https://sscweb.gsfc.nasa.gov/WS/sscr/2/locations/{ids_param}/{start_str},{end_str}/geo/"

        req = urllib.request.Request(
            url,
            headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            payload = json.loads(resp.read().decode("utf-8"))

        result_obj = payload[1]["Result"][1]
        sat_list = (result_obj.get("Data") or [None, []])[1] or []

        parsed: Dict[str, Dict[str, Any]] = {}
        now_ts = now.timestamp()

        for item in sat_list:
            sat_data = item[1] if isinstance(item, list) and len(item) > 1 else item
            if not isinstance(sat_data, dict):
                continue
            sid = str(sat_data.get("Id", "")).lower()
            coords_wrap = (sat_data.get("Coordinates") or [None, []])[1] or []
            if not coords_wrap:
                continue
            coord_obj = coords_wrap[0][1] if isinstance(coords_wrap[0], list) else coords_wrap[0]

            lats = (coord_obj.get("Latitude") or [None, []])[1] or []
            lons = (coord_obj.get("Longitude") or [None, []])[1] or []
            rads = (sat_data.get("RadialLength") or [None, []])[1] or []
            xs = (coord_obj.get("X") or [None, []])[1] or []
            ys = (coord_obj.get("Y") or [None, []])[1] or []
            zs = (coord_obj.get("Z") or [None, []])[1] or []
            times_raw = (sat_data.get("Time") or [None, []])[1] or []

            points: List[Dict[str, float]] = []
            n = min(len(lats), len(lons), len(times_raw))
            for idx in range(n):
                t_val = times_raw[idx][1] if isinstance(times_raw[idx], list) else times_raw[idx]
                ts = _parse_iso_ts(str(t_val))
                lat = float(lats[idx])
                lon = float(lons[idx])
                if lon > 180.0:
                    lon -= 360.0
                if idx < len(rads):
                    r_km = float(rads[idx])
                elif idx < len(xs) and idx < len(ys) and idx < len(zs):
                    r_km = math.sqrt(float(xs[idx]) ** 2 + float(ys[idx]) ** 2 + float(zs[idx]) ** 2)
                else:
                    r_km = EARTH_RADIUS_KM + 420.0

                points.append({
                    "ts": ts,
                    "lat": lat,
                    "lon": lon,
                    "radial_km": r_km,
                    "alt_km": max(0.0, r_km - EARTH_RADIUS_KM),
                })

            if not points:
                continue

            parsed[sid] = {
                "id": sid,
                "name": str(self._by_id.get(sid, {}).get("name", sid.upper())),
                "points": points,
                "fetched_at": now_ts,
            }
        return parsed

    @staticmethod
    def _interpolate_current(points: List[Dict[str, float]], now_ts: float) -> Dict[str, float]:
        if len(points) == 1 or now_ts <= points[0]["ts"]:
            return points[0]
        if now_ts >= points[-1]["ts"]:
            return points[-1]

        for i in range(len(points) - 1):
            a = points[i]
            b = points[i + 1]
            if a["ts"] <= now_ts <= b["ts"]:
                dt = max(1e-6, b["ts"] - a["ts"])
                t = (now_ts - a["ts"]) / dt
                # Shortest-path longitude interpolation across antimeridian
                dlon = b["lon"] - a["lon"]
                if dlon > 180.0:
                    dlon -= 360.0
                elif dlon < -180.0:
                    dlon += 360.0
                lon = a["lon"] + dlon * t
                if lon > 180.0:
                    lon -= 360.0
                elif lon < -180.0:
                    lon += 360.0
                r_km = a["radial_km"] + (b["radial_km"] - a["radial_km"]) * t
                return {
                    "ts": now_ts,
                    "lat": a["lat"] + (b["lat"] - a["lat"]) * t,
                    "lon": lon,
                    "radial_km": r_km,
                    "alt_km": max(0.0, r_km - EARTH_RADIUS_KM),
                }
        return points[-1]

    def get_tracks(self, ids: List[str]) -> Dict[str, Any]:
        """Return live interpolated position + 90m orbit track for up to 5 satellites."""
        clean_ids = []
        for raw in ids:
            sid = str(raw).strip().lower()
            if sid in self._by_id and sid not in clean_ids:
                clean_ids.append(sid)
            if len(clean_ids) >= MAX_ACTIVE_SATELLITES:
                break

        now_ts = datetime.now(timezone.utc).timestamp()
        missing: List[str] = []

        with self._lock:
            for sid in clean_ids:
                cached = self._track_cache.get(sid)
                if not cached or (now_ts - cached[0]) > _CACHE_TTL_SEC:
                    missing.append(sid)

        if missing:
            try:
                fresh = self._fetch_ssc_tracks(missing)
                with self._lock:
                    for sid, track in fresh.items():
                        self._track_cache[sid] = (now_ts, track)
            except Exception as exc:
                logger.warning("NASA SSCWeb fetch failed for %s: %s", missing, exc)

        satellites_out: List[Dict[str, Any]] = []
        with self._lock:
            for idx, sid in enumerate(clean_ids):
                cached = self._track_cache.get(sid)
                if not cached:
                    continue
                track = cached[1]
                pts = track["points"]
                cur = self._interpolate_current(pts, now_ts)
                satellites_out.append({
                    "id": sid,
                    "name": track["name"],
                    "color": _SATELLITE_PALETTE[idx % len(_SATELLITE_PALETTE)],
                    "current": cur,
                    "track": [{"ts": p["ts"], "lat": p["lat"], "lon": p["lon"], "radial_km": p["radial_km"]} for p in pts],
                })

        return {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "max_tracked": MAX_ACTIVE_SATELLITES,
            "satellites": satellites_out,
        }

