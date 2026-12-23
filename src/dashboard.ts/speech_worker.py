"""
Dashboard Speech Worker
Connects the Gemini Live speech & vision engine (LiveSessionEngine)
to the PySide6 WebGL 2 Holo Orb Dashboard via nonblocking UI dispatch.
"""

from __future__ import annotations

import asyncio
import ctypes
import json
import logging
import os
import sys
import threading
import time
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any

logger = logging.getLogger("DashSpeechWorker")

def _enable_windows_vt() -> bool:
    """Enables Virtual Terminal Processing in Windows Console for ANSI colors."""
    if os.name != "nt":
        return True
    try:
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        for handle_id in (-11, -12):  # STD_OUTPUT_HANDLE = -11, STD_ERROR_HANDLE = -12
            handle = kernel32.GetStdHandle(handle_id)
            mode = ctypes.c_ulong()
            if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                kernel32.SetConsoleMode(handle, mode.value | 0x0004)
        return True
    except Exception:
        return False

_VT_ACTIVE = _enable_windows_vt()

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


class TermColors:
    RESET = "\033[0m"
    BOLD = "\033[1m"
    DIM = "\033[2m"

    # Terminal Tags
    TAG_TIME = "\033[90m"        # Dim gray [HH:MM:SS]
    TAG_USER = "\033[96;1m"       # Bright Cyan Bold
    TAG_AI = "\033[95;1m"         # Bright Magenta Bold
    TAG_TOOL = "\033[93;1m"       # Bright Yellow Bold
    TAG_ERROR = "\033[91;1m"      # Bright Red Bold
    TAG_LIVE = "\033[92;1m"       # Bright Green Bold
    TAG_STATE = "\033[94;1m"      # Bright Blue Bold
    TAG_CONFIRM = "\033[33;1m"    # Amber Bold

    # Text bodies
    TEXT_USER = "\033[97m"        # Bright White
    TEXT_AI = "\033[97m"          # Bright White
    TEXT_TOOL_EXEC = "\033[36m"   # Cyan
    TEXT_TOOL_DONE = "\033[92m"   # Bright Green
    TEXT_TOOL_INFO = "\033[93m"   # Bright Yellow
    TEXT_ERROR = "\033[91m"       # Bright Red
    TEXT_LIVE = "\033[92m"        # Bright Green
    TEXT_STATE = "\033[94m"       # Bright Blue
    TEXT_CONFIRM = "\033[33m"     # Amber


def print_terminal_tag(
    tag: str,
    tag_style: str,
    message: str,
    text_style: str = "",
    file: Any = sys.stdout,
) -> None:
    """Formats and prints unified, high-visibility terminal logs with timestamps and tags."""
    now_str = datetime.now().strftime("%H:%M:%S")
    no_color = bool(os.environ.get("NO_COLOR"))

    if no_color:
        line = f"[{now_str}] {tag} {message}"
    else:
        time_part = f"{TermColors.TAG_TIME}[{now_str}]{TermColors.RESET}"
        tag_part = f"{tag_style}{tag}{TermColors.RESET}"
        msg_part = f"{text_style}{message}{TermColors.RESET}" if text_style else message
        line = f"{time_part} {tag_part} {msg_part}"

    try:
        print(line, file=file, flush=True)
    except UnicodeEncodeError:
        ascii_tag = (
            tag.replace("𝚃𝙾𝙾𝙻", "TOOL")
            .replace("𝙴𝚁𝚁𝙾𝚁", "ERROR")
            .replace("𝙻𝙸𝚅𝙴", "LIVE")
            .replace("𝚄𝚂𝙴𝚁", "USER")
            .replace("𝙰𝙸", "AI")
            .replace("𝚂𝚃𝙰𝚃𝙴", "STATE")
            .replace("𝙲𝙾𝙽𝙵𝙸𝚁𝙼", "CONFIRM")
        )
        try:
            ascii_line = line.replace(tag, ascii_tag).encode("ascii", "replace").decode("ascii")
            print(ascii_line, file=file, flush=True)
        except Exception:
            pass
    except Exception:
        pass


try:
    from face.lypsyn.lipsync import ModelLipSync
except ImportError:
    ModelLipSync = None  # type: ignore[assignment,misc]

try:
    from speech.frontend_engine import LiveSessionEngine, resolve_gemini_api_key
    try:
        from speech import audio_devices
    except ImportError:
        try:
            from src.speech import audio_devices
        except ImportError:
            audio_devices = None
    _SPEECH_AVAILABLE = True
