"""
Local HTTP Server for serving 3D Face assets, model.glb, textures and renderer HTML.
Ensures WebEngine and browser contexts can load glTF models and textures without CORS or file:// protocol blocks.
"""

from __future__ import annotations

import http.server
from pathlib import Path
import threading

from core.config import FACE_DIR

SENTINEL_DIR = Path(FACE_DIR).resolve() / "sentinel"


class _CORSRequestHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        face_dir = str(FACE_DIR)
        super().__init__(*args, directory=face_dir, **kwargs)

    def translate_path(self, path: str) -> str:
        clean = path.split("?", 1)[0].split("#", 1)[0]
        if clean.startswith("/sentinel/") or clean == "/sentinel":
            rel = clean[len("/sentinel"):].lstrip("/") or "sentinel.html"
            target = (SENTINEL_DIR / rel).resolve()
            if target == SENTINEL_DIR.resolve() or SENTINEL_DIR.resolve() in target.parents:
                return str(target)
        return super().translate_path(path)

    def log_message(self, format, *args):
        # Silence routine HTTP access logging
        pass

    def end_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def do_OPTIONS(self):
        self.send_response(200)
        self.end_headers()

    def do_GET(self):
        clean = self.path.split("?", 1)[0].split("#", 1)[0]
        if clean.startswith("/sentinel/") or clean == "/sentinel":
            rel = clean[len("/sentinel"):].lstrip("/") or "sentinel.html"
            try:
                from face.sentinel_loader import load_sentinel_asset

                result = load_sentinel_asset(SENTINEL_DIR, rel)
            except Exception:
                self.send_error(500, "Sentinel load error")
                return
            if result is None:
                self.send_error(404, "Sentinel asset not found")
                return
            body, ctype = result
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
            self.send_header("Pragma", "no-cache")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)
            return
        return super().do_GET()


class FaceServer:
    """Manages background HTTP server for 3D face avatar assets."""

    def __init__(self, host: str = "127.0.0.1", port: int | None = None) -> None:
        self.host = host
        self.port = port
        self._httpd: http.server.HTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self, preferred_ports: tuple[int, ...] = (8765, 8766, 8767, 8768, 8769)) -> int:
        """Starts the server on preferred or available port, returning active port."""
        if self._httpd is not None and self.port is not None:
            return self.port

        candidates = (self.port,) if self.port else preferred_ports
        for p in candidates:
            try:
                self._httpd = http.server.HTTPServer((self.host, p), _CORSRequestHandler)
                self.port = p
                break
            except OSError:
                continue

        if self._httpd is None:
            # Fallback to ephemeral system-assigned port
            self._httpd = http.server.HTTPServer((self.host, 0), _CORSRequestHandler)
            self.port = self._httpd.server_port

        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return self.port

    def get_url(self, path: str = "face_renderer.html") -> str:
        """Returns full HTTP URL for a given asset path."""
        p = self.start()
        return f"http://{self.host}:{p}/{path.lstrip('/')}"

    def stop(self) -> None:
        """Stops the server gracefully."""
        if self._httpd:
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except Exception:
                pass
            self._httpd = None
            self._thread = None


_GLOBAL_SERVER: FaceServer | None = None


def get_face_server() -> FaceServer:
    """Returns singleton FaceServer instance."""
    global _GLOBAL_SERVER
    if _GLOBAL_SERVER is None:
        _GLOBAL_SERVER = FaceServer()
    return _GLOBAL_SERVER
