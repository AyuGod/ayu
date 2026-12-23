"""
A.Y.U. Holo Orb - TypeScript Dashboard Window
Hardware-accelerated desktop viewer powered by pywebview (Microsoft Edge WebView2).
Serves TypeScript-compiled WebGL 2 Neural Dashboard assets.
"""

from __future__ import annotations

import json
import logging
import mimetypes
import os
import queue
import socket
import sys
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import webview

# Ensure modern web MIME types are recognized
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/javascript", ".ts")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("application/json", ".json")

try:
    from .orbital_store import get_orbital_store
    from .speech_worker import LiveSessionWorker
except ImportError:
    from orbital_store import get_orbital_store  # type: ignore[no-redef]
    from speech_worker import LiveSessionWorker  # type: ignore[no-redef]

logger = logging.getLogger("DashTSWindow")
logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")

from core.config import (
    DASHBOARD_CHAT_DIR as CHAT_DIR,
)
from core.config import (
    DASHBOARD_COMPILED_DIR as COMPILED_DIR,
)
from core.config import (
    DASHBOARD_OVERSEER_DIR as OVERSEER_DIR,
    get_bot_callsign,
)
from core.config import (
    DASHBOARD_WEB_DIR as WEB_DIR,
    FACE_DIR,
)

COMPILED_WEB_DIR = COMPILED_DIR / "web"
COMPILED_CHAT_DIR = COMPILED_DIR / "chat"
COMPILED_OVERSEER_DIR = COMPILED_DIR / ".overseer"

if str(OVERSEER_DIR) not in sys.path:
    sys.path.insert(0, str(OVERSEER_DIR))

try:
    from __init__ import attach_overseer  # type: ignore[import-not-found]
    from crash_analyzer import CrashAnalyzer  # type: ignore[import-not-found]
except Exception:
    try:
        from .overseer import CrashAnalyzer, attach_overseer  # type: ignore[import-not-found]
    except Exception:
        class CrashAnalyzer:  # type: ignore[no-redef]
            @staticmethod
            def record_telemetry(data: Any) -> None: pass
            @staticmethod
            def record_gl_error(data: Any) -> None: pass
            @staticmethod
            def write_report(data: Any) -> None: pass
            @staticmethod
            def query_recent_windows_event_log(within_seconds: int = 180) -> Any: return None
        def attach_overseer(window: Any, page: Any, server: Any = None) -> None: pass