except ImportError as err:
    logger.warning("speech.frontend_engine could not be imported: %s", err)
    _SPEECH_AVAILABLE = False
    audio_devices = None


class DashboardSessionUI:
    """UI Adapter implementing the LiveSessionEngine UI protocol."""

    def __init__(
        self,
        event_sink: Callable[[str, dict[str, Any]], None],
    ) -> None:
        self._sink = event_sink
        self.muted = False
        self.push_to_talk = False
        self.current_state = "IDLE"
        self.auto_confirm = False
        self._pending_confirms: dict[str, Callable[[], Any]] = {}
        self._confirm_counter = 0
        self._last_level_emit: float = 0.0
        self._last_level_val: float = 0.0
        self._last_viseme_emit: float = 0.0
        self._lipsync = ModelLipSync() if ModelLipSync is not None else None
        self._sentinel_mode: bool = False
        self._sentinel_thread: threading.Thread | None = None
        self._sentinel_stop = threading.Event()

    def _emit(self, event_type: str, data: dict[str, Any]) -> None:
        """Emit an arbitrary structured event directly to the frontend bridge."""
        self._sink(event_type, data)

    def _emit(self, event_type: str, data: dict[str, Any]) -> None:
        """Emit an arbitrary structured event directly to the frontend bridge."""
        self._sink(event_type, data)

    def focus_mode(self, enabled: Any) -> None:
        if isinstance(enabled, dict):
            val = bool(enabled.get("enabled", False))
        else:
            val = bool(enabled)
        self._sink("focus_mode", {"enabled": val})

    def set_sentinel_mode(self, enabled: bool) -> None:
        target = bool(enabled)
        if target == self._sentinel_mode:
            return
        self._sentinel_mode = target
        if target:
            self._sentinel_stop.clear()
            if self._lipsync is not None and (self._sentinel_thread is None or not self._sentinel_thread.is_alive()):
                self._sentinel_thread = threading.Thread(
                    target=self._sentinel_tick_loop,
                    daemon=True,
                )
                self._sentinel_thread.start()
        else:
            self._sentinel_stop.set()
            if self._lipsync is not None:
                self._lipsync.reset()

    def stop_sentinel_loop(self) -> None:
        self._sentinel_mode = False
        self._sentinel_stop.set()
        if self._sentinel_thread is not None and self._sentinel_thread.is_alive():
            self._sentinel_thread.join(timeout=0.5)
        self._sentinel_thread = None

    def _sentinel_tick_loop(self) -> None:
        while not self._sentinel_stop.is_set() and self._sentinel_mode:
            try:
                if self._lipsync is not None:
                    w = self._lipsync.step(
                        speaking=(self.current_state == "SPEAKING"),
                        muted=self.muted,
                        state=self.current_state,
                    )
                    yaw, pitch, roll = self._lipsync.get_head_pose()
                    upper_up = max(w.get("mouthUpperUpLeft", 0.0), w.get("mouthUpperUpRight", 0.0))
                    lower_down = max(w.get("mouthLowerDownLeft", 0.0), w.get("mouthLowerDownRight", 0.0))
                    stretch = max(w.get("mouthStretchLeft", 0.0), w.get("mouthStretchRight", 0.0))
                    press = max(
                        w.get("mouthPressLeft", 0.0),
                        w.get("mouthPressRight", 0.0),
                        w.get("viseme_PP", 0.0),
                    )
                    lower_roll = max(w.get("mouthRollLower", 0.0), w.get("viseme_FF", 0.0))
                    corner_l = w.get("mouthSmileLeft", 0.0) - w.get("mouthFrownLeft", 0.0)
                    corner_r = w.get("mouthSmileRight", 0.0) - w.get("mouthFrownRight", 0.0)
                    self._sink("sentinel_pose", {
                        "jawOpen": round(float(w.get("jawOpen", 0.0)), 4),
                        "upperUp": round(float(upper_up), 4),
                        "lowerDown": round(float(lower_down), 4),
                        "pucker": round(float(w.get("mouthPucker", 0.0)), 4),
                        "funnel": round(float(w.get("mouthFunnel", 0.0)), 4),
                        "stretch": round(float(stretch), 4),
                        "press": round(float(press), 4),
                        "lowerRoll": round(float(lower_roll), 4),
                        "cornerL": round(float(corner_l), 4),
                        "cornerR": round(float(corner_r), 4),
                        "blinkL": round(float(w.get("eyeBlinkLeft", 0.0)), 4),
                        "blinkR": round(float(w.get("eyeBlinkRight", 0.0)), 4),
                        "browRaise": round(float(w.get("browLift", 0.0)), 4),
                        "yaw": round(float(yaw), 4),
                        "pitch": round(float(pitch), 4),
                        "roll": round(float(roll), 4),
                        "speaking": bool(self._lipsync.is_speaking),
                    })
            except Exception:
                pass
            time.sleep(0.016)

    def set_state(self, state: str) -> None:
        state_upper = state.upper()
        if state_upper != self.current_state:
            self.current_state = state_upper
            print_terminal_tag("[ 𝚂𝚃𝙰𝚃𝙴 ]", TermColors.TAG_STATE, state_upper, TermColors.TEXT_STATE)
        self._sink("state", {"state": state.lower()})

    def set_audio_level(self, level: float) -> None:
        lvl = float(level)
        if self._lipsync is not None:
            self._lipsync.set_audio_level(lvl)
        if lvl <= 0.02 and self._last_level_val <= 0.02:
            return
        now = time.monotonic()
        if now - self._last_level_emit < 0.090:
            return
        self._last_level_emit = now
        self._last_level_val = lvl
        self._sink("level", {"level": round(lvl, 3)})

    def update_mouth(self, openness: float, width: float) -> None:
        if self._lipsync is not None:
            self._lipsync.update_mouth(openness, width)
        now = time.monotonic()
        if now - self._last_viseme_emit < 0.050:
            return
        self._last_viseme_emit = now
        self._sink("viseme", {
            "openness": round(float(openness), 3),
            "width": round(float(width), 3)
        })

    def push_visemes(
        self,
        frames: Sequence[tuple[float, float, float]],
        hop: float,
        at: float,
    ) -> None:
        if self._lipsync is not None and frames:
            self._lipsync.push_visemes(frames, hop, at)
        if frames:
            now = time.monotonic()
            if now - self._last_viseme_emit < 0.033:
                return
            self._last_viseme_emit = now
            last = frames[-1]
            # Blended frame tuple: (level, openness, width)
            energy = float(last[0])
            openness = float(last[1]) if len(last) > 1 else energy
            width = float(last[2]) if len(last) > 2 else 0.0
            self._sink("viseme", {
                "openness": round(max(0.0, min(1.0, openness)), 3),
                "width": round(max(-1.0, min(1.0, width)), 3),
                "energy": round(max(0.0, min(1.0, energy)), 3),
            })

    def write_log(self, message: str) -> None:
        clean = message.strip()
        if not clean:
            return

        if clean.startswith("Assistant:"):
            txt = clean.replace("Assistant:", "", 1).strip()
            print_terminal_tag("[  𝙰𝙸  ]", TermColors.TAG_AI, txt, TermColors.TEXT_AI)
            self._sink("transcript", {"speaker": "ai", "text": txt, "final": True})
        elif clean.startswith("User:"):
            txt = clean.replace("User:", "", 1).strip()
            print_terminal_tag("[ 𝚄𝚂𝙴𝚁 ]", TermColors.TAG_USER, txt, TermColors.TEXT_USER)
            self._sink("transcript", {"speaker": "user", "text": txt, "final": True})
        elif clean.startswith("TOOL:"):
            raw_tool = clean.replace("TOOL:", "", 1).strip()
            phase = "info"
            if "Executing" in raw_tool:
                text_col = TermColors.TEXT_TOOL_EXEC
                phase = "executing"
            elif "Finished" in raw_tool:
                text_col = TermColors.TEXT_TOOL_DONE
                phase = "finished"
            else:
                text_col = TermColors.TEXT_TOOL_INFO
            print_terminal_tag("[ 𝚃𝙾𝙾𝙻 ]", TermColors.TAG_TOOL, raw_tool, text_col)
            self._sink("tool_event", {
                "phase": phase,
                "raw": raw_tool,
                "status": "completed" if phase == "finished" else "running",
            })
            self._sink("log", {"message": clean})
        elif clean.startswith("ERR:"):
            raw_err = clean.replace("ERR:", "", 1).strip()
            print_terminal_tag("[ 𝙴𝚁𝚁𝙾𝚁 ]", TermColors.TAG_ERROR, raw_err, TermColors.TEXT_ERROR, file=sys.stderr)
            if "Tool '" in raw_err:
                self._sink("tool_event", {
                    "phase": "failed",
                    "raw": raw_err,
                    "status": "failed",
                })
            self._sink("log", {"message": clean})
        elif clean.startswith("SYS:"):
            raw_sys = clean.replace("SYS:", "", 1).strip()
            print_terminal_tag("[ 𝙻𝙸𝚅𝙴 ]", TermColors.TAG_LIVE, raw_sys, TermColors.TEXT_LIVE)
            self._sink("log", {"message": clean})
        elif clean.startswith("GATE:"):
            raw_gate = clean.replace("GATE:", "", 1).strip()
            print_terminal_tag("[ 𝙶𝙰𝚃𝙴 ]", TermColors.TAG_CONFIRM, raw_gate, TermColors.TEXT_CONFIRM)
            self._sink("log", {"message": clean})
        else:
            pass

        if clean.startswith(("TOOL:", "ERR:", "SYS:", "GATE:")):
            try:
                try:
                    from .orbital_store import get_orbital_store
                except ImportError:
                    from orbital_store import get_orbital_store  # type: ignore[no-redef]
                get_orbital_store().append_log_line(
                    "ayu-live-logs",
                    clean,
                    title="AYU STREAM LOGS",
                    subtitle="Speech & Tool Pipeline",
                    source="ayu",
                )
            except Exception:
                pass

    def tool_call(self, name: str) -> None:
        self._sink("tool_call", {"name": name, "phase": "executing"})

    def feed_text(self, text: str) -> None:
        if self._lipsync is not None:
            self._lipsync.feed_text(text)
        self._sink("transcript_chunk", {"speaker": "ai", "text": text, "final": False})

    def doubt_clarify(
        self,
        question: str,
        original_target: str = "",
        suggested_target: str = "",
        candidates: Sequence[Any] | None = None,
        entity_type: str = "DIRECTORY",
        doubt_id: str | None = None,
    ) -> None:
        """Dispatches experiential doubt disambiguation card to chat panel."""
        self._confirm_counter += 1
        d_id = doubt_id or f"doubt_{self._confirm_counter}"
        cands = list(candidates or [])
        print_terminal_tag(
            "[ 𝙳𝙾𝚄𝙱𝚃 ]",
            TermColors.TAG_CONFIRM,
            f"AI Questioning ({entity_type}): {question}",
            TermColors.TEXT_CONFIRM,
        )
        self._sink("doubt_clarify", {
            "id": d_id,
            "question": question,
            "original_target": original_target,
            "suggested_target": suggested_target,
            "candidates": cands,
            "entity_type": entity_type,
        })

    def show_confirm(
        self,
        title: str,
        description: str,
        on_confirm: Callable[[], Any],
    ) -> Any:
        print_terminal_tag(
            "[ 𝙲𝙾𝙽𝙵𝙸𝚁𝙼 ]",
            TermColors.TAG_CONFIRM,
            f"Approval requested: {title} — {description}",
            TermColors.TEXT_CONFIRM,
        )
        if self.auto_confirm:
            print_terminal_tag(
                "[ 𝙲𝙾𝙽𝙵𝙸𝚁𝙼 ]",
                TermColors.TAG_CONFIRM,
                f"Auto-approved: {title}",
                TermColors.TEXT_TOOL_DONE,
            )
            return on_confirm()

        self._confirm_counter += 1
        confirm_id = f"confirm_{self._confirm_counter}"
        self._pending_confirms[confirm_id] = on_confirm
        self._sink("confirm", {
            "id": confirm_id,
            "title": title,
            "description": description
        })
        return True

    def hide_confirm(self) -> None:
        self._sink("hide_confirm", {})

    def addressee_confirmation(self, payload: dict[str, Any]) -> None:
        """Dispatches an ambiguous addressee confirmation event to the UI."""
        self._sink("addressee_confirmation", payload)

    def resolve_confirm(self, confirm_id: str, approved: bool) -> bool:
        verdict = "Approved" if approved else "Declined"
        v_col = TermColors.TEXT_TOOL_DONE if approved else TermColors.TEXT_ERROR
        print_terminal_tag("[ 𝙲𝙾𝙽𝙵𝙸𝚁𝙼 ]", TermColors.TAG_CONFIRM, f"{verdict} action {confirm_id}", v_col)
        callback = self._pending_confirms.pop(confirm_id, None)
        if callback and approved:
            try:
                callback()
                return True
            except Exception as e:
                logger.exception("Error executing confirmed action: %s", e)
                print_terminal_tag(
                    "[ 𝙴𝚁𝚁𝙾𝚁 ]",
                    TermColors.TAG_ERROR,
                    f"Action execution failed: {e}",
                    TermColors.TEXT_ERROR,
                    file=sys.stderr,
                )
        return False


