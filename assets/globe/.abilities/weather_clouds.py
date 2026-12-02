"""
assets/globe/.abilities/weather_clouds.py
Fetches and caches:
  1. Live global infrared cloud satellite tiles from RainViewer (free, no API key).
  2. Real NASA GIBS VIIRS Black Marble Night Lights tiles (free, no API key).
"""

from __future__ import annotations

import json
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Optional

_ROOT = Path(__file__).resolve().parents[3]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from src.core.config import GLOBE_CACHE_DIR  # noqa: E402

_USER_AGENT = "AYU-Globe-Weather/1.0"
_CLOUDS_DIR = GLOBE_CACHE_DIR / "clouds"
_NIGHT_DIR = GLOBE_CACHE_DIR / "nightlights"
_CLOUDS_DIR.mkdir(parents=True, exist_ok=True)
_NIGHT_DIR.mkdir(parents=True, exist_ok=True)


class WeatherAndNightProvider:
    """Provides live RainViewer IR cloud tiles and cached NASA Black Marble night-light tiles."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sat_path: Optional[str] = None
        self._sat_fetched_at = 0.0

    def _get_rainviewer_sat_path(self) -> Optional[str]:
        now = time.time()
        with self._lock:
            if self._sat_path and (now - self._sat_fetched_at) < 600.0:
                return self._sat_path

        try:
            req = urllib.request.Request(
                "https://api.rainviewer.com/public/weather-maps.json",
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
            )
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            infrared = (data.get("satellite") or {}).get("infrared") or []
            if infrared:
                path = str(infrared[-1].get("path") or "")
                if path:
                    with self._lock:
                        self._sat_path = path
                        self._sat_fetched_at = now
                    return path
        except Exception:
            pass
        with self._lock:
            return self._sat_path

    def get_cloud_tile(self, z: int, x: int, y: int) -> Optional[bytes]:
        cache_file = _CLOUDS_DIR / f"{z}_{x}_{y}.png"
        if cache_file.is_file() and (time.time() - cache_file.stat().st_mtime) < 900.0:
            return cache_file.read_bytes()

        sat_path = self._get_rainviewer_sat_path()
        if not sat_path:
            return cache_file.read_bytes() if cache_file.is_file() else None

        url = f"https://tilecache.rainviewer.com{sat_path}/512/{z}/{x}/{y}/0/0_0.png"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
            with urllib.request.urlopen(req, timeout=8) as resp:
                raw = resp.read()
            if len(raw) > 100:
                cache_file.write_bytes(raw)
                return raw
        except Exception:
            if cache_file.is_file():
                return cache_file.read_bytes()
        return None

    def get_nightlight_tile(self, z: int, x: int, y: int) -> Optional[bytes]:
        cache_file = _NIGHT_DIR / f"{z}_{x}_{y}.png"
        if cache_file.is_file() and cache_file.stat().st_size > 100:
            return cache_file.read_bytes()

        url = (
            f"https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/"
            f"VIIRS_Black_Marble/default/2016-01-01/GoogleMapsCompatible_Level8/{z}/{y}/{x}.png"
        )
        try:
            req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
            with urllib.request.urlopen(req, timeout=10) as resp:
                raw = resp.read()
            if len(raw) > 100:
                cache_file.write_bytes(raw)
                return raw
        except Exception:
            pass
        return None

