#!/usr/bin/env python3
"""
src/actions/globe.py
═══════════════════════════════════════════════════════════════════════════════
A.Y.U. WebGL 2 Global & Street Atlas Launcher & Full AI Control Action.
Provides `open_globe`, `close_globe`, `control_globe`, and `get_globe_state`
so the AI has complete control over the 3D/2D Globe window.

Usage:
    python src/actions/globe.py
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_SRC_DIR = _PROJECT_ROOT / "src"
for _p in (str(_PROJECT_ROOT), str(_SRC_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from core.config import (  # noqa: E402
    GLOBE_DIR,
    GLOBE_RUNNER_SCRIPT,
    GLOBE_STATE_JSON,
    PROJECT_ROOT,
    VENV_PYTHON,
    load_json_config,
)

_globe_proc: subprocess.Popen[Any] | None = None
_hazard_cursor: dict[str, int] = {"earthquake": -1, "wildfire": -1, "cyclone": -1, "volcano": -1}


def _http_json(
    url: str,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    timeout: float = 3.0,
) -> dict[str, Any] | None:
    """Send a lightweight HTTP JSON request to the embedded Globe server."""
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except Exception:
        return None


def _get_live_port() -> int | None:
    """Return the active Globe HTTP server port if the window is alive."""
    state = load_json_config(GLOBE_STATE_JSON, default=None)
    if not isinstance(state, dict):
        return None
    port = state.get("port")
    if not isinstance(port, int) or port <= 0:
        return None
    res = _http_json(f"http://127.0.0.1:{port}/api/control/state", method="GET", timeout=0.8)
    if res is not None:
        return port
    return None


def _wait_for_live_port(timeout_s: float = 6.0) -> int | None:
    """Wait briefly for a newly launched Globe window to expose its HTTP control port."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        port = _get_live_port()
        if port is not None:
            return port
        time.sleep(0.15)
    return None


def open_globe(satellites: str | list[str] | None = None) -> dict[str, Any]:
    """
    Launch the A.Y.U. WebGL 2 3D/2D Globe window in the background if not already running,
    optionally pre-loading up to 5 NASA satellites by name.
    """
    global _globe_proc
    tracked_info: dict[str, Any] | None = None
    if satellites:
        from actions.globe_satellites import track_satellites
        tracked_info = track_satellites(satellites)

    live_port = _get_live_port()
    already_running = live_port is not None or (_globe_proc is not None and _globe_proc.poll() is None)
    if not already_running:
        py_exec = str(VENV_PYTHON if VENV_PYTHON.is_file() else sys.executable)
        creationflags = 0
        if sys.platform == "win32":
            creationflags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        _globe_proc = subprocess.Popen(
            [py_exec, str(GLOBE_RUNNER_SCRIPT)],
            cwd=str(PROJECT_ROOT),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )
    elif live_port is not None:
        _http_json(f"http://127.0.0.1:{live_port}/api/control", method="POST", payload={"action": "focus"})

    return {
        "ok": True,
        "already_running": already_running,
        "pid": _globe_proc.pid if _globe_proc else None,
        "port": live_port,
        "tracked": tracked_info,
        "output": (
            "A.Y.U. WebGL 2 Globe is already open."
            if already_running
            else "Launched A.Y.U. WebGL 2 Globe window."
        ),
    }


def close_globe() -> dict[str, Any]:
    """Close the running A.Y.U. WebGL 2 Globe window."""
    global _globe_proc
    port = _get_live_port()
    if port is not None:
        _http_json(f"http://127.0.0.1:{port}/api/control", method="POST", payload={"action": "close"})
        return {"ok": True, "output": "Closed A.Y.U. WebGL 2 Globe window."}

    if _globe_proc is not None and _globe_proc.poll() is None:
        _globe_proc.terminate()
        _globe_proc = None
        return {"ok": True, "output": "Terminated A.Y.U. WebGL 2 Globe process."}

    return {"ok": True, "output": "A.Y.U. WebGL 2 Globe is not currently running."}


def get_globe_state() -> dict[str, Any]:
    """Retrieve the current live state (mode, style, camera, layers, satellites) of the Globe."""
    port = _get_live_port()
    if port is None:
        return {"ok": False, "running": False, "output": "A.Y.U. Globe is not currently running."}
    state = _http_json(f"http://127.0.0.1:{port}/api/control/state", method="GET", timeout=1.5)
    if state is None:
        return {"ok": False, "running": False, "output": "Unable to read Globe state."}
    return {"ok": True, "running": True, "port": port, **state}


