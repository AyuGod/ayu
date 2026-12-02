"""
Disk-backed Slippy Map Tile Cache & Geocoding Proxy for A.Y.U. Globe.

Caches fetched raster tiles under `assets/globe/.caches/<style>/<z>/<x>/<y>.<ext>`
so repeated pans and zooms load instantaneously from disk without hitting upstream APIs.

Supported styles:
  - dark      : Mapbox dark-v11 (or CartoDB Dark Matter fallback)
  - street    : Mapbox streets-v12 (or OpenStreetMap fallback)
  - satellite : Mapbox satellite-v9 (or Esri World Imagery fallback)
  - hybrid    : Mapbox satellite-streets-v12 (or Esri World Imagery fallback)
"""

from __future__ import annotations

import io
import json
import logging
import os
import re
import shutil
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import sys

_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from src.core.config import GLOBE_CACHE_DIR as CACHE_ROOT, GLOBE_DIR

logger = logging.getLogger("AYU.Globe.TileCache")

CACHE_ROOT.mkdir(parents=True, exist_ok=True)

VALID_STYLES = ("dark", "street", "satellite", "hybrid")
MAX_STYLE_CACHE_BYTES = 15 * 1024 * 1024  # 15 MB max disk cache per mode/style

_MAPBOX_STYLE_IDS: Dict[str, str] = {
    "dark": "mapbox/dark-v11",
    "street": "mapbox/streets-v12",
    "satellite": "mapbox/satellite-v9",
    "hybrid": "mapbox/satellite-streets-v12",
}

_EXT_MAP: Dict[str, str] = {
    "dark": "png",
    "street": "png",
    "satellite": "jpg",
    "hybrid": "jpg",
}

_MIME_MAP: Dict[str, str] = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
}

_USER_AGENT = "AYU-Globe-WebGL2/1.0 (+https://github.com/ayu)"


def _find_project_root() -> Path:
    current = GLOBE_DIR
    for parent in [current] + list(current.parents):
        if (parent / ".env").is_file() or (parent / "pyproject.toml").is_file():
            return parent
    return current


def get_mapbox_token() -> str:
    """Resolve Mapbox access token from environment or project .env file."""
    token = (
        os.environ.get("MAPBOX_API_KEY")
        or os.environ.get("MAPBOX_ACCESS_TOKEN")
        or ""
    ).strip()
    if token:
        return token

    env_file = _find_project_root() / ".env"
    if env_file.is_file():
        try:
            for raw_line in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                if k in ("MAPBOX_API_KEY", "MAPBOX_ACCESS_TOKEN"):
                    val = v.strip().strip('"').strip("'")
                    if val:
                        return val
        except Exception as exc:
            logger.debug("Could not read .env for Mapbox key: %s", exc)
    return ""


