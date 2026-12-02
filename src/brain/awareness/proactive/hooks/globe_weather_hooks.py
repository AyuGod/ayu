"""
src/brain/awareness/proactive/hooks/globe_weather_hooks.py
═══════════════════════════════════════════════════════════════════════════════
Dynamic Weather, Hazard & NASA Satellite hooks bridging `assets/globe/.abilities/`
and `src/actions/globe_satellites.py` via `src/core/config.py` paths.

Features:
  - HazardTracker (USGS Earthquakes M4.5+, NASA EONET Wildfires, Cyclones, Volcanoes)
    with haversine proximity computation to user's live coordinates.
  - WeatherAndNightProvider (RainViewer IR cloud tiles + Open-Meteo local forecast
    with TTL caching and graceful offline fallback).
  - NASA Satellite Tracking (approaching satellites near user's city/coordinates).
"""

from __future__ import annotations

import importlib.util
import json
import logging
import math
import threading
import time
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

from core.config import GLOBE_DIR
from actions.globe_satellites import (
    find_night_hemisphere_satellite,
    find_satellites_near_location,
    list_satellites,
    track_satellites,
)

logger = logging.getLogger("AYU.Proactive.Hooks.GlobeWeather")

_ABILITIES_DIR = GLOBE_DIR / ".abilities"
_WEATHER_LOCK = threading.Lock()
_WEATHER_CACHE: Dict[Tuple[float, float], Tuple[float, Dict[str, Any]]] = {}
_WEATHER_TTL_S = 900.0  # 15 minutes

_HAZARD_TRACKER_INSTANCE: Any = None
_WEATHER_PROVIDER_INSTANCE: Any = None


def _load_ability_module(module_name: str, filename: str) -> Any:
    """Safely load a module from `assets/globe/.abilities/` (dot-folder safe)."""
    target = _ABILITIES_DIR / filename
    if not target.is_file():
        raise FileNotFoundError(f"Globe ability module missing: {target}")
    spec = importlib.util.spec_from_file_location(f"ayu_globe_ability_{module_name}", str(target))
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot build module spec for {target}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def get_hazard_tracker() -> Optional[Any]:
    """Return cached singleton `HazardTracker` from `assets/globe/.abilities/hazards.py`."""
    global _HAZARD_TRACKER_INSTANCE
    if _HAZARD_TRACKER_INSTANCE is None:
        try:
            mod = _load_ability_module("hazards", "hazards.py")
            tracker_cls = getattr(mod, "HazardTracker")
            _HAZARD_TRACKER_INSTANCE = tracker_cls()
        except Exception as exc:
            logger.debug("[GlobeWeatherHooks] HazardTracker load failed: %s", exc)
    return _HAZARD_TRACKER_INSTANCE


def get_weather_provider() -> Optional[Any]:
    """Return cached singleton `WeatherAndNightProvider` from `weather_clouds.py`."""
    global _WEATHER_PROVIDER_INSTANCE
    if _WEATHER_PROVIDER_INSTANCE is None:
        try:
            mod = _load_ability_module("weather_clouds", "weather_clouds.py")
            prov_cls = getattr(mod, "WeatherAndNightProvider")
            _WEATHER_PROVIDER_INSTANCE = prov_cls()
        except Exception as exc:
            logger.debug("[GlobeWeatherHooks] WeatherAndNightProvider load failed: %s", exc)
    return _WEATHER_PROVIDER_INSTANCE


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two (lat, lon) points in kilometers."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp * 0.5) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl * 0.5) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def fetch_nearby_hazards(
    lat: Optional[float] = None,
    lon: Optional[float] = None,
    *,
    radius_km: float = 500.0,
    kind: str = "",
) -> Dict[str, Any]:
    """
    Fetch global hazards via `HazardTracker.get_all()` and annotate proximity
    against the operator's live coordinates when available.
    """
    tracker = get_hazard_tracker()
    if tracker is None:
        return {"ok": False, "error": "hazard_tracker_unavailable", "nearby": [], "all": {}}

    try:
        raw = tracker.get_all(kind=kind)
    except Exception as exc:
        return {"ok": False, "error": str(exc), "nearby": [], "all": {}}

    nearby: List[Dict[str, Any]] = []
    if lat is not None and lon is not None:
        for bucket in ("earthquakes", "wildfires", "cyclones", "volcanoes"):
            for item in raw.get(bucket, []) or []:
                try:
                    d_km = haversine_km(float(lat), float(lon), float(item["lat"]), float(item["lon"]))
                    if d_km <= radius_km:
                        enriched = dict(item)
                        enriched["distance_km"] = round(d_km, 1)
                        nearby.append(enriched)
                except Exception:
                    continue
        nearby.sort(key=lambda x: (x.get("distance_km", 99999.0), -float(x.get("mag", 0.0))))

    return {
        "ok": bool(raw.get("ok", True)),
        "counts": raw.get("counts", {}),
        "nearby": nearby,
        "all": raw,
    }