def control_globe(
    action: str,
    location: str | None = None,
    lat: float | None = None,
    lon: float | None = None,
    zoom: float | None = None,
    style: str | None = None,
    mode: str | None = None,
    grid: bool | str | None = None,
    atmosphere: bool | str | None = None,
    spin: bool | str | None = None,
    fullscreen: bool | str | None = None,
    satellites_panel: bool | str | None = None,
    satellites: str | list[str] | None = None,
    cache_style: str | None = None,
    vision: str | None = None,
    flights: bool | str | None = None,
    hazards: bool | str | None = None,
    place_name: str | None = None,
    real_earth: bool | str | None = None,
    origin: str | None = None,
    country: str | None = None,
) -> dict[str, Any]:
    """
    Execute any control action on the A.Y.U. WebGL 2 Globe window.
    Automatically launches the Globe if it is not yet running (except for close/get_state).
    """
    act = (action or "get_state").strip().lower()

    if act == "close":
        return close_globe()
    if act in ("get_state", "status", "state"):
        return get_globe_state()
    if act in ("focus_satellite", "focus_sat"):
        target = satellites[0] if isinstance(satellites, list) and satellites else (satellites if isinstance(satellites, str) else location)
        return focus_satellite_on_globe(satellite=target)
    if act in ("unfocus_satellite", "unfocus_sat", "exit_focus"):
        return focus_satellite_on_globe(clear=True)
    if act in ("chase_satellite", "chase_sat", "cockpit", "chase_night_satellite", "chase_night"):
        target = satellites[0] if isinstance(satellites, list) and satellites else (satellites if isinstance(satellites, str) else location)
        if act in ("chase_night_satellite", "chase_night") or (target and "night" in str(target).lower()):
            from actions.globe_satellites import find_night_hemisphere_satellite
            sat_res = find_night_hemisphere_satellite()
        else:
            from actions.globe_satellites import focus_satellite as resolve_and_track
            sat_res = resolve_and_track(target or "")
        if not sat_res.get("ok"):
            return sat_res
        port = _get_live_port()
        if port is None:
            open_globe()
            port = _wait_for_live_port(timeout_s=6.0)
            if port is None:
                return {"ok": False, "output": "Globe window launched, but control server did not respond."}
        _http_json(f"http://127.0.0.1:{port}/api/control", method="POST", payload={"action": "chase_satellite", "satellite_id": sat_res["satellite_id"]})
        return {**sat_res, "chase": True, "output": f"3D Orbit-Lock Chase Cam active on {sat_res['name']} ({sat_res['lat']}°, {sat_res['lon']}°)."}

    if act == "open":
        res = open_globe(satellites=satellites)
        if any(v is not None for v in (location, lat, lon, zoom, style, mode, grid, atmosphere, spin, fullscreen, satellites_panel)):
            port = _wait_for_live_port(timeout_s=6.0)
            if port is not None:
                _dispatch_globe_commands(
                    port,
                    action="configure",
                    location=location,
                    lat=lat,
                    lon=lon,
                    zoom=zoom,
                    style=style,
                    mode=mode,
                    grid=grid,
                    atmosphere=atmosphere,
                    spin=spin,
                    fullscreen=fullscreen,
                    satellites_panel=satellites_panel,
                )
        return res

    port = _get_live_port()
    if port is None:
        open_globe(satellites=satellites)
        port = _wait_for_live_port(timeout_s=6.0)
        if port is None:
            return {"ok": False, "output": "Globe window launched, but control server did not respond in time."}

    return _dispatch_globe_commands(
        port,
        action=act,
        location=location,
        lat=lat,
        lon=lon,
        zoom=zoom,
        style=style,
        mode=mode,
        grid=grid,
        atmosphere=atmosphere,
        spin=spin,
        fullscreen=fullscreen,
        satellites_panel=satellites_panel,
        satellites=satellites,
        cache_style=cache_style,
        vision=vision,
        flights=flights,
        hazards=hazards,
        place_name=place_name,
        real_earth=real_earth,
        origin=origin,
        country=country,
    )