class TileCacheManager:
    """Thread-safe disk tile cache with upstream fetch and deduplication."""

    def __init__(self, cache_dir: Path = CACHE_ROOT) -> None:
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.mapbox_token = get_mapbox_token()
        self._inflight_locks: Dict[str, threading.Lock] = {}
        self._style_quota_locks: Dict[str, threading.Lock] = {s: threading.Lock() for s in VALID_STYLES}
        self._registry_lock = threading.Lock()
        self.hits = 0
        self.misses = 0
        self.evictions = 0

    def _get_tile_lock(self, key: str) -> threading.Lock:
        with self._registry_lock:
            lock = self._inflight_locks.get(key)
            if lock is None:
                lock = threading.Lock()
                self._inflight_locks[key] = lock
            return lock

    def _tile_path(self, style: str, z: int, x: int, y: int) -> Path:
        ext = _EXT_MAP.get(style, "png")
        return self.cache_dir / style / str(z) / str(x) / f"{y}.{ext}"

    def _build_upstream_urls(self, style: str, z: int, x: int, y: int) -> list[str]:
        urls: list[str] = []
        if self.mapbox_token:
            mb_style = _MAPBOX_STYLE_IDS.get(style, "mapbox/dark-v11")
            # Mapbox Raster Tiles API (512px crisp tiles, 4x less VRAM than @2x)
            urls.append(
                f"https://api.mapbox.com/styles/v1/{mb_style}/tiles/512/{z}/{x}/{y}"
                f"?access_token={urllib.parse.quote(self.mapbox_token)}"
            )

        # Public fallbacks (clean free providers without "API KEY REQUIRED" watermarks)
        if style == "dark":
            osm_sub = ("a", "b", "c")[(x + y) % 3]
            urls.append(f"https://{osm_sub}.tile.openstreetmap.org/{z}/{x}/{y}.png")
        elif style == "street":
            osm_sub = ("a", "b", "c")[(x + y) % 3]
            urls.append(f"https://{osm_sub}.tile.openstreetmap.org/{z}/{x}/{y}.png")
        elif style in ("satellite", "hybrid"):
            urls.append(
                f"https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
            )
        return urls

    @staticmethod
    def _is_bad_placeholder_tile(data: bytes, style: str) -> bool:
        """Detect CartoDB/Mapbox white/light-gray 'API KEY REQUIRED' placeholder PNGs."""
        if not data or len(data) < 200:
            return True
        if style == "dark" and len(data) < 20000:
            try:
                from PIL import Image
                im = Image.open(io.BytesIO(data)).convert("RGB")
                w, h = im.size
                corners = [im.getpixel((4, 4)), im.getpixel((w - 5, 4)), im.getpixel((4, h - 5)), im.getpixel((w - 5, h - 5))]
                if all(r > 230 and g > 230 and b > 230 for r, g, b in corners):
                    return True
            except Exception:
                pass
        return False

    def get_tile(
        self, style: str, z: int, x: int, y: int
    ) -> Tuple[Optional[bytes], str, bool]:
        """
        Return `(tile_bytes, mime_type, cache_hit)`.
        Returns `(None, "", False)` if all upstream providers fail.
        """
        if style not in VALID_STYLES:
            style = "dark"
        max_coord = (1 << z) - 1
        if z < 0 or z > 22 or x < 0 or x > max_coord or y < 0 or y > max_coord:
            return None, "", False

        tile_path = self._tile_path(style, z, x, y)
        ext = tile_path.suffix.lstrip(".")
        mime = _MIME_MAP.get(ext, "image/png")

        if tile_path.is_file() and tile_path.stat().st_size > 0:
            cached_bytes = tile_path.read_bytes()
            if self._is_bad_placeholder_tile(cached_bytes, style):
                try:
                    tile_path.unlink()
                except OSError:
                    pass
            else:
                self.hits += 1
                try:
                    os.utime(tile_path, None)
                except OSError:
                    pass
                return cached_bytes, mime, True

        key = f"{style}/{z}/{x}/{y}"
        tile_lock = self._get_tile_lock(key)
        with tile_lock:
            # Re-check after acquiring lock in case another thread just wrote it
            if tile_path.is_file() and tile_path.stat().st_size > 0:
                self.hits += 1
                try:
                    os.utime(tile_path, None)
                except OSError:
                    pass
                return tile_path.read_bytes(), mime, True

            for url in self._build_upstream_urls(style, z, x, y):
                try:
                    req = urllib.request.Request(
                        url,
                        headers={
                            "User-Agent": _USER_AGENT,
                            "Accept": "image/avif,image/webp,image/png,image/jpeg,*/*",
                        },
                    )
                    with urllib.request.urlopen(req, timeout=12) as resp:
                        if resp.status != 200:
                            continue
                        data = resp.read()
                        if not data or len(data) < 64 or self._is_bad_placeholder_tile(data, style):
                            continue
                        content_type = resp.headers.get("Content-Type", mime).split(";")[0].strip()
                        tile_path.parent.mkdir(parents=True, exist_ok=True)
                        tmp_path = tile_path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
                        tmp_path.write_bytes(data)
                        os.replace(tmp_path, tile_path)
                        self.misses += 1
                        self._enforce_style_quota(style)
                        return data, content_type or mime, False
                except Exception as exc:
                    logger.debug("Upstream tile fetch failed (%s): %s", url.split("?")[0], exc)
                    continue

        return None, "", False

    def _enforce_style_quota(self, style: str, max_bytes: int = MAX_STYLE_CACHE_BYTES) -> None:
        """Evict oldest cached tiles for `style` so disk usage stays <= `max_bytes` (15 MB)."""
        s_dir = self.cache_dir / style
        if not s_dir.is_dir():
            return
        lock = self._style_quota_locks.setdefault(style, threading.Lock())
        with lock:
            entries: list[tuple[float, int, Path]] = []
            total = 0
            for root, _, files in os.walk(s_dir):
                for fn in files:
                    if fn.endswith(".tmp"):
                        continue
                    fp = Path(root) / fn
                    try:
                        st = fp.stat()
                        entries.append((st.st_mtime, st.st_size, fp))
                        total += st.st_size
                    except OSError:
                        pass

            if total <= max_bytes:
                return

            entries.sort(key=lambda item: item[0])  # Oldest mtime first
            for _, size, fp in entries:
                if total <= max_bytes:
                    break
                try:
                    fp.unlink(missing_ok=True)
                    total -= size
                    self.evictions += 1
                    # Prune empty parent x/z directories
                    parent = fp.parent
                    while parent != s_dir and parent.is_dir():
                        try:
                            parent.rmdir()
                            parent = parent.parent
                        except OSError:
                            break
                except OSError:
                    pass

    def get_stats(self) -> Dict[str, Any]:
        """Compute per-style cached tile counts and disk usage."""
        styles: Dict[str, Dict[str, int]] = {}
        total_files = 0
        total_bytes = 0

        for style in VALID_STYLES:
            s_dir = self.cache_dir / style
            count = 0
            size = 0
            if s_dir.is_dir():
                for root, _, files in os.walk(s_dir):
                    for fn in files:
                        if fn.endswith(".tmp"):
                            continue
                        fp = Path(root) / fn
                        try:
                            st = fp.stat()
                            count += 1
                            size += st.st_size
                        except OSError:
                            pass
            styles[style] = {"tiles": count, "bytes": size}
            total_files += count
            total_bytes += size

        return {
            "cache_dir": str(self.cache_dir),
            "provider": "mapbox" if self.mapbox_token else "public-osm-carto-esri",
            "max_bytes_per_style": MAX_STYLE_CACHE_BYTES,
            "total_tiles": total_files,
            "total_bytes": total_bytes,
            "session_hits": self.hits,
            "session_misses": self.misses,
            "evictions": self.evictions,
            "styles": styles,
        }

    def clear_cache(self, style: Optional[str] = None) -> Dict[str, Any]:
        """Clear cached tiles for a specific style or all styles."""
        targets = [style] if style and style in VALID_STYLES else list(VALID_STYLES)
        for s in targets:
            s_dir = self.cache_dir / s
            if s_dir.is_dir():
                shutil.rmtree(s_dir, ignore_errors=True)
        self.hits = 0
        self.misses = 0
        return self.get_stats()

    def geocode(
        self,
        query: str,
        proximity: Optional[Tuple[float, float]] = None,
    ) -> Dict[str, Any]:
        """Resolve a place, sports venue, street, address, or 'lat, lon' string to coordinates."""
        q = query.strip()
        if not q:
            return {"results": []}

        # Direct coordinate match: "28.6139, 77.2090"
        m = re.match(r"^\s*(-?\d+(?:\.\d+)?)\s*[,;\s]\s*(-?\d+(?:\.\d+)?)\s*$", q)
        if m:
            lat = float(m.group(1))
            lon = float(m.group(2))
            if -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0:
                return {
                    "results": [
                        {
                            "name": f"{lat:.4f}, {lon:.4f}",
                            "lat": lat,
                            "lon": lon,
                            "zoom": 15.0,
                            "type": "coordinates",
                        }
                    ]
                }

        results: list[Dict[str, Any]] = []
        seen: list[Tuple[float, float]] = []

        def _add_result(name: str, lat: float, lon: float, zoom: float, rtype: str) -> None:
            for s_lat, s_lon in seen:
                if abs(s_lat - lat) < 0.0008 and abs(s_lon - lon) < 0.0008:
                    return
            seen.append((lat, lon))
            results.append({"name": name, "lat": lat, "lon": lon, "zoom": zoom, "type": rtype})

        if self.mapbox_token:
            try:
                encoded = urllib.parse.quote(q)
                prox_param = (
                    f"&proximity={proximity[1]:.5f},{proximity[0]:.5f}"
                    if proximity is not None
                    else ""
                )
                url = (
                    f"https://api.mapbox.com/geocoding/v5/mapbox.places/{encoded}.json"
                    f"?limit=8&fuzzyMatch=true"
                    f"&types=address,poi,neighborhood,locality,place,district,region,country"
                    f"{prox_param}"
                    f"&access_token={urllib.parse.quote(self.mapbox_token)}"
                )
                req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
                with urllib.request.urlopen(req, timeout=8) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                for feat in payload.get("features", []):
                    center = feat.get("center") or []
                    if len(center) == 2:
                        pt = (feat.get("place_type") or ["place"])[0]
                        zoom_map = {
                            "address": 18.0,
                            "poi": 16.8,
                            "neighborhood": 15.0,
                            "locality": 14.0,
                            "place": 12.0,
                            "district": 10.5,
                            "region": 7.5,
                            "country": 4.5,
                        }
                        cat = (feat.get("properties") or {}).get("category")
                        label_type = str(cat or pt)
                        _add_result(
                            feat.get("place_name", q),
                            float(center[1]),
                            float(center[0]),
                            zoom_map.get(pt, 14.0),
                            label_type,
                        )
            except Exception as exc:
                logger.debug("Mapbox geocoding failed: %s", exc)

        # OpenStreetMap Nominatim (rich coverage for sports venues, stadiums, streets, buildings)
        if len(results) < 5:
            try:
                encoded = urllib.parse.quote(q)
                url = (
                    f"https://nominatim.openstreetmap.org/search"
                    f"?q={encoded}&format=json&limit=8&addressdetails=1&extratags=1"
                )
                req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
                with urllib.request.urlopen(req, timeout=8) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                for item in payload:
                    item_type = str(item.get("type") or item.get("class") or "place")
                    zoom = 16.5 if item.get("class") in ("leisure", "sport", "amenity", "building", "highway") else 13.5
                    _add_result(
                        item.get("display_name", q),
                        float(item["lat"]),
                        float(item["lon"]),
                        zoom,
                        item_type,
                    )
            except Exception as exc:
                logger.debug("Nominatim geocoding failed: %s", exc)

        return {"results": results[:10]}