def fetch_local_weather(
    lat: float,
    lon: float,
    *,
    city: str = "",
    timeout_s: float = 6.0,
) -> Dict[str, Any]:
    """
    Fetch live local weather conditions & precipitation risk via Open-Meteo (free, no key)
    plus RainViewer radar/IR frame freshness from `WeatherAndNightProvider`.
    """
    key = (round(float(lat), 2), round(float(lon), 2))
    now = time.time()
    with _WEATHER_LOCK:
        cached = _WEATHER_CACHE.get(key)
        if cached and (now - cached[0]) < _WEATHER_TTL_S:
            return dict(cached[1])

    url = (
        f"https://api.open-meteo.com/v1/forecast?latitude={key[0]}&longitude={key[1]}"
        "&current=temperature_2m,apparent_temperature,precipitation,rain,weather_code,wind_speed_10m"
        "&hourly=precipitation_probability,weather_code&forecast_days=1"
    )
    result: Dict[str, Any] = {"ok": False, "city": city, "lat": key[0], "lon": key[1]}
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "AYU-ProactiveWeather/1.0"})
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        cur = data.get("current") or {}
        hourly = data.get("hourly") or {}
        precip_probs = [int(p or 0) for p in (hourly.get("precipitation_probability") or [])[:6]]
        w_code = int(cur.get("weather_code", 0) or 0)
        # WMO weather codes: >=95 thunderstorm, 61-82 rain/showers, 71-77 snow
        severe = w_code >= 95 or float(cur.get("wind_speed_10m", 0.0) or 0.0) >= 45.0
        rain_likely = w_code in range(51, 99) or (max(precip_probs) >= 70 if precip_probs else False)
        result = {
            "ok": True,
            "city": city,
            "lat": key[0],
            "lon": key[1],
            "temp_c": cur.get("temperature_2m"),
            "feels_like_c": cur.get("apparent_temperature"),
            "wind_kmh": cur.get("wind_speed_10m"),
            "precip_mm": cur.get("precipitation"),
            "weather_code": w_code,
            "next_6h_precip_prob_max": max(precip_probs) if precip_probs else 0,
            "rain_likely": rain_likely,
            "severe_weather": severe,
            "fetched_at": now,
        }
        # Attach RainViewer live IR satellite path status if available
        wp = get_weather_provider()
        if wp is not None and hasattr(wp, "_get_rainviewer_sat_path"):
            try:
                result["rainviewer_ir_path"] = wp._get_rainviewer_sat_path()
            except Exception:
                pass
        with _WEATHER_LOCK:
            _WEATHER_CACHE[key] = (now, result)
    except Exception as exc:
        result["error"] = str(exc)
    return result


def fetch_approaching_satellites(location: str) -> Dict[str, Any]:
    """Find NASA satellites currently approaching the operator's location."""
    if not location or not location.strip():
        return {"ok": False, "error": "missing_location", "satellites": []}
    try:
        return dict(find_satellites_near_location(location) or {})
    except Exception as exc:
        logger.debug("[GlobeWeatherHooks] Satellite proximity lookup failed: %s", exc)
        return {"ok": False, "error": str(exc), "satellites": []}


def probe_globe_weather_hooks_health() -> Dict[str, Any]:
    return {
        "abilities_dir_exists": _ABILITIES_DIR.is_dir(),
        "hazard_tracker": get_hazard_tracker() is not None,
        "weather_provider": get_weather_provider() is not None,
        "satellite_tracker": callable(find_satellites_near_location) and callable(track_satellites),
    }


__all__ = [
    "fetch_approaching_satellites",
    "fetch_local_weather",
    "fetch_nearby_hazards",
    "find_night_hemisphere_satellite",
    "find_satellites_near_location",
    "get_hazard_tracker",
    "get_weather_provider",
    "haversine_km",
    "list_satellites",
    "probe_globe_weather_hooks_health",
    "track_satellites",
]
