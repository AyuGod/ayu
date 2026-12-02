"""
Local HTTP Server for serving 3D Face assets, model.glb, textures and renderer HTML.
Ensures WebEngine and browser contexts can load glTF models and textures without CORS or file:// protocol blocks.
"""

from __future__ import annotations

import http.server
import os
from pathlib import Path
import socket
import threading
from typing import Optional


from core.config import FACE_DIR


class _CORSRequestHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        face_dir = str(FACE_DIR)
        super().__init__(*args, directory=face_dir, **kwargs)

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


class FaceServer:
    """Manages background HTTP server for 3D face avatar assets."""

    def __init__(self, host: str = "127.0.0.1", port: Optional[int] = None) -> None:
        self.host = host
        self.port = port
        self._httpd: Optional[http.server.HTTPServer] = None
        self._thread: Optional[threading.Thread] = None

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


_GLOBAL_SERVER: Optional[FaceServer] = None


def get_face_server() -> FaceServer:
    """Returns singleton FaceServer instance."""
    global _GLOBAL_SERVER
    if _GLOBAL_SERVER is None:
        _GLOBAL_SERVER = FaceServer()
    return _GLOBAL_SERVER