class DashHttpRequestHandler(SimpleHTTPRequestHandler):
    """HTTP handler serving dashboard web assets and live IPC endpoints."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(WEB_DIR), **kwargs)

    def translate_path(self, path: str) -> str:
        clean_path = path.split("?", 1)[0].split("#", 1)[0]
        if clean_path.startswith("/sentinel/") or clean_path == "/sentinel":
            rel = clean_path[len("/sentinel"):].lstrip("/") or "sentinel.html"
            sentinel_root = (FACE_DIR / "sentinel").resolve()
            target = (sentinel_root / rel).resolve()
            if target == sentinel_root or sentinel_root in target.parents:
                return str(target)
            return str(sentinel_root / "sentinel.html")

        if clean_path.startswith("/.overseer/"):
            rel = clean_path[len("/.overseer/"):].lstrip("/")
            compiled_target = COMPILED_OVERSEER_DIR / rel
            if compiled_target.exists():
                return str(compiled_target)
            if (COMPILED_OVERSEER_DIR / f"{rel}.js").exists():
                return str(COMPILED_OVERSEER_DIR / f"{rel}.js")
            src_target = OVERSEER_DIR / rel
            if src_target.exists():
                return str(src_target)
            if (OVERSEER_DIR / f"{rel}.js").exists():
                return str(OVERSEER_DIR / f"{rel}.js")
            return str(compiled_target)

        if clean_path.startswith("/chat/"):
            rel = clean_path[len("/chat/"):].lstrip("/")
            # 1. Check compiled/chat directory first
            compiled_target = COMPILED_CHAT_DIR / rel
            if compiled_target.exists():
                return str(compiled_target)
            if (COMPILED_CHAT_DIR / f"{rel}.js").exists():
                return str(COMPILED_CHAT_DIR / f"{rel}.js")
            # 2. Fall back to source chat directory
            src_target = CHAT_DIR / rel
            if src_target.exists():
                return str(src_target)
            if (CHAT_DIR / f"{rel}.js").exists():
                return str(CHAT_DIR / f"{rel}.js")
            if (CHAT_DIR / f"{rel}.ts").exists():
                return str(CHAT_DIR / f"{rel}.ts")
            return str(compiled_target)

        # Base directory path translation (web)
        rel = clean_path.lstrip("/")
        if not rel:
            return str(WEB_DIR / "index.html")

        # 1. Check compiled/web directory first
        compiled_target = COMPILED_WEB_DIR / rel
        if compiled_target.exists():
            return str(compiled_target)
        if (COMPILED_WEB_DIR / f"{rel}.js").exists():
            return str(COMPILED_WEB_DIR / f"{rel}.js")

        # If .ts is requested, check if compiled .js exists in compiled/web
        if rel.endswith(".ts"):
            js_name = f"{Path(rel).stem}.js"
            if (COMPILED_WEB_DIR / js_name).exists():
                return str(COMPILED_WEB_DIR / js_name)

        # 2. Fall back to source web directory
        src_target = WEB_DIR / rel
        if src_target.exists():
            return str(src_target)
        if (WEB_DIR / f"{rel}.js").exists():
            return str(WEB_DIR / f"{rel}.js")
        if (WEB_DIR / f"{rel}.ts").exists():
            return str(WEB_DIR / f"{rel}.ts")

        return super().translate_path(path)

    def guess_type(self, path: str | os.PathLike[str]) -> str:
        clean_path = os.fspath(path).split("?", 1)[0].split("#", 1)[0].lower()
        if clean_path.endswith(".js") or clean_path.endswith(".ts") or clean_path.endswith("orb"):
            return "text/javascript; charset=utf-8"
        if clean_path.endswith(".css"):
            return "text/css; charset=utf-8"
        if clean_path.endswith(".json") or clean_path.endswith(".map"):
            return "application/json; charset=utf-8"
        return super().guess_type(path)

    def end_headers(self):
        super().end_headers()

    def log_message(self, format, *args):
        # Suppress standard HTTP access logs
        pass

    def do_POST(self):
        worker = getattr(self.server, "worker", None)
        content_length = int(self.headers.get("Content-Length", 0))
        post_data = self.rfile.read(content_length) if content_length > 0 else b"{}"

        try:
            data = json.loads(post_data.decode("utf-8")) if post_data else {}
        except Exception:
            data = {}

        if hasattr(CrashAnalyzer, "record_breadcrumb") and self.path != "/api/overseer/telemetry":
            CrashAnalyzer.record_breadcrumb(
                category="api",
                action="POST",
                target=self.path,
                details=data if self.path != "/api/overseer/crash" else None,
            )

        if self.path == "/api/prompt":
            text = str(data.get("text") or data.get("prompt", "")).strip()
            success = worker.send_prompt(text) if worker else False
            self._send_json({"status": "ok" if success else "failed", "prompt": text})
            return

        elif self.path == "/api/confirm":
            confirm_id = str(data.get("id", ""))
            approved = bool(data.get("approved", False))
            success = worker.respond_confirm(confirm_id, approved) if worker else False
            self._send_json({"status": "ok" if success else "failed"})
            return

        elif self.path == "/api/addressee_feedback":
            event_id = str(data.get("event_id", "")).strip()
            label = str(data.get("label", "")).strip()
            try:
                weight = float(data.get("weight", 1.0))
            except (TypeError, ValueError):
                weight = 1.0
            success = (
                worker.record_addressee_feedback(event_id, label, weight=weight)
                if worker and hasattr(worker, "record_addressee_feedback")
                else False
            )
            self._send_json({
                "status": "ok" if success else "failed",
                "event_id": event_id,
                "label": label,
            })
            return

        elif self.path == "/api/doubt_answer":
            alias = str(data.get("alias", "")).strip()
            answer = str(data.get("answer", "")).strip()
            entity_type = str(data.get("entity_type", "DIRECTORY")).strip()
            try:
                from brain.cognitive.doubts import DoubtEngine
                de = DoubtEngine.get_instance()
                de.resolve_doubt(raw_alias=alias, confirmed_target=answer, entity_type=entity_type)
            except Exception as ex:
                logger.warning(f"Error saving resolved doubt: {ex}")

            if worker and hasattr(worker, "send_prompt"):
                worker.send_prompt(f"Regarding '{alias}', I meant '{answer}'.")
            self._send_json({"status": "ok", "answer": answer})
            return

        elif self.path == "/api/test_doubt":
            if worker and hasattr(worker, "ui") and hasattr(worker.ui, "doubt_clarify"):
                worker.ui.doubt_clarify(
                    question="Did you mean 'A.Y.U.bkp' or 'A.Y.U'?",
                    original_target="ayu",
                    suggested_target="A.Y.U.bkp",
                    candidates=[["A.Y.U.bkp", 0.96], ["A.Y.U", 0.91]],
                    entity_type="DIRECTORY",
                )
            self._send_json({"status": "ok"})
            return

        elif self.path == "/api/mute":
            muted = bool(data.get("muted", False))
            if worker:
                worker.set_muted(muted)
            self._send_json({"status": "ok", "muted": muted})
            return

        elif self.path == "/api/focus_mode":
            enabled = data.get("enabled", None)
            if worker:
                if enabled is None:
                    new_state = worker.set_focus_mode(not worker.focus_mode)
                else:
                    new_state = worker.set_focus_mode(bool(enabled))
            else:
                new_state = False
            self._send_json({"status": "ok", "focus_mode": new_state})
            return

        elif self.path == "/api/sentinel_mode":
            enabled = data.get("enabled", None)
            if worker:
                if enabled is None:
                    new_state = worker.set_sentinel_mode(not worker.sentinel_mode)
                else:
                    new_state = worker.set_sentinel_mode(bool(enabled))
            else:
                new_state = False
            self._send_json({"status": "ok", "sentinel_mode": new_state})
            return

        elif self.path == "/api/toggle_engine":
            if worker:
                if worker.is_running:
                    worker.stop()
                else:
                    worker.start()
            self._send_json({"status": "ok", "running": worker.is_running if worker else False})
            return

        elif self.path == "/api/overseer/telemetry":
            CrashAnalyzer.record_telemetry(data)
            self._send_json({"status": "ok"})
            return

        elif self.path == "/api/overseer/crash":
            logger.critical("[OVERSEER ALERT] WebGL 2 crash reported by frontend sentinel!")
            report = {
                "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                "event_type": data.get("type", "WEBGL_FRONTEND_CRASH"),
                "crash_data": data.get("data", {}),
                "last_webgl_telemetry": data.get("telemetry", {}),
                "windows_event_log": CrashAnalyzer.query_recent_windows_event_log(within_seconds=180),
                "explanation": "Frontend WebGL2 Context Loss or unhandled JS exception captured by Overseer Sentinel.",
                "remedy": (
                    "1. Direct3D 11 ANGLE backend recommended: add --use-angle=d3d11.\n"
                    "2. Avoid experimental Chromium flags like --enable-webgl2-compute-context.\n"
                    "3. Check for out-of-memory or unbounded uniform array updates."
                )
            }
            CrashAnalyzer.write_report(report)
            self._send_json({"status": "ok"})
            return

        elif self.path == "/api/overseer/error":
            logger.warning("[OVERSEER NOTICE] WebGL 2 Shader/Program Error reported by frontend")
            CrashAnalyzer.record_gl_error(data)
            self._send_json({"status": "ok"})
            return

        elif self.path == "/api/audio_device":
            direction = str(data.get("direction", "output")).lower()
            device_name = data.get("device")
            if worker and hasattr(worker, "set_audio_device"):
                worker.set_audio_device(direction, device_name)
                self._send_json({
                    "status": "ok",
                    "direction": direction,
                    "device": device_name,
                    "headphones": getattr(worker, "assume_headphones", False),
                })
            else:
                self._send_json({"status": "error", "message": "Worker not available"})
            return

        elif self.path == "/api/headphone_mode":
            enabled = bool(data.get("enabled", False))
            if worker and hasattr(worker, "set_headphone_mode"):
                worker.set_headphone_mode(enabled)
                self._send_json({"status": "ok", "headphones": enabled})
            else:
                self._send_json({"status": "error", "message": "Worker not available"})
            return

        elif self.path == "/api/cognitive/feedback":
            decision_id = str(data.get("decision_id", "")).strip()
            feedback = str(data.get("feedback", "")).strip()
            if not decision_id or not feedback:
                self._send_json({"status": "error", "message": "decision_id and feedback required"}, status=400)
                return
            try:
                from core.cognitive_bridge import get_cognitive_bridge
                res = get_cognitive_bridge().record_feedback(decision_id, feedback)
                self._send_json({"status": "ok", **res})
            except Exception as ex:
                self._send_json({"status": "error", "message": str(ex)}, status=500)
            return

        elif self.path == "/api/settings/biometric":
            enabled = bool(data.get("enabled", True))
            try:
                from core.settings import update_settings

                update_settings({"speech_filters": {"speaker_verification_enabled": enabled}})
                self._send_json({"status": "ok", "enabled": enabled})
            except Exception as ex:
                self._send_json({"status": "error", "message": str(ex)}, status=500)
            return

        elif self.path == "/api/orbital_cards":
            try:
                card = get_orbital_store().upsert_card(data, broadcast=True)
                self._send_json({"status": "ok", "card": card})
            except Exception as ex:
                self._send_json({"status": "error", "message": str(ex)}, status=500)
            return

        elif self.path == "/api/orbital_cards/summon":
            query = str(data.get("id") or data.get("query") or "").strip()
            if not query:
                self._send_json({"status": "error", "message": "id or query required"}, status=400)
                return
            card = get_orbital_store().summon(query)
            if card:
                self._send_json({"status": "ok", "card": card})
            else:
                self._send_json({"status": "not_found", "query": query}, status=404)
            return

        elif self.path == "/api/orbital_cards/dismiss":
            card_id = data.get("id")
            get_orbital_store().dismiss(str(card_id) if card_id else None)
            self._send_json({"status": "ok"})
            return

        elif self.path == "/api/hud/control":
            dispatch = getattr(self.server, "dispatch_event", None)
            if callable(dispatch):
                dispatch("hud_control", json.dumps(data))
            self._send_json({"status": "ok"})
            return

        elif self.path == "/api/hud/terminal/spawn":
            dispatch = getattr(self.server, "dispatch_event", None)
            payload = {"action": "spawn", **data}
            if callable(dispatch):
                dispatch("hud_terminal", json.dumps(payload))
            self._send_json({"status": "ok"})
            return

        elif self.path == "/api/hud/terminal/append":
            dispatch = getattr(self.server, "dispatch_event", None)
            payload = {"action": "append", **data}
            if callable(dispatch):
                dispatch("hud_terminal", json.dumps(payload))
            self._send_json({"status": "ok"})
            return

        elif self.path == "/api/hud/terminal/close":
            dispatch = getattr(self.server, "dispatch_event", None)
            payload = {"action": "close", **data}
            if callable(dispatch):
                dispatch("hud_terminal", json.dumps(payload))
            self._send_json({"status": "ok"})
            return

        self.send_response(404)
        self.end_headers()

    def do_GET(self) -> None:
        if hasattr(CrashAnalyzer, "record_breadcrumb") and self.path != "/api/audio_status":
            CrashAnalyzer.record_breadcrumb(category="api", action="GET", target=self.path)

        clean_path = self.path.split("?", 1)[0].split("#", 1)[0]
        if clean_path.startswith("/sentinel/") or clean_path == "/sentinel":
            rel = clean_path[len("/sentinel"):].lstrip("/") or "sentinel.html"
            try:
                from face.sentinel_loader import load_sentinel_asset

                result = load_sentinel_asset(FACE_DIR / "sentinel", rel)
            except Exception as ex:
                logger.warning(f"Sentinel loader failed for '{rel}': {ex}")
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

        if self.path == "/api/settings/biometric":
            try:
                from core.settings import get_setting

                enabled = bool(get_setting("speech_filters", "speaker_verification_enabled", True))
                self._send_json({"status": "ok", "enabled": enabled})
            except Exception as ex:
                self._send_json({"status": "error", "enabled": True, "message": str(ex)}, status=500)
            return

        if self.path == "/api/audio_status":
            worker = getattr(self.server, "worker", None)
            is_hp = getattr(worker, "assume_headphones", False) if worker else False
            cur_in = (getattr(worker, "input_device", None) if worker else None) or "Default Microphone"
            cur_out = (getattr(worker, "output_device", None) if worker else None) or "Default Speaker"
            self._send_json({
                "headphones": is_hp,
                "current_input": cur_in,
                "current_output": cur_out,
            })
            return

        if self.path == "/api/audio_devices":
            worker = getattr(self.server, "worker", None)
            if worker and hasattr(worker, "get_audio_devices_info"):
                res = worker.get_audio_devices_info()
            else:
                res = {
                    "inputs": [],
                    "outputs": [],
                    "current_input": "",
                    "current_output": "",
                    "resolved_input": "Default Microphone",
                    "resolved_output": "Default Speaker",
                    "headphones": False,
                }
            self._send_json(res)
            return

        if self.path == "/api/status":
            worker = getattr(self.server, "worker", None)
            res = {
                "running": worker.is_running if worker else False,
                "available": worker.is_available if worker else False,
                "state": worker.ui.current_state if worker else "offline",
                "muted": worker.ui.muted if worker else False,
                "focus_mode": worker.focus_mode if worker else False,
                "sentinel_mode": worker.sentinel_mode if worker else False,
            }
            self._send_json(res)
            return

        if self.path == "/api/orbital_cards":
            cards = get_orbital_store().list_cards()
            self._send_json({"status": "ok", "cards": cards})
            return

        if self.path == "/api/system/telemetry":
            self._send_json(_collect_system_telemetry())
            return

        if self.path.startswith("/api/dronzer/media/"):
            rel_media = self.path[len("/api/dronzer/media/"):].split("?", 1)[0].lstrip("/")
            try:
                from urllib.parse import unquote
                from core.config import DRONZER_LOOT_DIR
                rel_media = unquote(rel_media)
                base_dir = Path(DRONZER_LOOT_DIR).resolve()
                target = (base_dir / rel_media).resolve()
                if not str(target).startswith(str(base_dir)) or not target.is_file():
                    self.send_error(404, "Media not found")
                    return
                ctype = self.guess_type(target)
                data_bytes = target.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data_bytes)))
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                self.wfile.write(data_bytes)
                return
            except Exception as ex:
                self._send_json({"status": "error", "message": str(ex)}, status=500)
                return

        if self.path == "/api/cognitive/status":
            try:
                from core.cognitive_bridge import get_cognitive_bridge
                self._send_json({"status": "ok", **get_cognitive_bridge().get_status()})
            except Exception as ex:
                self._send_json({"status": "error", "message": str(ex)}, status=500)
            return

        elif self.path == "/api/settings/biometric":
            enabled = bool(data.get("enabled", True))
            try:
                from core.settings import update_settings

                update_settings({"speech_filters": {"speaker_verification_enabled": enabled}})
                self._send_json({"status": "ok", "enabled": enabled})
            except Exception as ex:
                self._send_json({"status": "error", "message": str(ex)}, status=500)
            return
        super().do_GET()

    def _send_json(self, payload: dict[str, Any], status: int = 200) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)


class EmbeddedServer:
    """Lightweight localhost HTTP daemon serving WebGL frontend assets."""

    def __init__(self, directory: Path, worker: Any = None):
        self.directory = directory
        self.worker = worker
        self.port = self._find_free_port()
        self.server: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/index.html"

    @staticmethod
    def _find_free_port() -> int:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]

    def start(self) -> bool:
        try:
            self.server = ThreadingHTTPServer(("127.0.0.1", self.port), DashHttpRequestHandler)
            setattr(self.server, "worker", self.worker)
            self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
            self.thread.start()
            logger.info(f"Embedded Dash HTTP server listening on http://127.0.0.1:{self.port}")
            return True
        except Exception as e:
            logger.warning(f"Failed to start embedded HTTP server: {e}. Falling back to file:// scheme.")
            return False

    def stop(self) -> None:
        if hasattr(self, "_orbital_emitter"):
            try:
                get_orbital_store().unregister_emitter(self._orbital_emitter)
            except Exception:
                pass

        if self.server:
            try:
                self.server.shutdown()
                self.server.server_close()
            except Exception:
                pass


_TELEMETRY_LOCK = threading.Lock()
_TELEMETRY_START_TS = time.time()
_TELEMETRY_LAST_NET: tuple[float, int, int] | None = None
_TELEMETRY_CPU_SAMPLES: list[float] = []
_TELEMETRY_PRIMED = False

try:
    import psutil as _psutil_prime  # type: ignore[import-untyped]
    _psutil_prime.cpu_percent(interval=None)
    _TELEMETRY_PRIMED = True
except Exception:
    pass


def _collect_system_telemetry() -> dict[str, Any]:
    """Collect lightweight live host telemetry for the HUD wings and bottom bar."""
    global _TELEMETRY_LAST_NET, _TELEMETRY_PRIMED
    now = time.time()
    uptime_sec = max(0.0, now - _TELEMETRY_START_TS)

    try:
        import psutil  # type: ignore[import-untyped]
    except Exception:
        return {
            "status": "OPTIMAL",
            "available": False,
            "cpu_percent": None,
            "memory_percent": None,
            "memory_used_gb": None,
            "memory_total_gb": None,
            "temp_c": None,
            "net_rx_kbps": 0.0,
            "net_tx_kbps": 0.0,
            "process_count": 0,
            "uptime_sec": round(uptime_sec, 1),
            "timestamp": now,
        }

    with _TELEMETRY_LOCK:
        if not _TELEMETRY_PRIMED:
            psutil.cpu_percent(interval=None)
            _TELEMETRY_PRIMED = True
            raw_cpu = float(psutil.cpu_percent(interval=0.05))
        else:
            raw_cpu = float(psutil.cpu_percent(interval=None))
        _TELEMETRY_CPU_SAMPLES.append(raw_cpu)
        if len(_TELEMETRY_CPU_SAMPLES) > 5:
            _TELEMETRY_CPU_SAMPLES.pop(0)
        cpu_pct = sum(_TELEMETRY_CPU_SAMPLES) / len(_TELEMETRY_CPU_SAMPLES)
        if cpu_pct <= 0.1 and raw_cpu <= 0.1:
            # Fallback single short sample to avoid reporting misleading 0%
            raw_cpu = float(psutil.cpu_percent(interval=0.04))
            if raw_cpu > 0.0:
                _TELEMETRY_CPU_SAMPLES[-1] = raw_cpu
                cpu_pct = sum(_TELEMETRY_CPU_SAMPLES) / len(_TELEMETRY_CPU_SAMPLES)
    vm = psutil.virtual_memory()
    mem_pct = float(vm.percent)
    mem_used_gb = round(vm.used / (1024 ** 3), 2)
    mem_total_gb = round(vm.total / (1024 ** 3), 2)

    temp_c: float | None = None
    try:
        temps_fn = getattr(psutil, "sensors_temperatures", None)
        if callable(temps_fn):
            temps = temps_fn() or {}
            for key in ("coretemp", "k10temp", "cpu_thermal", "acpitz"):
                entries = temps.get(key)
                if entries:
                    vals = [float(e.current) for e in entries if getattr(e, "current", None) is not None]
                    if vals:
                        temp_c = round(sum(vals) / len(vals), 1)
                        break
            if temp_c is None:
                for entries in temps.values():
                    if entries and getattr(entries[0], "current", None) is not None:
                        temp_c = round(float(entries[0].current), 1)
                        break
    except Exception:
        temp_c = None

    rx_kbps = 0.0
    tx_kbps = 0.0
    try:
        io = psutil.net_io_counters()
        with _TELEMETRY_LOCK:
            if _TELEMETRY_LAST_NET is not None:
                prev_ts, prev_rx, prev_tx = _TELEMETRY_LAST_NET
                dt = max(0.05, now - prev_ts)
                rx_kbps = max(0.0, (io.bytes_recv - prev_rx) / 1024.0 / dt)
                tx_kbps = max(0.0, (io.bytes_sent - prev_tx) / 1024.0 / dt)
            _TELEMETRY_LAST_NET = (now, int(io.bytes_recv), int(io.bytes_sent))
    except Exception:
        pass

    try:
        proc_count = len(psutil.pids())
    except Exception:
        proc_count = 0

    status = "OPTIMAL"
    if cpu_pct >= 88.0 or mem_pct >= 90.0 or (temp_c is not None and temp_c >= 88.0):
        status = "CRITICAL"
    elif cpu_pct >= 68.0 or mem_pct >= 78.0 or (temp_c is not None and temp_c >= 75.0):
        status = "ELEVATED"

    return {
        "status": status,
        "available": True,
        "cpu_percent": round(cpu_pct, 1),
        "memory_percent": round(mem_pct, 1),
        "memory_used_gb": mem_used_gb,
        "memory_total_gb": mem_total_gb,
        "temp_c": temp_c,
        "net_rx_kbps": round(rx_kbps, 1),
        "net_tx_kbps": round(tx_kbps, 1),
        "process_count": proc_count,
        "uptime_sec": round(uptime_sec, 1),
        "timestamp": now,
    }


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
        dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))
        dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(black), ctypes.sizeof(black))
        dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(black), ctypes.sizeof(black))
    except Exception:
        pass


class DashJsApi:
    """JS-to-Python API exposed to DashTS for fullscreen shortcut."""

    def __init__(self, dash_window: DashWindow) -> None:
        self._dash = dash_window

    def _on_orbital_event(self, ev_type: str, payload: dict[str, Any]) -> None:
        if ev_type == "focus_window":
            self.bring_to_front()
        self._dispatch_to_web(ev_type, json.dumps(payload))

    def bring_to_front(self) -> None:
        """Restore and focus the AYU desktop window on Windows."""
        if self._is_closing or self.window is None:
            return
        try:
            if hasattr(self.window, "restore"):
                self.window.restore()
        except Exception:
            pass
        if sys.platform == "win32":
            try:
                import ctypes

                user32 = ctypes.windll.user32
                hwnd = user32.FindWindowW(None, self.WINDOW_TITLE)
                if hwnd:
                    SW_RESTORE = 9
                    user32.ShowWindow(hwnd, SW_RESTORE)
                    fg = user32.GetForegroundWindow()
                    if fg and fg != hwnd:
                        fg_tid = user32.GetWindowThreadProcessId(fg, None)
                        cur_tid = ctypes.windll.kernel32.GetCurrentThreadId()
                        if fg_tid and cur_tid and fg_tid != cur_tid:
                            user32.AttachThreadInput(cur_tid, fg_tid, True)
                            user32.SetForegroundWindow(hwnd)
                            user32.AttachThreadInput(cur_tid, fg_tid, False)
                        else:
                            user32.SetForegroundWindow(hwnd)
                    else:
                        user32.SetForegroundWindow(hwnd)
                    user32.BringWindowToTop(hwnd)
            except Exception as exc:
                logger.debug("bring_to_front Win32 fallback notice: %s", exc)

    def toggle_fullscreen(self) -> None:
        self._dash.toggle_fullscreen()


class DashWindow:
    """Main application window rendering the WebGL 2 Holo Orb Dashboard via Edge WebView2."""

    WINDOW_TITLE = get_bot_callsign()

    def __init__(self, use_server: bool = True, start_speech: bool = True):
        self._is_closing = False
        self._page_ready = False
        self.use_server = use_server
        self.start_speech = start_speech
        self.server: EmbeddedServer | None = None
        self.window: Any = None
        self.target_url = ""

        # Non-blocking JS event dispatcher so WebView2 stalls never freeze
        # the asyncio speech engine or HTTP request threads.
        self._js_queue: queue.Queue[tuple[str, str]] = queue.Queue(maxsize=256)
        self._js_latest_highfreq: dict[str, str] = {}
        self._js_highfreq_lock = threading.Lock()
        self._js_wakeup = threading.Event()
        self._js_thread = threading.Thread(
            target=self._js_dispatch_loop,
            name="DashJsDispatcher",
            daemon=True,
        )
        self._js_thread.start()

        # Background speech worker for Gemini Live
        self.worker = LiveSessionWorker(
            on_event=self._dispatch_to_web,
            ui_dispatch=None,
        )

        self._orbital_emitter = self._on_orbital_event
        get_orbital_store().register_emitter(self._orbital_emitter)

        self._setup_server()

    def _setup_server(self) -> None:
        if self.use_server:
            self.server = EmbeddedServer(WEB_DIR, worker=self.worker)
            if self.server.start():
                if self.server.server is not None:
                    setattr(self.server.server, "dispatch_event", self._dispatch_to_web)
                self.target_url = self.server.url
                return

        html_file = WEB_DIR / "index.html"
        self.target_url = html_file.resolve().as_uri()

    def _on_loaded(self) -> None:
        self._page_ready = True
        _apply_dark_titlebar(self.WINDOW_TITLE)
        if self.window is not None:
            try:
                self.window.evaluate_js(
                    "window.addEventListener('keydown', (e) => {"
                    "  if (e.key === 'F11') { e.preventDefault(); window.pywebview?.api?.toggle_fullscreen(); }"
                    "  if (e.key === 'F5' || (e.ctrlKey && e.key.toLowerCase() === 'r')) { e.preventDefault(); location.reload(); }"
                    "});"
                )
            except Exception:
                pass
        if hasattr(self, "worker") and self.worker:
            logger.info("DashTS page loaded successfully.")
            self._dispatch_to_web(
                "audio_endpoint_changed",
                json.dumps({
                    "headphones": self.worker.assume_headphones,
                    "input": self.worker.input_device or "Default Microphone",
                    "output": self.worker.output_device or "Default Speaker",
                    "reason": "Initial page sync",
                }),
            )
            if self.start_speech and self.worker.is_available:
                threading.Timer(1.2, self.worker.start).start()
            threading.Timer(4.0, self._start_call_watcher_deferred).start()

    @staticmethod
    def _start_call_watcher_deferred() -> None:
        try:
            from actions.call_assistant import start_call_watcher

            start_call_watcher(auto_pickup_seconds=10.0)
            logger.info("[DashTS] Call screening watcher online (10s auto-pickup active)")
        except Exception as exc:
            logger.debug("[DashTS] Call watcher auto-start notice: %s", exc)

    def _eval_js_event(self, event_type: str, payload_json: str) -> None:
        if self._is_closing or not self._page_ready or self.window is None:
            return
        try:
            event_json = json.dumps(event_type)
            script = f"if (window.dashBridge) {{ window.dashBridge.emit({event_json}, {payload_json}); }}"
            self.window.evaluate_js(script)
        except Exception as e:
            logger.debug(f"Error dispatching JS event {event_type}: {e}")

    def _js_dispatch_loop(self) -> None:
        while not self._is_closing:
            self._js_wakeup.wait(timeout=0.05)
            self._js_wakeup.clear()
            if self._is_closing:
                break
            if not self._page_ready or self.window is None:
                continue

            while not self._is_closing:
                try:
                    ev_type, payload_json = self._js_queue.get_nowait()
                except queue.Empty:
                    break
                self._eval_js_event(ev_type, payload_json)

            with self._js_highfreq_lock:
                if not self._js_latest_highfreq:
                    continue
                batch = self._js_latest_highfreq
                self._js_latest_highfreq = {}
            for ev_type, payload_json in batch.items():
                if self._is_closing:
                    break
                self._eval_js_event(ev_type, payload_json)

    def _dispatch_to_web(self, event_type: str, payload_json: str) -> None:
        """Queues speech engine events for non-blocking dispatch to WebView2."""
        if self._is_closing or not self._page_ready or self.window is None:
            return

        if event_type not in ("viseme", "level") and hasattr(CrashAnalyzer, "record_breadcrumb"):
            CrashAnalyzer.record_breadcrumb(category="bridge", action="dispatch_event", target=event_type)

        if event_type in ("viseme", "level"):
            with self._js_highfreq_lock:
                self._js_latest_highfreq[event_type] = payload_json
            self._js_wakeup.set()
            return

        try:
            self._js_queue.put_nowait((event_type, payload_json))
        except queue.Full:
            logger.debug("JS dispatch queue full; dropping event %s", event_type)
            return
        self._js_wakeup.set()

    def _on_orbital_event(self, ev_type: str, payload: dict[str, Any]) -> None:
        if ev_type == "focus_window":
            self.bring_to_front()
        self._dispatch_to_web(ev_type, json.dumps(payload))

    def bring_to_front(self) -> None:
        """Restore and focus the AYU desktop window on Windows."""
        if self._is_closing or self.window is None:
            return
        try:
            if hasattr(self.window, "restore"):
                self.window.restore()
        except Exception:
            pass
        if sys.platform == "win32":
            try:
                import ctypes

                user32 = ctypes.windll.user32
                hwnd = user32.FindWindowW(None, self.WINDOW_TITLE)
                if hwnd:
                    SW_RESTORE = 9
                    user32.ShowWindow(hwnd, SW_RESTORE)
                    fg = user32.GetForegroundWindow()
                    if fg and fg != hwnd:
                        fg_tid = user32.GetWindowThreadProcessId(fg, None)
                        cur_tid = ctypes.windll.kernel32.GetCurrentThreadId()
                        if fg_tid and cur_tid and fg_tid != cur_tid:
                            user32.AttachThreadInput(cur_tid, fg_tid, True)
                            user32.SetForegroundWindow(hwnd)
                            user32.AttachThreadInput(cur_tid, fg_tid, False)
                        else:
                            user32.SetForegroundWindow(hwnd)
                    else:
                        user32.SetForegroundWindow(hwnd)
                    user32.BringWindowToTop(hwnd)
            except Exception as exc:
                logger.debug("bring_to_front Win32 fallback notice: %s", exc)

    def toggle_fullscreen(self) -> None:
        if self.window is not None:
            self.window.toggle_fullscreen()

    def _on_closed(self) -> None:
        if self._is_closing:
            return
        self._is_closing = True
        self._js_wakeup.set()

        if hasattr(CrashAnalyzer, "record_breadcrumb"):
            CrashAnalyzer.record_breadcrumb(category="lifecycle", action="window_close_initiated", target="main_window")

        logger.info("Closing DashTS window, performing graceful teardown...")

        try:
            from actions.call_assistant import stop_call_watcher
            stop_call_watcher()
        except Exception:
            pass

        if hasattr(self, "worker") and self.worker:
            try:
                if hasattr(self.worker, "shutdown"):
                    self.worker.shutdown()
                else:
                    self.worker.stop()
            except Exception as e:
                logger.debug(f"Error stopping worker: {e}")

        if hasattr(self, "_orbital_emitter"):
            try:
                get_orbital_store().unregister_emitter(self._orbital_emitter)
            except Exception:
                pass

        if self.server:
            try:
                self.server.stop()
            except Exception as e:
                logger.debug(f"Error stopping server: {e}")

    def run(self) -> int:
        logger.info(f"Loading DashTS from: {self.target_url}")
        self.window = webview.create_window(
            title=self.WINDOW_TITLE,
            url=self.target_url,
            width=1360,
            height=840,
            min_size=(880, 560),
            background_color="#040404",
            resizable=True,
            js_api=DashJsApi(self),
        )
        attach_overseer(self.window, None, self.server)
        if self.window is not None:
            self.window.events.loaded += self._on_loaded
            self.window.events.closed += self._on_closed
        _wv_storage = Path(__file__).resolve().parents[2] / ".logs" / "webview2"
        _wv_storage.mkdir(parents=True, exist_ok=True)
        webview.start(gui="edgechromium", debug=True, storage_path=str(_wv_storage), private_mode=False)
        return 0


def launch_dash() -> int:
    """Application entry point."""
    dash = DashWindow(use_server=True)
    return dash.run()


if __name__ == "__main__":
    sys.exit(launch_dash())