def _dispatch_globe_commands(
    port: int,
    action: str,
    location: str | None = None,
    lat: float | None = None,
    lon: float | None = None,
    zoom: float | None = None,
    style: str | None = None,
    mode: str | None = None,
    grid: bool | str | None = None,
    atmosphere: bool | str | None = None,
    spin: bool | str | None = None,
    fullscreen: bool | str | None = None,
    satellites_panel: bool | str | None = None,
    satellites: str | list[str] | None = None,
    cache_style: str | None = None,
    vision: str | None = None,
    flights: bool | str | None = None,
    hazards: bool | str | None = None,
    place_name: str | None = None,
    real_earth: bool | str | None = None,
    origin: str | None = None,
    country: str | None = None,
) -> dict[str, Any]:
    """Build and send one or more control payloads to the running Globe server."""
    base_url = f"http://127.0.0.1:{port}"
    applied: list[str] = []

    if satellites is not None:
        from actions.globe_satellites import track_satellites
        track_res = track_satellites(satellites)
        if track_res.get("ok"):
            _http_json(f"{base_url}/api/control", method="POST", payload={"action": "refresh_satellites"})
            applied.append(f"tracking {len(track_res.get('satellites', []))} satellites")

    if action == "clear_satellites":
        _http_json(f"{base_url}/api/satellites/active", method="POST", payload={"ids": []})
        _http_json(f"{base_url}/api/control", method="POST", payload={"action": "unfocus_satellite"})
        _http_json(f"{base_url}/api/control", method="POST", payload={"action": "refresh_satellites"})
        applied.append("cleared satellites")

    # Check saved places first, then geocode if location/place_name provided without explicit lat/lon
    resolved_name: str | None = None
    lookup_query = location or place_name
    if lookup_query and (lat is None or lon is None) and action not in ("focus_flight", "find_flight_to", "save_place", "delete_place", "clear_points"):
        try:
            sys.path.insert(0, str(GLOBE_DIR / ".abilities"))
            from places import SavedPlacesManager  # type: ignore[import-not-found]
            saved = SavedPlacesManager().resolve_place(lookup_query)
            if saved:
                lat = float(saved["lat"])
                lon = float(saved["lon"])
                if zoom is None or float(zoom) < 12.0:
                    zoom = float(saved.get("zoom", 19.6))
                resolved_name = str(saved["name"])
                _http_json(f"{base_url}/api/control", method="POST", payload={"action": "set_places", "value": True})
        except Exception:
            pass

    if lookup_query and (lat is None or lon is None) and action not in ("find_flight_to", "save_place", "delete_place", "clear_points"):
        qs = urllib.parse.urlencode({"q": lookup_query})
        geo = _http_json(f"{base_url}/api/geocode?{qs}", method="GET", timeout=4.0)
        results = (geo or {}).get("results") or []
        if results:
            top = results[0]
            lat = float(top["lat"])
            lon = float(top["lon"])
            if zoom is None and "zoom" in top and action != "focus_flight":
                zoom = float(top["zoom"])
            resolved_name = str(top.get("name", lookup_query))
        elif action != "focus_flight":
            return {"ok": False, "output": f"Could not find location '{lookup_query}' on the globe."}

    if action == "focus_flight":
        q_lat = lat if lat is not None else 28.6139
        q_lon = lon if lon is not None else 77.2090
        qs = urllib.parse.urlencode({"lat": q_lat, "lon": q_lon, "q": place_name or ""})
        fl_res = _http_json(f"{base_url}/api/abilities/flights/nearest?{qs}", method="GET", timeout=8.0) or {}
        fl = fl_res.get("flight")
        if not fl:
            return {"ok": False, "output": f"No live ADS-B flights found near {resolved_name or f'{q_lat:.2f}, {q_lon:.2f}'}."}
        _http_json(
            f"{base_url}/api/control",
            method="POST",
            payload={"action": "focus_flight", "hex": fl["hex"], "lat": fl["lat"], "lon": fl["lon"], "zoom": zoom or 8.2},
        )
        return {
            "ok": True,
            "flight": fl,
            "output": f"Locked onto flight {fl['callsign']} at {int(fl['alt_ft'])} ft, {fl['speed_kts']} kts ({fl['distance_km']} km from {resolved_name or 'target'}).",
        }

    if action == "find_flight_to":
        dest_q = str(place_name or location or "").strip()
        orig_q = str(origin or "").strip()
        region_q = str(country or origin or "").strip()
        if not dest_q and not orig_q:
            return {"ok": False, "output": "Please specify a destination or origin city/country."}

        cur_state = _http_json(f"{base_url}/api/control/state", method="GET", timeout=1.5) or {}
        s_lat = lat if lat is not None else float(cur_state.get("lat", 28.6139))
        s_lon = lon if lon is not None else float(cur_state.get("lon", 77.2090))

        # Only geocode a new search center if origin or country was explicitly specified,
        # or if the Globe is still at its initial (0, 0) ocean default.
        if (region_q or (abs(s_lat) < 0.5 and abs(s_lon) < 0.5 and dest_q)) and (lat is None or lon is None):
            geo_q = region_q or dest_q
            geo = _http_json(f"{base_url}/api/geocode?{urllib.parse.urlencode({'q': geo_q})}", method="GET", timeout=4.0) or {}
            g_res = geo.get("results") or []
            if g_res:
                s_lat = float(g_res[0]["lat"])
                s_lon = float(g_res[0]["lon"])

        qs = urllib.parse.urlencode({"dest": dest_q, "orig": orig_q, "lat": s_lat, "lon": s_lon})
        res = _http_json(f"{base_url}/api/abilities/flights/to?{qs}", method="GET", timeout=15.0) or {}
        matches = res.get("matches") or []
        if not matches:
            scope = f"over {region_q}" if region_q else "in the current Globe window"
            return {"ok": False, "output": f"No live flights {scope} matching destination '{dest_q}' / origin '{orig_q}'."}

        top = matches[0]
        fl, rt = top["flight"], top["route"]
        _http_json(
            f"{base_url}/api/control",
            method="POST",
            payload={
                "action": "focus_flight",
                "hex": fl["hex"],
                "lat": fl["lat"],
                "lon": fl["lon"],
                "zoom": zoom or 7.6,
                "jump": bool(region_q),
                "route": rt,
            },
        )
        summary = "; ".join(
            f"{m['flight']['callsign']} ({m['route']['origin']['iata']} -> {m['route']['destination']['iata']})"
            for m in matches[:5]
        )
        return {
            "ok": True,
            "count": len(matches),
            "flight": fl,
            "route": rt,
            "matches": matches,
            "output": f"Found {len(matches)} matching flight(s): {summary}. Highlighted {fl['callsign']}.",
        }

    if action in (
        "show_earthquakes", "show_wildfires", "show_cyclones", "show_volcanoes", "show_all_hazards",
    ):
        kind_map = {
            "show_earthquakes": "earthquake",
            "show_wildfires": "wildfire",
            "show_cyclones": "cyclone",
            "show_volcanoes": "volcano",
            "show_all_hazards": "all",
        }
        hz_kind = kind_map[action]
        _http_json(f"{base_url}/api/control", method="POST", payload={"action": "set_hazards", "value": True, "kind": hz_kind})
        _http_json(f"{base_url}/api/control", method="POST", payload={"action": "set_real_earth", "value": True})
        return {"ok": True, "kind": hz_kind, "output": f"Showing {hz_kind} layer on Globe."}

    if action in (
        "focus_earthquake", "next_earthquake", "other_earthquake",
        "focus_wildfire", "next_wildfire", "other_wildfire",
        "focus_cyclone", "next_cyclone", "other_cyclone",
        "focus_volcano", "next_volcano", "other_volcano",
    ):
        hz_kind = (
            "earthquake" if "earthquake" in action else
            "cyclone" if "cyclone" in action else
            "volcano" if "volcano" in action else
            "wildfire"
        )
        hz_key = "volcanoes" if hz_kind == "volcano" else f"{hz_kind}s"
        hz_res = _http_json(f"{base_url}/api/abilities/hazards?kind={hz_kind}", method="GET", timeout=15.0) or {}
        items = hz_res.get(hz_key) or []
        _http_json(f"{base_url}/api/control", method="POST", payload={"action": "set_hazards", "value": True, "kind": hz_kind})
        _http_json(f"{base_url}/api/control", method="POST", payload={"action": "set_real_earth", "value": True})
        if not items:
            return {"ok": False, "output": f"No active {hz_kind}s found right now."}

        query = (place_name or location or "").strip().lower()
        chosen = None
        if query and query not in ("next", "other", "another", "switch", "different"):
            for i, it in enumerate(items):
                if query in str(it.get("title", "")).lower() or query in str(it.get("place", "")).lower():
                    _hazard_cursor[hz_kind] = i
                    chosen = it
                    break

        if chosen is None:
            if action.startswith(("next_", "other_")) or query in ("next", "other", "another", "switch", "different") or _hazard_cursor[hz_kind] >= 0:
                _hazard_cursor[hz_kind] = (_hazard_cursor[hz_kind] + 1) % len(items)
            else:
                _hazard_cursor[hz_kind] = 0
            chosen = items[_hazard_cursor[hz_kind]]

        _http_json(
            f"{base_url}/api/control",
            method="POST",
            payload={
                "action": "fly_to",
                "lat": chosen["lat"],
                "lon": chosen["lon"],
                "zoom": zoom or 6.2,
                "jump": True,
                "label": chosen["title"],
            },
        )
        return {
            "ok": True,
            "hazard": chosen,
            "index": _hazard_cursor[hz_kind] + 1,
            "total": len(items),
            "output": f"Jumped to {hz_kind} {_hazard_cursor[hz_kind] + 1}/{len(items)}: {chosen['title']}.",
        }

    if action == "save_place":
        target_name = place_name or location
        if not target_name or lat is None or lon is None:
            return {"ok": False, "output": "Provide place_name, lat, and lon to save a place."}
        res = _http_json(f"{base_url}/api/abilities/places", method="POST", payload={"op": "save", "name": target_name, "lat": lat, "lon": lon, "zoom": zoom or 16.5})
        _http_json(f"{base_url}/api/control", method="POST", payload={"action": "refresh_places"})
        return {"ok": bool((res or {}).get("ok")), "output": f"Saved place '{target_name}' at {lat:.4f}°, {lon:.4f}°."}

    if action == "list_places":
        res = _http_json(f"{base_url}/api/abilities/places", method="GET", timeout=2.0) or {}
        places = res.get("places") or []
        names = ", ".join(p["name"] for p in places) if places else "none"
        return {"ok": True, "places": places, "output": f"Saved places: {names}."}

    if action == "delete_place":
        target_name = place_name or location or ""
        res = _http_json(f"{base_url}/api/abilities/places", method="POST", payload={"op": "delete", "name": target_name})
        _http_json(f"{base_url}/api/control", method="POST", payload={"action": "refresh_places"})
        return {"ok": bool((res or {}).get("removed")), "output": f"Removed saved place '{target_name}'." if (res or {}).get("removed") else f"Saved place '{target_name}' not found."}

    if action == "plot_point":
        if lat is None or lon is None:
            return {"ok": False, "output": "Provide lat and lon (or a resolvable location) to plot a point on the globe."}
        label = str(place_name or resolved_name or location or f"{float(lat):.5f}, {float(lon):.5f}").strip()
        point_id = label.lower().replace(" ", "_")
        payload = {
            "action": "plot_point",
            "id": point_id,
            "label": label,
            "lat": float(lat),
            "lon": float(lon),
            "zoom": float(zoom) if zoom is not None else 15.5,
            "jump": True,
        }
        _http_json(f"{base_url}/api/control", method="POST", payload=payload)
        return {
            "ok": True,
            "port": port,
            "id": point_id,
            "label": label,
            "lat": float(lat),
            "lon": float(lon),
            "output": f"Plotted '{label}' at {float(lat):.5f}°, {float(lon):.5f}° with wave ping on Globe.",
        }

    if action == "clear_points":
        target_name = str(place_name or location or "").strip()
        payload = {"action": "clear_points"}
        if target_name:
            payload["id"] = target_name.lower().replace(" ", "_")
        _http_json(f"{base_url}/api/control", method="POST", payload=payload)
        return {
            "ok": True,
            "port": port,
            "output": f"Cleared plotted point '{target_name}'." if target_name else "Cleared all plotted points on Globe.",
        }

    if lat is not None and lon is not None:
        payload: dict[str, Any] = {"action": "fly_to", "lat": float(lat), "lon": float(lon), "jump": True}
        if zoom is not None:
            payload["zoom"] = float(zoom)
        _http_json(f"{base_url}/api/control", method="POST", payload=payload)
        applied.append(f"flew to {resolved_name or f'{lat:.4f}, {lon:.4f}'}")

    if action in ("zoom_in", "zoom_out", "reset", "reload", "devtools", "focus"):
        _http_json(f"{base_url}/api/control", method="POST", payload={"action": action})
        applied.append(action)

    if action == "set_zoom" or (zoom is not None and lat is None and lon is None):
        if zoom is not None:
            _http_json(f"{base_url}/api/control", method="POST", payload={"action": "set_zoom", "zoom": float(zoom)})
            applied.append(f"zoom={zoom}")

    if style is not None:
        _http_json(f"{base_url}/api/control", method="POST", payload={"action": "set_style", "style": str(style).lower()})
        applied.append(f"style={style}")

    if mode is not None or action == "set_mode":
        m_val = str(mode or "toggle").lower()
        _http_json(f"{base_url}/api/control", method="POST", payload={"action": "set_mode", "mode": m_val})
        applied.append(f"mode={m_val}")

    if grid is not None or action == "set_grid":
        g_val = "toggle" if grid is None else grid
        _http_json(f"{base_url}/api/control", method="POST", payload={"action": "set_grid", "value": g_val})
        applied.append(f"grid={g_val}")

    if atmosphere is not None or action == "set_atmosphere":
        a_val = "toggle" if atmosphere is None else atmosphere
        _http_json(f"{base_url}/api/control", method="POST", payload={"action": "set_atmosphere", "value": a_val})
        applied.append(f"atmosphere={a_val}")

    if spin is not None or action == "set_spin":
        s_val = "toggle" if spin is None else spin
        _http_json(f"{base_url}/api/control", method="POST", payload={"action": "set_spin", "value": s_val})
        applied.append(f"spin={s_val}")

    if fullscreen is not None or action == "fullscreen":
        f_val = "toggle" if fullscreen is None else fullscreen
        _http_json(f"{base_url}/api/control", method="POST", payload={"action": "fullscreen", "value": f_val})
        applied.append(f"fullscreen={f_val}")

    if satellites_panel is not None or action == "satellites_panel":
        p_val = "toggle" if satellites_panel is None else satellites_panel
        _http_json(f"{base_url}/api/control", method="POST", payload={"action": "satellites_panel", "value": p_val})
        applied.append(f"satellites_panel={p_val}")

    if action == "clear_cache":
        qs = f"?style={urllib.parse.quote(cache_style)}" if cache_style else ""
        _http_json(f"{base_url}/api/cache/clear{qs}", method="POST", payload={})
        applied.append(f"cleared cache ({cache_style or 'all'})")

    if vision is not None or action == "set_vision":
        v_val = str(vision or "normal").lower()
        _http_json(f"{base_url}/api/control", method="POST", payload={"action": "set_vision", "vision": v_val})
        applied.append(f"vision={v_val}")

    if flights is not None or action in ("set_flights", "toggle_flights"):
        fl_val = "toggle" if flights is None else flights
        _http_json(f"{base_url}/api/control", method="POST", payload={"action": "set_flights", "value": fl_val})
        applied.append(f"flights={fl_val}")
        if fl_val is not False:
            cur_state = _http_json(f"{base_url}/api/control/state", method="GET", timeout=1.0) or {}
            s_lat = lat if lat is not None else float(cur_state.get("lat", 28.6139))
            s_lon = lon if lon is not None else float(cur_state.get("lon", 77.2090))
            fl_res = _http_json(f"{base_url}/api/abilities/flights?lat={s_lat:.4f}&lon={s_lon:.4f}&dist=220", method="GET", timeout=6.0) or {}
            fl_list = fl_res.get("flights") or []
            if fl_list:
                sample = ", ".join(f"{f['callsign']} ({int(f['alt_ft'])} ft)" for f in fl_list[:5])
                return {
                    "ok": True,
                    "port": port,
                    "count": len(fl_list),
                    "flights": fl_list[:10],
                    "output": f"Live flights enabled: {len(fl_list)} aircraft in view (e.g. {sample}).",
                }

    if hazards is not None or action in ("set_hazards", "toggle_hazards"):
        hz_val = "toggle" if hazards is None else hazards
        _http_json(f"{base_url}/api/control", method="POST", payload={"action": "set_hazards", "value": hz_val})
        applied.append(f"hazards={hz_val}")
        if hz_val is not False:
            hz_res = _http_json(f"{base_url}/api/abilities/hazards", method="GET", timeout=15.0) or {}
            eq = hz_res.get("earthquakes") or []
            wf = hz_res.get("wildfires") or []
            cy = hz_res.get("cyclones") or []
            vo = hz_res.get("volcanoes") or []
            top_eq = "; ".join(f"{e['title']} ({e['time_utc']})" for e in eq[:3])
            parts = [f"{len(eq)} earthquakes", f"{len(wf)} wildfires", f"{len(cy)} cyclones", f"{len(vo)} volcanoes"]
            detail = f" Top earthquakes: {top_eq}." if top_eq else ""
            return {
                "ok": True,
                "port": port,
                "counts": hz_res.get("counts", {}),
                "earthquakes": eq[:5],
                "wildfires": wf[:5],
                "cyclones": cy[:5],
                "volcanoes": vo[:5],
                "output": f"Hazards enabled: {', '.join(parts)}.{detail}",
            }

    if action in ("set_places", "show_places", "hide_places", "toggle_places"):
        p_val: bool | str = True if action == "show_places" else (False if action == "hide_places" else "toggle")
        _http_json(f"{base_url}/api/control", method="POST", payload={"action": "set_places", "value": p_val})
        applied.append(f"markers={p_val}")
        if p_val is not False:
            pl_res = _http_json(f"{base_url}/api/abilities/places", method="GET", timeout=2.0) or {}
            places = pl_res.get("places") or []
            names = ", ".join(p["name"] for p in places) if places else "none"
            return {"ok": True, "port": port, "places": places, "output": f"Saved markers enabled ({len(places)}): {names}."}

    if real_earth is not None or action in ("set_real_earth", "toggle_real_earth", "real_earth", "holo_globe"):
        if action == "holo_globe":
            re_val: bool | str = False
        elif action == "real_earth" and real_earth is None:
            re_val = True
        else:
            re_val = "toggle" if real_earth is None else real_earth
        _http_json(f"{base_url}/api/control", method="POST", payload={"action": "set_real_earth", "value": re_val})
        applied.append(f"real_earth={re_val}")

    summary = ", ".join(applied) if applied else f"Executed '{action}'"
    return {"ok": True, "port": port, "applied": applied, "output": f"Globe updated: {summary}."}


