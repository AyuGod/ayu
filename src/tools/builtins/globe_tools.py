"""Self-registering Mapbox imagery and WebGL 2 3D/2D Globe & NASA satellite tools."""

from __future__ import annotations

import logging
from typing import Any

from tools.registry.registry import registry

logger = logging.getLogger("AYU.Tools.Globe")


async def execute_map_imagery(
    args: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Fetches sub-meter satellite / street imagery via Mapbox and persists it to .config/.mcp."""
    try:
        from actions.map import fetch_map_image

        return await fetch_map_image(
            location=args.get("location"),
            latitude=args.get("latitude"),
            longitude=args.get("longitude"),
            style=str(args.get("style", "satellite_streets")),
            zoom=args.get("zoom"),
            width=int(args.get("width", 800)),
            height=int(args.get("height", 800)),
            retina=bool(args.get("retina", True)),
            bearing=float(args.get("bearing", 0.0)),
            pitch=float(args.get("pitch", 0.0)),
            marker=bool(args.get("marker", True)),
            show_image=bool(args.get("show_image", False)),
        )
    except Exception as exc:
        logger.error("[Globe:map_imagery] Execution failed: %s", exc)
        return {"status": "error", "error": str(exc), "output": f"Map imagery failed: {exc}", "success": False}


def execute_open_globe(
    args: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Opens the A.Y.U. WebGL 2 3D/2D Globe window."""
    try:
        from actions.globe import open_globe
        res = open_globe(satellites=args.get("satellites"))
        return {"status": "ok", "success": bool(res.get("ok", True)), **res}
    except Exception as exc:
        logger.error("[Globe:open_globe] Execution failed: %s", exc)
        return {"status": "error", "success": False, "error": str(exc), "output": f"Failed to open globe: {exc}"}


def execute_track_satellites(
    args: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Tracks up to 5 real-time NASA satellites on the Globe or lists the catalog."""
    try:
        from actions.globe import open_globe
        from actions.globe_satellites import (
            find_night_hemisphere_satellite,
            find_satellites_near_location,
            list_satellites,
            track_satellites,
        )

        if args.get("location") and args.get("list_only", True):
            req_sats = args.get("satellites") or args.get("query") or None
            res = find_satellites_near_location(str(args["location"]), satellites=req_sats)
            if not res.get("ok"):
                return {"status": "error", "success": False, **res}
            parts = []
            for s in res.get("satellites", [])[:5]:
                eta_txt = f"in ~{s['eta_min']} min ({s['eta_local']} local)" if s.get("eta_local") else "now"
                pass_txt = "passes over/near target" if s.get("passes_over") else "does not pass directly overhead in next 45 min"
                parts.append(
                    f"{s['name']} (now {int(s['distance_km'])} km away; closest approach {int(s['closest_upcoming_km'])} km {eta_txt}, {pass_txt})"
                )
            summary = "; ".join(parts)
            return {
                "status": "ok",
                "success": True,
                "output": f"Satellite pass prediction for {res['location']}: {summary}",
                **res,
            }

        if str(args.get("hemisphere", "")).lower() == "night":
            if args.get("list_only"):
                res = find_night_hemisphere_satellite(list_all=True)
                names = ", ".join(f"{s['name']} ({s['lat']}°, {s['lon']}°)" for s in res.get("satellites", [])[:8])
                return {
                    "status": "ok" if res.get("ok") else "warning",
                    "success": bool(res.get("ok")),
                    "output": f"Found {res.get('count', 0)} satellites currently in the night hemisphere: {names}" if names else "No LEO satellites found in the night hemisphere right now.",
                    **res,
                }
            res = find_night_hemisphere_satellite(list_all=False)
            if res.get("ok") and args.get("open_window", True):
                open_globe()
            return {"status": "ok" if res.get("ok") else "error", "success": bool(res.get("ok")), **res}

        if args.get("list_only"):
            res = list_satellites(query=str(args.get("query", "")))
            return {"status": "ok", "success": True, "output": f"Found {res['matched']} of {res['total']} satellites.", **res}

        sats = args.get("satellites") or args.get("query") or []
        res = track_satellites(sats)
        if res.get("ok"):
            from actions.globe import _get_live_port, _http_json
            port = _get_live_port()
            if port is not None:
                _http_json(f"http://127.0.0.1:{port}/api/control", method="POST", payload={"action": "refresh_satellites"})
            if args.get("open_window", True):
                open_globe()
        summary = ", ".join(
            f"{s['name']} ({s['lat']}°, {s['lon']}°, {s['alt_km']} km)"
            for s in res.get("satellites", [])
        )
        return {
            "status": "ok" if res.get("ok") else "error",
            "success": bool(res.get("ok")),
            "output": summary or res.get("error", "No satellites tracked."),
            **res,
        }
    except Exception as exc:
        logger.error("[Globe:track_satellites] Execution failed: %s", exc)
        return {"status": "error", "success": False, "error": str(exc), "output": f"Satellite tracking failed: {exc}"}


def execute_globe_control(
    args: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Executes any full-window control command on the A.Y.U. WebGL 2 Globe."""
    try:
        from actions.globe import control_globe

        res = control_globe(
            action=str(args.get("action", "get_state")),
            location=args.get("location"),
            lat=args.get("lat"),
            lon=args.get("lon"),
            zoom=args.get("zoom"),
            style=args.get("style"),
            mode=args.get("mode"),
            grid=args.get("grid"),
            atmosphere=args.get("atmosphere"),
            spin=args.get("spin"),
            fullscreen=args.get("fullscreen"),
            satellites_panel=args.get("satellites_panel"),
            satellites=args.get("satellites"),
            cache_style=args.get("cache_style"),
            vision=args.get("vision"),
            flights=args.get("flights"),
            hazards=args.get("hazards"),
            place_name=args.get("place_name"),
            real_earth=args.get("real_earth"),
            origin=args.get("origin"),
            country=args.get("country"),
        )
        return {"status": "ok" if res.get("ok") else "error", "success": bool(res.get("ok")), **res}
    except Exception as exc:
        logger.error("[Globe:globe_control] Execution failed: %s", exc)
        return {"status": "error", "success": False, "error": str(exc), "output": f"Globe control failed: {exc}"}


def execute_focus_satellite(
    args: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Focuses (2D lock) or chases (3D cockpit cam) a specific NASA satellite."""
    try:
        from actions.globe import control_globe, focus_satellite_on_globe

        mode = str(args.get("mode", "2d_lock")).lower().strip()
        sat = args.get("satellite") or args.get("name")
        if args.get("exit"):
            res = focus_satellite_on_globe(clear=True)
        elif mode == "3d_chase" or "chase" in mode:
            res = control_globe(action="chase_satellite", satellites=[sat] if sat else None)
        else:
            res = focus_satellite_on_globe(satellite=sat, clear=False)
        return {"status": "ok" if res.get("ok") else "error", "success": bool(res.get("ok")), **res}
    except Exception as exc:
        logger.error("[Globe:focus_satellite] Execution failed: %s", exc)
        return {"status": "error", "success": False, "error": str(exc), "output": f"Focus satellite failed: {exc}"}


_GLOBE_TOOLS = (
    (
        {
            "name": "map_imagery",
            "description": (
                "[PRIMARY ACTION] Fetches crisp, sub-meter street-level and campus satellite imagery "
                "using Mapbox (Maxar optical imagery). Automatically geocodes place names, landmarks, "
                "universities, or coordinates, selects optimal zoom, and saves the high-DPI image "
                "and metadata to .config/.mcp/images/. Use this whenever the user asks for a "
                "satellite image, street map, aerial view, or to show a location on a map."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "location": {"type": "string", "description": "Place name, university, landmark, address, or 'lat, lon' string (e.g. 'Galgotias University')."},
                    "latitude": {"type": "number", "description": "Optional explicit latitude if known."},
                    "longitude": {"type": "number", "description": "Optional explicit longitude if known."},
                    "style": {
                        "type": "string",
                        "description": "Map layer style: 'satellite_streets' (satellite + labels, default), 'satellite' (pure aerial), 'streets', 'outdoors', 'dark', or 'light'.",
                        "enum": ["satellite_streets", "satellite", "streets", "outdoors", "dark", "light"],
                    },
                    "zoom": {"type": "number", "description": "Optional zoom level (0-22). If omitted, dynamically inferred (e.g. 17.5 for campuses/buildings)."},
                    "show_image": {"type": "boolean", "description": "If true, opens the saved satellite image in the desktop image viewer (default: true when user says 'show me')."},
                    "marker": {"type": "boolean", "description": "Whether to drop a pin marker at the target location (default: true)."},
                },
            },
            "behavior": "NON_BLOCKING",
            "scope": "voice",
            "tier": "primary_native",
            "mcp_mirror": None,
        },
        execute_map_imagery,
    ),
    (
        {
            "name": "open_globe",
            "description": (
                "[PRIMARY ACTION] Opens the interactive A.Y.U. WebGL 2 3D/2D Globe window, "
                "optionally displaying up to 5 real-time NASA Earth-orbiting satellites on launch. "
                "Use whenever the user asks to open the globe, 3D Earth, or view satellites on the globe."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "satellites": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional list of up to 5 NASA satellite names/IDs to track immediately (e.g. ['ISS', 'Aqua', 'Landsat 8']).",
                    },
                },
            },
            "behavior": "NON_BLOCKING",
            "scope": "voice",
            "tier": "primary_native",
            "mcp_mirror": None,
        },
        execute_open_globe,
    ),
    (
        {
            "name": "track_satellites",
            "description": (
                "[PRIMARY ACTION] Tracks up to 5 real-time NASA Earth-orbiting satellites on the A.Y.U. Globe "
                "(in both 3D and 2D modes) using `assets/globe/catalogs/satellites.json` and NASA SSCWeb live positions, "
                "lists/searches available satellites when `list_only=true`, or predicts exact pass/approach ETA over a `location`. "
                "Use whenever the user asks to track, show, find satellites, or ask when a satellite will pass over a city/country."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "satellites": {"type": "array", "items": {"type": "string"}, "description": "Up to 5 satellite names or IDs to track (e.g. ['ISS', 'Aqua'])."},
                    "query": {"type": "string", "description": "Optional search keyword when listing available satellites."},
                    "list_only": {"type": "boolean", "description": "If true, lists/searches matching satellites in the catalog without changing active tracking."},
                    "hemisphere": {"type": "string", "enum": ["all", "night"], "description": "Set to 'night' to find satellites currently in Earth's night hemisphere."},
                    "location": {"type": "string", "description": "Optional country or city (e.g. 'India', 'Japan') to find approaching satellites or predict exact pass ETA for `satellites`."},
                    "open_window": {"type": "boolean", "description": "If true, also opens the Globe window if it is not already running (default: true)."},
                },
            },
            "behavior": "NON_BLOCKING",
            "scope": "voice",
            "tier": "primary_native",
            "mcp_mirror": None,
        },
        execute_track_satellites,
    ),
    (
        {
            "name": "globe_control",
            "description": (
                "[PRIMARY ACTION] Full AI control over the A.Y.U. WebGL 2 3D/2D Globe window. "
                "IMPORTANT: Only call when the user EXPLICITLY asks to change or view something on the Globe. "
                "Execute ONLY the single requested action — NEVER chain or trigger unrequested actions like focus_flight, "
                "next_earthquake, or next_wildfire. "
                "Use action='fly_to' with location='<city>' and flights=True to show live flights OVER a city/region "
                "(e.g. 'Show me flights over Delhi'). Use action='find_flight_to' ONLY to find which flight is flying TO a destination "
                "(with optional origin/country). "
                "Can fly to any city/landmark/saved-place/coordinates, plot exact coordinates with a wave ping ('plot_point'), "
                "switch map style or tactical vision shader, "
                "switch 3D/2D/Real-Earth, zoom, toggle layers, focus flights/hazards, chase satellites, or manage saved places. "
                "When plotting exact coordinates (e.g. from DRONZER !location), use action='plot_point' with lat, lon, and place_name."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "description": (
                            "Control action: 'open', 'close', 'fly_to', 'set_style', 'set_vision', 'set_mode', "
                            "'zoom_in', 'zoom_out', 'set_zoom', 'reset', 'set_grid', 'set_atmosphere', 'set_spin', "
                            "'fullscreen', 'satellites_panel', 'track_satellites', 'clear_satellites', 'chase_satellite', "
                            "'chase_night_satellite', 'set_flights', 'focus_flight', 'find_flight_to', 'set_hazards', "
                            "'show_earthquakes', 'show_wildfires', 'show_cyclones', 'show_volcanoes', 'show_all_hazards', "
                            "'focus_earthquake', 'next_earthquake', "
                            "'focus_wildfire', 'next_wildfire', 'focus_cyclone', 'next_cyclone', 'focus_volcano', 'next_volcano', "
                            "'save_place', 'list_places', 'delete_place', 'show_places', 'hide_places', 'toggle_places', "
                            "'plot_point', 'clear_points', 'set_real_earth', "
                            "'real_earth', 'holo_globe', 'clear_cache', 'reload', 'focus', 'get_state'."
                        ),
                    },
                    "location": {"type": "string", "description": "City, street, landmark, saved place name (e.g. 'Home', 'Office'), or 'lat, lon' to fly to (e.g. 'Tokyo', 'Eiffel Tower'). For saved places like 'Home', pass location='Home' and omit zoom so it flies to exact saved coordinates at max zoom."},
                    "lat": {"type": "number", "description": "Target latitude (-85 to 85) for fly_to."},
                    "lon": {"type": "number", "description": "Target longitude (-180 to 180) for fly_to."},
                    "zoom": {"type": "number", "description": "Zoom level (1.1 to 19.6; >=5.0 enters 2D street tiles, <4.45 returns to 3D)."},
                    "style": {"type": "string", "enum": ["dark", "street", "satellite", "hybrid"], "description": "Map style to switch to."},
                    "mode": {"type": "string", "enum": ["3d", "2d", "toggle"], "description": "View mode: '3d', '2d', or 'toggle'."},
                    "grid": {"type": "boolean", "description": "Enable/disable lat-lon graticule grid."},
                    "atmosphere": {"type": "boolean", "description": "Enable/disable 3D atmospheric glow."},
                    "spin": {"type": "boolean", "description": "Enable/disable 3D auto-rotation."},
                    "fullscreen": {"type": "boolean", "description": "Enable/disable fullscreen mode."},
                    "satellites_panel": {"type": "boolean", "description": "Open/close the NASA satellites drawer."},
                    "satellites": {"type": "array", "items": {"type": "string"}, "description": "Optional list of up to 5 NASA satellites to track."},
                    "cache_style": {"type": "string", "description": "Optional style name when clearing disk tile cache."},
                    "vision": {"type": "string", "enum": ["normal", "flir", "nvg", "crt"], "description": "Tactical vision shader mode: 'normal', 'flir' (thermal), 'nvg' (night-vision), 'crt'."},
                    "flights": {"type": "boolean", "description": "Enable/disable live ADS-B aircraft overlay."},
                    "hazards": {"type": "boolean", "description": "Enable/disable live USGS earthquakes & NASA EONET wildfires overlay."},
                    "place_name": {"type": "string", "description": "Name of a saved coordinate marker (e.g. 'Home', 'Office') or flight callsign."},
                    "real_earth": {"type": "boolean", "description": "True for Real Earth mode (day/night hemisphere, clouds, night city lights), False for default Holo Globe."},
                    "origin": {"type": "string", "description": "Origin/boarding city or country for find_flight_to (e.g. 'Delhi', 'India')."},
                    "country": {"type": "string", "description": "Country airspace to search for flights in find_flight_to (e.g. 'India', 'UK')."},
                },
                "required": ["action"],
            },
            "behavior": "NON_BLOCKING",
            "scope": "voice",
            "tier": "primary_native",
            "mcp_mirror": None,
        },
        execute_globe_control,
    ),
    (
        {
            "name": "focus_satellite",
            "description": (
                "[PRIMARY ACTION] Focuses or chases a specific NASA satellite on the A.Y.U. Globe. "
                "Use mode='2d_lock' when the user asks to focus/lock onto a satellite in 2D view. "
                "Use mode='3d_chase' when the user asks to enable chase mode, 3D chase cam, or cockpit view on a satellite. "
                "Set exit=true to exit focus/chase mode."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "satellite": {"type": "string", "description": "Name or ID of the NASA satellite (e.g. 'ISS', 'Aqua', 'Landsat 8')."},
                    "mode": {"type": "string", "enum": ["2d_lock", "3d_chase"], "description": "'2d_lock' for 2D top-down orbital lock, '3d_chase' for 3D cockpit chase mode."},
                    "exit": {"type": "boolean", "description": "If true, exits satellite focus/chase mode."},
                },
            },
            "behavior": "NON_BLOCKING",
            "scope": "voice",
            "tier": "primary_native",
            "mcp_mirror": None,
        },
        execute_focus_satellite,
    ),
)

for _schema, _handler in _GLOBE_TOOLS:
    registry.register(
        str(_schema["name"]),
        schema=_schema,
        handler=_handler,
        scope="voice",
        toolset="globe",
        source="voice",
    )

