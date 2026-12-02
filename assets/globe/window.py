"""
A.Y.U. Globe - Hardware-Accelerated WebGL 2 Desktop Window
Powered by pywebview (Microsoft Edge WebView2), eliminating QtWebEngineCore.dll crashes.
Serves TypeScript-compiled WebGL 2 3D/2D Globe assets and disk-cached street tiles.
"""

from __future__ import annotations

import json
import logging
import mimetypes
import os
import re
import socket
import subprocess
import sys
import threading
import urllib.parse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional

import webview

# Ensure modern web & shader MIME types are recognized
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/javascript", ".mjs")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("application/json", ".json")
mimetypes.add_type("text/plain", ".glsl")

try:
    from .tile_cache import TileCacheManager
except ImportError:
    from tile_cache import TileCacheManager  # type: ignore[no-redef]

try:
    from .satellite_tracker import SatelliteTracker
except ImportError:
    from satellite_tracker import SatelliteTracker  # type: ignore[no-redef]

try:
    from .hooks import (
        attach_globe_overseer,
        handle_overseer_post,
        record_globe_breadcrumb,
        resolve_overseer_asset,
    )
except ImportError:
    from hooks import (  # type: ignore[no-redef]
        attach_globe_overseer,
        handle_overseer_post,
        record_globe_breadcrumb,
        resolve_overseer_asset,
    )

try:
    sys.path.insert(0, str(Path(__file__).resolve().parent / ".abilities"))
    from adsb_flights import FlightTracker  # type: ignore[import-not-found]
    from hazards import HazardTracker  # type: ignore[import-not-found]
    from places import SavedPlacesManager  # type: ignore[import-not-found]
    from weather_clouds import WeatherAndNightProvider  # type: ignore[import-not-found]
except Exception as _ab_exc:  # pragma: no cover
    FlightTracker = None  # type: ignore[assignment]
    HazardTracker = None  # type: ignore[assignment]
    SavedPlacesManager = None  # type: ignore[assignment]
    WeatherAndNightProvider = None  # type: ignore[assignment]

logger = logging.getLogger("AYU.Globe.Window")
logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")

_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from src.core.config import (
    GLOBE_COMPILED_DIR as COMPILED_DIR,
    GLOBE_CORE_DIR as CORE_DIR,
    GLOBE_DIR,
    GLOBE_SHADERS_DIR as SHADERS_DIR,
    GLOBE_STATE_JSON,
    GLOBE_WEB_DIR as WEB_DIR,
    save_json_config,
)

COMPILED_WEB_DIR = COMPILED_DIR / "web"
COMPILED_CORE_DIR = COMPILED_DIR / "core"
COMPILED_ABILITIES_DIR = COMPILED_DIR / ".abilities"

_TILE_ROUTE_RE = re.compile(r"^/api/tiles/(dark|street|satellite|hybrid)/(\d+)/(\d+)/(\d+)(?:\.[a-zA-Z0-9]+)?$")
_CLOUD_ROUTE_RE = re.compile(r"^/api/abilities/clouds/(\d+)/(\d+)/(\d+)(?:\.png)?$")
_NIGHT_ROUTE_RE = re.compile(r"^/api/abilities/nightlights/(\d+)/(\d+)/(\d+)(?:\.png)?$")