def focus_satellite_on_globe(
    satellite: str | None = None,
    clear: bool = False,
) -> dict[str, Any]:
    """
    Focus the Globe camera onto a specific NASA satellite in 2D view, keeping it
    centered as the background moves along its orbital path (or jump between satellites).
    """
    if clear or (satellite and satellite.strip().lower() in ("off", "none", "exit", "stop", "clear")):
        port = _get_live_port()
        if port is not None:
            _http_json(f"http://127.0.0.1:{port}/api/control", method="POST", payload={"action": "unfocus_satellite"})
        return {"ok": True, "focused": False, "output": "Exited satellite focus mode."}

    from actions.globe_satellites import focus_satellite as resolve_and_track

    sat_res = resolve_and_track(satellite or "")
    if not sat_res.get("ok"):
        return sat_res

    port = _get_live_port()
    if port is None:
        open_globe()
        port = _wait_for_live_port(timeout_s=6.0)
        if port is None:
            return {
                "ok": False,
                "error": "globe_unreachable",
                "output": "Globe window launched, but control server did not respond in time.",
            }

    _http_json(
        f"http://127.0.0.1:{port}/api/control",
        method="POST",
        payload={
            "action": "focus_satellite",
            "satellite_id": sat_res["satellite_id"],
            "name": sat_res["name"],
            "lat": sat_res["lat"],
            "lon": sat_res["lon"],
        },
    )
    return {
        **sat_res,
        "focused": True,
        "port": port,
        "output": (
            f"Focusing on {sat_res['name']} in 2D view "
            f"({sat_res['lat']}°, {sat_res['lon']}°, alt {sat_res['alt_km']} km)."
        ),
    }


def main() -> int:
    if VENV_PYTHON.exists() and Path(sys.executable).resolve() != VENV_PYTHON.resolve():
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        result = subprocess.run([str(VENV_PYTHON)] + sys.argv, cwd=str(PROJECT_ROOT), env=env)
        return result.returncode

    if str(GLOBE_DIR) not in sys.path:
        sys.path.insert(0, str(GLOBE_DIR))

    from window import launch_globe  # type: ignore[import-not-found]
    return launch_globe()


if __name__ == "__main__":
    sys.exit(main())

