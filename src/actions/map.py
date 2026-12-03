"""
src/actions/map.py
═══════════════════════════════════════════════════════════════════════════════
Production Mapbox Geolocation & Sub-Meter Satellite Imagery Action for A.Y.U.

Capabilities:
1. Dynamic Geocoding: Resolves natural language queries ("Galgotias University",
   "Eiffel Tower") or raw "lat, lon" pairs via Mapbox Geocoding API with
   OpenStreetMap Nominatim fallback.
2. Dynamic Zoom & Style Inference: Automatically selects optimal zoom level from
   place type / bounding box (e.g. 17.5 for campuses/POIs, 12.5 for cities) and
   supports satellite, satellite_streets, streets, outdoors, dark, and light.
3. High-DPI (@2x) Static Imagery Capture: Fetches crisp sub-meter Maxar satellite
   or vector tiles via Mapbox Static Images API.
4. Persistent Archival: Saves full-resolution images, companion .meta.json files,
   and execution logs into .config/.mcp/{images,logs}/YYYY-MM-DD/.
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import time
import urllib.parse
from datetime import datetime
from pathlib import Path
from typing import Any

try:
    import httpx
    _HAS_HTTPX = True
except ImportError:
    _HAS_HTTPX = False

try:
    import io as _io

    from PIL import Image as PILImage
    _HAS_PIL = True
except ImportError:
    _HAS_PIL = False

logger = logging.getLogger("AYU.Actions.Map")

_MAPBOX_STYLE_MAP: dict[str, str] = {
    "satellite": "mapbox/satellite-v9",
    "satellite_streets": "mapbox/satellite-streets-v12",
    "hybrid": "mapbox/satellite-streets-v12",
    "streets": "mapbox/streets-v12",
    "outdoors": "mapbox/outdoors-v12",
    "dark": "mapbox/dark-v11",
    "light": "mapbox/light-v11",
}

_PLACE_TYPE_DEFAULT_ZOOM: dict[str, float] = {
    "address": 18.0,
    "poi": 17.5,
    "neighborhood": 15.0,
    "locality": 14.5,
    "postcode": 13.5,
    "place": 12.5,
    "district": 10.5,
    "region": 8.0,
    "country": 5.0,
}

_COORD_PATTERN = re.compile(
    r"^\s*(-?\d+(?:\.\d+)?)\s*[,;\s]\s*(-?\d+(?:\.\d+)?)\s*$"
)


from core.config import PROJECT_ROOT as _PROJECT_ROOT


def _get_mapbox_api_key() -> str:
    """Resolves Mapbox API key from environment or .env file."""
    key = (
        os.environ.get("MAPBOX_API_KEY")
        or os.environ.get("MAPBOX_ACCESS_TOKEN")
        or ""
    ).strip()
    if key:
        return key

    env_path = _PROJECT_ROOT / ".env"
    if env_path.is_file():
        try:
            with open(env_path, encoding="utf-8") as f:
                for line in f:
                    s = line.strip()
                    if not s or s.startswith("#") or "=" not in s:
                        continue
                    k, _, v = s.partition("=")
                    k = k.strip()
                    if k in ("MAPBOX_API_KEY", "MAPBOX_ACCESS_TOKEN"):
                        val = v.strip().strip('"').strip("'")
                        if val:
                            os.environ[k] = val
                            return val
        except Exception:
            pass
    return ""


async def _http_get_json(url: str, timeout: float = 10.0) -> Any | None:
    headers = {"User-Agent": "AYU-AI-Companion/1.0"}
    if _HAS_HTTPX:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            resp = await client.get(url, headers=headers)
            if resp.status_code == 200:
                return resp.json()
            _safe_url = urllib.parse.urlsplit(url)
            logger.warning(
                "[Map] HTTP %d from %s%s: %s",
                resp.status_code,
                _safe_url.netloc,
                _safe_url.path,
                resp.text[:200],
            )
            return None
    else:
        import asyncio

        def _fetch():
            import urllib.request
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))

        return await asyncio.get_running_loop().run_in_executor(None, _fetch)


async def _http_get_bytes(url: str, timeout: float = 15.0) -> tuple[bytes | None, str]:
    headers = {"User-Agent": "AYU-AI-Companion/1.0"}
    if _HAS_HTTPX:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            resp = await client.get(url, headers=headers)
            if resp.status_code == 200:
                ctype = resp.headers.get("content-type", "image/png")
                return resp.content, ctype
            logger.warning("[Map] HTTP %d fetching image: %s", resp.status_code, resp.text[:200])
            return None, ""
    else:
        import asyncio

        def _fetch():
            import urllib.request
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read(), r.headers.get("Content-Type", "image/png")

        return await asyncio.get_running_loop().run_in_executor(None, _fetch)


def _infer_zoom(place_types: list[str], bbox: list[float] | None) -> float:
    """Infers an optimal Mapbox zoom level from geocoded place type or bounding box."""
    for pt in place_types:
        if pt in _PLACE_TYPE_DEFAULT_ZOOM:
            return _PLACE_TYPE_DEFAULT_ZOOM[pt]

    if bbox and len(bbox) == 4:
        lon_span = abs(float(bbox[2]) - float(bbox[0]))
        lat_span = abs(float(bbox[3]) - float(bbox[1]))
        max_span = max(lon_span, lat_span, 1e-4)
        # Approximate zoom level fitting the span in an 800px viewport
        zoom = math.log2(360.0 / max_span)
        return round(max(2.0, min(18.5, zoom)), 2)

    return 17.0


async def geocode_location(
    query: str,
    api_key: str | None = None,
) -> dict[str, Any]:
    """
    Resolves a location name or coordinate pair into exact latitude/longitude
    and metadata using concurrent Mapbox Geocoding + OpenStreetMap Nominatim
    verification to ensure pinpoint POI accuracy (e.g. universities, landmarks).
    """
    import asyncio

    clean_query = (query or "").strip()
    if not clean_query:
        return {"success": False, "error": "Empty location query."}

    # Direct coordinate check: "28.3639, 77.5372"
    coord_match = _COORD_PATTERN.match(clean_query)
    if coord_match:
        lat = float(coord_match.group(1))
        lon = float(coord_match.group(2))
        if -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0:
            return {
                "success": True,
                "latitude": lat,
                "longitude": lon,
                "place_name": f"{lat:.6f}, {lon:.6f}",
                "place_types": ["poi"],
                "bbox": None,
                "source": "direct_coordinates",
            }

    token = api_key or _get_mapbox_api_key()
    encoded = urllib.parse.quote(clean_query)

    async def _query_mapbox() -> dict[str, Any] | None:
        if not token:
            return None
        mb_url = f"https://api.mapbox.com/geocoding/v5/mapbox.places/{encoded}.json"
        if _HAS_HTTPX:
            async def _fetch_mb() -> Any | None:
                async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
                    resp = await client.get(
                        mb_url,
                        headers={"User-Agent": "AYU-AI-Companion/1.0"},
                        params={"limit": 1, "access_token": token},
                    )
                    if resp.status_code == 200:
                        return resp.json()
                    logger.warning("[Map] HTTP %d from api.mapbox.com/geocoding: %s", resp.status_code, resp.text[:200])
                    return None
        else:
            async def _fetch_mb() -> Any | None:
                return await _http_get_json(f"{mb_url}?limit=1&access_token={urllib.parse.quote(token)}")
        try:
            data = await _fetch_mb()
            features = (data or {}).get("features", [])
            if features:
                feat = features[0]
                center = feat.get("center", [])
                if len(center) == 2:
                    return {
                        "success": True,
                        "latitude": float(center[1]),
                        "longitude": float(center[0]),
                        "place_name": feat.get("place_name", clean_query),
                        "place_types": feat.get("place_type", ["poi"]),
                        "bbox": feat.get("bbox"),
                        "relevance": float(feat.get("relevance", 0.0)),
                        "source": "mapbox_geocoding",
                    }
        except Exception as exc:
            logger.debug("[Map] Mapbox geocoding notice for '%s': %s", clean_query, exc)
        return None

    async def _query_nominatim() -> dict[str, Any] | None:
        nom_url = f"https://nominatim.openstreetmap.org/search?q={encoded}&format=json&limit=1"
        try:
            nom_data = await _http_get_json(nom_url)
            if isinstance(nom_data, list) and nom_data:
                hit = nom_data[0]
                raw_bbox = hit.get("boundingbox")
                bbox_norm = None
                if isinstance(raw_bbox, list) and len(raw_bbox) == 4:
                    # Nominatim: [south, north, west, east] -> [west, south, east, north]
                    bbox_norm = [
                        float(raw_bbox[2]),
                        float(raw_bbox[0]),
                        float(raw_bbox[3]),
                        float(raw_bbox[1]),
                    ]
                place_t = str(hit.get("type", "poi")).lower()
                if place_t in ("university", "college", "school", "hospital", "building", "campus"):
                    place_types = ["poi"]
                else:
                    place_types = [place_t]
                return {
                    "success": True,
                    "latitude": float(hit["lat"]),
                    "longitude": float(hit["lon"]),
                    "place_name": hit.get("display_name", clean_query),
                    "place_types": place_types,
                    "bbox": bbox_norm,
                    "source": "nominatim_osm",
                }
        except Exception as exc:
            logger.debug("[Map] Nominatim geocoding notice for '%s': %s", clean_query, exc)
        return None

    mb_res, nom_res = await asyncio.gather(_query_mapbox(), _query_nominatim())

    # Score keyword overlap between query and returned place_name so exact POIs win
    # over generic nearby street fallbacks.
    q_tokens = {w for w in re.findall(r"[a-z0-9]+", clean_query.lower()) if len(w) >= 3}

    def _overlap_score(res: dict[str, Any] | None) -> float:
        if not res:
            return -1.0
        pname = str(res.get("place_name", "")).lower()
        p_tokens = set(re.findall(r"[a-z0-9]+", pname))
        overlap = len(q_tokens & p_tokens) / max(1, len(q_tokens))
        is_poi = 0.15 if "poi" in res.get("place_types", []) else 0.0
        return overlap + is_poi

    if mb_res and nom_res:
        return nom_res if _overlap_score(nom_res) >= _overlap_score(mb_res) else mb_res
    if nom_res:
        return nom_res
    if mb_res:
        return mb_res

    return {
        "success": False,
        "error": f"Could not resolve coordinates for location '{clean_query}'.",
    }


def _persist_map_asset_and_log(
    image_bytes: bytes,
    mime_type: str,
    tool_name: str,
    arguments: dict[str, Any],
    source_url: str,
    location_meta: dict[str, Any],
    duration_ms: float,
) -> tuple[Path, Path]:
    """
    Stores the captured map image, companion .meta.json, and execution log
    into .config/.mcp/{images,logs}/YYYY-MM-DD/ matching MCPStorage conventions.
    """
    mcp_dir = _PROJECT_ROOT / ".config" / ".mcp"
    date_str = datetime.now().strftime("%Y-%m-%d")
    timestamp_iso = datetime.now().isoformat()
    ts_compact = datetime.now().strftime("%Y%m%d_%H%M%S")
    uid = os.urandom(3).hex()
    call_id = f"{ts_compact}_{tool_name}_{uid}"

    day_images_dir = mcp_dir / "images" / date_str
    day_logs_dir = mcp_dir / "logs" / date_str
    day_images_dir.mkdir(parents=True, exist_ok=True)
    day_logs_dir.mkdir(parents=True, exist_ok=True)

    # Determine image dimensions and extension
    w, h, ext = None, None, ".png"
    if "jpeg" in mime_type.lower() or "jpg" in mime_type.lower():
        ext = ".jpg"
    if _HAS_PIL:
        try:
            with PILImage.open(_io.BytesIO(image_bytes)) as img:
                w, h = img.width, img.height
                if img.format:
                    ext = f".{img.format.lower()}"
        except Exception:
            pass

    slug_raw = str(location_meta.get("place_name", "location")).split(",")[0]
    safe_slug = re.sub(r"[^a-zA-Z0-9_]", "_", slug_raw)[:32].strip("_") or "map"
    img_filename = f"{call_id}_{safe_slug}{ext}"
    img_path = day_images_dir / img_filename
    meta_path = day_images_dir / f"{call_id}_{safe_slug}.meta.json"

    with open(img_path, "wb") as f:
        f.write(image_bytes)

    # Redact access token before logging source URL
    redacted_url = re.sub(r"(access_token=)[^&]+", r"\1[REDACTED]", source_url)

    image_meta = {
        "call_id": call_id,
        "server": "actions.map",
        "tool": tool_name,
        "timestamp": timestamp_iso,
        "date": date_str,
        "source_type": "mapbox_static_api",
        "source_url": redacted_url,
        "mime_type": mime_type or f"image/{ext.lstrip('.')}",
        "file_path": str(img_path.resolve()),
        "file_name": img_filename,
        "file_size_bytes": len(image_bytes),
        "width": w,
        "height": h,
        "location": location_meta,
        "arguments": arguments,
    }
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(image_meta, f, indent=2, ensure_ascii=False)

    detailed_log_path = day_logs_dir / f"{call_id}_{tool_name}.json"
    summary_record = {
        "call_id": call_id,
        "timestamp": timestamp_iso,
        "date": date_str,
        "server": "actions.map",
        "tool": tool_name,
        "arguments": arguments,
        "success": True,
        "is_error": False,
        "duration_ms": round(duration_ms, 2),
        "saved_images_count": 1,
        "saved_images": [str(img_path.resolve())],
        "output_preview": f"Captured {location_meta.get('style')} map for {location_meta.get('place_name')}",
        "detailed_log": str(detailed_log_path.resolve()),
    }
    with open(day_logs_dir / "tool_calls.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(summary_record) + "\n")

    detailed_record = {
        **summary_record,
        "location": location_meta,
        "images_metadata": [image_meta],
    }
    with open(detailed_log_path, "w", encoding="utf-8") as f:
        json.dump(detailed_record, f, indent=2, ensure_ascii=False)

    return img_path, meta_path


async def fetch_map_image(
    location: str | None = None,
    latitude: float | None = None,
    longitude: float | None = None,
    style: str = "satellite_streets",
    zoom: float | None = None,
    width: int = 800,
    height: int = 800,
    retina: bool = True,
    bearing: float = 0.0,
    pitch: float = 0.0,
    marker: bool = True,
    show_image: bool = False,
) -> dict[str, Any]:
    """
    Production Mapbox static imagery fetcher with dynamic geocoding, auto-zoom,
    and persistent archival to .config/.mcp.
    """
    t_start = time.perf_counter()
    api_key = _get_mapbox_api_key()
    if not api_key:
        return {
            "success": False,
            "error": "MAPBOX_API_KEY is not configured in .env or environment.",
            "output": "Mapbox API key is missing. Please set MAPBOX_API_KEY in .env.",
        }

    # 1. Resolve Coordinates
    place_name = location or ""
    place_types: list[str] = ["poi"]
    bbox: list[float] | None = None
    geo_source = "explicit_coordinates"

    if latitude is not None and longitude is not None:
        lat = float(latitude)
        lon = float(longitude)
        if not place_name:
            place_name = f"{lat:.6f}, {lon:.6f}"
    elif location:
        geo = await geocode_location(location, api_key=api_key)
        if not geo.get("success"):
            return {
                "success": False,
                "error": geo.get("error", "Geocoding failed."),
                "output": f"Could not locate '{location}' on the map.",
            }
        lat = float(geo["latitude"])
        lon = float(geo["longitude"])
        place_name = str(geo.get("place_name", location))
        place_types = list(geo.get("place_types", ["poi"]))
        bbox = geo.get("bbox")
        geo_source = str(geo.get("source", "mapbox_geocoding"))
    else:
        return {
            "success": False,
            "error": "Provide either 'location' or ('latitude' and 'longitude').",
            "output": "Please provide a location name or GPS coordinates.",
        }

    # 2. Resolve Style & Dynamic Zoom
    clean_style = str(style or "satellite_streets").lower().strip()
    mb_style = _MAPBOX_STYLE_MAP.get(clean_style, "mapbox/satellite-streets-v12")

    effective_zoom = (
        max(0.0, min(22.0, float(zoom)))
        if zoom is not None
        else _infer_zoom(place_types, bbox)
    )

    clamped_w = max(100, min(1280, int(width)))
    clamped_h = max(100, min(1280, int(height)))
    clamped_bearing = float(bearing) % 360.0
    clamped_pitch = max(0.0, min(60.0, float(pitch)))
    retina_suffix = "@2x" if retina else ""

    overlay = f"pin-l+ef4444({lon:.6f},{lat:.6f})/" if marker else ""
    url = (
        f"https://api.mapbox.com/styles/v1/{mb_style}/static/"
        f"{overlay}{lon:.6f},{lat:.6f},{effective_zoom:.2f},{clamped_bearing:.1f},{clamped_pitch:.1f}/"
        f"{clamped_w}x{clamped_h}{retina_suffix}"
        f"?access_token={urllib.parse.quote(api_key)}"
    )

    # 3. Fetch Image Bytes
    img_bytes, ctype = await _http_get_bytes(url)
    if not img_bytes or len(img_bytes) < 512:
        return {
            "success": False,
            "error": "Mapbox Static API returned an empty or invalid image.",
            "output": f"Failed to capture satellite imagery for '{place_name}'.",
        }

    duration_ms = (time.perf_counter() - t_start) * 1000.0
    location_meta = {
        "place_name": place_name,
        "latitude": lat,
        "longitude": lon,
        "zoom": effective_zoom,
        "style": clean_style,
        "mapbox_style_id": mb_style,
        "geo_source": geo_source,
        "bearing": clamped_bearing,
        "pitch": clamped_pitch,
    }
    args_snapshot = {
        "location": location,
        "latitude": lat,
        "longitude": lon,
        "style": clean_style,
        "zoom": effective_zoom,
        "width": clamped_w,
        "height": clamped_h,
        "retina": retina,
        "marker": marker,
    }

    # 4. Persist Image, Metadata, and Logs
    img_path, meta_path = _persist_map_asset_and_log(
        image_bytes=img_bytes,
        mime_type=ctype,
        tool_name="map_imagery",
        arguments=args_snapshot,
        source_url=url,
        location_meta=location_meta,
        duration_ms=duration_ms,
    )

    # Optionally launch in native image viewer if user asked to show it
    opened_viewer = False
    if show_image and hasattr(os, "startfile"):
        try:
            os.startfile(str(img_path))
            opened_viewer = True
        except Exception as exc:
            logger.debug("[Map] Could not open viewer: %s", exc)

    res_dims = f"{clamped_w * 2}x{clamped_h * 2}" if retina else f"{clamped_w}x{clamped_h}"
    output_msg = (
        f"Captured {clean_style} imagery for '{place_name}' "
        f"(lat={lat:.5f}, lon={lon:.5f}, zoom={effective_zoom}, res={res_dims}). "
        f"Saved to: {img_path}"
    )
    if opened_viewer:
        output_msg += " (opened in image viewer)."

    return {
        "success": True,
        "place_name": place_name,
        "latitude": lat,
        "longitude": lon,
        "zoom": effective_zoom,
        "style": clean_style,
        "file_path": str(img_path.resolve()),
        "meta_path": str(meta_path.resolve()),
        "saved_images": [str(img_path.resolve())],
        "opened_viewer": opened_viewer,
        "output": output_msg,
    }


__all__ = ["geocode_location", "fetch_map_image"]