def _apply_dark_titlebar(title: str) -> None:
    """Apply pure-black Windows 11 DWM titlebar styling to the WebView2 window."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        user32 = ctypes.windll.user32
        dwmapi = ctypes.windll.dwmapi
        hwnd = user32.FindWindowW(None, title)
        if not hwnd:
            return
        dark = ctypes.c_int(1)
        black = ctypes.c_int(0x00000000)
        dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))   # DWMWA_USE_IMMERSIVE_DARK_MODE
        dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(black), ctypes.sizeof(black)) # DWMWA_CAPTION_COLOR
        dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(black), ctypes.sizeof(black)) # DWMWA_BORDER_COLOR
    except Exception:
        pass


def ensure_typescript_compiled() -> None:
    """Compile TypeScript sources if compiled output is missing or stale."""
    main_js = COMPILED_WEB_DIR / "main.js"
    tsconfig = GLOBE_DIR / "tsconfig.json"
    if not tsconfig.is_file():
        return

    needs_build = not main_js.is_file()
    if not needs_build:
        main_mtime = main_js.stat().st_mtime
        for src_dir in (WEB_DIR, CORE_DIR):
            for ts_file in src_dir.glob("*.ts"):
                if ts_file.stat().st_mtime > main_mtime:
                    needs_build = True
                    break
            if needs_build:
                break

    if needs_build:
        logger.info("Compiling TypeScript sources for A.Y.U. Globe...")
        cmd = ["cmd", "/c", "npx", "-p", "typescript", "tsc", "-p", str(tsconfig)]
        res = subprocess.run(cmd, cwd=str(GLOBE_DIR), capture_output=True, text=True)
        if res.returncode != 0:
            logger.warning("TypeScript compile warning/error:\n%s\n%s", res.stdout, res.stderr)
        else:
            logger.info("TypeScript compilation succeeded.")


class GlobeHttpHandler(SimpleHTTPRequestHandler):
    """HTTP handler serving WebGL2 Globe assets and disk-cached tile APIs."""

    tile_cache: TileCacheManager
    satellite_tracker: SatelliteTracker
    control_server: Any
    flight_tracker: Any
    hazard_tracker: Any
    places_manager: Any
    weather_provider: Any

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(WEB_DIR), **kwargs)

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def translate_path(self, path: str) -> str:
        clean_path = path.split("?", 1)[0].split("#", 1)[0]

        if clean_path in ("/", "/index.html"):
            return str(WEB_DIR / "index.html")

        if clean_path.startswith("/.overseer/"):
            rel = clean_path[len("/.overseer/"):].lstrip("/")
            resolved = resolve_overseer_asset(rel)
            if resolved is not None:
                return str(resolved)
            return str(WEB_DIR / rel)

        if clean_path.startswith("/shaders/"):
            rel = clean_path[len("/shaders/"):].lstrip("/")
            return str(SHADERS_DIR / rel)

        if clean_path.startswith("/core/"):
            rel = clean_path[len("/core/"):].lstrip("/")
            for candidate in (COMPILED_CORE_DIR / rel, COMPILED_CORE_DIR / f"{rel}.js"):
                if candidate.is_file():
                    return str(candidate)
            return str(COMPILED_CORE_DIR / rel)

        if clean_path.startswith("/.abilities/"):
            rel = clean_path[len("/.abilities/"):].lstrip("/")
            for candidate in (COMPILED_ABILITIES_DIR / rel, COMPILED_ABILITIES_DIR / f"{rel}.js"):
                if candidate.is_file():
                    return str(candidate)
            return str(COMPILED_ABILITIES_DIR / rel)

        if clean_path.startswith("/web/"):
            rel = clean_path[len("/web/"):].lstrip("/")
            for candidate in (
                COMPILED_WEB_DIR / rel,
                COMPILED_WEB_DIR / f"{rel}.js",
                WEB_DIR / rel,
            ):
                if candidate.is_file():
                    return str(candidate)
            return str(WEB_DIR / rel)

        rel = clean_path.lstrip("/")
        for candidate in (
            COMPILED_WEB_DIR / rel,
            COMPILED_WEB_DIR / f"{rel}.js",
            WEB_DIR / rel,
        ):
            if candidate.is_file():
                return str(candidate)
        return str(WEB_DIR / rel)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        clean_path = parsed.path

        # 1. Disk-cached slippy map tiles
        m = _TILE_ROUTE_RE.match(clean_path)
        if m:
            style, z_s, x_s, y_s = m.groups()
            data, mime, hit = self.tile_cache.get_tile(style, int(z_s), int(x_s), int(y_s))
            if data is None:
                self.send_error(404, "Tile not available")
                return
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Tile-Cache", "HIT" if hit else "MISS")
            self.send_header("Cache-Control", "public, max-age=31536000")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(data)
            return

        # 1b. Live RainViewer Clouds & NASA Black Marble Night Lights
        mc = _CLOUD_ROUTE_RE.match(clean_path)
        if mc and self.weather_provider:
            z_s, x_s, y_s = mc.groups()
            raw = self.weather_provider.get_cloud_tile(int(z_s), int(x_s), int(y_s))
            if raw is None:
                self.send_error(404, "Cloud tile unavailable")
                return
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "public, max-age=600")
            self.end_headers()
            self.wfile.write(raw)
            return

        mn = _NIGHT_ROUTE_RE.match(clean_path)
        if mn and self.weather_provider:
            z_s, x_s, y_s = mn.groups()
            raw = self.weather_provider.get_nightlight_tile(int(z_s), int(x_s), int(y_s))
            if raw is None:
                self.send_error(404, "Night-light tile unavailable")
                return
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "public, max-age=31536000")
            self.end_headers()
            self.wfile.write(raw)
            return

        # 2. Cache stats endpoint
        if clean_path == "/api/cache/stats":
            self._send_json(200, self.tile_cache.get_stats())
            return

        # 3. Geocode search endpoint
        if clean_path == "/api/geocode":
            qs = urllib.parse.parse_qs(parsed.query)
            q = (qs.get("q") or [""])[0]
            prox = None
            try:
                if "lat" in qs and "lon" in qs:
                    prox = (float(qs["lat"][0]), float(qs["lon"][0]))
            except ValueError:
                prox = None
            self._send_json(200, self.tile_cache.geocode(q, proximity=prox))
            return

        # 4. Satellite catalog & live NASA SSC tracking endpoints (max 5)
        if clean_path == "/api/satellites":
            self._send_json(200, self.satellite_tracker.get_catalog())
            return

        if clean_path == "/api/satellites/active":
            ids = self.satellite_tracker.get_active_ids()
            tracks = self.satellite_tracker.get_tracks(ids) if ids else {"satellites": [], "max_tracked": 5}
            tracks["active_ids"] = ids
            self._send_json(200, tracks)
            return

        if clean_path == "/api/satellites/track":
            qs = urllib.parse.parse_qs(parsed.query)
            raw_ids = (qs.get("ids") or [""])[0]
            ids = [x.strip() for x in raw_ids.split(",") if x.strip()]
            self._send_json(200, self.satellite_tracker.get_tracks(ids))
            return

        # 5. AI Control endpoints
        if clean_path == "/api/control/pending":
            cmds = self.control_server.pop_pending_commands()
            self._send_json(200, {"commands": cmds})
            return

        if clean_path == "/api/control/state":
            self._send_json(200, self.control_server.get_state())
            return

        # 6. Abilities endpoints: Live Flights, Hazards (Earthquakes/Wildfires), Saved Places
        if clean_path == "/api/abilities/flights":
            qs = urllib.parse.parse_qs(parsed.query)
            lat = float((qs.get("lat") or ["28.6139"])[0])
            lon = float((qs.get("lon") or ["77.2090"])[0])
            dist = int(float((qs.get("dist") or ["220"])[0]))
            res = self.flight_tracker.get_flights(lat=lat, lon=lon, dist_nm=dist) if self.flight_tracker else {"ok": False, "flights": []}
            self._send_json(200, res)
            return

        if clean_path == "/api/abilities/flights/nearest":
            qs = urllib.parse.parse_qs(parsed.query)
            lat = float((qs.get("lat") or ["28.6139"])[0])
            lon = float((qs.get("lon") or ["77.2090"])[0])
            q = (qs.get("q") or [""])[0]
            fl = self.flight_tracker.find_nearest_flight(lat=lat, lon=lon, callsign_query=q) if self.flight_tracker else None
            self._send_json(200, {"ok": fl is not None, "flight": fl})
            return

        if clean_path == "/api/abilities/flights/route":
            qs = urllib.parse.parse_qs(parsed.query)
            cs = (qs.get("callsign") or [""])[0]
            rt = self.flight_tracker.get_flight_route(cs) if self.flight_tracker else None
            self._send_json(200, {"ok": rt is not None, "route": rt})
            return

        if clean_path == "/api/abilities/flights/to":
            qs = urllib.parse.parse_qs(parsed.query)
            dest = (qs.get("dest") or [""])[0]
            orig = (qs.get("orig") or [""])[0]
            lat = float((qs.get("lat") or ["28.6139"])[0])
            lon = float((qs.get("lon") or ["77.2090"])[0])
            matches = self.flight_tracker.find_flights_matching(destination_query=dest, origin_query=orig, search_lat=lat, search_lon=lon) if self.flight_tracker else []
            top = matches[0] if matches else {}
            self._send_json(200, {"ok": len(matches) > 0, "matches": matches, **top})
            return

        if clean_path == "/api/abilities/hazards":
            qs = urllib.parse.parse_qs(parsed.query)
            kind = (qs.get("kind") or [""])[0]
            res = self.hazard_tracker.get_all(kind=kind) if self.hazard_tracker else {"ok": False, "earthquakes": [], "wildfires": []}
            self._send_json(200, res)
            return

        if clean_path == "/api/abilities/places":
            places = self.places_manager.list_places() if self.places_manager else []
            self._send_json(200, {"ok": True, "places": places})
            return

        super().do_GET()

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        content_len = int(self.headers.get("Content-Length", "0") or 0)
        raw_body = self.rfile.read(content_len) if content_len > 0 else b"{}"
        try:
            data = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        except Exception:
            data = {}

        overseer_resp = handle_overseer_post(parsed.path, data)
        if overseer_resp is not None:
            self._send_json(200, overseer_resp)
            return

        if parsed.path == "/api/control":
            self.control_server.enqueue_command(data)
            self._send_json(200, {"ok": True})
            return

        if parsed.path == "/api/control/state":
            self.control_server.update_state(data)
            self._send_json(200, {"ok": True})
            return

        if parsed.path == "/api/abilities/places":
            if not self.places_manager:
                self._send_json(500, {"ok": False, "error": "SavedPlacesManager unavailable"})
                return
            op = str(data.get("op", "save")).lower()
            if op == "delete":
                res = self.places_manager.delete_place(str(data.get("name", "")))
            else:
                res = self.places_manager.save_place(
                    name=str(data.get("name", "")),
                    lat=float(data.get("lat", 0.0)),
                    lon=float(data.get("lon", 0.0)),
                    zoom=float(data.get("zoom", 16.5)),
                )
            self._send_json(200, res)
            return

        if parsed.path == "/api/satellites/active":
            ids = data.get("ids") or []
            if isinstance(ids, str):
                ids = [x.strip() for x in ids.split(",") if x.strip()]
            clean_ids = self.satellite_tracker.set_active_ids(ids)
            tracks = self.satellite_tracker.get_tracks(clean_ids) if clean_ids else {"satellites": [], "max_tracked": 5}
            tracks["active_ids"] = clean_ids
            self._send_json(200, tracks)
            return

        if parsed.path == "/api/cache/clear":
            qs = urllib.parse.parse_qs(parsed.query)
            style = (qs.get("style") or [None])[0]
            record_globe_breadcrumb(category="api", action="POST", target="/api/cache/clear", value=str(style or "all"))
            stats = self.tile_cache.clear_cache(style=style)
            self._send_json(200, stats)
            return
        self.send_error(404, "Unknown endpoint")


class EmbeddedGlobeServer:
    """Runs the Globe HTTP server on an ephemeral localhost port."""

    def __init__(
        self,
        tile_cache: TileCacheManager,
        satellite_tracker: SatelliteTracker,
        window_cmd_cb: Optional[Any] = None,
    ) -> None:
        self.tile_cache = tile_cache
        self.satellite_tracker = satellite_tracker
        self.flight_tracker = FlightTracker() if FlightTracker else None
        self.hazard_tracker = HazardTracker() if HazardTracker else None
        self.places_manager = SavedPlacesManager() if SavedPlacesManager else None
        self.weather_provider = WeatherAndNightProvider() if WeatherAndNightProvider else None
        self.window_cmd_cb = window_cmd_cb
        self._cmd_lock = threading.Lock()
        self._pending_commands: list[dict[str, Any]] = []
        self._live_state: dict[str, Any] = {}
        self.port = self._find_free_port()
        handler_cls = type(
            "BoundGlobeHttpHandler",
            (GlobeHttpHandler,),
            {
                "tile_cache": tile_cache,
                "satellite_tracker": satellite_tracker,
                "control_server": self,
                "flight_tracker": self.flight_tracker,
                "hazard_tracker": self.hazard_tracker,
                "places_manager": self.places_manager,
                "weather_provider": self.weather_provider,
            },
        )
        self.httpd = ThreadingHTTPServer(("127.0.0.1", self.port), handler_cls)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        logger.info("Globe HTTP + Tile Cache server listening at http://127.0.0.1:%d", self.port)

    def enqueue_command(self, cmd: dict[str, Any]) -> None:
        action = str(cmd.get("action", "")).lower().strip()
        if action in ("close", "fullscreen", "focus", "reload", "devtools") and self.window_cmd_cb:
            self.window_cmd_cb(cmd)
            return
        with self._cmd_lock:
            self._pending_commands.append(cmd)

    def pop_pending_commands(self) -> list[dict[str, Any]]:
        with self._cmd_lock:
            cmds = list(self._pending_commands)
            self._pending_commands.clear()
            return cmds

    def update_state(self, state: dict[str, Any]) -> None:
        with self._cmd_lock:
            self._live_state.update(state)

    def get_state(self) -> dict[str, Any]:
        with self._cmd_lock:
            return dict(self._live_state)

    @staticmethod
    def _find_free_port() -> int:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            return int(s.getsockname()[1])

    def stop(self) -> None:
        try:
            self.httpd.shutdown()
            self.httpd.server_close()
        except Exception:
            pass


class GlobeWindowController:
    """Manages the Edge WebView2 window lifecycle and native AI window commands."""

    WINDOW_TITLE = "A.Y.U. // GLOBE"

    def __init__(self) -> None:
        self.tile_cache = TileCacheManager()
        self.satellite_tracker = SatelliteTracker()
        self.server = EmbeddedGlobeServer(
            self.tile_cache,
            self.satellite_tracker,
            window_cmd_cb=self._handle_window_command,
        )
        self.is_fullscreen = False
        self.window: Any = None
        save_json_config(GLOBE_STATE_JSON, {"port": self.server.port, "pid": os.getpid()})

    def _handle_window_command(self, cmd: dict[str, Any]) -> None:
        if self.window is None:
            return
        action = str(cmd.get("action", "")).lower().strip()
        if action == "close":
            self.window.destroy()
        elif action == "reload":
            self.window.evaluate_js("location.reload()")
        elif action == "focus":
            try:
                self.window.restore()
            except Exception:
                pass
            if sys.platform == "win32":
                try:
                    import ctypes
                    user32 = ctypes.windll.user32
                    hwnd = user32.FindWindowW(None, self.WINDOW_TITLE)
                    if hwnd:
                        user32.ShowWindow(hwnd, 9)
                        user32.BringWindowToTop(hwnd)
                        user32.SetForegroundWindow(hwnd)
                except Exception:
                    pass
        elif action == "fullscreen":
            val = cmd.get("value")
            if isinstance(val, str):
                v_low = val.strip().lower()
                if v_low in ("true", "1", "yes", "on"):
                    val = True
                elif v_low in ("false", "0", "no", "off"):
                    val = False
                else:
                    val = "toggle"
            if val is True and not self.is_fullscreen:
                self.window.toggle_fullscreen()
                self.is_fullscreen = True
            elif val is False and self.is_fullscreen:
                self.window.toggle_fullscreen()
                self.is_fullscreen = False
            elif val is None or val == "toggle":
                self.window.toggle_fullscreen()
                self.is_fullscreen = not self.is_fullscreen

    def _on_loaded(self) -> None:
        _apply_dark_titlebar(self.WINDOW_TITLE)

    def _on_closed(self) -> None:
        try:
            if GLOBE_STATE_JSON.is_file():
                GLOBE_STATE_JSON.unlink()
        except Exception:
            pass
        self.server.stop()

    def run(self) -> int:
        url = f"http://127.0.0.1:{self.server.port}/index.html"
        self.window = webview.create_window(
            title=self.WINDOW_TITLE,
            url=url,
            width=1380,
            height=880,
            min_size=(960, 640),
            background_color="#040408",
            resizable=True,
        )
        attach_globe_overseer(self.window, None, self.server)
        self.window.events.loaded += self._on_loaded
        self.window.events.closed += self._on_closed
        webview.start(gui="edgechromium", debug=True)
        return 0


def launch_globe() -> int:
    ensure_typescript_compiled()
    controller = GlobeWindowController()
    return controller.run()


if __name__ == "__main__":
    sys.exit(launch_globe())