class LiveSessionWorker:
    """Manages the background asyncio thread running the LiveSessionEngine."""

    def __init__(
        self,
        on_event: Callable[[str, str], None],
        ui_dispatch: Callable[[Callable[[], None]], None] | None = None,
    ) -> None:
        self.on_event = on_event
        self.ui_dispatch = ui_dispatch
        self.ui = DashboardSessionUI(self._emit_event)
        self.engine: Any | None = None
        self.thread: threading.Thread | None = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self._running = False
        self._sentinel_mode = False
        self._lock = threading.Lock()

        # Dynamic Audio Endpoint Management
        self.input_device: str | None = None
        self.output_device: str | None = None
        self.assume_headphones: bool = False

        # Hotplug Watcher Tracking
        self._last_default_in: int | None = None
        self._last_default_out: int | None = None
        self._last_spk_id: str | None = None
        self._last_hp_state: bool | None = None
        self._watcher_thread: threading.Thread | None = None
        self._watcher_running: bool = False

        if audio_devices is not None:
            try:
                self.assume_headphones = audio_devices.detect_headphone_in_use()
            except Exception:
                self.assume_headphones = False

        self._start_hotplug_watcher()

    def _emit_event(self, event_type: str, data: dict[str, Any]) -> None:
        try:
            payload_str = json.dumps(data)
            self.on_event(event_type, payload_str)
        except Exception as e:
            logger.debug("Failed emitting event %s: %s", event_type, e)

    @property
    def is_running(self) -> bool:
        return self._running and self.thread is not None and self.thread.is_alive()

    @property
    def is_available(self) -> bool:
        return _SPEECH_AVAILABLE and bool(resolve_gemini_api_key())

    def start(self) -> bool:
        with self._lock:
            if self._running:
                return True

            if not _SPEECH_AVAILABLE:
                self._emit_event("log", {"message": "Speech engine module unavailable."})
                self._emit_event("state", {"state": "error"})
                return False

            if not resolve_gemini_api_key():
                self._emit_event("log", {"message": "Missing GEMINI_API_KEY. Set API key in environment to enable live voice."})
                self._emit_event("state", {"state": "offline"})
                return False

            self._running = True
            self.thread = threading.Thread(target=self._run_loop, name="GeminiLiveEngineThread", daemon=True)
            self.thread.start()
            logger.info("LiveSessionWorker thread launched.")
            return True

    def _run_loop(self) -> None:
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)

        try:
            if audio_devices is not None:
                try:
                    self.assume_headphones = audio_devices.detect_headphone_in_use(
                        selected_output=self.output_device,
                        selected_input=self.input_device,
                    )
                except Exception:
                    self.assume_headphones = False

            self.engine = LiveSessionEngine(
                ui=self.ui,
                ui_dispatch=self.ui_dispatch,
                assume_headphones=self.assume_headphones,
            )
            if hasattr(self.engine, "set_sentinel_mode"):
                self.engine.set_sentinel_mode(self._sentinel_mode)
            try:
                from core.cognitive_bridge import get_cognitive_bridge
                bridge = get_cognitive_bridge()
                bridge.mount_ui(self.ui)
                bridge.attach_speech_engine(self.engine)
            except Exception as cb_err:
                logger.debug("Cognitive bridge attach note: %s", cb_err)
            try:
                from tools.builtins.hardware_tool import start_hardware_watcher
                start_hardware_watcher(
                    context={"session_engine": self.engine, "ui": self.ui},
                    auto_deep_probe_idle=False,
                )
            except Exception as hw_err:
                logger.debug("Hardware watcher auto-start note: %s", hw_err)
            self._bind_device_resolvers()
            self._emit_event("state", {"state": "connecting"})
            self.loop.run_until_complete(self.engine.run_live_session())
        except asyncio.CancelledError:
            logger.info("Live session task cancelled.")
        except Exception as e:
            logger.exception("Error in LiveSessionEngine loop: %s", e)
            self._emit_event("log", {"message": f"Engine error: {e}"})
            self._emit_event("state", {"state": "error"})
        finally:
            try:
                from tools.builtins.hardware_tool import stop_hardware_watcher
                stop_hardware_watcher()
            except Exception:
                pass
            self._running = False
            self._emit_event("state", {"state": "idle"})
            try:
                # Cancel remaining pending tasks
                pending = asyncio.all_tasks(self.loop)
                for task in pending:
                    task.cancel()
                if pending:
                    self.loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                self.loop.close()
            except Exception:
                pass
            logger.info("LiveSessionWorker thread exited.")

    def _bind_device_resolvers(self) -> None:
        """Injects dynamic device resolver linking selected endpoints to sounddevice indices."""
        if self.engine is None:
            return

        def _custom_resolve(direction: str) -> Any:
            target = self.input_device if direction == "input" else self.output_device
            if not target or target in ("Default Microphone", "Default Speaker", "System default"):
                return None
            if audio_devices is not None:
                try:
                    return audio_devices.resolve_audio_device_index(target, direction)
                except Exception:
                    pass
            return None

        self.engine._resolve_audio_device = _custom_resolve

    def set_audio_device(self, direction: str, device_name: str | None) -> None:
        """Updates active audio hardware device and re-initializes endpoints."""
        clean_name = device_name if device_name and device_name not in ("Default Microphone", "Default Speaker") else None
        if direction == "input":
            self.input_device = clean_name
        else:
            self.output_device = clean_name

        if audio_devices is not None:
            try:
                self.assume_headphones = audio_devices.detect_headphone_in_use(
                    selected_output=self.output_device,
                    selected_input=self.input_device,
                )
                if self.engine is not None:
                    self.engine._assume_headphones = self.assume_headphones
            except Exception:
                pass

        if self.engine is not None and self._running:
            self.trigger_endpoint_change()

        self._emit_event("audio_endpoint_changed", {
            "headphones": self.assume_headphones,
            "input": self.input_device or "Default Microphone",
            "output": self.output_device or "Default Speaker",
            "reason": f"Manual {direction} switch",
        })

    def set_headphone_mode(self, enabled: bool) -> None:
        """Sets full-duplex headphone barge-in mode."""
        self.assume_headphones = enabled
        if self.engine is not None:
            self.engine._assume_headphones = enabled
        self._emit_event("audio_endpoint_changed", {
            "headphones": self.assume_headphones,
            "input": self.input_device or "Default Microphone",
            "output": self.output_device or "Default Speaker",
            "reason": "Headphone mode toggled",
        })

    def trigger_endpoint_change(self) -> None:
        """Thread-safely triggers engine audio endpoint reconnection."""
        if self.engine is not None and self.loop and self._running and not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self.engine.handle_audio_endpoint_change)

    def _start_hotplug_watcher(self) -> None:
        """Launches continuous 1.0s background watcher checking for audio endpoint & headphone hotplugs."""
        if self._watcher_running:
            return
        self._watcher_running = True
        self._watcher_thread = threading.Thread(
            target=self._hotplug_watcher_loop,
            name="AudioHotplugWatcherThread",
            daemon=True,
        )
        self._watcher_thread.start()

    def _stop_hotplug_watcher(self) -> None:
        self._watcher_running = False
        if self._watcher_thread and self._watcher_thread.is_alive():
            self._watcher_thread.join(timeout=1.0)
        self._watcher_thread = None

    def _hotplug_watcher_loop(self) -> None:
        """Polls audio devices every 1.0s and seamlessly notifies UI and migrates engine streams."""
        while self._watcher_running:
            time.sleep(1.0)
            if not self._watcher_running:
                break

            try:
                # 1. Query sounddevice default device indices
                try:
                    import sounddevice as sd
                    def_in, def_out = sd.default.device
                except Exception:
                    def_in, def_out = None, None

                # 2. Query Windows CoreAudio default speaker endpoint ID
                spk_id = None
                spk_friendly = None
                try:
                    from core.com_guard import com_initialized
                    with com_initialized():
                        from pycaw.pycaw import AudioUtilities
                        spk = AudioUtilities.GetSpeakers()
                        try:
                            if spk is not None:
                                spk_id = getattr(spk, "id", None)
                                spk_friendly = getattr(spk, "FriendlyName", None) or str(spk)
                        finally:
                            spk = None
                except Exception:
                    pass

                # 3. Detect headphone status
                is_hp = False
                if audio_devices is not None:
                    try:
                        is_hp = audio_devices.detect_headphone_in_use(
                            selected_output=self.output_device,
                            selected_input=self.input_device,
                        )
                    except Exception:
                        pass

                # Initialize baselines on first run
                if self._last_default_out is None and self._last_spk_id is None and self._last_hp_state is None:
                    self._last_default_in = def_in
                    self._last_default_out = def_out
                    self._last_spk_id = spk_id
                    self._last_hp_state = is_hp
                    self.assume_headphones = is_hp
                    self._emit_event("audio_endpoint_changed", {
                        "headphones": is_hp,
                        "input": self.input_device or "Default Microphone",
                        "output": self.output_device or "Default Speaker",
                        "reason": "Hardware initialized",
                    })
                    continue

                changed = False
                reasons = []

                endpoint_changed = False
                if spk_id and spk_id != self._last_spk_id:
                    changed = True
                    endpoint_changed = True
                    reasons.append(f"Output endpoint switched to {spk_friendly or 'New Device'}")

                if not self.output_device and def_out != self._last_default_out:
                    changed = True
                    endpoint_changed = True
                    reasons.append("Default output endpoint changed")

                if not self.input_device and def_in != self._last_default_in:
                    changed = True
                    endpoint_changed = True
                    reasons.append("Default input endpoint changed")

                if is_hp != self._last_hp_state:
                    changed = True
                    reasons.append(f"Headphones {'Connected' if is_hp else 'Disconnected'}")

                if changed:
                    if audio_devices is not None:
                        try:
                            with audio_devices._CACHE_LOCK:
                                audio_devices._DEVICE_CACHE = None
                        except Exception:
                            pass

                    self._last_default_in = def_in
                    self._last_default_out = def_out
                    self._last_spk_id = spk_id
                    self._last_hp_state = is_hp
                    self.assume_headphones = is_hp
                    if self.engine is not None:
                        self.engine._assume_headphones = is_hp

                    reason_str = ", ".join(reasons)
                    print_terminal_tag(
                        "[ 𝙰𝚄𝙳𝙸𝙾 ]",
                        TermColors.TAG_LIVE,
                        f"Hotplug detected ({reason_str}) -> Mode: {'Headphones (Full-Duplex Barge-in)' if is_hp else 'Speakers (Echo Suppression)'}",
                        TermColors.TEXT_LIVE,
                    )

                    # Only migrate live engine stream if physical audio endpoint changed
                    if endpoint_changed and self._running and self.engine is not None:
                        self.trigger_endpoint_change()

                    # Always notify frontend bridge in real time
                    self._emit_event("audio_endpoint_changed", {
                        "headphones": is_hp,
                        "input": self.input_device or "Default Microphone",
                        "output": self.output_device or "Default Speaker",
                        "reason": reason_str,
                    })

            except Exception as e:
                logger.debug("Error in audio hotplug watcher: %s", e)

    def get_audio_devices_info(self) -> dict[str, Any]:
        """Returns active inputs, outputs, current selection, and headphone state."""
        inputs: list[str] = []
        outputs: list[str] = []
        is_hp = self.assume_headphones
        resolved_in_name = "Default Microphone"
        resolved_out_name = "Default Speaker"

        if audio_devices is not None:
            try:
                inputs = audio_devices.list_available_audio_devices("input", refresh=False)
                outputs = audio_devices.list_available_audio_devices("output", refresh=False)
                is_hp = audio_devices.detect_headphone_in_use(
                    selected_output=self.output_device,
                    selected_input=self.input_device,
                )
                self.assume_headphones = is_hp
            except Exception as e:
                logger.debug("Failed querying audio devices: %s", e)

        try:
            import sounddevice as sd
            def_in_idx, def_out_idx = sd.default.device
            if def_in_idx is not None and def_in_idx >= 0:
                dev = sd.query_devices(def_in_idx)
                if isinstance(dev, dict):
                    resolved_in_name = dev.get("name", "Default Microphone")
            if def_out_idx is not None and def_out_idx >= 0:
                dev = sd.query_devices(def_out_idx)
                if isinstance(dev, dict):
                    resolved_out_name = dev.get("name", "Default Speaker")
        except Exception:
            pass

        return {
            "inputs": inputs,
            "outputs": outputs,
            "current_input": self.input_device or "",
            "current_output": self.output_device or "",
            "resolved_input": resolved_in_name,
            "resolved_output": resolved_out_name,
            "headphones": is_hp,
        }

    def stop(self) -> None:
        with self._lock:
            if not self._running:
                return

            self._running = False
            if self.engine:
                try:
                    self.engine.stop_engine()
                except Exception as e:
                    logger.debug("Error stopping engine: %s", e)

            if self.thread and self.thread.is_alive():
                self.thread.join(timeout=2.0)
            self.thread = None
            self.engine = None
            self.loop = None
            logger.info("LiveSessionWorker stopped.")

    def shutdown(self) -> None:
        """Terminates live speech session and shuts down background hotplug watcher."""
        self.ui.stop_sentinel_loop()
        self._stop_hotplug_watcher()
        try:
            from tools.builtins.hardware_tool import stop_hardware_watcher
            stop_hardware_watcher()
        except Exception:
            pass
        self.stop()

    def send_prompt(self, text: str) -> bool:
        raw = str(text or "").strip()
        if not raw:
            return False

        # Log immediately on submission so we can distinguish dropped prompts
        # from event-loop or Gemini Live session stalls.
        print_terminal_tag("[ 𝚄𝚂𝙴𝚁 ]", TermColors.TAG_USER, raw, TermColors.TEXT_USER)

        if not self.is_running or not self.engine:
            print_terminal_tag(
                "[ 𝙴𝚁𝚁𝙾𝚁 ]",
                TermColors.TAG_ERROR,
                "Prompt dropped: speech engine is not running.",
                TermColors.TEXT_ERROR,
                file=sys.stderr,
            )
            return False

        try:
            if _SPEECH_AVAILABLE:
                try:
                    from speech.frontend_engine import evaluate_focus_intent
                    intent = evaluate_focus_intent(raw)
                    if intent is not None:
                        self.set_focus_mode(intent)
                except Exception:
                    pass

            if getattr(self.engine, "session", None) is None:
                print_terminal_tag(
                    "[ 𝙴𝚁𝚁𝙾𝚁 ]",
                    TermColors.TAG_ERROR,
                    "Prompt dropped: no active Gemini Live session.",
                    TermColors.TEXT_ERROR,
                    file=sys.stderr,
                )
                return False

            self.engine.send_text_prompt(raw, already_logged=True)
            return True
        except Exception as e:
            logger.warning("Failed sending prompt to engine: %s", e)
            print_terminal_tag(
                "[ 𝙴𝚁𝚁𝙾𝚁 ]",
                TermColors.TAG_ERROR,
                f"Failed sending prompt: {e}",
                TermColors.TEXT_ERROR,
                file=sys.stderr,
            )
            return False

    def set_muted(self, muted: bool) -> None:
        self.ui.muted = muted
        self._emit_event("mute_state", {"muted": self.ui.muted})

    @property
    def sentinel_mode(self) -> bool:
        if self.engine and hasattr(self.engine, "sentinel_mode"):
            return bool(self.engine.sentinel_mode)
        return bool(self._sentinel_mode)

    def set_sentinel_mode(self, enabled: bool) -> bool:
        target = bool(enabled)
        self._sentinel_mode = target
        self.ui.set_sentinel_mode(target)
        if self.engine and hasattr(self.engine, "set_sentinel_mode"):
            res = bool(self.engine.set_sentinel_mode(target))
        else:
            res = target
        self._emit_event("sentinel_mode", {"enabled": res})
        return res

    @property
    def focus_mode(self) -> bool:
        if self.engine and hasattr(self.engine, "focus_mode"):
            return bool(self.engine.focus_mode)
        return False

    def set_focus_mode(self, enabled: bool) -> bool:
        enabled = bool(enabled)
        if self.engine and hasattr(self.engine, "set_focus_mode"):
            res = bool(self.engine.set_focus_mode(enabled))
        else:
            res = enabled
        self._emit_event("focus_mode", {"enabled": res})
        return res

    def respond_confirm(self, confirm_id: str, approved: bool) -> bool:
        return self.ui.resolve_confirm(confirm_id, approved)

    def record_addressee_feedback(
        self,
        event_id: str,
        label: str,
        weight: float = 1.0,
        source: str = "ui_feedback",
    ) -> bool:
        if not event_id or label not in ("to_ai", "to_human"):
            return False
        engine = self.engine
        pipeline = getattr(engine, "_addressee_pipeline", None) if engine else None
        if pipeline is None or not hasattr(pipeline, "record_feedback"):
            return False
        try:
            return bool(pipeline.record_feedback(event_id, label, weight=weight, source=source))
        except Exception as e:
            logger.debug("Failed recording addressee feedback: %s", e)
            return False
