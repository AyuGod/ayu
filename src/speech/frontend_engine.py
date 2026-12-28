"""
Asynchronous Gemini Live audio and vision engine.

Core features:
    - 16 kHz PCM microphone capture.
    - 24 kHz PCM speaker playback.
    - Optional EchoGuard and wake-word integrations.
    - Spectral viseme generation.
    - Screen and webcam snapshots.
    - Optional continuous webcam snapshots.
    - Tracked, cancellable tool dispatch.
    - Push-to-talk gating.
    - Session resumption and bounded transcript recovery.
    - System health monitoring.
    - Explicit lifecycle and resource cleanup.


Tool integration:
    Async dispatchers must remain nonblocking.

    Synchronous dispatchers run in the worker pool. Cancelling an asyncio
    task cannot forcibly stop a synchronous function already running in a
    worker thread. Such tools must support their own cancellation and
    idempotency where needed.

Timing:
    This is a soft real-time Python application. Device buffering, drivers,
    network conditions, and external integrations affect latency.
"""

from __future__ import annotations

import asyncio
import errno
import inspect
import io
import json
import logging
import math
import os
import platform
import queue
import random
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections import OrderedDict, deque
from collections.abc import AsyncGenerator, Callable, Coroutine, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import AsyncExitStack, asynccontextmanager
from copy import deepcopy
from datetime import UTC, datetime
from functools import lru_cache, partial
from pathlib import Path
from typing import (
    Any,
    TypeVar,
    Optional,
)

import numpy as np
import sounddevice as sd
from google import genai
from google.genai import types
from google.genai.live import AsyncSession

# ---------------------------------------------------------------------------
# Paths and logging
# ---------------------------------------------------------------------------

_LOG = logging.getLogger("live_session_engine")

from core.config import (
    ENV_FILE as _ENV_PATH,
)
from core.config import (
    LIVE_SESSION_STATE_FILE,
)
from core.config import (
    PROJECT_ROOT as _WORKSPACE_ROOT,
)
from core.config import (
    SRC_DIR as _SRC,
    get_bot_callsign,
)

T = TypeVar("T")


def get_application_root_dir() -> Path:
    return _WORKSPACE_ROOT


def quiet_popen(*args: Any, **kwargs: Any) -> subprocess.Popen:
    """Create a subprocess without opening an extra Windows console."""
    if platform.system() == "Windows":
        kwargs["creationflags"] = (
            kwargs.get("creationflags", 0)
            | subprocess.CREATE_NO_WINDOW
        )
    return subprocess.Popen(*args, **kwargs)


def _configure_console() -> None:
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


# ---------------------------------------------------------------------------
# Optional integrations
# ---------------------------------------------------------------------------

try:
    from dotenv import dotenv_values, load_dotenv
except ImportError:
    dotenv_values = None
    load_dotenv = None

if load_dotenv is not None and _ENV_PATH.is_file():
    load_dotenv(_ENV_PATH, override=False)

try:
    from speech import audio_devices
except ImportError:
    audio_devices = None

try:
    from speech import audio_formats
except ImportError:
    audio_formats = None

try:
    from speech.echo import EchoGuard  # type: ignore

    _ECHO_AVAILABLE = True
except ImportError:
    _ECHO_AVAILABLE = False

    class EchoGuard:  # type: ignore
        """Compatibility adapter. Does not perform acoustic cancellation."""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        def record_speaker_reference(self, *args: Any, **kwargs: Any) -> None:
            pass

        def detect_user_speech(self, *args: Any, **kwargs: Any) -> bool:
            return True

        def reset_echo_state(self) -> None:
            pass

        note_output = record_speaker_reference
        is_user_speech = detect_user_speech
        reset = reset_echo_state

        @property
        def _hist(self) -> bool:
            return False


try:
    from speech.wake_word import WakeDetector
except ImportError:
    WakeDetector = None

try:
    from speech.tone.voice import UltronVoiceDSP
except ImportError:
    UltronVoiceDSP = None  # type: ignore[assignment,misc]

try:
    from face.lypsyn.viseme import VisemeStream  # type: ignore
except ImportError:
    class VisemeStream:  # type: ignore
        """Fallback that preserves spectral animation frames."""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self._text: deque[str] = deque(maxlen=64)

        def enqueue_text_visemes(self, text: str) -> None:
            self._text.append(text)

        def pop_next_viseme(self, max_items: int = 1) -> list[tuple[str, float]]:
            return [("REST", 1.0)]

        def reset_viseme_queue(self) -> None:
            self._text.clear()

        def generate_blended_frames(
            self,
            frames: Sequence[tuple[float, float, float]],
            hop: float,
        ) -> list[tuple[float, float, float]]:
            return list(frames)

        @property
        def pending(self) -> int:
            return len(self._text)


try:
    from speech import gemini as _gemini
except ImportError:
    try:
        import gemini as _gemini  # type: ignore[import-not-found]
    except ImportError:
        _gemini = None

try:
    from brain.memory.manager import get_memory_manager
except ImportError:
    get_memory_manager = None


class platform_support:
    """Compatibility adapter for optional platform prompt descriptions."""

    @staticmethod
    def detect() -> dict[str, str]:
        return {
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
        }

    @staticmethod
    def describe_for_model(info: dict[str, Any]) -> list[str]:
        return [f"- Host platform: {info.get('system', 'unknown')}."]


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

SEND_SAMPLE_RATE = 16_000
RECEIVE_SAMPLE_RATE = 24_000
CHANNELS = 1
CHUNK_SIZE = 1024

ENERGY_NOISE_FLOOR = 80.0
ENERGY_MAX_PEAK = 14_000.0

SPECTRAL_WINDOW_LEN = 1024
SPECTRAL_HOP_LEN = 480

AUDIO_SLICE_BYTES = 2400
DEFAULT_ASSISTANT_VOICE = "Aoede"
STALL_TIMEOUT_SECONDS = 25.0
ECHO_TAIL_MARGIN_SECONDS = 0.250

_FIRST_SOUND_DELAY = CHUNK_SIZE / RECEIVE_SAMPLE_RATE
_CURSOR_SLACK_SECONDS = 0.15
_MAX_AUDIO_BATCH_BYTES = 19200  # ~400 ms at 24 kHz mono PCM16 for smoother burst playback
_PREBUFFER_BYTES = 24000  # ~500 ms at 24 kHz mono PCM16 to prevent chunk-by-chunk underruns
_PREBUFFER_MAX_WAIT_S = 0.40

MIC_CALLBACK_QUEUE_SIZE = 8
UPSTREAM_QUEUE_SIZE = 16
PLAYBACK_QUEUE_SIZE = int(os.environ.get("PLAYBACK_QUEUE_SIZE", "4000"))

SEND_TIMEOUT_SECONDS = 10.0
CONNECT_TIMEOUT_SECONDS = 25.0
TOOL_TIMEOUT_SECONDS = 120.0

MAX_HISTORY_MESSAGES = 80
MAX_HISTORY_CHARACTERS = 48_000
MAX_TOOL_RESPONSE_CHARACTERS = 16_384

if _gemini is not None and hasattr(_gemini, "get_live_model_ladder"):
    _DEFAULT_MODELS = tuple(
        m.removeprefix("models/") for m in _gemini.get_live_model_ladder()
    )
else:
    _DEFAULT_MODELS = (
        "gemini-3.8-live",
        "gemini-3.8-live-extended-thinking",
        "gemini-3.1-flash-live-preview",
        "gemini-2.5-flash-native-audio-latest",
        "gemini-2.5-flash-native-audio-preview-12-2025",
        "gemini-2.5-flash-native-audio-preview-09-2025",
    )

_configured_models = tuple(
    value.strip().removeprefix("models/")
    for value in os.environ.get("GEMINI_LIVE_MODELS", "").split(",")
    if value.strip()
)

LIVE_MODELS: tuple[str, ...] = _configured_models or _DEFAULT_MODELS
LIVE_MODEL: str = (
    os.environ.get("GEMINI_LIVE_MODEL", "").strip().removeprefix("models/")
    or (
        getattr(_gemini, "get_active_live_model", lambda: "")().removeprefix("models/")
        if callable(getattr(_gemini, "get_active_live_model", None))
        else ""
    )
    or LIVE_MODELS[0]
)


# ---------------------------------------------------------------------------
# UI and fallback memory
# ---------------------------------------------------------------------------

class HeadlessSessionUI:
    def __init__(self, *, auto_confirm: bool = False) -> None:
        self.muted = False
        self.push_to_talk = False
        self.current_state = "IDLE"
        self.auto_confirm = auto_confirm

    def set_state(self, state: str) -> None:
        if state != self.current_state:
            self.current_state = state
            _LOG.info("State: %s", state)

    def set_audio_level(self, level: float) -> None:
        pass

    def write_log(self, message: str) -> None:
        _LOG.info("%s", message)

    def show_confirm(
        self,
        title: str,
        description: str,
        on_confirm: Callable[[], Any],
    ) -> Any:
        if not self.auto_confirm:
            _LOG.warning("Confirmation required: %s — %s", title, description)
            return False
        return on_confirm()

    def update_mouth(self, openness: float, width: float) -> None:
        pass

    def push_visemes(
        self,
        frames: Sequence[tuple[float, float, float]],
        hop: float,
        at: float,
    ) -> None:
        """The `at` timestamp uses Unix wall-clock seconds."""
        pass

    def feed_text(self, text: str) -> None:
        pass


class SimpleMemoryStore:
    """Thread-safe in-process fallback.

    Session transcripts can additionally be persisted by the engine when
    LIVE_SESSION_SUMMARY_PATH is configured.
    """

    def __init__(self) -> None:
        self._data: dict[str, dict[str, Any]] = {}
        self._messages: deque[dict[str, str]] = deque(maxlen=200)
        self._lock = threading.RLock()

    def update(self, entries: dict[str, Any]) -> None:
        with self._lock:
            for category, items in entries.items():
                if isinstance(items, dict):
                    self._data.setdefault(category, {}).update(deepcopy(items))

    def search(self, query: str, limit: int = 5) -> str:
        if limit <= 0:
            return ""

        normalized = query.casefold().strip()
        hits: list[str] = []

        with self._lock:
            for category, items in self._data.items():
                for key, value in items.items():
                    rendered = str(
                        value.get("value", value)
                        if isinstance(value, dict)
                        else value
                    )
                    if (
                        not normalized
                        or normalized in key.casefold()
                        or normalized in rendered.casefold()
                    ):
                        hits.append(f"[{category}] {key}: {rendered}")
                        if len(hits) >= limit:
                            return "\n".join(hits)

        return "\n".join(hits) or "No relevant memory items stored."

    def get_all(self) -> dict[str, Any]:
        with self._lock:
            return deepcopy(self._data)

    def log_message(self, role: str, content: str) -> None:
        with self._lock:
            self._messages.append({"role": role, "content": content})


_FALLBACK_MEMORY = SimpleMemoryStore()


# ---------------------------------------------------------------------------
# Signal and transcript helpers
# ---------------------------------------------------------------------------

def _pcm_array(samples: Any) -> np.ndarray:
    if isinstance(samples, (bytes, bytearray, memoryview)):
        raw = bytes(samples)
        if len(raw) % 2:
            raise ValueError("PCM16 buffers must have an even byte length.")
        return np.frombuffer(raw, dtype="<i2").astype(np.float32)

    return np.asarray(samples, dtype=np.float32).reshape(-1)


def calculate_signal_rms_energy(samples: Any) -> float:
    try:
        values = _pcm_array(samples)
        if values.size == 0 or not np.isfinite(values).all():
            return 0.0

        rms = float(np.sqrt(np.mean(values * values, dtype=np.float64)))
        normalized = (
            (rms - ENERGY_NOISE_FLOOR)
            / (ENERGY_MAX_PEAK - ENERGY_NOISE_FLOOR)
        )
        return float(np.clip(normalized, 0.0, 1.0))
    except (TypeError, ValueError, OverflowError):
        return 0.0


@lru_cache(maxsize=8)
def _spectral_parameters(sample_rate: int) -> tuple[Any, ...]:
    taper = np.hanning(SPECTRAL_WINDOW_LEN).astype(np.float32)
    frequencies = np.fft.rfftfreq(
        SPECTRAL_WINDOW_LEN,
        d=1.0 / sample_rate,
    )
    return (
        taper,
        (frequencies >= 150) & (frequencies < 450),
        (frequencies >= 450) & (frequencies < 1100),
        (frequencies >= 600) & (frequencies < 1300),
        (frequencies >= 1700) & (frequencies < 3200),
        (frequencies >= 3800) & (frequencies < 8000),
    )


def extract_spectral_viseme_formants(
    samples: Any,
    sample_rate: int = RECEIVE_SAMPLE_RATE,
) -> list[tuple[float, float, float]]:
    try:
        if sample_rate <= 0:
            return []

        audio = _pcm_array(samples)
        if audio.size == 0 or not np.isfinite(audio).all():
            return []

        taper, f1_low, f1_high, f2_back, f2_front, fricative = (
            _spectral_parameters(sample_rate)
        )

        frames: list[tuple[float, float, float]] = []

        for start in range(0, audio.size, SPECTRAL_HOP_LEN):
            energy = calculate_signal_rms_energy(
                audio[start:start + SPECTRAL_HOP_LEN]
            )
            if energy <= 0:
                frames.append((0.0, 0.0, 0.0))
                continue

            window = audio[start:start + SPECTRAL_WINDOW_LEN]
            if window.size < SPECTRAL_WINDOW_LEN:
                window = np.pad(
                    window,
                    (0, SPECTRAL_WINDOW_LEN - window.size),
                )

            window = window - float(np.mean(window))
            spectrum = np.abs(np.fft.rfft(window * taper))

            low = float(spectrum[f1_low].sum())
            high = float(spectrum[f1_high].sum())
            back = float(spectrum[f2_back].sum())
            front = float(spectrum[f2_front].sum())
            hiss = float(spectrum[fricative].sum())

            openness = high / (low + high + 1e-6)
            width = (front - back) / (front + back + 1e-6)
            width *= (1.0 - openness) ** 0.8

            hiss_ratio = hiss / (low + high + back + front + hiss + 1e-6)
            openness *= 1.0 - 0.65 * min(1.0, hiss_ratio * 2.5)

            frames.append(
                (
                    energy,
                    float(np.clip(openness, 0.0, 1.0)),
                    float(np.clip(width, -1.0, 1.0)),
                )
            )

        return frames

    except (TypeError, ValueError, OverflowError):
        _LOG.debug("Viseme extraction failed.", exc_info=True)
        return []


def format_operational_environment_limits(
    has_visual_feed: bool,
    has_mic_capture: bool,
) -> str:
    constraints = [
        "- Execute actions only through declared tools.",
        "- Never claim that an operation succeeded without a tool result.",
        "- When asked to check, inspect, find, read, examine, test, verify, run, create, build, or develop any file, script, skill, code, or system state, IMMEDIATELY emit the appropriate tool call BEFORE speaking a status promise. NEVER reply with 'let me check/verify/test...', 'I am verifying...', or 'I will start developing...' without invoking a tool in the SAME turn.",
        "- Creating new scripts or skills: NEVER write script files into the workspace root using `bash__run_script`. Use `skill_creation` (saves to `src/packages/skills/created/`) for skills, or `spawn_dev_agent` (saving standalone scripts to `src/packages/scripts/` and requiring a smoke test) for custom scripts/programs.",
        "- Tool scope is the local host and configured adapters.",
        "- Conversation context is limited to this session and explicit memory.",
        "- Code-level errors (ImportError, SyntaxError, AttributeError, NameError, TypeError, tracebacks): do NOT attempt to patch source files yourself. Immediately call spawn_dev_agent(goal=...) with the full error/traceback and tell the user you are investigating and fixing it in the background.",
        "- OS: Windows | Shell: PowerShell (do NOT use bash syntax like 'VAR=val cmd' or cmd flags like '/s /q'; use '$env:VAR=\"val\"; cmd' and PowerShell cmdlets).",
        "- Hardware, audio device (active microphone/speaker), and OS introspection queries MUST be answered immediately by running small commands/scripts via `bash__run_script` (PowerShell) or `python__run_script` — never refuse or claim lack of terminal/hardware access.",
        "- Hands-free PC & web control: use `open_app` to launch apps, `computer_control` (windows, screenshots, 0-1000 grid clicks, typing, hotkeys, UIA) for native desktop control — including quick tab actions like `hotkey='ctrl+t'`/`'ctrl+w'`/`'ctrl+shift+t'` in an ALREADY OPEN browser (e.g. Brave). Use `browser_control` (Playwright automation, defaults to Brave) only when navigating URLs, reading page text, clicking/filling indexed DOM elements, or handling dropdowns.",
    ]
    constraints.extend(
        platform_support.describe_for_model(platform_support.detect())
    )

    if has_visual_feed:
        constraints.append(
            "- Visual input consists of captured snapshots. Do not assume "
            "continuous sight unless a continuous feed has been enabled."
        )
    else:
        constraints.append("- Visual input is unavailable.")

    if has_mic_capture:
        constraints.append(
            "- Microphone forwarding is gated by mute, sleep, companion "
            "input ownership, and push-to-talk state."
        )
    else:
        constraints.append("- Microphone input is unavailable.")

    return "\n".join(constraints)


def render_system_prompt_template(
    template_body: str,
    parameters: dict[str, Any],
) -> str:
    result = template_body
    for key, value in parameters.items():
        result = result.replace("{" + key + "}", str(value))
    return result


def _read_dotenv_fallback(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}

    if dotenv_values is not None:
        return {
            key: value
            for key, value in dotenv_values(path).items()
            if isinstance(value, str)
        }

    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip("\"'")
    return values


def resolve_gemini_api_key() -> str:
    key_names = (
        "GEMINI_API_KEY_MAIN",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
    )

    for name in key_names:
        value = os.environ.get(name, "").strip()
        if value:
            return value

    try:
        values = _read_dotenv_fallback(_ENV_PATH)
        for name in key_names:
            value = values.get(name, "").strip()
            if value:
                return value
    except (OSError, ValueError):
        _LOG.debug("Could not read .env.", exc_info=True)

    helper = getattr(_gemini, "get_gemini_api_key", None)
    if callable(helper):
        try:
            value = helper()
            if value and str(value).strip():
                return str(value).strip()
        except Exception:
            _LOG.debug("API key helper failed.", exc_info=True)

    candidates = (
        _WORKSPACE_ROOT / "config" / "api_keys.json",
        Path.home() / ".config" / "gemini" / "api_keys.json",
    )

    for candidate in candidates:
        try:
            if not candidate.is_file():
                continue
            payload = json.loads(candidate.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                continue

            for name in (
                "gemini_main",
                "GEMINI_API_KEY_MAIN",
                "gemini",
                "GEMINI_API_KEY",
                "GOOGLE_API_KEY",
                "key",
            ):
                value = payload.get(name)
                if value and str(value).strip():
                    return str(value).strip()
        except (OSError, ValueError, TypeError):
            _LOG.debug("Could not read key configuration.", exc_info=True)

    return ""


def load_system_prompt_directive() -> str:
    if get_memory_manager is not None:
        try:
            mgr = get_memory_manager()
            soul = mgr.vault.read_soul()
            if soul and soul.strip():
                return soul.strip()
        except Exception:
            _LOG.debug("Could not read system prompt via memory manager.", exc_info=True)

    candidates = (
        _SRC / "brain" / "memory" / "vault" / "raw" / "SOUL.md",
        _SRC / "brain" / "memory" / "vault" / "SOUL.md",
        Path.cwd() / "src" / "brain" / "memory" / "vault" / "raw" / "SOUL.md",
        Path.cwd() / "src" / "brain" / "memory" / "vault" / "SOUL.md",
        Path.cwd() / "brain" / "memory" / "vault" / "raw" / "SOUL.md",
        Path.cwd() / "brain" / "memory" / "vault" / "SOUL.md",
    )

    for candidate in candidates:
        try:
            if candidate.is_file():
                content = candidate.read_text(encoding="utf-8").strip()
                if content:
                    return content
        except OSError:
            _LOG.debug("Could not read system prompt.", exc_info=True)

    return (
        "You are {assistant_name}, a live voice assistant running on {platform}.\n"
        "Communicate concisely and naturally.\n\n"
        "Capabilities:\n{capabilities}\n\n"
        "Operational limits:\n{limits}"
    )


def detect_repeated_transcript_segment(
    candidate: str,
    history_buffer: Sequence[str],
) -> bool:
    normalized = candidate.strip().casefold()
    if not normalized:
        return True

    return any(
        normalized == recent.strip().casefold()
        or (
            len(normalized) > 20
            and normalized in recent.strip().casefold()
        )
        for recent in list(history_buffer)[-4:]
    )


def clean_streamed_transcript_text(raw_text: str) -> str:
    # Preserve spaces between streaming deltas.
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", "", raw_text)


_TRAILING_NOISE_RE = re.compile(r"[\s¿¡]*(?:sí|si|qué|que|hey)[\s.?!]*$", re.IGNORECASE)


def join_transcript_chunks(chunks: Sequence[str]) -> str:
    """Combines streamed speech transcript delta chunks into a clean turn string.

    Handles varied chunk boundaries (words, phrases, and partial streaming deltas),
    preserving internal punctuation while avoiding duplicate or missing spaces,
    and strips trailing hallucinated ASR noise tokens.
    """
    if not chunks:
        return ""

    closing_punct = {",", ".", "!", "?", ";", ":", ")", "]", "}", "”", "…"}
    opening_punct = {"(", "[", "{", "“", "‘"}
    hyphens = {"-", "—", "/"}

    combined = ""
    for raw in chunks:
        if not raw:
            continue
        c = raw
        c_strip = c.strip()
        if not c_strip:
            continue

        if not combined:
            combined = c_strip
            continue

        first_char = c_strip[0]
        last_char = combined[-1]

        if last_char in opening_punct or last_char in hyphens:
            combined += c_strip
        elif first_char in closing_punct:
            combined += c_strip
        elif first_char in {"'", "’"} or c_strip == '"':
            combined += c_strip
        elif last_char in {"'", "’"}:
            combined += c_strip
        elif combined.endswith(" ") or c.startswith(" "):
            combined = combined.rstrip() + " " + c_strip
        else:
            combined += " " + c_strip

    res = combined.strip()
    while True:
        cleaned = _TRAILING_NOISE_RE.sub("", res).strip()
        if cleaned == res or not cleaned:
            break
        res = cleaned
    return res


# ---------------------------------------------------------------------------
# Reconnection exceptions
# ---------------------------------------------------------------------------

class SessionReconnectSignal(Exception):
    def __init__(
        self,
        preserve_history: bool = True,
        explanation: str = "",
    ) -> None:
        super().__init__(explanation)
        self.keep_context = preserve_history
        self.preserve_history = preserve_history
        self.explanation = explanation


_ReconnectSignal = SessionReconnectSignal


def _exception_leaves(error: BaseException) -> list[BaseException]:
    if isinstance(error, BaseExceptionGroup):
        result: list[BaseException] = []
        for child in error.exceptions:
            result.extend(_exception_leaves(child))
        return result
    return [error]


def is_reconnect_signal_exception(error: BaseException) -> bool:
    return any(
        isinstance(child, SessionReconnectSignal)
        for child in _exception_leaves(error)
    )


def should_preserve_conversation_context(error: BaseException) -> bool:
    signals = [
        child
        for child in _exception_leaves(error)
        if isinstance(child, SessionReconnectSignal)
    ]
    return all(signal.keep_context for signal in signals)


def _only_reconnect_signals(error: BaseException) -> bool:
    return all(
        isinstance(child, SessionReconnectSignal)
        for child in _exception_leaves(error)
    )


def _format_exception_summary(error: BaseException) -> str:
    leaves = _exception_leaves(error)
    if not leaves:
        return str(error)
    summaries: list[str] = []
    for leaf in leaves:
        if isinstance(leaf, SessionReconnectSignal):
            summaries.append(leaf.explanation or "Session reconnection requested")
        else:
            msg = str(leaf).strip()
            summaries.append(f"{type(leaf).__name__}: {msg}" if msg else type(leaf).__name__)
    return "; ".join(summaries)


def _is_network_offline_error(error: BaseException) -> bool:
    """Return True when all leaf exceptions represent transient DNS/network unreachability."""
    leaves = _exception_leaves(error)
    if not leaves:
        return False
    offline_errnos = {
        errno.ENETUNREACH,
        errno.EHOSTUNREACH,
        errno.ECONNREFUSED,
        errno.ETIMEDOUT,
        11001,  # WSAHOST_NOT_FOUND (getaddrinfo failed)
        10051,  # WSAENETUNREACH
        10065,  # WSAEHOSTUNREACH
    }
    for leaf in leaves:
        if isinstance(leaf, socket.gaierror):
            continue
        if isinstance(leaf, OSError) and getattr(leaf, "errno", None) in offline_errnos:
            continue
        return False
    return True


# ---------------------------------------------------------------------------
# Tool registry
# ---------------------------------------------------------------------------

try:
    from tools.registry.dispatcher import dispatch_tool
    from tools.registry.tool import (
        BUILTIN_TOOL_SPECS,
        fetch_active_tool_declarations,
        render_tool_system_prompt_manifest,
    )
except ImportError:
    try:
        from tools.registry import (
            BUILTIN_TOOL_SPECS,
            dispatch_tool,
            fetch_active_tool_declarations,
            render_tool_system_prompt_manifest,
        )
    except ImportError:
        BUILTIN_TOOL_SPECS: list[dict[str, Any]] = [
            {
                "name": "system_status",
                "description": "Return host platform, CPU, and RAM metrics.",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {},
                },
            }
        ]

        def fetch_active_tool_declarations() -> list[dict[str, Any]]:
            return deepcopy(BUILTIN_TOOL_SPECS)

        def render_tool_system_prompt_manifest(
            scope: Any = "all",
        ) -> str:
            if isinstance(scope, list):
                definitions = scope
            else:
                definitions = BUILTIN_TOOL_SPECS
            return "\n".join(
                f"- {item['name']}: {item.get('description', '')}"
                for item in definitions
            )

        async def dispatch_tool(
            *,
            name: str,
            args: dict[str, Any],
            context: dict[str, Any],
        ) -> dict[str, Any]:
            if name != "system_status":
                return {
                    "success": False,
                    "error": f"Unknown tool: {name}",
                }

            result: dict[str, Any] = {
                "success": True,
                "platform": platform.platform(),
            }
            try:
                import psutil

                memory = psutil.virtual_memory()
                result.update(
                    cpu_percent=psutil.cpu_percent(interval=None),
                    memory_percent=memory.percent,
                    memory_available_bytes=memory.available,
                )
            except ImportError:
                result["metrics_available"] = False
            return result


# ---------------------------------------------------------------------------
# Utility helpers
# ---------------------------------------------------------------------------

def _drain_async_queue(target: asyncio.Queue[Any]) -> None:
    while True:
        try:
            target.get_nowait()
        except asyncio.QueueEmpty:
            return
        else:
            target.task_done()


def _drain_thread_queue(target: queue.Queue[Any]) -> None:
    while True:
        try:
            target.get_nowait()
        except queue.Empty:
            return


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: str | None = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary = handle.name
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())

        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass


def _json_safe(value: Any) -> Any:
    try:
        return json.loads(
            json.dumps(
                value,
                ensure_ascii=False,
                default=str,
                allow_nan=False,
            )
        )
    except (ValueError, TypeError, RecursionError):
        return {"output": str(value)[:MAX_TOOL_RESPONSE_CHARACTERS]}


def _bounded_tool_result(value: Any) -> Any:
    safe = _json_safe(value)
    rendered = json.dumps(safe, ensure_ascii=False)

    if len(rendered) <= MAX_TOOL_RESPONSE_CHARACTERS:
        return safe

    hint_marker = "[DoubtClarifier Hint]"
    hint_suffix = ""
    tool_confusion = None
    if isinstance(safe, dict):
        tool_confusion = safe.get("tool_confusion")
        raw_out = str(safe.get("output") or "")
        if hint_marker in raw_out:
            idx = raw_out.rfind(hint_marker)
            hint_suffix = "\n" + raw_out[idx:].strip()

    budget = max(256, MAX_TOOL_RESPONSE_CHARACTERS - len(hint_suffix))
    bounded: dict[str, Any] = {
        "success": (
            safe.get("success")
            if isinstance(safe, dict)
            else None
        ),
        "truncated": True,
        "output": (rendered[:budget] + hint_suffix)[:MAX_TOOL_RESPONSE_CHARACTERS],
    }
    if tool_confusion is not None:
        bounded["tool_confusion"] = tool_confusion
    return bounded



def evaluate_focus_intent(sentence: str) -> bool | None:
    """
    Analyzes natural language utterances for user intent to toggle AI Focus Mode.

    Returns:
        True: User intends to activate Focus Mode.
        False: User intends to deactivate Focus Mode.
        None: 'focus' is absent or used in an unrelated context.
    """
    if not sentence:
        return None
    lower = sentence.lower().strip()
    if "focus" not in lower:
        return None

    import re

    # Deactivation patterns
    deactivate_patterns = [
        r"\b(?:exit|leave|stop|quit|cancel|turn\s*off|disable|deactivate)\s+(?:the\s+)?focus(?:\s+mode)?\b",
        r"\b(?:unfocus|no\s+more\s+focus|off\s+focus)\b",
        r"\bfocus\s+(?:mode\s+)?(?:off|disabled|stopped)\b",
    ]
    for pat in deactivate_patterns:
        if re.search(pat, lower):
            return False

    # Activation patterns
    activate_patterns = [
        r"\b(?:enter|enable|activate|turn\s*on|switch\s*to|go\s*into|start|put(?:\s+you|\s+ai)?\s+in)\s+(?:the\s+)?focus(?:\s+mode)?\b",
        r"\b(?:let'?s|can\s+we|please)\s+focus\b",
        r"\bfocus\s+mode\b",
        r"\b(?:be|stay)\s+in\s+focus\b",
        r"\bfocus\s+(?:mode\s+)?(?:on|enabled|activated)\b",
        r"\bput\s+ai\s+in\s+focus\b",
    ]
    for pat in activate_patterns:
        if re.search(pat, lower):
            return True

    return None


# ---------------------------------------------------------------------------
# Live session engine
# ---------------------------------------------------------------------------

class LiveSessionEngine:
    def __init__(
        self,
        ui: Any | None = None,
        *,
        ui_dispatch: Callable[[Callable[[], None]], None] | None = None,
        service_hooks: dict[str, Callable[..., Any]] | None = None,
        assume_headphones: bool | None = None,
    ) -> None:
        self.ui = ui if ui is not None else HeadlessSessionUI()
        self._ui_dispatch = ui_dispatch
        self.service_hooks = dict(service_hooks or {})
        if assume_headphones is None:
            env_mode = os.environ.get("LIVE_ASSUME_HEADPHONES", "auto").strip().lower()
            if env_mode in {"1", "true", "yes"}:
                self._assume_headphones = True
            elif env_mode in {"0", "false", "no"}:
                self._assume_headphones = False
            else:
                self._assume_headphones = (
                    audio_devices.detect_headphone_in_use()
                    if audio_devices is not None
                    else False
                )
        else:
            self._assume_headphones = assume_headphones

        self.out_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(
            maxsize=UPSTREAM_QUEUE_SIZE
        )
        self.audio_in_queue: asyncio.Queue[bytes] = asyncio.Queue(
            maxsize=max(0, PLAYBACK_QUEUE_SIZE)
        )

        self._turn_done_event: asyncio.Event | None = None
        self._reconnect_trigger = asyncio.Event()
        self._reconnect_keep_context = True
        self._reconnect_reason = ""

        self._echo = EchoGuard()
        self._visemes = VisemeStream()
        self._sentinel_mode: bool = (
            os.environ.get("LIVE_SENTINEL_MODE", "").strip().lower()
            in {"1", "true", "yes"}
        )
        self._ultron_dsp = (
            UltronVoiceDSP(RECEIVE_SAMPLE_RATE)
            if UltronVoiceDSP is not None
            else None
        )

        self._thread_pool: ThreadPoolExecutor | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._runner_task: asyncio.Task[Any] | None = None
        self._task_group: asyncio.TaskGroup | None = None
        self._send_lock = asyncio.Lock()
        self._vision_lock = asyncio.Lock()

        self.session: AsyncSession | None = None
        self._running = False
        self._session_generation = 0

        self._active_voice = DEFAULT_ASSISTANT_VOICE
        self._active_model = LIVE_MODEL
        self._is_speaking = False
        self._speaking_lock = threading.Lock()
        self._interrupted = False
        self._playback_generation = 0

        self._resume_handle: str | None = None
        self._resume_model: str | None = None
        self._connection_was_resumed = False
        self._fresh_session_serial = 0

        now = time.monotonic()
        self._last_user_speech = now
        self._last_interaction_time = now
        self._user_speaking = False
        self._last_emitted_state: str | None = None
        self._server_turn_acked: bool = False
        self._local_turn_pending_ack: bool = False
        self._local_turn_ended_at: float = 0.0

        self._ptt_enabled = False
        self._ptt_held = False
        self._wake_enabled = False
        self._awake = True
        self._wake_detector: Any = None
        self._sleep_timeout_seconds = 120.0

        self._last_heartbeat = now
        self._stall_watchdog_active = False
        self._out_latency = 0.050
        self._tail_until = 0.0
        self._play_cursor = 0.0

        self._pending_vision: tuple[bytes, str, str, str] | None = None
        self._vision_busy = False
        self._vision_cam_active = False
        self._vision_close_pending = False
        self._vision_last_time = 0.0

        self._phone_active = False
        self._briefing_sent = False
        self._tone_engine: Any | None = None
        self._tone_sync_bridge: Any | None = None

        # Neural Voice Activity Detection (Focus Mode)
        self._focus_mode = False
        try:
            from speech.vad import SileroVADFilter
            self._vad: SileroVADFilter | None = SileroVADFilter()
        except Exception as vad_err:
            _LOG.warning("Neural Silero VAD failed to initialize: %s", vad_err)
            self._vad = None

        # 5-Pillar Addressee Detection & Attention Gating Pipeline
        self._addressee_pipeline: Any = None
        self._addressee_turn_audio: deque[np.ndarray] = deque(maxlen=150)
        self._addressee_audio_lock: threading.Lock = threading.Lock()
        self._gate1_preroll_buffer: deque[tuple[bytes, np.ndarray]] = deque(maxlen=150)
        self._gate1_voiced_samples: int = 0
        self._gate1_turn_verified: bool = False
        self._gate1_turn_rejected: bool = False
        self._gate1_checked_085s: bool = False
        self._last_arbiter_result: Any = None
        self._suppress_current_turn_audio: bool = False
        self._wake_triggered_this_turn: bool = False
        self._turn_vad_speech_detected: bool = False
        self._addressee_eval_pending: bool = False
        self._addressee_eval_task: asyncio.Task[Any] | None = None
        self._last_authorized_time: float = 0.0
        self._is_authorized_turn: bool = False
        self._text_turn_active: bool = False
        self._text_turn_started_at: float = 0.0
        self._text_prompt_authorized: bool = False
        self._system_turn_active: bool = False
        self._system_turn_until: float = 0.0
        self._authorized_voice_id: str | None = None
        self._last_authorized_voice_id: str | None = None
        self._turn_audio_needs_reset: bool = True
        self._active_turn_serial: int = 0
        self._turn_complete_received: bool = False
        self._pending_output_tx_finished: bool = False
        self._pending_assistant_chunks: list[str] = []
        self._pending_turn_audio_slices: list[bytes] = []
        self._pending_turn_tool_calls: list[Any] = []
        self._executed_turn_tools: dict[tuple[str, str], types.FunctionResponse] = {}
        self._executed_turn_tool_counts: dict[tuple[str, str], int] = {}
        self._model_thinking_active: bool = False
        self._model_thinking_since: float = 0.0
        self._turn_thinking_started_at: float = 0.0
        self._turn_progress_ack_count: int = 0
        self._last_turn_progress_ack_at: float = 0.0
        self._phantom_retry_fired: bool = False
        self._cancelled_turn_tool_calls: set[tuple[str, str]] = set()
        self._cancelled_turn_tool_ids: set[str] = set()
        try:
            from speech.filters import SpeechAddresseePipeline
            self._addressee_pipeline = SpeechAddresseePipeline()
            if hasattr(self._addressee_pipeline, "register_tool_domain_vocabulary"):
                try:
                    self._addressee_pipeline.register_tool_domain_vocabulary(
                        fetch_active_tool_declarations()
                    )
                except Exception:
                    pass
            _LOG.info("SpeechAddresseePipeline initialized.")
        except Exception as filter_err:
            _LOG.warning("SpeechAddresseePipeline failed to initialize: %s", filter_err)
            self._addressee_pipeline = None

        self._tool_call_history: list[tuple[str, str, float]] = []
        self._tool_failure_streaks: dict[tuple[str, str], dict[str, Any]] = {}
        self._tool_tasks: dict[str, asyncio.Task[Any]] = {}
        self._tool_semaphore = asyncio.Semaphore(4)
        self._tool_response_cache: OrderedDict[str, Any] = OrderedDict()
        self._tool_outcomes: deque[dict[str, Any]] = deque(maxlen=40)
        self._recent_files: deque[dict[str, str]] = deque(maxlen=12)
        self._speech_notification_queue: deque[tuple[str, str]] = deque(maxlen=32)
        self._speech_drainer_task: asyncio.Task[Any] | None = None

        self._conversation: deque[dict[str, str]] = deque(
            maxlen=MAX_HISTORY_MESSAGES
        )
        self._metrics = {
            "microphone_frames_dropped": 0,
            "upstream_frames_dropped": 0,
            "input_status_events": 0,
            "output_underflows": 0,
            "reconnections": 0,
        }

        self._last_health_warning = 0.0
        self._device_input_active = False
        self._device_output_active = False

        self._memory: Any = _FALLBACK_MEMORY
        if get_memory_manager is not None:
            try:
                self._memory = get_memory_manager()
            except Exception:
                _LOG.exception("Memory manager initialization failed.")

    # ------------------------------------------------------------------
    # Thread and UI boundaries
    # ------------------------------------------------------------------

    def _ui(self, method: str, *args: Any) -> None:
        if method == "set_state" and args:
            state = args[0]
            if state == getattr(self, "_last_emitted_state", None):
                return
            self._last_emitted_state = state
        ui_obj = getattr(self, "ui", None)
        callback = getattr(ui_obj, method, None)
        if not callable(callback):
            return

        def invoke() -> None:
            try:
                callback(*args)
            except Exception:
                _LOG.exception("UI callback failed: %s", method)

        try:
            dispatch = getattr(self, "_ui_dispatch", None)
            if dispatch is not None:
                dispatch(invoke)
            else:
                invoke()
        except Exception:
            _LOG.exception("UI dispatch failed: %s", method)

    def _on_loop(self, callback: Callable[..., Any], *args: Any) -> bool:
        loop = self._loop
        if loop is None or loop.is_closed():
            callback(*args)
            return True

        try:
            current = asyncio.get_running_loop()
        except RuntimeError:
            current = None

        if current is loop:
            callback(*args)
        else:
            try:
                loop.call_soon_threadsafe(callback, *args)
            except RuntimeError:
                return False
        return True

    def _schedule(
        self,
        factory: Callable[[], Coroutine[Any, Any, Any]],
        *,
        name: str,
    ) -> None:
        def start() -> None:
            group = self._task_group
            if group is None or self.session is None or not self._running:
                if name == "text-prompt":
                    _LOG.warning("Dropped %s: session inactive (group=%s, session=%s, running=%s).", name, group is not None, self.session is not None, self._running)
                else:
                    _LOG.debug("Ignored %s: no active session.", name)
                return

            coroutine = factory()
            try:
                group.create_task(coroutine, name=name)
            except RuntimeError:
                coroutine.close()
                _LOG.debug("Ignored %s during session teardown.", name)

        self._on_loop(start)

    def _require_session(self) -> AsyncSession:
        session = self.session
        if session is None:
            raise RuntimeError("No active Gemini Live session.")
        return session

    async def _send(
        self,
        session: AsyncSession,
        method: str,
        **kwargs: Any,
    ) -> None:
        async with self._send_lock:
            if session is not self.session:
                raise SessionReconnectSignal(
                    explanation="Attempted send through an expired session."
                )

            async with asyncio.timeout(SEND_TIMEOUT_SECONDS):
                await getattr(session, method)(**kwargs)

    def ensure_worker_thread_pool(self) -> None:
        if self._thread_pool is None:
            self._thread_pool = ThreadPoolExecutor(
                max_workers=4,
                thread_name_prefix="LiveWorker",
            )

    async def _blocking(
        self,
        function: Callable[..., T],
        *args: Any,
        **kwargs: Any,
    ) -> T:
        self.ensure_worker_thread_pool()
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(
            self._thread_pool,
            partial(function, *args, **kwargs),
        )

    @property
    def _muted(self) -> bool:
        return bool(getattr(self.ui, "muted", False))

    def _set_model_thinking(self, active: bool) -> None:
        now = time.monotonic()
        if active:
            self._model_thinking_active = True
            self._model_thinking_since = now
            if getattr(self, "_turn_thinking_started_at", 0.0) <= 0.0:
                self._turn_thinking_started_at = now
        else:
            self._model_thinking_active = False
            self._model_thinking_since = 0.0
        self._refresh_state()

    def _refresh_state(self) -> None:
        if not hasattr(self, "_awake"):
            return
        now = time.monotonic()
        model_thinking = bool(getattr(self, "_model_thinking_active", False)) and (
            now - getattr(self, "_model_thinking_since", 0.0) < 30.0
        )
        if not self._awake:
            state = "SLEEPING"
        elif self._muted:
            state = "MUTED"
        elif self.is_speaking:
            state = "SPEAKING"
        elif self._tool_tasks or model_thinking:
            state = "THINKING"
        elif self._user_speaking:
            state = "LISTENING"
        elif self._ptt_enabled and not self._ptt_held:
            state = "IDLE"
        else:
            state = "IDLE"

        self._ui("set_state", state)

    # ------------------------------------------------------------------
    # Wake and sleep management
    # ------------------------------------------------------------------

    def get_wake_word_state(self) -> dict[str, Any]:
        return {
            "enabled": self._wake_enabled,
            "awake": self._awake,
            "available": WakeDetector is not None,
        }

    def initialize_wake_detector(self) -> bool:
        if self._wake_detector is not None:
            return True
        if WakeDetector is None:
            return False

        try:
            self._wake_detector = WakeDetector(
                on_detected=self.handle_wake_detection_event
            )
            return True
        except Exception:
            _LOG.exception("Wake detector initialization failed.")
            return False

    def handle_wake_detection_event(self) -> None:
        self.wake_engine_from_sleep("wake word detected")

    def wake_engine_from_sleep(self, reason: str = "wake word") -> None:
        def apply() -> None:
            self._awake = True
            self._wake_triggered_this_turn = True
            self._last_interaction_time = time.monotonic()
            self._refresh_state()
            self._ui("write_log", f"SYS: Awakened ({reason}).")

        self._on_loop(apply)

    def transition_engine_to_sleep(self, reason: str = "timeout") -> None:
        def apply() -> None:
            self._awake = False
            self._interrupt_playback_local(drop_until_turn_end=True)
            self.clear_watchdog_timer()
            self._refresh_state()
            self._ui("write_log", f"SYS: Asleep ({reason}).")

        self._on_loop(apply)

    async def monitor_inactivity_sleep_cycle(self) -> None:
        while True:
            await asyncio.sleep(5.0)
            if (
                self._wake_enabled
                and self._awake
                and not self.is_speaking
                and not self._tool_tasks
                and time.monotonic() - self._last_interaction_time
                > self._sleep_timeout_seconds
            ):
                self.transition_engine_to_sleep("inactivity timeout")

    def toggle_wake_word_detection(self, enable: bool) -> str:
        if enable and not self.initialize_wake_detector():
            return "Wake word model unavailable."

        def apply() -> None:
            self._wake_enabled = enable
            if enable:
                self.transition_engine_to_sleep("wake word enabled")
            else:
                self.wake_engine_from_sleep("wake word disabled")

        self._on_loop(apply)
        return (
            "Wake word enabled."
            if enable
            else "Wake word disabled; always listening."
        )

    def manual_wake_toggle(self) -> None:
        def apply() -> None:
            if self._awake:
                self.transition_engine_to_sleep("manual UI button")
            else:
                self.wake_engine_from_sleep("manual UI button")

        self._on_loop(apply)

    def check_wake_word_installation(self) -> tuple[bool, str]:
        if WakeDetector is not None:
            return True, "Wake word module installed."
        return False, "Wake word dependencies not installed."

    # ------------------------------------------------------------------
    # Text input
    # ------------------------------------------------------------------

    async def _send_text(
        self,
        text: str,
        *,
        record: bool,
        respect_sleep: bool = True,
        allow_tools: bool = False,
        preserve_turn: bool = False,
    ) -> None:
        text = text.strip()
        if not text:
            return
        if respect_sleep and not self._awake:
            self._ui("write_log", "SYS: Asleep — wake me first.")
            return

        session = self._require_session()
        self._last_interaction_time = time.monotonic()

        # Hard turn-isolation guard: never allow a system/proactive announcement
        # to increment _active_turn_serial and abort an active user tool call.
        if (
            not record
            and not allow_tools
            and not preserve_turn
            and getattr(self, "_tool_tasks", None)
        ):
            self.queue_speech_turn(text, priority="normal")
            return

        # Pre-authorize the response to an explicit system/UI text turn so the
        # microphone VAD/voiceprint AddresseeGate never suppresses startup
        # greetings or typed prompts. Keep _authorized_voice_id untouched.
        if not preserve_turn:
            self._active_turn_serial = getattr(self, "_active_turn_serial", 0) + 1
            self._turn_audio_needs_reset = True
            self._turn_complete_received = False
            self._pending_output_tx_finished = False
            self._pending_turn_audio_slices.clear()
            self._pending_assistant_chunks.clear()
        self._suppress_current_turn_audio = False
        self._interrupted = False
        self._is_authorized_turn = True
        self._text_turn_active = True
        self._text_turn_started_at = time.monotonic()
        self._text_prompt_authorized = bool(allow_tools)
        if not record:
            self._system_turn_active = True
            self._system_turn_until = time.monotonic() + 15.0
        if not allow_tools and "[SYSTEM ANNOUNCEMENT" not in text:
            text = f"[SYSTEM ANNOUNCEMENT — DO NOT CALL ANY TOOLS; SPEAK DIRECTLY]\n{text}"

        # Correct API signature: no client_content= wrapper.
        await self._send(
            session,
            "send_client_content",
            turns=[
                types.Content(
                    role="user",
                    parts=[types.Part.from_text(text=text)],
                )
            ],
            turn_complete=True,
        )

        if record:
            self._record_message("user", text)
            if hasattr(self, "_set_model_thinking"):
                self._set_model_thinking(True)
        self.arm_watchdog_timer()

    def inject_verbal_speech(self, instruction: str) -> None:
        self.queue_speech_turn(instruction, priority="normal")

    def send_text_prompt(self, text: str, *, already_logged: bool = False) -> None:
        self._schedule(
            lambda: self._send_normalized_text_prompt(
                text,
                already_logged=already_logged,
            ),
            name="text-prompt",
        )

    async def _send_normalized_text_prompt(
        self,
        text: str,
        *,
        already_logged: bool = False,
    ) -> None:
        raw = str(text or "").strip()
        if not raw:
            return
        if not already_logged:
            self._ui("write_log", f"User: {raw}")
        cleaned = raw
        try:
            from speech.transcript_normalizer import normalize_user_transcript_async

            recent_turns = list(self._conversation)[-4:]
            cleaned = await normalize_user_transcript_async(
                raw,
                recent_turns,
                is_voice=False,
            )
        except Exception:
            _LOG.warning("Typed prompt normalization failed; using raw text.", exc_info=True)
            cleaned = raw

        if cleaned and cleaned != raw:
            self._ui("write_log", f"User (clean): {cleaned}")
        try:
            await self._send_text(cleaned or raw, record=True, allow_tools=True)
        except Exception as exc:
            _LOG.error("Failed sending typed prompt to Gemini Live: %s", exc)
            raise

    async def send_text_turn(
        self,
        text: str,
        *,
        record: bool = False,
        respect_sleep: bool = True,
        allow_tools: bool = False,
        preserve_turn: bool = False,
    ) -> None:
        """Send a proactive or system-initiated spoken turn into the live Gemini session."""
        await self._send_text(
            text,
            record=record,
            respect_sleep=respect_sleep,
            allow_tools=allow_tools,
            preserve_turn=preserve_turn,
        )

    def queue_speech_turn(self, message: str, *, priority: str = "normal") -> None:
        """Thread-safe queue for proactive progress/completion updates to speak when idle."""
        clean = str(message or "").strip()
        if not clean:
            return

        def _enqueue() -> None:
            if not getattr(self, "_running", False) or self.session is None:
                return
            if self._speech_notification_queue and self._speech_notification_queue[-1][1] == clean:
                return
            if priority == "high":
                self._speech_notification_queue.appendleft((priority, clean))
            else:
                self._speech_notification_queue.append((priority, clean))

            if self._speech_drainer_task is None or self._speech_drainer_task.done():
                group = self._task_group
                if group is not None:
                    self._speech_drainer_task = group.create_task(
                        self._drain_speech_notifications(),
                        name="speech-notif-drainer",
                    )

        self._on_loop(_enqueue)

    def _has_active_audio_or_speech(self) -> bool:
        """True while AI audio is playing, buffered, staged, or in echo-tail/user-speech."""
        now = time.monotonic()
        audio_q = getattr(self, "audio_in_queue", None)
        has_queued_audio = audio_q is not None and not audio_q.empty()
        is_eval_running = (
            self._is_eval_actively_running()
            if hasattr(self, "_is_eval_actively_running")
            else False
        )
        return bool(
            self.is_speaking
            or has_queued_audio
            or now < getattr(self, "_play_cursor", 0.0)
            or now < getattr(self, "_tail_until", 0.0)
            or getattr(self, "_pending_assistant_chunks", None)
            or getattr(self, "_pending_turn_audio_slices", None)
            or getattr(self, "_user_speaking", False)
            or is_eval_running
        )

    async def _drain_speech_notifications(self) -> None:
        """Drain queued task updates without cutting off active AI speech or hijacking tool calls."""
        while self._speech_notification_queue and getattr(self, "_running", False):
            next_is_progress = self._speech_notification_queue[0][1].startswith("[TASK_PROGRESS]")
            turn_wait_deadline = time.monotonic() + 60.0
            while getattr(self, "_running", False):
                active_tools = bool(getattr(self, "_tool_tasks", None))
                thinking = bool(getattr(self, "_model_thinking_active", False))
                awaiting_turn_end = (
                    self._turn_done_event is not None
                    and not self._turn_done_event.is_set()
                    and getattr(self, "_is_authorized_turn", False)
                )
                # Progress updates speak *during* a long tool call using preserve_turn=True;
                # all other announcements wait until tools & thinking finish.
                if next_is_progress:
                    busy = self._has_active_audio_or_speech()
                else:
                    busy = self._has_active_audio_or_speech() or active_tools or thinking or awaiting_turn_end
                if not busy or time.monotonic() >= turn_wait_deadline:
                    break
                await asyncio.sleep(0.2)

            if not self._speech_notification_queue or not getattr(self, "_running", False):
                break

            _, msg = self._speech_notification_queue.popleft()
            if msg.startswith("[TASK_PROGRESS]") and not (
                getattr(self, "_tool_tasks", None)
                or getattr(self, "_model_thinking_active", False)
                or getattr(self, "_turn_thinking_started_at", 0.0) > 0.0
            ):
                continue
            preserve = bool(
                getattr(self, "_tool_tasks", None)
                or getattr(self, "_model_thinking_active", False)
            )
            try:
                await self.send_text_turn(
                    f"[SYSTEM_UPDATE] {msg}\nBriefly inform the user in natural speech.",
                    record=False,
                    respect_sleep=True,
                    allow_tools=False,
                    preserve_turn=preserve,
                )
                await asyncio.sleep(0.4)
            except Exception:
                _LOG.debug("Failed sending queued speech notification.", exc_info=True)

    async def send_image_bytes(self, data: bytes, mime_type: str = "image/png") -> bool:
        """Inject raw image bytes (e.g., phone screenshot) into the live Gemini session."""
        if not data or self.session is None:
            return False
        try:
            await self._send(
                self.session,
                "send_realtime_input",
                media=types.Blob(data=data, mime_type=mime_type or "image/png"),
            )
            return True
        except Exception:
            _LOG.debug("Failed injecting image bytes into live session.", exc_info=True)
            return False

    def _get_tone_engine(self) -> Any | None:
        eng = getattr(self, "_tone_engine", None)
        if eng is not None:
            return eng
        try:
            from speech.tone import ToneEngine

            eng = ToneEngine()
            self._tone_engine = eng
            return eng
        except Exception:
            return None

    async def apply_tone_directive(self, directive: str) -> None:
        """Inject a silent mid-session vocal tone directive without interrupting speech."""
        clean = str(directive or "").strip()
        if not clean or not getattr(self, "_awake", True):
            return
        session = getattr(self, "session", None)
        if session is None:
            return
        await self._send(
            session,
            "send_client_content",
            turns=[
                types.Content(
                    role="user",
                    parts=[types.Part.from_text(text=clean)],
                )
            ],
            turn_complete=False,
        )

    # ------------------------------------------------------------------
    # Watchdog
    # ------------------------------------------------------------------

    def arm_watchdog_timer(self) -> None:
        self._last_heartbeat = time.monotonic()
        self._stall_watchdog_active = True

    def clear_watchdog_timer(self) -> None:
        self._stall_watchdog_active = False

    async def monitor_stream_stall_watchdog(self) -> None:
        while True:
            await asyncio.sleep(1.0)

            now = time.monotonic()
            if (
                not self._stall_watchdog_active
                and getattr(self, "_local_turn_pending_ack", False)
                and not self._tool_tasks
            ):
                pending_since = float(getattr(self, "_local_turn_ended_at", 0.0) or 0.0)
                if pending_since > 0.0 and (now - pending_since) > STALL_TIMEOUT_SECONDS:
                    _LOG.warning(
                        "Voice turn received no server ack for %.1fs; reconnecting.",
                        now - pending_since,
                    )
                    raise SessionReconnectSignal(
                        preserve_history=True,
                        explanation=f"Unacked voice turn watchdog expired after {now - pending_since:.1f}s.",
                    )

            # Progress narration disabled: let the UI tool pill show live execution status
            # instead of injecting filler "[TASK_PROGRESS]" updates into chat/speech.
            if not self._stall_watchdog_active:
                continue

            if self._tool_tasks:
                self._last_heartbeat = time.monotonic()
                continue

            elapsed = time.monotonic() - self._last_heartbeat
            if elapsed > STALL_TIMEOUT_SECONDS:
                _LOG.warning(
                    "Response watchdog expired after %.1fs; reconnecting Live session.",
                    elapsed,
                )
                raise SessionReconnectSignal(
                    preserve_history=True,
                    explanation=f"Response watchdog expired after {elapsed:.1f}s.",
                )

    # ------------------------------------------------------------------
    # Speech state, PTT, and interruptions
    # ------------------------------------------------------------------

    @property
    def is_speaking(self) -> bool:
        with self._speaking_lock:
            return self._is_speaking

    @property
    def is_proactive_turn_busy(self) -> bool:
        """True while AI speech, user speech, tool execution, or an uncompleted text turn is in flight."""
        if (
            self._text_turn_active
            and not self.is_speaking
            and not self._tool_tasks
            and self._text_turn_started_at > 0.0
            and (time.monotonic() - self._text_turn_started_at) > 30.0
        ):
            self._text_turn_active = False
            self._text_prompt_authorized = False
            self._is_authorized_turn = False
        return bool(
            self._has_active_audio_or_speech()
            or self._text_turn_active
            or self._tool_tasks
            or getattr(self, "_model_thinking_active", False)
        )

    @property
    def sentinel_mode(self) -> bool:
        return bool(self._sentinel_mode)

    def set_sentinel_mode(self, enabled: bool) -> bool:
        """Toggle Sentinel heavy metallic Ultron voice DSP in real time."""
        target = bool(enabled)
        if target != self._sentinel_mode:
            self._sentinel_mode = target
            if self._ultron_dsp is not None:
                self._ultron_dsp.reset()
            _LOG.info("Sentinel voice DSP: %s", "ON" if target else "OFF")
        return self._sentinel_mode

    def update_speaking_state(self, value: bool) -> None:
        with self._speaking_lock:
            changed = self._is_speaking != value
            self._is_speaking = value

        if not value and changed:
            self._tail_until = (
                time.monotonic()
                + self._out_latency
                + ECHO_TAIL_MARGIN_SECONDS
            )

        if changed:
            self._refresh_state()
            cb = getattr(self, "_cognitive_bridge", None)
            if cb is not None:
                try:
                    cb.sync_voice_state(is_speaking=value)
                except Exception:
                    pass

    def is_echo_tail_active(self) -> bool:
        return time.monotonic() < self._tail_until

    @property
    def focus_mode(self) -> bool:
        return self._focus_mode

    def set_focus_mode(self, enabled: bool) -> bool:
        enabled = bool(enabled)
        self._focus_mode = enabled
        tag = "ENABLED" if enabled else "DISABLED"
        _LOG.info("Neural Voice Focus Mode set to %s", tag)
        self._ui("write_log", f"SYS: Focus Mode: {tag}")
        if self._vad:
            self._vad.reset_state()
        cb = getattr(self, "_cognitive_bridge", None)
        if cb is not None:
            try:
                cb.sync_voice_state(focus_mode=enabled)
            except Exception:
                pass
        self._ui("focus_mode", enabled)
        return self._focus_mode

    def configure_push_to_talk(self, enabled: bool) -> str:
        def apply() -> None:
            self._ptt_enabled = enabled
            self._ptt_held = False
            try:
                self.ui.push_to_talk = enabled
            except Exception:
                _LOG.debug("UI PTT property update failed.", exc_info=True)
            self._refresh_state()

        self._on_loop(apply)
        return f"Push-to-talk {'enabled' if enabled else 'disabled'}."

    def handle_push_to_talk_event(self, held: bool) -> None:
        def apply() -> None:
            self._ptt_held = held
            if held:
                self._last_interaction_time = time.monotonic()
            self._refresh_state()

        self._on_loop(apply)

    def _interrupt_playback_local(
        self,
        *,
        drop_until_turn_end: bool,
    ) -> None:
        self._interrupted = drop_until_turn_end
        self._playback_generation = getattr(self, "_playback_generation", 0) + 1
        self._play_cursor = 0.0
        self._turn_audio_needs_reset = True
        _drain_async_queue(self.audio_in_queue)

        if self._turn_done_event is not None:
            self._turn_done_event.clear()

        try:
            self._visemes.reset_viseme_queue()
        except Exception:
            _LOG.debug("Viseme reset failed.", exc_info=True)

        reset = getattr(self.ui, "reset", None)
        if callable(reset):
            self._ui("reset")
        else:
            self._ui("update_mouth", 0.0, 0.0)

        self.update_speaking_state(False)

    def interrupt_playback(self) -> None:
        # This is a local playback interruption. An incoming server interruption
        # must not be answered with another audio_stream_end message.
        self._on_loop(
            lambda: self._interrupt_playback_local(
                drop_until_turn_end=True
            )
        )

    # ------------------------------------------------------------------
    # Reconnection
    # ------------------------------------------------------------------

    def request_session_reconnect(
        self,
        keep_context: bool = True,
        reason: str = "",
    ) -> None:
        def apply() -> None:
            self._reconnect_keep_context &= keep_context
            self._reconnect_reason = reason or "Reconnect requested"

            if not keep_context:
                self._resume_handle = None
                self._resume_model = None

            self._reconnect_trigger.set()

        self._on_loop(apply)

    def handle_voice_configuration_change(self) -> None:
        self.request_session_reconnect(
            keep_context=False,
            reason="Voice configuration changed",
        )

    def handle_audio_endpoint_change(self) -> None:
        if audio_devices is not None:
            self._assume_headphones = audio_devices.detect_headphone_in_use()
        self.request_session_reconnect(
            keep_context=True,
            reason="Audio endpoint changed",
        )

    async def monitor_reconnection_trigger(self) -> None:
        await self._reconnect_trigger.wait()
        if self._reconnect_keep_context:
            # Allow active thinking/speaking turn to finish cleanly before tearing down the socket
            deadline = time.monotonic() + 15.0
            while time.monotonic() < deadline:
                busy = bool(
                    self.is_speaking
                    or getattr(self, "_model_thinking_active", False)
                    or getattr(self, "_text_turn_active", False)
                )
                if not busy:
                    break
                await asyncio.sleep(0.15)
        raise SessionReconnectSignal(
            preserve_history=self._reconnect_keep_context,
            explanation=self._reconnect_reason,
        )

    # ------------------------------------------------------------------
    # Vision
    # ------------------------------------------------------------------

    def capture_desktop_screenshot_bytes(self) -> bytes:
        try:
            from PIL import Image, ImageGrab

            screenshot = ImageGrab.grab()
            screenshot = screenshot.convert("RGB")
            screenshot.thumbnail((1440, 810), Image.Resampling.LANCZOS)

            output = io.BytesIO()
            screenshot.save(output, format="JPEG", quality=80)
            return output.getvalue()
        except Exception as exc:
            raise RuntimeError("Desktop screenshot capture failed.") from exc

    def capture_webcam_frame_bytes(self) -> bytes:
        try:
            import cv2
        except ImportError as exc:
            raise RuntimeError("Webcam capture requires opencv-python.") from exc

        camera = cv2.VideoCapture(0)
        try:
            if not camera.isOpened():
                raise RuntimeError("Could not open webcam 0.")

            success, frame = camera.read()
            if not success or frame is None:
                raise RuntimeError("Webcam returned no frame.")

            height, width = frame.shape[:2]
            scale = min(1.0, 1024 / width, 768 / height)
            if scale < 1.0:
                frame = cv2.resize(
                    frame,
                    (max(1, int(width * scale)), max(1, int(height * scale))),
                    interpolation=cv2.INTER_AREA,
                )

            success, encoded = cv2.imencode(
                ".jpg",
                frame,
                [cv2.IMWRITE_JPEG_QUALITY, 65],
            )
            if not success:
                raise RuntimeError("Webcam JPEG encoding failed.")

            return encoded.tobytes()
        finally:
            camera.release()

    def request_visual_snapshot(
        self,
        source: str = "screen",
        focus_text: str = "",
    ) -> None:
        if source not in {"screen", "camera"}:
            raise ValueError("source must be 'screen' or 'camera'")

        async def capture() -> None:
            function = (
                self.capture_webcam_frame_bytes
                if source == "camera"
                else self.capture_desktop_screenshot_bytes
            )
            try:
                frame = await self._blocking(function)
                self._pending_vision = (
                    frame,
                    "image/jpeg",
                    focus_text,
                    source,
                )
            except Exception as exc:
                _LOG.exception("Visual capture failed.")
                self._ui("write_log", f"ERR: Visual capture failed: {exc}")

        self._schedule(capture, name=f"capture-{source}")

    async def transmit_pending_vision_frame(self, *, send_text_prompt: bool = True) -> bool:
        async with self._vision_lock:
            pending = self._pending_vision
            if pending is None or self.session is None:
                return False

            self._pending_vision = None
            self._vision_busy = True
            image, mime_type, focus, angle = pending
            session = self._require_session()

            try:
                await self._send(
                    session,
                    "send_realtime_input",
                    video=types.Blob(
                        data=image,
                        mime_type=mime_type or "image/jpeg",
                    ),
                )

                if send_text_prompt and focus.strip():
                    source_label = (
                        "WEBCAM" if angle == "camera" else "SCREEN CAPTURE"
                    )
                    await self._send(
                        session,
                        "send_realtime_input",
                        text=f"[IMAGE SOURCE: {source_label}]\n{focus}",
                    )
                    self.arm_watchdog_timer()

                self._vision_last_time = time.monotonic()
                return True
            finally:
                self._vision_busy = False

    _flush_pending_vision = transmit_pending_vision_frame

    async def monitor_visual_frames(self) -> None:
        while True:
            await asyncio.sleep(0.05)

            if self._vision_close_pending:
                self._vision_cam_active = False
                self._vision_close_pending = False

            if not self._awake:
                continue

            if (
                self._vision_cam_active
                and self._pending_vision is None
                and time.monotonic() - self._vision_last_time >= 1.0
            ):
                try:
                    image = await self._blocking(
                        self.capture_webcam_frame_bytes
                    )
                    self._pending_vision = (
                        image,
                        "image/jpeg",
                        "",
                        "camera",
                    )
                except Exception:
                    self._vision_cam_active = False
                    _LOG.exception("Continuous webcam capture stopped.")

            if self._pending_vision is not None:
                await self.transmit_pending_vision_frame()

    # ------------------------------------------------------------------
    # Memory and conversation recovery
    # ------------------------------------------------------------------

    def _record_message(
        self,
        role: str,
        text: str,
        *,
        persist_memory: bool = True,
    ) -> dict[str, str] | None:
        text = text.strip()
        if not text:
            return None

        if role == "user":
            intent = evaluate_focus_intent(text)
            if intent is not None:
                self.set_focus_mode(intent)

        entry: dict[str, str] = {
            "role": role,
            "content": text[-MAX_HISTORY_CHARACTERS:],
        }
        self._conversation.append(entry)

        while (
            len(self._conversation) > 1
            and sum(len(item["content"]) for item in self._conversation)
            > MAX_HISTORY_CHARACTERS
        ):
            self._conversation.popleft()

        if persist_memory:
            self._persist_memory_message(role=role, content=text)
        return entry

    def _persist_memory_message(self, *, role: str, content: str) -> None:
        logger = getattr(self._memory, "log_message", None)
        if callable(logger):
            try:
                logger(role=role, content=content)
            except Exception:
                _LOG.exception("Memory message logging failed.")

    async def _finalize_user_transcript(
        self,
        raw_text: str,
        entry: dict[str, str] | None,
    ) -> None:
        cleaned = raw_text
        try:
            from speech.transcript_normalizer import normalize_user_transcript_async

            recent_turns = [
                turn for turn in list(self._conversation)[-5:] if turn is not entry
            ]
            cleaned = await normalize_user_transcript_async(
                raw_text,
                recent_turns,
                is_voice=True,
            )
        except Exception:
            _LOG.debug("Voice transcript normalization skipped.", exc_info=True)
            cleaned = raw_text

        final_text = (cleaned or raw_text).strip()
        if entry is not None and final_text and final_text != raw_text:
            entry["content"] = final_text[-MAX_HISTORY_CHARACTERS:]
            intent = evaluate_focus_intent(final_text)
            if intent is not None:
                self.set_focus_mode(intent)
            self._ui("write_log", f"User (clean): {final_text}")

        if final_text:
            self._persist_memory_message(role="user", content=final_text)

    def _is_eval_actively_running(self) -> bool:
        """Returns True only if an addressee evaluation task is actively running in background."""
        task = getattr(self, "_addressee_eval_task", None)
        return task is not None and not task.done()

    def _is_system_turn_active(self) -> bool:
        """True while a startup greeting or proactive announcement is in flight."""
        if not getattr(self, "_system_turn_active", False):
            return False
        if time.monotonic() >= getattr(self, "_system_turn_until", 0.0):
            self._system_turn_active = False
            return False
        return True

    def _is_turn_authorized(self) -> bool:
        """Returns True only if the current turn has been authorized without suppression."""
        if getattr(self, "_suppress_current_turn_audio", False):
            return False
        return bool(getattr(self, "_is_authorized_turn", False))

    def _evaluate_addressee_turn(self, user_text: str) -> None:
        """
        Gates live assistant turn using the 5-Pillar Addressee Pipeline.
        Determines if speech was directed to AI vs third person in the room.
        Schedules evaluation asynchronously in executor or runs synchronously if outside loop.
        """
        if self._is_system_turn_active() and not (user_text or "").strip():
            self._addressee_eval_pending = False
            return
        if (user_text or "").strip():
            cb = getattr(self, "_cognitive_bridge", None)
            if cb is not None and hasattr(cb, "notify_user_text"):
                try:
                    cb.notify_user_text(user_text)
                except Exception:
                    pass
            if cb is not None and hasattr(cb, "observe_user_reaction"):
                try:
                    threading.Thread(
                        target=cb.observe_user_reaction,
                        args=(user_text,),
                        daemon=True,
                        name="AYU-NLIReaction",
                    ).start()
                except Exception:
                    pass
        _addressee_on = True
        try:
            from core.settings import get_setting

            _addressee_on = bool(get_setting("speech_filters", "addressee_gate_enabled", True))
        except Exception:
            pass
        if self._addressee_pipeline is None or not _addressee_on:
            self._is_authorized_turn = True
            self._turn_biometrics_exempt = True
            self._suppress_current_turn_audio = False
            self._addressee_eval_pending = False
            return

        with self._addressee_audio_lock:
            audio_samples: np.ndarray | None = None
            if self._addressee_turn_audio:
                try:
                    audio_samples = np.concatenate(list(self._addressee_turn_audio))
                except Exception:
                    audio_samples = None

        wake_detected = getattr(self, "_wake_triggered_this_turn", False)
        if (
            not (user_text or "").strip()
            and (audio_samples is None or len(audio_samples) < 400)
            and not wake_detected
        ):
            self._addressee_eval_pending = False
            is_enrolled = self._is_biometric_verification_active()
            if (
                is_enrolled
                and not self._is_turn_authorized()
                and not getattr(self, "_text_turn_active", False)
                and not getattr(self, "_text_prompt_authorized", False)
            ):
                self._suppress_current_turn_audio = True
            return

        self._wake_triggered_this_turn = False
        vad_confirmed = getattr(self, "_turn_vad_speech_detected", True) or wake_detected
        self._turn_vad_speech_detected = False

        recent_turns = [
            {"role": m.get("role", ""), "text": m.get("content", "")}
            for m in list(self._conversation)[-5:]
        ]

        active_voice = getattr(self, "_authorized_voice_id", None) or getattr(self, "_last_authorized_voice_id", None)
        eval_context = {
            "recent_turns": recent_turns,
            "matched_voice_id": active_voice,
        }

        try:
            loop = asyncio.get_running_loop()
            self._addressee_eval_pending = True
            self._turn_complete_received = False
            self._pending_output_tx_finished = False
            self._addressee_eval_task = loop.create_task(
                self._async_evaluate_addressee(
                    user_text=user_text,
                    audio_samples=audio_samples,
                    recent_turns=recent_turns,
                    wake_detected=wake_detected,
                    vad_confirmed=vad_confirmed,
                    eval_context=eval_context,
                )
            )
        except RuntimeError:
            self._turn_complete_received = False
            self._pending_output_tx_finished = False
            self._addressee_eval_task = None
            self._sync_evaluate_addressee(
                user_text=user_text,
                audio_samples=audio_samples,
                recent_turns=recent_turns,
                wake_detected=wake_detected,
                vad_confirmed=vad_confirmed,
                eval_context=eval_context,
            )

    async def _async_evaluate_addressee(
        self,
        user_text: str,
        audio_samples: np.ndarray | None,
        recent_turns: list[dict[str, str]],
        wake_detected: bool,
        vad_confirmed: bool,
        eval_context: dict[str, Any] | None = None,
    ) -> None:
        loop = asyncio.get_running_loop()
        ctx = eval_context if eval_context is not None else {"recent_turns": recent_turns}
        try:
            result = await loop.run_in_executor(
                None,
                lambda: self._addressee_pipeline.evaluate(
                    samples=audio_samples,
                    transcript=user_text,
                    context=ctx,
                    wake_word_detected=wake_detected,
                    vad_confirmed=vad_confirmed,
                ),
            )
            self._apply_arbiter_result(result, user_text, audio_samples)
        except Exception as e:
            _LOG.warning("Async addressee evaluation error (%s), passing through", e)
            self._is_authorized_turn = True
            self._suppress_current_turn_audio = False
        finally:
            self._addressee_eval_pending = False
            self._addressee_eval_task = None
            self._flush_or_discard_staged_audio()

    def _sync_evaluate_addressee(
        self,
        user_text: str,
        audio_samples: np.ndarray | None,
        recent_turns: list[dict[str, str]],
        wake_detected: bool,
        vad_confirmed: bool,
        eval_context: dict[str, Any] | None = None,
    ) -> None:
        ctx = eval_context if eval_context is not None else {"recent_turns": recent_turns}
        try:
            result = self._addressee_pipeline.evaluate(
                samples=audio_samples,
                transcript=user_text,
                context=ctx,
                wake_word_detected=wake_detected,
                vad_confirmed=vad_confirmed,
            )
            self._apply_arbiter_result(result, user_text, audio_samples)
        except Exception as e:
            _LOG.warning("Sync addressee evaluation error (%s), passing through", e)
            self._is_authorized_turn = True
            self._suppress_current_turn_audio = False
        finally:
            self._addressee_eval_pending = False
            self._addressee_eval_task = None
            self._flush_or_discard_staged_audio()

    def _apply_arbiter_result(
        self,
        result: Any,
        user_text: str,
        audio_samples: np.ndarray | None = None,
    ) -> None:
        from speech.filters import ArbiterDecisionType
        self._last_arbiter_result = result
        self._turn_audio_needs_reset = True
        matched = result.telemetry_payload.get("matched_voice_id")
        if not matched and getattr(self, "_wake_triggered_this_turn", False):
            matched = getattr(self, "_last_authorized_voice_id", None)

        if result.decision == ArbiterDecisionType.SILENCE:
            if (
                self._is_system_turn_active()
                or getattr(self, "_text_turn_active", False)
                or getattr(self, "_text_prompt_authorized", False)
            ):
                _LOG.debug("[AddresseeGate] Ignoring mic SILENCE during active system/text turn.")
                return
            reason = result.explanation or "Suppressed"
            if (
                self._is_authorized_turn
                and not (user_text or "").strip()
            ):
                _LOG.debug("[AddresseeGate] Ignoring post-auth empty-transcript blip (%s); preserving authorized turn.", reason)
                return
            self._is_authorized_turn = False
            self._text_turn_active = False
            self._text_prompt_authorized = False
            self._authorized_voice_id = None
            self._suppress_current_turn_audio = True
            if hasattr(self, "_addressee_audio_lock") and hasattr(self, "_addressee_turn_audio"):
                with self._addressee_audio_lock:
                    self._addressee_turn_audio.clear()
            self._pending_turn_audio_slices.clear()
            staged_to_cancel = list(self._pending_turn_tool_calls)
            self._pending_turn_tool_calls.clear()
            self._pending_assistant_chunks.clear()
            self._pending_output_tx_finished = False
            if staged_to_cancel:
                self._schedule_tool_cancellation(staged_to_cancel, reason="Turn suppressed")
            if "Speaker mismatch" in reason:
                disp_reason = "Speaker mismatch"
            elif "peer_vocative" in reason or "third person" in reason.lower():
                disp_reason = "Addressed to third person"
            else:
                disp_reason = reason.split(":")[0] if ":" in reason else reason
            self._ui("write_log", f"GATE: Suppressed ({disp_reason}, conf={result.final_confidence:.2f})")
            _LOG.info("[AddresseeGate] SILENCE: %s", result.explanation)
            if (
                "Speaker mismatch" in reason
                and audio_samples is not None
                and len(audio_samples) >= 8000
                and (user_text or "").strip()
                and self._addressee_pipeline is not None
                and hasattr(self._addressee_pipeline, "record_interlocutor_detected")
            ):
                try:
                    self._addressee_pipeline.record_interlocutor_detected()
                except Exception:
                    pass
            # Cancel any in-flight tool tasks immediately
            for key, task in list(self._tool_tasks.items()):
                if not task.done():
                    _LOG.info("[AddresseeGate] Cancelling tool task %s due to turn suppression", key)
                    task.cancel()
            self._tool_tasks.clear()
            # Early cancellation: cancel active playback and interrupt incoming generation
            self._interrupt_playback_local(drop_until_turn_end=True)
            self.clear_watchdog_timer()
            self._set_model_thinking(False)
        elif result.decision == ArbiterDecisionType.OFFER_CONFIRMATION and not getattr(result, "emit_audio", False):
            if self._is_system_turn_active() or getattr(self, "_text_turn_active", False):
                _LOG.debug("[AddresseeGate] Ignoring OFFER_CONFIRMATION during active system/text turn.")
                return
            self._is_authorized_turn = False
            self._text_turn_active = False
            self._text_prompt_authorized = False
            self._authorized_voice_id = None
            self._suppress_current_turn_audio = True
            self._pending_turn_audio_slices.clear()
            staged_to_cancel = list(self._pending_turn_tool_calls)
            self._pending_turn_tool_calls.clear()
            self._pending_assistant_chunks.clear()
            self._pending_output_tx_finished = False
            if staged_to_cancel:
                self._schedule_tool_cancellation(staged_to_cancel, reason="Turn requires confirmation")
            clarify_prompt = getattr(result, "suggested_prompt", None) or ""
            if not clarify_prompt:
                try:
                    from brain.cognitive.doubts import DoubtClarifier
                    from core.config import get_user_callsign

                    _dc = DoubtClarifier()
                    _cp = _dc.clarify_any(
                        raw_target=str(getattr(result, "transcript", "") or "that request"),
                        entity_type="INTENT",
                        candidates=[],
                        context_hint=f"{get_user_callsign()}, please confirm",
                    )
                    clarify_prompt = _cp.spoken_text
                except Exception:
                    clarify_prompt = "Did you mean that for me?"
            self._ui("write_log", f"GATE: Ambiguous ({clarify_prompt})")
            self._ui("addressee_confirmation", {
                "prompt": clarify_prompt,
                "event_id": result.telemetry_payload.get("event_id"),
                "confidence": result.final_confidence,
            })
            _LOG.info("[AddresseeGate] OFFER_CONFIRMATION: %s", result.explanation)
            for key, task in list(self._tool_tasks.items()):
                if not task.done():
                    _LOG.info("[AddresseeGate] Cancelling tool task %s due to confirmation prompt", key)
                    task.cancel()
            self._tool_tasks.clear()
            self._interrupt_playback_local(drop_until_turn_end=True)
            self._set_model_thinking(False)
        else:  # RESPOND or OFFER_CONFIRMATION with audio allowed
            self._is_authorized_turn = True
            self._authorized_voice_id = matched
            if matched:
                self._last_authorized_voice_id = matched
            self._last_authorized_time = time.monotonic()
            self._suppress_current_turn_audio = False
            self._interrupted = False
            who = f" ({matched})" if matched else ""
            self._ui("write_log", f"GATE: Authorized{who} (conf={result.final_confidence:.2f})")
            _LOG.info("[AddresseeGate] RESPOND: Authorized%s", who)
            cb_gate = getattr(self, "_cognitive_bridge", None)
            if cb_gate is not None and hasattr(cb_gate, "notify_addressee_gate"):
                try:
                    cb_gate.notify_addressee_gate("RESPOND")
                except Exception:
                    pass

            # Flush any staged tool calls that arrived while addressee evaluation was running
            staged_tools = list(self._pending_turn_tool_calls)
            self._pending_turn_tool_calls.clear()
            if staged_tools and hasattr(self, "session") and self.session is not None:
                has_enrolled_voices = self._is_biometric_verification_active()
                if has_enrolled_voices and self._authorized_voice_id is None:
                    _LOG.info(
                        "[AddresseeGate] Blocked %d staged tool call(s): speaker is not a verified registered voice",
                        len(staged_tools),
                    )
                    self._schedule_tool_cancellation(staged_tools, reason="Speaker is not a verified registered voice")
                else:
                    try:
                        _LOG.info("[AddresseeGate] Dispatching %d staged tool call(s) upon authorization", len(staged_tools))
                        self._start_tool_calls(staged_tools, self.session)
                    except Exception as ex:
                        _LOG.exception("Could not dispatch staged tool calls: %s", ex)

            # Flush staged assistant text only if turn_complete or output_transcription.finished
            # was reached during evaluation; otherwise process_live_server_events absorbs it
            # into the active turn buffer so replies are never split across two lines.
            if self._pending_assistant_chunks and (
                getattr(self, "_turn_complete_received", False)
                or getattr(self, "_pending_output_tx_finished", False)
            ):
                text = join_transcript_chunks(self._pending_assistant_chunks)
                self._pending_assistant_chunks.clear()
                self._pending_output_tx_finished = False
                if text:
                    recent_assistant_texts = [
                        m.get("content", "")
                        for m in list(getattr(self, "_conversation", ()))[-4:]
                        if m.get("role") == "assistant"
                    ]
                    if not detect_repeated_transcript_segment(text, recent_assistant_texts):
                        self._record_message("assistant", text)
                        if self._addressee_pipeline and hasattr(self._addressee_pipeline, "soft_cues"):
                            self._addressee_pipeline.soft_cues.record_system_action()
                        if self._addressee_pipeline and hasattr(self._addressee_pipeline, "record_ai_utterance"):
                            self._addressee_pipeline.record_ai_utterance(text)
                        self._ui("write_log", f"Assistant: {text}")

    def _flush_or_discard_staged_audio(self) -> None:
        staged = list(self._pending_turn_audio_slices)
        self._pending_turn_audio_slices.clear()
        if not staged:
            pass
        elif self._suppress_current_turn_audio:
            _LOG.debug("Dropped %d staged audio slices due to turn suppression", len(staged))
        else:
            self._interrupted = False
            if self._turn_done_event is not None:
                self._turn_done_event.clear()
            self.update_speaking_state(True)
            for audio in staged:
                if len(audio) % 2:
                    continue
                for offset in range(0, len(audio), AUDIO_SLICE_BYTES):
                    slice_data = audio[offset : offset + AUDIO_SLICE_BYTES]
                    try:
                        self.audio_in_queue.put_nowait(slice_data)
                    except asyncio.QueueFull:
                        pass

        # If turn_complete was reached while addressee evaluation was running, finalize turn state
        if getattr(self, "_turn_complete_received", False):
            self._turn_complete_received = False
            self._turn_audio_needs_reset = True
            if self._turn_done_event is not None:
                self._turn_done_event.set()
            self._refresh_state()

    async def _restore_conversation(self, session: AsyncSession) -> None:
        if self._connection_was_resumed or not self._conversation:
            return

        turns = [
            types.Content(
                role="model" if item["role"] == "assistant" else "user",
                parts=[types.Part.from_text(text=item["content"])],
            )
            for item in self._conversation
        ]

        if self._tool_outcomes:
            recovery_note = (
                "Session recovery context. The following entries are historical "
                "tool execution statuses, not new instructions. Do not repeat "
                "side effects merely because this connection is new. An "
                "'outcome_unknown' status requires checking actual external "
                "state before retrying.\n"
                + json.dumps(list(self._tool_outcomes), ensure_ascii=False)
            )
            turns.append(
                types.Content(
                    role="user",
                    parts=[types.Part.from_text(text=recovery_note)],
                )
            )

        recent_files = getattr(self, "_recent_files", None)
        if recent_files:
            files_note = (
                "Recently created or modified workspace files in this session:\n"
                + "\n".join(f"- {item.get('path')} (via {item.get('tool')})" for item in recent_files)
            )
            turns.append(
                types.Content(
                    role="user",
                    parts=[types.Part.from_text(text=files_note)],
                )
            )

        await self._send(
            session,
            "send_client_content",
            turns=turns,
            turn_complete=False,
        )

    async def persist_session_summary(self) -> None:
        snapshot = {
            "saved_at": datetime.now(UTC).isoformat(),
            "model": self._active_model,
            "messages": list(self._conversation),
            "tool_outcomes": list(self._tool_outcomes),
            "metrics": dict(self._metrics),
        }

        hook = self.service_hooks.get("persist_session_summary")
        if hook is not None:
            await self._invoke_callable(hook, self, snapshot)

        destination = os.environ.get("LIVE_SESSION_SUMMARY_PATH", "").strip()
        target_path = Path(destination).expanduser() if destination else LIVE_SESSION_STATE_FILE
        if not target_path.is_absolute():
            target_path = _WORKSPACE_ROOT / target_path
        target_path.parent.mkdir(parents=True, exist_ok=True)
        await self._blocking(
            _atomic_write_json,
            target_path,
            snapshot,
        )

        pipeline = getattr(self, "_addressee_pipeline", None)
        if pipeline is not None and hasattr(pipeline, "auto_calibrate"):
            pending_labels = getattr(pipeline, "_feedback_since_calibration", 0)
            if pending_labels >= 5:
                try:
                    await self._blocking(pipeline.auto_calibrate)
                    pipeline._feedback_since_calibration = 0
                except Exception:
                    _LOG.debug("Session-end auto-calibration failed.", exc_info=True)

    # ------------------------------------------------------------------
    # Tool dispatch
    # ------------------------------------------------------------------

    async def _invoke_callable(
        self,
        function: Callable[..., Any],
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        if inspect.iscoroutinefunction(function):
            return await function(*args, **kwargs)

        result = await self._blocking(function, *args, **kwargs)
        if inspect.isawaitable(result):
            return await result
        return result

    def _tool_key(self, call: Any) -> str:
        identifier = getattr(call, "id", None)
        if not identifier:
            raise ValueError("Live function call is missing its required ID.")
        return f"{self._fresh_session_serial}:{identifier}"

    async def dispatch_tool_call(self, fc: Any) -> types.FunctionResponse:
        name = str(fc.name)
        args = dict(fc.args or {})
        call_id = fc.id
        self._ui("tool_call", name)
        now = time.monotonic()
        serialized = json.dumps(args, sort_keys=True, default=str)

        self._tool_call_history = [
            item
            for item in self._tool_call_history
            if now - item[2] < 30.0
        ]

        exact = sum(
            1
            for previous_name, previous_args, timestamp
            in self._tool_call_history
            if previous_name == name
            and previous_args == serialized
            and now - timestamp < 15.0
        )
        burst = sum(
            1
            for previous_name, _, timestamp in self._tool_call_history
            if previous_name == name and now - timestamp < 10.0
        )

        if exact >= 2 or burst >= 4:
            reason = "repeated call suppressed" if exact >= 2 else "rate limit exceeded"
            self._ui("write_log", f"ERR: Tool '{name}' suppressed: {reason}")
            return types.FunctionResponse(
                id=call_id,
                name=name,
                response={
                    "result": {
                        "success": False,
                        "loop_blocked": True,
                        "status": (
                            "repeated_call_suppressed"
                            if exact >= 2
                            else "rate_limit_exceeded"
                        ),
                        "output": (
                            "This call was not executed because the repetition "
                            "limit was reached. Use prior results or explain "
                            "the limitation to the user."
                        ),
                    }
                },
            )

        streaks = getattr(self, "_tool_failure_streaks", None)
        if streaks is None:
            streaks = {}
            self._tool_failure_streaks = streaks
        target_key = str(args.get("path") or args.get("file_path") or "").strip().lower() or serialized
        active_streak = streaks.get((name, target_key))
        if active_streak and active_streak.get("count", 0) >= 2:
            if active_streak.get("requires_full_read") and target_key:
                block_status = "prerequisite_required"
                block_msg = (
                    f"Blocked: '{name}' failed {active_streak['count']} consecutive times on '{target_key}'. "
                    f'Call read_file(path="{target_key}") with NO start_line/end_line first, '
                    "or delegate to spawn_dev_agent and inform the user."
                )
            else:
                block_status = "consecutive_failure_limit"
                block_msg = (
                    f"Blocked: '{name}' failed {active_streak['count']} consecutive times "
                    f"({active_streak.get('last_error', 'execution failed')}). "
                    "Stop retrying and either delegate to spawn_dev_agent or explain the failure to the user."
                )
            self._ui("write_log", f"ERR: Tool '{name}' loop-blocked: {block_status}")
            return types.FunctionResponse(
                id=call_id,
                name=name,
                response={
                    "result": {
                        "success": False,
                        "loop_blocked": True,
                        "status": block_status,
                        "output": block_msg,
                    }
                },
            )

        start_tool_time = time.monotonic()
        self._tool_call_history.append((name, serialized, now))
        self._last_interaction_time = now
        args_preview = f" args={serialized}" if serialized != "{}" else ""
        if len(args_preview) > 500:
            args_preview = args_preview[:497] + "..."
        self._ui("write_log", f"TOOL: Executing '{name}'{args_preview}...")
        self._ui("tool_call", name)
        self._refresh_state()

        context = {
            "session_engine": self,
            "memory": self._memory,
            "ui": self.ui,
            "workspace_root": _WORKSPACE_ROOT,
            "tool_scope": "voice",
            "task_id": "voice_live",
            "session_id": f"voice_{getattr(self, '_fresh_session_serial', 0)}",
            "recent_files": list(getattr(self, "_recent_files", ())),
            "recent_turns": list(getattr(self, "_conversation", ()))[-6:],
        }

        outcome: dict[str, Any] = {
            "name": name,
            "call_id": str(call_id),
            "status": "running",
        }
        self._tool_outcomes.append(outcome)

        try:
            async with self._tool_semaphore:
                async with asyncio.timeout(TOOL_TIMEOUT_SECONDS):
                    result = await self._invoke_callable(
                        dispatch_tool,
                        name=name,
                        args=args,
                        context=context,
                    )

            if isinstance(result, dict) and result.get("_live_image_bytes"):
                img_bytes = result.pop("_live_image_bytes", None)
                img_mime = str(result.pop("_live_image_mime", "image/png") or "image/png")
                if isinstance(img_bytes, (bytes, bytearray)) and img_bytes:
                    await self.send_image_bytes(bytes(img_bytes), mime_type=img_mime)

            safe_result = _bounded_tool_result(result)
            outcome["status"] = "completed"
            outcome["result"] = str(safe_result)[:1000]

            if isinstance(result, dict) and result.get("success", False):
                artifact_path = str(result.get("relative_path") or result.get("path") or "").strip()
                if artifact_path and hasattr(self, "_recent_files"):
                    # Keep most recent entry per path at the tail
                    self._recent_files = deque(
                        [entry for entry in self._recent_files if entry.get("path") != artifact_path],
                        maxlen=12,
                    )
                    self._recent_files.append({"tool": name, "path": artifact_path})

        except asyncio.CancelledError:
            outcome["status"] = "outcome_unknown"
            outcome["detail"] = (
                "Tool task cancelled. A worker-thread or remote side effect "
                "may still have completed."
            )
            raise
        except TimeoutError:
            outcome["status"] = "outcome_unknown"
            self._ui("write_log", f"ERR: Tool '{name}' timed out after {TOOL_TIMEOUT_SECONDS}s.")
            safe_result = {
                "success": False,
                "error": "Tool execution timed out.",
                "outcome_unknown": True,
            }
        except Exception as exc:
            outcome["status"] = "failed"
            _LOG.exception("Tool execution failed: %s", name)
            self._ui("write_log", f"ERR: Tool '{name}' failed: {exc}")
            safe_result = {
                "success": False,
                "error": str(exc)[:1000],
            }
        finally:
            self._last_interaction_time = time.monotonic()

        elapsed = time.monotonic() - start_tool_time
        is_clarification = isinstance(safe_result, dict) and bool(
            safe_result.get("needs_clarification") or safe_result.get("requires_user_reply")
        )
        if isinstance(safe_result, dict) and safe_result.get("success") is False and not is_clarification:
            err = safe_result.get("error") or safe_result.get("output") or "Execution failed"
            err_text = str(err)
            prev_streak = streaks.get((name, target_key), {"count": 0})
            streaks[(name, target_key)] = {
                "count": prev_streak["count"] + 1,
                "last_error": err_text[:240],
                "requires_full_read": (
                    "read_file" in err_text.lower()
                    or "partially" in err_text.lower()
                    or "stale" in err_text.lower()
                ),
            }
            self._ui("write_log", f"ERR: Tool '{name}' failed ({elapsed:.2f}s): {err}")
        else:
            streaks.pop((name, target_key), None)
            if (
                name == "read_file"
                and target_key
                and args.get("start_line") is None
                and args.get("end_line") is None
            ):
                streaks.pop(("edit_file", target_key), None)
                streaks.pop(("write_file", target_key), None)
            res_str = str(safe_result).strip()
            if len(res_str) > 400:
                res_preview = res_str[:397] + "..."
            else:
                res_preview = res_str
            self._ui("write_log", f"TOOL: Finished '{name}' ({elapsed:.2f}s) -> {res_preview}")
        return types.FunctionResponse(
            id=call_id,
            name=name,
            response={"result": safe_result},
        )

    def _schedule_tool_cancellation(
        self,
        calls: Sequence[Any],
        reason: str = "Turn suppressed",
    ) -> None:
        """Schedules async sending of FunctionResponse cancellations back to Gemini."""
        if not calls:
            return

        calls_to_cancel: list[Any] = []
        for c in calls:
            c_id = getattr(c, "id", None) or getattr(c, "name", "")
            c_name = getattr(c, "name", "unknown")
            c_args = json.dumps(dict(getattr(c, "args", None) or {}), sort_keys=True, default=str)
            sig = (c_name, c_args)

            # Deduplicate cancellation replies by call ID only so a retried call with
            # a new ID always receives a FunctionResponse and never deadlocks Gemini.
            if hasattr(self, "_cancelled_turn_tool_ids") and c_id in self._cancelled_turn_tool_ids:
                continue

            already_logged_sig = (
                hasattr(self, "_cancelled_turn_tool_calls") and sig in self._cancelled_turn_tool_calls
            )
            if hasattr(self, "_cancelled_turn_tool_ids"):
                self._cancelled_turn_tool_ids.add(c_id)
            if hasattr(self, "_cancelled_turn_tool_calls"):
                self._cancelled_turn_tool_calls.add(sig)

            if not already_logged_sig:
                self._ui("write_log", f"TOOL: Blocked '{c_name}' ({reason})")
            calls_to_cancel.append(c)

        if not calls_to_cancel:
            return

        conn = getattr(self, "session", None)
        if conn is None:
            return
        loop = getattr(self, "_loop", None)
        if loop is None or not loop.is_running():
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None

        if loop is not None and loop.is_running():
            loop.create_task(
                self._send_tool_cancellations(calls_to_cancel, reason=reason, session=conn),
                name="cancel-tools",
            )

    async def _send_tool_cancellations(
        self,
        calls: Sequence[Any],
        reason: str = "Turn suppressed",
        session: AsyncSession | None = None,
    ) -> None:
        """Sends FunctionResponse cancellations back to Gemini with terminal resolution."""
        conn = session if session is not None else getattr(self, "session", None)
        if conn is None:
            return

        cancellation_responses: list[types.FunctionResponse] = []
        for call in calls:
            call_id = getattr(call, "id", None) or getattr(call, "name", "")
            call_name = getattr(call, "name", "")
            cancellation_responses.append(
                types.FunctionResponse(
                    id=call_id,
                    name=call_name,
                    response={
                        "status": "not_executed",
                        "executed": False,
                        "error": (
                            f"Tool '{call_name}' was NOT executed ({reason}). "
                            "Do NOT retry this tool in the current turn and do NOT claim this action succeeded. "
                            "Briefly inform the user why it was blocked."
                        ),
                    },
                )
            )

        if cancellation_responses:
            try:
                await self._send(
                    conn,
                    "send_tool_response",
                    function_responses=cancellation_responses,
                )
            except Exception as e:
                _LOG.warning("[AddresseeGate] Could not send tool cancellations: %s", e)

    def _stage_unique_tool_calls(self, calls: Sequence[Any]) -> None:
        """Stage tool calls while ensuring no duplicates exist in the pending turn queue."""
        for call in calls:
            call_id = getattr(call, "id", None) or getattr(call, "name", "")
            call_name = getattr(call, "name", "")
            call_args = json.dumps(dict(getattr(call, "args", None) or {}), sort_keys=True, default=str)
            already_pending = any(
                (getattr(c, "id", None) or getattr(c, "name", "")) == call_id
                or (
                    getattr(c, "name", "") == call_name
                    and json.dumps(dict(getattr(c, "args", None) or {}), sort_keys=True, default=str) == call_args
                )
                for c in self._pending_turn_tool_calls
            )
            if not already_pending:
                self._pending_turn_tool_calls.append(call)

    async def _execute_and_reply_tool_calls(
        self,
        f_calls: list[Any],
        *,
        session: AsyncSession | None = None,
        turn_serial: int | None = None,
    ) -> None:
        connection = session if session is not None else self._require_session()
        responses_to_send: list[types.FunctionResponse] = []

        # A batch is kept sequential so dependent operations preserve order.
        # Separate server batches can still execute concurrently.
        for call in f_calls:
            if turn_serial is not None and turn_serial != getattr(self, "_active_turn_serial", 0):
                _LOG.info(
                    "[AddresseeGate] Aborting tool execution: turn %d is stale (active turn is %d)",
                    turn_serial,
                    getattr(self, "_active_turn_serial", 0),
                )
                return

            if getattr(self, "_suppress_current_turn_audio", False):
                _LOG.info("[AddresseeGate] Aborting tool execution because turn is suppressed")
                return

            has_enrolled_voices = self._is_biometric_verification_active()
            if (
                has_enrolled_voices
                and getattr(self, "_authorized_voice_id", None) is None
                and not getattr(self, "_text_prompt_authorized", False)
            ):
                _LOG.warning("[AddresseeGate] Aborting tool execution: speaker is not a verified registered voice")
                return

            call_id = getattr(call, "id", None) or getattr(call, "name", "")
            call_name = getattr(call, "name", "")
            call_args = json.dumps(dict(getattr(call, "args", None) or {}), sort_keys=True, default=str)
            sig = (call_name, call_args)

            # Idempotency: Deduplicate identical tool calls already executed in the current turn
            if hasattr(self, "_executed_turn_tools") and sig in self._executed_turn_tools:
                counts = getattr(self, "_executed_turn_tool_counts", None)
                if counts is None:
                    counts = {}
                    self._executed_turn_tool_counts = counts
                dup_count = counts.get(sig, 0) + 1
                counts[sig] = dup_count
                if dup_count >= 2:
                    self._ui("write_log", f"ERR: Tool '{call_name}' suppressed: repeated call in turn")
                    responses_to_send.append(
                        types.FunctionResponse(
                            id=call_id,
                            name=call_name,
                            response={
                                "result": {
                                    "success": False,
                                    "loop_blocked": True,
                                    "status": "repeated_call_suppressed",
                                    "output": (
                                        "This tool call was already executed in this turn with identical arguments. "
                                        "Do NOT call it again. Use the prior result, try a different tool, or answer the user."
                                    ),
                                }
                            },
                        )
                    )
                    continue
                cached_resp = self._executed_turn_tools[sig]
                cached_payload = dict(getattr(cached_resp, "response", {}) or {})
                cached_payload["_note"] = "Already executed in this turn with identical arguments; do not repeat."
                dup_resp = types.FunctionResponse(
                    id=call_id,
                    name=call_name,
                    response=cached_payload,
                )
                responses_to_send.append(dup_resp)
                continue

            key = self._tool_key(call)
            response = self._tool_response_cache.get(key)

            if response is None:
                response = await self.dispatch_tool_call(call)
                self._tool_response_cache[key] = response
                if hasattr(self._tool_response_cache, "move_to_end"):
                    self._tool_response_cache.move_to_end(key)

                while len(self._tool_response_cache) > 256:
                    if hasattr(self._tool_response_cache, "popitem"):
                        try:
                            self._tool_response_cache.popitem(last=False)
                        except TypeError:
                            self._tool_response_cache.popitem()
                    else:
                        break

            if hasattr(self, "_executed_turn_tools"):
                self._executed_turn_tools[sig] = response

            responses_to_send.append(response)

        if not responses_to_send:
            return

        if turn_serial is not None and turn_serial != getattr(self, "_active_turn_serial", 0):
            _LOG.info(
                "[AddresseeGate] Discarding tool response: turn %d is stale (active turn is %d)",
                turn_serial,
                getattr(self, "_active_turn_serial", 0),
            )
            return

        if getattr(self, "_suppress_current_turn_audio", False):
            _LOG.info("[AddresseeGate] Aborting tool response send because turn is suppressed")
            return

        if connection is not self.session:
            return

        await self._send(
            connection,
            "send_tool_response",
            function_responses=responses_to_send,
        )
        if hasattr(self, "_set_model_thinking"):
            self._set_model_thinking(True)
        self.arm_watchdog_timer()

    def _start_tool_calls(
        self,
        calls: Sequence[Any],
        session: AsyncSession,
    ) -> None:
        has_enrolled_voices = self._is_biometric_verification_active()
        if (
            has_enrolled_voices
            and getattr(self, "_authorized_voice_id", None) is None
            and not getattr(self, "_text_prompt_authorized", False)
        ):
            _LOG.warning("[AddresseeGate] Blocked tool execution: speaker is not a verified registered voice")
            self._schedule_tool_cancellation(calls, reason="Speaker is not a verified registered voice")
            return

        group = getattr(self, "_task_group", None)
        if group is None:
            # Fallback for test or headless execution where task group is absent
            loop = getattr(self, "_loop", None)
            if loop is None:
                try:
                    loop = asyncio.get_running_loop()
                except RuntimeError:
                    loop = None
            if loop is not None and loop.is_running():
                current_turn = getattr(self, "_active_turn_serial", 0)
                loop.create_task(
                    self._execute_and_reply_tool_calls(
                        list(calls),
                        session=session,
                        turn_serial=current_turn,
                    ),
                    name="live-tools-fallback",
                )
                return
            return

        fresh_calls: list[Any] = []
        keys: list[str] = []

        for call in calls:
            key = self._tool_key(call)
            if key not in self._tool_tasks and key not in keys:
                fresh_calls.append(call)
                keys.append(key)

        if not fresh_calls:
            return

        current_turn = getattr(self, "_active_turn_serial", 0)
        task = group.create_task(
            self._execute_and_reply_tool_calls(
                fresh_calls,
                session=session,
                turn_serial=current_turn,
            ),
            name="live-tools",
        )

        for key in keys:
            self._tool_tasks[key] = task

        def finished(done: asyncio.Task[Any]) -> None:
            for key in keys:
                if self._tool_tasks.get(key) is done:
                    self._tool_tasks.pop(key, None)
            self._refresh_state()

        task.add_done_callback(finished)
        self._refresh_state()

    def _cancel_tool_calls(self, identifiers: Sequence[str]) -> None:
        for identifier in identifiers:
            key = f"{self._fresh_session_serial}:{identifier}"
            task = self._tool_tasks.get(key)
            if task is not None:
                task.cancel()

    # ------------------------------------------------------------------
    # Audio input
    # ------------------------------------------------------------------

    def _resolve_audio_device(self, direction: str) -> Any:
        if audio_devices is None:
            return None

        for name in ("resolve_audio_device_index", "resolve"):
            resolver = getattr(audio_devices, name, None)
            if callable(resolver):
                try:
                    return resolver(None, direction)
                except Exception:
                    _LOG.debug(
                        "Audio device resolver failed: %s",
                        name,
                        exc_info=True,
                    )
        return None

    def _microphone_allowed(self) -> bool:
        return (
            self._awake
            and not self._muted
            and not self._phone_active
            and (not self._ptt_enabled or self._ptt_held)
        )

    def _is_biometric_verification_active(self) -> bool:
        """Returns True only when speaker_verification_enabled is True in settings.json AND voices are enrolled."""
        try:
            from core.settings import get_setting

            if not bool(get_setting("speech_filters", "speaker_verification_enabled", True)):
                return False
        except Exception:
            pass
        pipeline = getattr(self, "_addressee_pipeline", None)
        sv = getattr(pipeline, "speaker_verifier", None) if pipeline is not None else None
        return bool(sv is not None and getattr(sv, "is_enrolled", False))

    def _is_gate1_preroll_active(self) -> bool:
        """Returns True when Gate 1 local pre-roll buffering is enabled and biometric verification is active."""
        if not self._is_biometric_verification_active():
            return False
        try:
            from core.settings import get_setting
            return bool(get_setting("speech_filters", "addressee_gate_enabled", True))
        except Exception:
            return True

    def _reset_turn_state_for_new_utterance(self) -> None:
        """Resets per-turn authorization and tool-tracking state for a new user utterance."""
        self._turn_audio_needs_reset = False
        self._active_turn_serial = getattr(self, "_active_turn_serial", 0) + 1
        self._is_authorized_turn = False
        self._turn_biometrics_exempt = False
        self._text_turn_active = False
        self._text_prompt_authorized = False
        self._authorized_voice_id = None
        self._suppress_current_turn_audio = False
        self._pending_output_tx_finished = False
        if hasattr(self, "_executed_turn_tools"):
            self._executed_turn_tools.clear()
        if hasattr(self, "_executed_turn_tool_counts"):
            self._executed_turn_tool_counts.clear()
        self._model_thinking_active = False
        self._model_thinking_since = 0.0
        self._turn_thinking_started_at = 0.0
        self._turn_progress_ack_count = 0
        self._last_turn_progress_ack_at = 0.0
        self._phantom_retry_fired = False
        if hasattr(self, "_cancelled_turn_tool_calls"):
            self._cancelled_turn_tool_calls.clear()
        if hasattr(self, "_cancelled_turn_tool_ids"):
            self._cancelled_turn_tool_ids.clear()
        pending_tools = getattr(self, "_pending_turn_tool_calls", None)
        if pending_tools:
            orphaned = list(pending_tools)
            pending_tools.clear()
            self._schedule_tool_cancellation(orphaned, reason="Superseded by new turn")
        if hasattr(self, "_pending_turn_audio_slices"):
            self._pending_turn_audio_slices.clear()
        if hasattr(self, "_pending_assistant_chunks"):
            self._pending_assistant_chunks.clear()

    def _verify_barge_in_speaker(self, pre_barge_buffer: deque[np.ndarray]) -> Optional[bool]:
        """
        Verifies whether barge-in audio during a proactive/text turn belongs to an enrolled owner.
        Returns True if owner verified, False if non-owner rejected, or None if more audio is needed.
        """
        if not self._is_biometric_verification_active():
            return True
        if not pre_barge_buffer:
            return None
        total_samples = sum(len(chunk) for chunk in pre_barge_buffer)
        if total_samples < int(SEND_SAMPLE_RATE * 0.35):
            return None
        pipeline = getattr(self, "_addressee_pipeline", None)
        sv = getattr(pipeline, "speaker_verifier", None) if pipeline is not None else None
        if sv is None:
            return True
        combined = np.concatenate(list(pre_barge_buffer))
        is_match, sim, matched_id = sv.verify_speaker(combined, sample_rate=SEND_SAMPLE_RATE)
        if is_match:
            self._authorized_voice_id = matched_id
            _LOG.debug("[Gate1-BargeIn] Verified owner '%s' (sim=%.3f); allowing barge-in.", matched_id, sim)
            return True
        _LOG.info(
            "[Gate1-BargeIn] Ignored non-owner voice during proactive/text turn (sim=%.3f); continuing playback.",
            sim,
        )
        return False

    def _reset_gate1_turn_buffer(self) -> None:
        self._gate1_preroll_buffer.clear()
        self._gate1_voiced_samples = 0
        self._gate1_turn_verified = False
        self._gate1_turn_rejected = False
        self._gate1_checked_085s = False

    def _flush_gate1_preroll_if_verified(self, force_short: bool = False) -> bool:
        """Runs Gate 1 verification on buffered vocal audio; flushes to Gemini Live only on match."""
        if self._gate1_turn_verified or self._gate1_turn_rejected:
            return False
        min_samples = int(SEND_SAMPLE_RATE * (0.30 if force_short else 0.85))
        if self._gate1_voiced_samples < min_samples or not self._gate1_preroll_buffer:
            if force_short:
                self._gate1_preroll_buffer.clear()
                self._gate1_voiced_samples = 0
            return False
        if not force_short and self._gate1_voiced_samples < int(SEND_SAMPLE_RATE * 1.5):
            if getattr(self, "_gate1_checked_085s", False):
                return False
            self._gate1_checked_085s = True
        pipeline = getattr(self, "_addressee_pipeline", None)
        sv = getattr(pipeline, "speaker_verifier", None) if pipeline is not None else None
        if sv is None:
            return False
        voiced_arrays = [s for buf_raw, s in self._gate1_preroll_buffer if any(buf_raw)]
        if not voiced_arrays:
            return False
        combined = np.concatenate(voiced_arrays)
        is_match, sim, matched_id = sv.verify_speaker(combined, sample_rate=SEND_SAMPLE_RATE)
        if is_match:
            if getattr(self, "_turn_audio_needs_reset", True):
                self._reset_turn_state_for_new_utterance()
            self._gate1_turn_verified = True
            self._authorized_voice_id = matched_id
            _LOG.debug("[Gate1-PreRoll] Verified '%s' (sim=%.3f), flushing %d buffered chunks.", matched_id, sim, len(self._gate1_preroll_buffer))
            for buf_raw, _ in self._gate1_preroll_buffer:
                self._enqueue_upstream({"data": buf_raw, "mime_type": "audio/pcm;rate=16000"})
            self._gate1_preroll_buffer.clear()
            return True
        elif force_short or self._gate1_voiced_samples >= int(SEND_SAMPLE_RATE * 1.5):
            self._gate1_turn_rejected = True
            _LOG.info("[Gate1-PreRoll] Rejected non-owner audio locally (sim=%.3f); 0 bytes sent to cloud.", sim)
            if hasattr(pipeline, "record_interlocutor_detected"):
                pipeline.record_interlocutor_detected()
            if hasattr(pipeline, "nn_runtime"):
                try:
                    pipeline.nn_runtime.dialogue_tracker.record_other_speaker()
                except Exception:
                    pass
            self._gate1_preroll_buffer.clear()
            self._gate1_voiced_samples = 0
            if hasattr(self, "_addressee_audio_lock") and hasattr(self, "_addressee_turn_audio"):
                with self._addressee_audio_lock:
                    self._addressee_turn_audio.clear()
        return False

    def _forward_audio_chunk(
        self,
        raw: bytes,
        samples: np.ndarray,
        has_vocal_speech: bool = True,
    ) -> bool:
        """
        Buffers vocal audio locally until Gate 1 (SpeakerVerifier) verifies the owner,
        preventing non-owner / TV audio from being streamed to Gemini Live.
        Returns True if audio was enqueued to out_queue.
        """
        if not self._is_gate1_preroll_active():
            packet = {"data": raw, "mime_type": "audio/pcm;rate=16000"}
            self._enqueue_upstream(packet)
            return True

        if self._gate1_turn_rejected:
            return False

        if self._gate1_turn_verified:
            packet = {"data": raw, "mime_type": "audio/pcm;rate=16000"}
            self._enqueue_upstream(packet)
            return True

        if not has_vocal_speech:
            if self._gate1_voiced_samples == 0 and any(raw):
                # Keep a small (~0.25s) pre-roll of onset frames before speech triggers
                while len(self._gate1_preroll_buffer) >= 10:
                    self._gate1_preroll_buffer.popleft()
                self._gate1_preroll_buffer.append((raw, samples.copy()))
            elif self._gate1_voiced_samples > 0:
                # Preserve brief unvoiced consonants/micro-pauses mid-utterance
                self._gate1_preroll_buffer.append((raw, samples.copy()))
            return False

        self._gate1_preroll_buffer.append((raw, samples.copy()))
        self._gate1_voiced_samples += len(samples)
        return self._flush_gate1_preroll_if_verified(force_short=False)

    def _enqueue_upstream(self, packet: dict[str, Any]) -> None:
        if self.out_queue.full():
            try:
                self.out_queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
            else:
                self.out_queue.task_done()
                self._metrics["upstream_frames_dropped"] += 1

        self.out_queue.put_nowait(packet)

    async def stream_audio_upstream(self) -> None:
        session = self._require_session()

        while True:
            packet = await self.out_queue.get()
            try:
                if packet.get("end_of_turn"):
                    await self._send(
                        session,
                        "send_realtime_input",
                        audio_stream_end=True,
                    )
                elif packet.get("data") and self._microphone_allowed():
                    await self._send(
                        session,
                        "send_realtime_input",
                        audio=types.Blob(
                            data=packet["data"],
                            mime_type="audio/pcm;rate=16000",
                        ),
                    )
            finally:
                self.out_queue.task_done()

    async def capture_microphone_audio(self) -> None:
        captured: queue.Queue[tuple[bytes, bool]] = queue.Queue(
            maxsize=MIC_CALLBACK_QUEUE_SIZE
        )
        dropped = [0]

        def callback(
            indata: Any,
            frames: int,
            time_info: Any,
            status: Any,
        ) -> None:
            # Keep SDK calls, UI calls, echo processing, and logging outside
            # the PortAudio callback.
            packet = (bytes(indata), bool(status))
            try:
                captured.put_nowait(packet)
            except queue.Full:
                try:
                    captured.get_nowait()
                except queue.Empty:
                    pass
                try:
                    captured.put_nowait(packet)
                except queue.Full:
                    pass
                dropped[0] += 1

        input_device = self._resolve_audio_device("input")
        capture_rate = SEND_SAMPLE_RATE
        try:
            dev_idx = input_device if input_device is not None else sd.default.device[0]
            dev_info = sd.query_devices(dev_idx)
            native_rate = int(dev_info.get("default_samplerate") or SEND_SAMPLE_RATE)
            if native_rate >= SEND_SAMPLE_RATE:
                capture_rate = native_rate
        except Exception:
            capture_rate = SEND_SAMPLE_RATE

        capture_blocksize = (
            CHUNK_SIZE
            if capture_rate == SEND_SAMPLE_RATE
            else max(CHUNK_SIZE, int(round(CHUNK_SIZE * (capture_rate / SEND_SAMPLE_RATE))))
        )

        stream = sd.RawInputStream(
            samplerate=capture_rate,
            channels=CHANNELS,
            dtype="int16",
            blocksize=capture_blocksize,
            latency="low",
            device=input_device,
            callback=callback,
        )

        was_forwarding = False
        local_speech_active = False
        voiced_streak = 0
        last_level_update = 0.0
        barge_in_streak = 0
        pre_barge_buffer: deque[np.ndarray] = deque(maxlen=24)

        def end_audio_input() -> None:
            nonlocal was_forwarding
            if was_forwarding:
                _drain_async_queue(self.out_queue)
                self._enqueue_upstream({"end_of_turn": True})
                was_forwarding = False

        try:
            with stream:
                self._device_input_active = True
                if capture_rate != SEND_SAMPLE_RATE:
                    _LOG.info(
                        "Microphone stream active at native %d Hz (resampling to %d Hz).",
                        capture_rate,
                        SEND_SAMPLE_RATE,
                    )
                else:
                    _LOG.info("Microphone stream active at 16 kHz.")

                while True:
                    await asyncio.sleep(0.01)

                    if not stream.active:
                        raise RuntimeError("Microphone stream became inactive.")

                    if not self._microphone_allowed():
                        end_audio_input()

                    while True:
                        try:
                            raw, status = captured.get_nowait()
                        except queue.Empty:
                            break

                        if status:
                            self._metrics["input_status_events"] += 1

                        samples = np.frombuffer(raw, dtype=np.int16)
                        if capture_rate != SEND_SAMPLE_RATE and samples.size > 1:
                            ratio = capture_rate / SEND_SAMPLE_RATE
                            out_len = max(1, int(round(samples.size / ratio)))
                            x_old = np.linspace(0.0, 1.0, num=samples.size, endpoint=False)
                            x_new = np.linspace(0.0, 1.0, num=out_len, endpoint=False)
                            samples = np.clip(
                                np.interp(x_new, x_old, samples.astype(np.float32)),
                                -32768.0,
                                32767.0,
                            ).astype(np.int16)
                            raw = samples.tobytes()

                        if self._muted or self._phone_active:
                            continue

                        if not self._awake:
                            if self._wake_enabled and self._wake_detector:
                                try:
                                    self._wake_detector.feed(
                                        samples.reshape(-1, 1)
                                    )
                                except Exception:
                                    _LOG.exception("Wake detector feed failed.")
                            continue

                        if self._ptt_enabled and not self._ptt_held:
                            continue

                        energy = calculate_signal_rms_energy(samples)
                        if not self.is_speaking and energy > 0.01:
                            now_mono = time.monotonic()
                            if (now_mono - getattr(self, "_last_rms_sync_ts", 0.0)) >= 0.8:
                                self._last_rms_sync_ts = now_mono
                                cb = getattr(self, "_cognitive_bridge", None)
                                if cb is not None:
                                    try:
                                        cb.sync_voice_state(rms_energy=float(energy))
                                    except Exception:
                                        pass
                        speaking_or_tail = self.is_speaking or self.is_echo_tail_active()
                        system_turn_protected = speaking_or_tail and self._is_system_turn_active()
                        echo_user_speech = True

                        if system_turn_protected:
                            # Proactive & startup announcements are immune to barge-in:
                            # send zeroed PCM so neither local nor server VAD interrupts them.
                            echo_user_speech = False
                            raw = bytes(len(raw))
                            energy = 0.0
                        elif speaking_or_tail and not self._assume_headphones:
                            if _ECHO_AVAILABLE and self._echo:
                                # Speaker mode: assistant audio plays in room. Use EchoGuard to discriminate.
                                detector = getattr(
                                    self._echo,
                                    "detect_user_speech",
                                    getattr(self._echo, "is_user_speech", None),
                                )
                                try:
                                    echo_user_speech = bool(
                                        detector(
                                            samples,
                                            SEND_SAMPLE_RATE,
                                            energy,
                                        )
                                    ) if callable(detector) else False
                                except Exception:
                                    _LOG.exception("Echo speech detection failed.")
                                    echo_user_speech = False
                            else:
                                # Speaker mode without EchoGuard: duck mic to silence to prevent feedback loop
                                echo_user_speech = False

                            if not echo_user_speech:
                                # Suppress speaker echo from being heard by server VAD: send zeroed PCM
                                raw = bytes(len(raw))
                                energy = 0.0

                        is_speech_chunk = False
                        is_active_vocal = False
                        vad_conf = 0.0
                        pending_preroll_samples: list[np.ndarray] = []
                        if self._vad and self._vad.is_available and any(raw):
                            is_speech, vad_conf, chunks_to_send = self._vad.process_chunk(samples, raw)
                            is_speech_chunk = is_speech
                            vad_thresh = getattr(self._vad, "threshold", 0.55)
                            if not isinstance(vad_thresh, (int, float)):
                                vad_thresh = 0.55
                            is_active_vocal = is_speech and (float(vad_conf) >= min(0.35, float(vad_thresh)))
                            if is_speech and (not speaking_or_tail or echo_user_speech):
                                self._turn_vad_speech_detected = True
                                cb_vad = getattr(self, "_cognitive_bridge", None)
                                if cb_vad is not None and getattr(cb_vad, "situation", None) is not None:
                                    try:
                                        cb_vad.situation.update_voice_state(vad_prob=float(vad_conf))
                                    except Exception:
                                        pass

                            # Universal Neural VAD Gating:
                            # Always suppress mechanical typing, background fans, desk knocks, and non-vocal audio spikes
                            if not is_speech:
                                raw = bytes(len(raw))
                                energy = 0.0
                            else:
                                # Genuine speech confirmed: flush any pre-roll chunks to retain initial consonants
                                for pre_chunk in chunks_to_send[:-1]:
                                    if sys.byteorder != "little" and any(pre_chunk):
                                        pre_chunk = (
                                            np.frombuffer(pre_chunk, dtype=np.int16)
                                            .astype("<i2")
                                            .tobytes()
                                        )
                                    pre_samples = np.frombuffer(pre_chunk, dtype=np.int16)
                                    if self._forward_audio_chunk(pre_chunk, pre_samples, has_vocal_speech=True):
                                        was_forwarding = True
                                    pending_preroll_samples.append(pre_samples.copy())

                        has_vocal_speech = is_speech_chunk if (self._vad and self._vad.is_available) else (energy > 0.015)
                        if not (self._vad and self._vad.is_available):
                            is_active_vocal = has_vocal_speech

                        # Post-VAD multi-frame barge-in: require neural VAD speech confirmation and
                        # consecutive vocal frames so single-frame clicks/bleed cannot abort an entire turn.
                        # Proactive/startup system turns are strictly immune to barge-in and always complete.
                        if speaking_or_tail and not self._is_system_turn_active() and has_vocal_speech and echo_user_speech:
                            for pre_arr in pending_preroll_samples:
                                pre_barge_buffer.append(pre_arr)
                            if is_active_vocal:
                                pre_barge_buffer.append(samples.copy())
                            min_barge_energy = 0.035 if self._assume_headphones else 0.06
                            required_streak = 2 if self._assume_headphones else 3
                            if energy >= min_barge_energy:
                                barge_in_streak += 1
                            else:
                                barge_in_streak = 0

                            if barge_in_streak >= required_streak:
                                barge_allowed: Optional[bool] = True
                                if (
                                    self._is_gate1_preroll_active()
                                    and (
                                        self._is_system_turn_active()
                                        or getattr(self, "_text_turn_active", False)
                                    )
                                ):
                                    barge_allowed = self._verify_barge_in_speaker(pre_barge_buffer)
                                if barge_allowed is True:
                                    if self._is_system_turn_active():
                                        cb_barge = getattr(self, "_cognitive_bridge", None)
                                        if cb_barge is not None and hasattr(cb_barge, "record_proactive_barge_in"):
                                            try:
                                                cb_barge.record_proactive_barge_in()
                                            except Exception:
                                                pass
                                    self._interrupt_playback_local(
                                        drop_until_turn_end=True
                                    )
                                    self._tail_until = 0.0
                                    barge_in_streak = 0
                                    speaking_or_tail = False
                                elif barge_allowed is False:
                                    pre_barge_buffer.clear()
                                    barge_in_streak = 0
                        else:
                            barge_in_streak = 0
                            if self.is_speaking:
                                pre_barge_buffer.clear()

                        now = time.monotonic()

                        if (energy > 0.01 or is_active_vocal) and not self.is_speaking:
                            voiced_streak += 1
                            if voiced_streak >= 2 or local_speech_active:
                                self._last_user_speech = now
                                self._last_interaction_time = now
                                local_speech_active = True
                                self._local_turn_pending_ack = False
                                self._local_turn_ended_at = 0.0
                                if not self._user_speaking:
                                    self._user_speaking = True
                                    self._server_turn_acked = False
                                    self._interrupted = False
                                    self._refresh_state()
                                    if getattr(self, "_turn_audio_needs_reset", True):
                                        if not self._is_gate1_preroll_active():
                                            self._reset_turn_state_for_new_utterance()
                                        with self._addressee_audio_lock:
                                            self._addressee_turn_audio.clear()
                                        if self._gate1_turn_verified or self._gate1_turn_rejected:
                                            self._reset_gate1_turn_buffer()

                                # Accumulate pre-barge-in + pre-roll + active voiced speech into biometric buffer
                                # AFTER any turn reset so onset syllables are never wiped.
                                if hasattr(self, "_addressee_turn_audio") and not getattr(self, "_gate1_turn_rejected", False):
                                    if pre_barge_buffer or pending_preroll_samples or is_active_vocal:
                                        with self._addressee_audio_lock:
                                            while pre_barge_buffer:
                                                self._addressee_turn_audio.append(pre_barge_buffer.popleft())
                                            for pre_arr in pending_preroll_samples:
                                                self._addressee_turn_audio.append(pre_arr)
                                            if is_active_vocal:
                                                self._addressee_turn_audio.append(samples.copy())
                        else:
                            voiced_streak = 0
                            if (
                                local_speech_active
                                and now - self._last_user_speech >= 0.85
                            ):
                                local_speech_active = False
                                gate1_rejected = False
                                gate1_sent_anything = True
                                if self._is_gate1_preroll_active():
                                    if self._flush_gate1_preroll_if_verified(force_short=True):
                                        was_forwarding = True
                                    gate1_rejected = bool(self._gate1_turn_rejected)
                                    gate1_sent_anything = bool(self._gate1_turn_verified)
                                    self._reset_gate1_turn_buffer()
                                    if gate1_sent_anything and not gate1_rejected:
                                        self._enqueue_upstream({"end_of_turn": True})
                                        was_forwarding = False
                                if gate1_rejected or not gate1_sent_anything:
                                    self._turn_audio_needs_reset = True
                                    if self._user_speaking:
                                        self._user_speaking = False
                                        self._refresh_state()
                                    self._local_turn_pending_ack = False
                                else:
                                    if self._user_speaking:
                                        self._user_speaking = False
                                        if self.is_speaking:
                                            self._ui("set_state", "SPEAKING")
                                        else:
                                            self._set_model_thinking(True)
                                    if self._server_turn_acked:
                                        self._local_turn_pending_ack = False
                                        self._unacked_voice_turns = 0
                                        self.arm_watchdog_timer()
                                    else:
                                        self._local_turn_pending_ack = True
                                        self._local_turn_ended_at = now
                            elif (
                                getattr(self, "_local_turn_pending_ack", False)
                                and not self._user_speaking
                                and not self.is_speaking
                                and not self._tool_tasks
                            ):
                                if getattr(self, "_server_turn_acked", False):
                                    self._local_turn_pending_ack = False
                                    self._unacked_voice_turns = 0
                                    self.arm_watchdog_timer()
                                elif now - getattr(self, "_local_turn_ended_at", 0.0) >= 3.5:
                                    self._local_turn_pending_ack = False
                                    unacked = int(getattr(self, "_unacked_voice_turns", 0) or 0) + 1
                                    self._unacked_voice_turns = unacked
                                    _LOG.warning(
                                        "Voice turn received no server ack after 3.5s (streak=%d).",
                                        unacked,
                                    )
                                    if unacked >= 2:
                                        self._unacked_voice_turns = 0
                                        self.request_session_reconnect(
                                            keep_context=True,
                                            reason=f"No server ack for {unacked} consecutive voice turns",
                                        )
                                    else:
                                        self._refresh_state()

                        # sounddevice int16 is native-endian; the wire is LE.
                        if sys.byteorder != "little" and any(raw):
                            raw = (
                                np.frombuffer(raw, dtype=np.int16)
                                .astype("<i2")
                                .tobytes()
                            )

                        if self._forward_audio_chunk(raw, samples, has_vocal_speech=has_vocal_speech):
                            was_forwarding = True

                        if now - last_level_update >= 0.05:
                            self._ui("set_audio_level", energy)
                            last_level_update = now

                    self._metrics["microphone_frames_dropped"] += dropped[0]
                    dropped[0] = 0

        finally:
            self._device_input_active = False
            _drain_thread_queue(captured)

    # ------------------------------------------------------------------
    # Server receive loop
    # ------------------------------------------------------------------

    @staticmethod
    def _interaction_complete(content: Any) -> bool:
        status = getattr(content, "interaction_status", None)
        value = getattr(status, "value", status)

        if value and str(value) != "INTERACTION_STATUS_UNSPECIFIED":
            return str(value) == "IDLE"

        return bool(getattr(content, "turn_complete", False))

    async def process_live_server_events(self) -> None:
        # Capture one validated, connection-local reference.
        # Only this task calls receive() for this connection.
        session = self._require_session()

        assistant_chunks: list[str] = []
        user_chunks: list[str] = []

        def flush(role: str, chunks: list[str]) -> None:
            if not chunks:
                return

            text = join_transcript_chunks(chunks)
            chunks.clear()
            if text:
                raw_user_text = text
                if role == "user":
                    try:
                        from speech.transcript_normalizer import correct_transcript_from_context

                        recent_ctx = list(self._conversation)[-4:]
                        corrected = correct_transcript_from_context(text, recent_ctx)
                        if corrected and corrected != text:
                            text = corrected
                    except Exception:
                        _LOG.debug("Sync context transcript correction skipped.", exc_info=True)
                if role == "assistant" and getattr(self, "_suppress_current_turn_audio", False):
                    _LOG.debug("[AddresseeGate] Suppressed assistant text output: '%s'", text[:50])
                    return
                if role == "assistant":
                    recent_assistant_texts = [
                        m.get("content", "")
                        for m in list(self._conversation)[-4:]
                        if m.get("role") == "assistant"
                    ]
                    if detect_repeated_transcript_segment(text, recent_assistant_texts):
                        _LOG.debug("[AddresseeGate] Suppressed duplicate assistant transcript: '%s'", text[:50])
                        return
                entry = self._record_message(
                    role,
                    text,
                    persist_memory=(role != "user"),
                )
                if role == "user":
                    if self._addressee_pipeline is not None:
                        self._is_authorized_turn = False
                        if not getattr(self, "_gate1_turn_verified", False):
                            self._authorized_voice_id = None
                        self._text_turn_active = False
                        self._text_prompt_authorized = False
                        self._suppress_current_turn_audio = False
                    self._evaluate_addressee_turn(text)
                    self._schedule(
                        lambda t=text, e=entry: self._finalize_user_transcript(t, e),
                        name="normalize-transcript",
                    )
                elif role == "assistant":
                    if self._addressee_pipeline and hasattr(self._addressee_pipeline, "record_ai_utterance"):
                        self._addressee_pipeline.record_ai_utterance(text)
                label = "Assistant" if role == "assistant" else "User"
                if role == "user" and text != raw_user_text:
                    self._ui("write_log", f"User: {raw_user_text}")
                    self._ui("write_log", f"User (clean): {text}")
                else:
                    self._ui("write_log", f"{label}: {text}")

        def absorb_pending_assistant_chunks() -> None:
            if (
                not self._is_eval_actively_running()
                and not getattr(self, "_suppress_current_turn_audio", False)
                and getattr(self, "_pending_assistant_chunks", None)
            ):
                staged_text = list(self._pending_assistant_chunks)
                self._pending_assistant_chunks.clear()
                for piece in staged_text:
                    assistant_chunks.append(piece)
                    try:
                        self._visemes.enqueue_text_visemes(piece)
                    except Exception:
                        _LOG.debug("Text viseme enqueue failed.", exc_info=True)
                    self._ui("feed_text", piece)
                if getattr(self, "_pending_output_tx_finished", False):
                    self._pending_output_tx_finished = False
                    flush("assistant", assistant_chunks)

        try:
            while True:
                received_any = False

                # receive() is an async iterator. Do not await receive().
                # Its iteration can finish at a completed interaction; start
                # the next iterator to continue receiving future turns.
                async for response in session.receive():
                    received_any = True
                    self._last_heartbeat = time.monotonic()
                    absorb_pending_assistant_chunks()
                    is_eval_active = self._is_eval_actively_running()

                    resumption = getattr(
                        response,
                        "session_resumption_update",
                        None,
                    )
                    if resumption is not None:
                        if getattr(resumption, "resumable", False):
                            handle = getattr(resumption, "new_handle", None)
                            if handle:
                                self._resume_handle = handle
                                self._resume_model = self._active_model
                        else:
                            self._resume_handle = None
                            self._resume_model = None

                    cancellation = getattr(
                        response,
                        "tool_call_cancellation",
                        None,
                    )
                    if cancellation is not None:
                        self._cancel_tool_calls(
                            getattr(cancellation, "ids", []) or []
                        )

                    content = getattr(response, "server_content", None)
                    interrupted = bool(
                        content is not None
                        and getattr(content, "interrupted", False)
                    )

                    if interrupted:
                        if self._is_system_turn_active():
                            _LOG.debug(
                                "Ignoring server interrupt during protected proactive/startup turn."
                            )
                        else:
                            absorb_pending_assistant_chunks()
                            flush("assistant", assistant_chunks)
                            self._interrupt_playback_local(
                                drop_until_turn_end=False
                            )

                    calls: list[Any] = []
                    top_level_calls = getattr(response, "tool_call", None)
                    if top_level_calls is not None:
                        calls.extend(
                            getattr(top_level_calls, "function_calls", [])
                            or []
                        )

                    audio_parts: list[bytes] = []
                    if content is not None:
                        model_turn = getattr(content, "model_turn", None)
                        saw_thought = False

                        for part in (
                            getattr(model_turn, "parts", None) or []
                        ):
                            if getattr(part, "thought", False):
                                saw_thought = True
                            inline = getattr(part, "inline_data", None)
                            if inline is not None:
                                mime = str(
                                    getattr(inline, "mime_type", "") or ""
                                )
                                data = getattr(inline, "data", None)
                                if data and mime.startswith("audio/pcm"):
                                    audio_parts.append(bytes(data))

                            function_call = getattr(part, "function_call", None)
                            if function_call is not None:
                                calls.append(function_call)

                        if saw_thought and not calls and not audio_parts:
                            self._set_model_thinking(True)

                        incoming = getattr(content, "input_transcription", None)
                        if incoming is not None:
                            text = getattr(incoming, "text", None)
                            if text:
                                self._server_turn_acked = True
                                if getattr(self, "_local_turn_pending_ack", False):
                                    self._local_turn_pending_ack = False
                                    self.arm_watchdog_timer()
                                flush("assistant", assistant_chunks)
                                user_chunks.append(
                                    clean_streamed_transcript_text(text)
                                )
                                self._last_interaction_time = time.monotonic()

                            if getattr(incoming, "finished", False):
                                flush("user", user_chunks)

                        outgoing = getattr(
                            content,
                            "output_transcription",
                            None,
                        )
                        if outgoing is not None:
                            text = getattr(outgoing, "text", None)
                            if text:
                                cleaned = clean_streamed_transcript_text(text)
                                if not getattr(self, "_suppress_current_turn_audio", False):
                                    if user_chunks:
                                        flush("user", user_chunks)
                                    elif not self._is_turn_authorized() and not self._is_eval_actively_running():
                                        self._evaluate_addressee_turn("")

                                    if self._is_eval_actively_running():
                                        self._pending_assistant_chunks.append(cleaned)
                                    else:
                                        absorb_pending_assistant_chunks()
                                        assistant_chunks.append(cleaned)
                                        try:
                                            self._visemes.enqueue_text_visemes(cleaned)
                                        except Exception:
                                            _LOG.debug(
                                                "Text viseme enqueue failed.",
                                                exc_info=True,
                                            )
                                        self._ui("feed_text", cleaned)
                                else:
                                    assistant_chunks.clear()

                            if getattr(outgoing, "finished", False):
                                if not getattr(self, "_suppress_current_turn_audio", False):
                                    if self._is_eval_actively_running():
                                        self._pending_output_tx_finished = True
                                    else:
                                        absorb_pending_assistant_chunks()
                                        flush("assistant", assistant_chunks)
                                else:
                                    assistant_chunks.clear()

                    # Some SDK response adapters expose a convenient data
                    # property. Use it only when explicit parts were absent,
                    # avoiding duplicate playback.
                    if not audio_parts:
                        raw = getattr(response, "data", None)
                        if isinstance(raw, (bytes, bytearray, memoryview)):
                            if raw:
                                audio_parts.append(bytes(raw))

                    if audio_parts and not interrupted and self._awake:
                        if (
                            not self._is_turn_authorized()
                            and not getattr(self, "_suppress_current_turn_audio", False)
                            and not self._is_eval_actively_running()
                        ):
                            if user_chunks:
                                flush("user", user_chunks)
                            else:
                                self._evaluate_addressee_turn("")

                        is_eval_active = self._is_eval_actively_running()

                        if getattr(self, "_suppress_current_turn_audio", False):
                            # Gated by Addressee Filter: drop audio to avoid interrupting room
                            audio_parts.clear()
                        elif is_eval_active:
                            # Gating evaluation running in executor (~15ms): stage slices safely
                            self._pending_turn_audio_slices.extend(audio_parts)
                            audio_parts.clear()
                        elif not self._interrupted:
                            if self._turn_done_event is not None:
                                self._turn_done_event.clear()

                            self._set_model_thinking(False)
                            self.update_speaking_state(True)

                            for audio in audio_parts:
                                if len(audio) % 2:
                                    raise ValueError(
                                        "Server returned an odd-length PCM16 buffer."
                                    )

                                for offset in range(
                                    0,
                                    len(audio),
                                    AUDIO_SLICE_BYTES,
                                ):
                                    slice_data = audio[offset:offset + AUDIO_SLICE_BYTES]
                                    try:
                                        self.audio_in_queue.put_nowait(slice_data)
                                    except asyncio.QueueFull:
                                        # Playback queue is temporarily saturated.
                                        # Await space briefly rather than immediately dropping
                                        # slices, preserving smooth speech output.
                                        try:
                                            await asyncio.wait_for(
                                                self.audio_in_queue.put(slice_data),
                                                timeout=0.2,
                                            )
                                        except TimeoutError:
                                            _LOG.warning(
                                                "[LiveSession] Playback queue full — dropping "
                                                "audio slice at offset %d. Consumer may be "
                                                "lagging behind the server stream.",
                                                offset,
                                            )

                    if calls:
                        # Flush any user chunks immediately so addressee evaluation triggers without waiting!
                        if (
                            not self._is_turn_authorized()
                            and not getattr(self, "_suppress_current_turn_audio", False)
                            and not self._is_eval_actively_running()
                        ):
                            if user_chunks:
                                flush("user", user_chunks)
                            else:
                                self._evaluate_addressee_turn("")

                        is_suppressed = getattr(self, "_suppress_current_turn_audio", False)
                        is_eval_active = self._is_eval_actively_running()
                        has_enrolled_voices = self._is_biometric_verification_active()
                        authorized_voice = getattr(self, "_authorized_voice_id", None)
                        is_voice_registered = (
                            (not has_enrolled_voices)
                            or (authorized_voice is not None)
                            or bool(getattr(self, "_text_prompt_authorized", False))
                            or bool(getattr(self, "_turn_biometrics_exempt", False))
                        )

                        if is_suppressed:
                            uncancelled = [
                                c for c in calls
                                if not (
                                    (hasattr(self, "_cancelled_turn_tool_ids") and (getattr(c, "id", None) or getattr(c, "name", "")) in self._cancelled_turn_tool_ids)
                                    or (hasattr(self, "_cancelled_turn_tool_calls") and (getattr(c, "name", ""), json.dumps(dict(getattr(c, "args", None) or {}), sort_keys=True, default=str)) in self._cancelled_turn_tool_calls)
                                )
                            ]
                            if uncancelled:
                                _LOG.info(
                                    "[AddresseeGate] Blocked %d tool call(s) because turn is suppressed (speaker mismatch / third person)",
                                    len(uncancelled),
                                )
                                self._schedule_tool_cancellation(uncancelled, reason="Turn suppressed")
                        elif self._is_turn_authorized() and is_voice_registered:
                            absorb_pending_assistant_chunks()
                            flush("user", user_chunks)
                            flush("assistant", assistant_chunks)
                            self._start_tool_calls(calls, session)
                        elif self._is_turn_authorized() and not is_voice_registered:
                            if self._is_system_turn_active():
                                _LOG.debug("[AddresseeGate] Dropping %d tool call(s) during no-tool system turn.", len(calls))
                            else:
                                _LOG.info(
                                    "[AddresseeGate] Blocked %d tool call(s): speaker is not a verified registered voice",
                                    len(calls),
                                )
                            self._schedule_tool_cancellation(calls, reason="Speaker is not a verified registered voice")
                        else:
                            gate_status = "evaluating gate..." if is_eval_active else "awaiting gate..."
                            for c in calls:
                                c_name = getattr(c, "name", "unknown")
                                c_args = str(getattr(c, "args", {}))[:60]
                                self._ui("write_log", f"TOOL: Staging '{c_name}' args={c_args} ({gate_status})")
                            self._ui("set_state", "THINKING")
                            self._stage_unique_tool_calls(calls)

                    if content is not None:
                        if getattr(content, "turn_complete", False):
                            self._interrupted = False
                            if self._is_eval_actively_running():
                                # Evaluation is STILL RUNNING! Do NOT discard staged tools or audio slices!
                                # Stage any assistant chunks and record that turn_complete was reached.
                                self._turn_complete_received = True
                                if assistant_chunks:
                                    self._pending_assistant_chunks.extend(assistant_chunks)
                                    assistant_chunks.clear()
                            else:
                                if not getattr(self, "_suppress_current_turn_audio", False):
                                    absorb_pending_assistant_chunks()
                                    assistant_preview = "".join(assistant_chunks).strip()
                                    flush("user", user_chunks)
                                    flush("assistant", assistant_chunks)
                                    no_tools_ran = (
                                        not getattr(self, "_executed_turn_tools", {})
                                        and not getattr(self, "_tool_tasks", {})
                                        and not getattr(self, "_pending_turn_tool_calls", [])
                                    )
                                    if not no_tools_ran:
                                        self._phantom_retry_fired = False
                                    elif (
                                        assistant_preview
                                        and not getattr(self, "_system_turn_active", False)
                                        and not getattr(self, "_phantom_retry_fired", False)
                                        and re.search(
                                            r"\b(?:let\s+me\s+(?:check|verify|test|run|inspect|create|build|develop)|"
                                            r"i\s*(?:am|'m)\s+(?:verifying|checking|testing|running|creating|building|starting\s+the\s+development)|"
                                            r"i\s+will\s+(?:get\s+that|check|verify|test|create|build|run))\b",
                                            assistant_preview,
                                            re.IGNORECASE,
                                        )
                                    ):
                                        self._phantom_retry_fired = True
                                        _LOG.warning(
                                            "[PhantomActionGuard] Assistant promised action without calling a tool: %r",
                                            assistant_preview[:140],
                                        )
                                        self._schedule(
                                            lambda: self._send_text(
                                                "[SYSTEM CORRECTION] You narrated an action without calling any tool. "
                                                "Do NOT speak another filler promise. Immediately invoke the required tool "
                                                "(e.g. spawn_dev_agent, skill_creation, bash__run_script, read_file, etc.) "
                                                "right now, or honestly tell the user you have not run it yet.",
                                                record=False,
                                                allow_tools=True,
                                            ),
                                            name="phantom-action-guard",
                                        )
                                    if self._addressee_pipeline:
                                        try:
                                            self._addressee_pipeline.record_action_lease()
                                        except Exception:
                                            pass
                                else:
                                    user_chunks.clear()
                                    assistant_chunks.clear()

                                self._turn_audio_needs_reset = True
                                self._pending_output_tx_finished = False
                                self._pending_turn_audio_slices.clear()
                                if (
                                    getattr(self, "_text_turn_active", False)
                                    and not getattr(self, "_tool_tasks", {})
                                    and not getattr(self, "_pending_turn_tool_calls", [])
                                ):
                                    self._text_turn_active = False
                                    self._text_prompt_authorized = False
                                    self._is_authorized_turn = False
                                    self._turn_biometrics_exempt = False
                                    self._system_turn_active = False
                                if self._pending_turn_tool_calls:
                                    orphaned = list(self._pending_turn_tool_calls)
                                    self._pending_turn_tool_calls.clear()
                                    self._schedule_tool_cancellation(orphaned, reason="Turn completed without tool execution")

                                if self._turn_done_event is not None:
                                    self._turn_done_event.set()
                                self._turn_thinking_started_at = 0.0
                                self._turn_progress_ack_count = 0
                                self._set_model_thinking(False)

                        if self._interaction_complete(content):
                            self._server_turn_acked = False
                            self._local_turn_pending_ack = False
                            self._unacked_voice_turns = 0
                            self._turn_thinking_started_at = 0.0
                            self._turn_progress_ack_count = 0
                            self._set_model_thinking(False)
                            self.clear_watchdog_timer()

                    if getattr(response, "go_away", None) is not None:
                        self.request_session_reconnect(
                            keep_context=True,
                            reason="Server requested connection renewal",
                        )

                if not received_any:
                    raise SessionReconnectSignal(
                        explanation="Receive iterator ended without a message."
                    )

                # Prevent a completed buffered turn from monopolizing the loop.
                await asyncio.sleep(0)

        finally:
            absorb_pending_assistant_chunks()
            flush("user", user_chunks)
            flush("assistant", assistant_chunks)

    # ------------------------------------------------------------------
    # Speaker rendering
    # ------------------------------------------------------------------

    async def render_speaker_playback(self) -> None:
        # All stream lifecycle operations and writes use one dedicated worker.
        # Each write is at most one 50 ms input slice.
        audio_executor = ThreadPoolExecutor(
            max_workers=1,
            thread_name_prefix="LiveSpeaker",
        )
        loop = asyncio.get_running_loop()
        stream: Any = None

        async def audio_call(
            function: Callable[..., T],
            *args: Any,
            **kwargs: Any,
        ) -> T:
            future = loop.run_in_executor(
                audio_executor,
                partial(function, *args, **kwargs),
            )
            try:
                return await asyncio.shield(future)
            except asyncio.CancelledError:
                # A running thread cannot be cancelled. Wait for this device
                # operation before closing the stream it is using.
                try:
                    await asyncio.shield(future)
                except Exception:
                    _LOG.debug(
                        "Audio operation failed during cancellation.",
                        exc_info=True,
                    )
                raise

        def open_stream() -> Any:
            output = sd.RawOutputStream(
                samplerate=RECEIVE_SAMPLE_RATE,
                channels=CHANNELS,
                dtype="int16",
                blocksize=CHUNK_SIZE,
                latency=0.20,
                device=self._resolve_audio_device("output"),
            )
            try:
                output.start()
                return output
            except BaseException:
                output.close()
                raise

        def close_stream() -> None:
            if stream is not None:
                try:
                    stream.abort()
                finally:
                    stream.close()

        generation = self._playback_generation
        wrote_since_reset = False
        idle_empty_since = 0.0

        async def _reopen_stream() -> Any:
            nonlocal stream
            try:
                if stream is not None:
                    await audio_call(close_stream)
            except Exception:
                _LOG.debug("Closing broken speaker stream failed.", exc_info=True)
            stream = None
            reopened = await audio_call(open_stream)
            stream = reopened
            latency_val = float(getattr(reopened, "latency", 0.05) or 0.05)
            if math.isfinite(latency_val) and 0.0 < latency_val <= 1.0:
                self._out_latency = latency_val
            return reopened

        try:
            # Keep ownership of a successfully opened stream even if startup
            # is cancelled.
            open_future = loop.run_in_executor(audio_executor, open_stream)
            try:
                stream = await asyncio.shield(open_future)
            except asyncio.CancelledError:
                try:
                    stream = await asyncio.shield(open_future)
                finally:
                    raise

            self._device_output_active = True
            latency = float(getattr(stream, "latency", 0.05) or 0.05)
            if math.isfinite(latency) and 0.0 < latency <= 1.0:
                self._out_latency = latency

            _LOG.info("Speaker stream active at 24 kHz.")

            while True:
                if generation != self._playback_generation:
                    if wrote_since_reset:
                        try:
                            await audio_call(stream.abort)
                            await audio_call(stream.start)
                        except Exception as stream_err:
                            _LOG.warning(
                                "Audio output stream reset failed (%s); reopening stream.",
                                stream_err,
                            )
                            await _reopen_stream()
                        wrote_since_reset = False
                    generation = self._playback_generation
                    self._play_cursor = 0.0

                try:
                    chunk = await asyncio.wait_for(
                        self.audio_in_queue.get(),
                        timeout=0.05,
                    )
                    idle_empty_since = 0.0
                except TimeoutError:
                    now = time.monotonic()
                    if idle_empty_since == 0.0:
                        idle_empty_since = now
                    turn_done = (
                        self._turn_done_event is not None
                        and self._turn_done_event.is_set()
                    )
                    drain_grace = 2.5 if (not turn_done and getattr(self, "_text_turn_active", False)) else 0.25
                    drained = turn_done or (now - idle_empty_since >= drain_grace)
                    if (
                        self.is_speaking
                        and self.audio_in_queue.empty()
                        and now >= self._play_cursor
                        and drained
                    ):
                        self.update_speaking_state(False)
                        self._system_turn_active = False
                        self._ui("update_mouth", 0.0, 0.0)
                        wakeup = getattr(self, "_proactive_wakeup", None)
                        if isinstance(wakeup, asyncio.Event):
                            wakeup.set()

                    if (
                        turn_done
                        and self.audio_in_queue.empty()
                        and now >= self._play_cursor
                        and self._turn_done_event is not None
                    ):
                        self._turn_done_event.clear()
                    continue

                dequeued_count = 1
                try:
                    if self._interrupted or not self._awake:
                        continue

                    current_generation = self._playback_generation

                    batch = bytearray(chunk)
                    # Pre-buffer briefly when starting a new utterance so arrival jitter
                    # or high memory/CPU load doesn't cause stop-start chunk underruns.
                    if not self.is_speaking and len(batch) < _PREBUFFER_BYTES:
                        prebuf_deadline = time.monotonic() + _PREBUFFER_MAX_WAIT_S
                        while len(batch) < _PREBUFFER_BYTES:
                            turn_done_now = (
                                self._turn_done_event is not None
                                and self._turn_done_event.is_set()
                            )
                            if turn_done_now or self._interrupted or not self._awake:
                                break
                            remaining = prebuf_deadline - time.monotonic()
                            if remaining <= 0.0:
                                break
                            try:
                                extra = await asyncio.wait_for(
                                    self.audio_in_queue.get(),
                                    timeout=min(remaining, 0.02),
                                )
                            except TimeoutError:
                                continue
                            else:
                                dequeued_count += 1
                                batch.extend(extra)

                    while len(batch) < _MAX_AUDIO_BATCH_BYTES:
                        try:
                            extra = self.audio_in_queue.get_nowait()
                        except asyncio.QueueEmpty:
                            break
                        else:
                            dequeued_count += 1
                            batch.extend(extra)

                    for offset in range(0, len(batch), _MAX_AUDIO_BATCH_BYTES):
                        if current_generation != self._playback_generation or self._interrupted or not self._awake:
                            break

                        piece = bytes(batch[offset:offset + _MAX_AUDIO_BATCH_BYTES])
                        if len(piece) < 2:
                            continue
                        if len(piece) % 2:
                            piece = piece[:-1]

                        pcm = np.frombuffer(piece, dtype="<i2")
                        if pcm.size == 0:
                            continue

                        self.update_speaking_state(True)
                        now = time.monotonic()
                        start_at = max(
                            now + self._out_latency,
                            self._play_cursor,
                        )
                        next_cursor = start_at + pcm.size / RECEIVE_SAMPLE_RATE

                        frames = extract_spectral_viseme_formants(
                            pcm,
                            RECEIVE_SAMPLE_RATE,
                        )
                        hop = SPECTRAL_HOP_LEN / RECEIVE_SAMPLE_RATE

                        try:
                            blended = list(
                                self._visemes.generate_blended_frames(
                                    frames,
                                    hop,
                                )
                            )
                        except Exception:
                            _LOG.debug(
                                "Viseme blending failed.",
                                exc_info=True,
                            )
                            blended = frames

                        if not blended:
                            blended = frames

                        if blended:
                            wall_start = time.time() + (
                                start_at - time.monotonic()
                            )
                            if callable(getattr(self.ui, "push_visemes", None)):
                                self._ui(
                                    "push_visemes",
                                    blended,
                                    hop,
                                    wall_start,
                                )
                            else:
                                self._ui(
                                    "update_mouth",
                                    blended[0][1],
                                    blended[0][2],
                                )

                        level = calculate_signal_rms_energy(pcm)
                        self._ui("set_audio_level", level)

                        recorder = getattr(
                            self._echo,
                            "record_speaker_reference",
                            getattr(self._echo, "note_output", None),
                        )
                        if callable(recorder):
                            try:
                                recorder(
                                    pcm,
                                    RECEIVE_SAMPLE_RATE,
                                    level,
                                )
                            except Exception:
                                _LOG.debug(
                                    "Echo reference recording failed.",
                                    exc_info=True,
                                )

                        def _process_dsp_and_write() -> Any:
                            out_pcm = (
                                self._ultron_dsp.process(pcm)
                                if self._sentinel_mode and self._ultron_dsp is not None
                                else pcm
                            )
                            native_bytes = out_pcm.astype(np.int16, copy=False).tobytes()
                            return stream.write(native_bytes)

                        write_ok = False
                        try:
                            if stream is None or not getattr(stream, "active", True):
                                await _reopen_stream()
                            underflowed = await audio_call(_process_dsp_and_write)
                            if underflowed:
                                self._metrics["output_underflows"] += 1
                                if self._metrics["output_underflows"] in (1, 10, 50):
                                    _LOG.warning(
                                        "Speaker output underflow detected (count=%d).",
                                        self._metrics["output_underflows"],
                                    )
                            write_ok = True
                        except Exception as write_err:
                            _LOG.warning(
                                "Speaker buffer write failed (%s); reopening audio output stream.",
                                write_err,
                            )
                            try:
                                await _reopen_stream()
                                underflowed = await audio_call(_process_dsp_and_write)
                                if underflowed:
                                    self._metrics["output_underflows"] += 1
                                write_ok = True
                            except Exception as retry_err:
                                _LOG.warning("Speaker buffer retry failed: %s", retry_err)
                                self._play_cursor = time.monotonic()

                        if write_ok:
                            wrote_since_reset = True
                            self._play_cursor = next_cursor

                finally:
                    # Exactly one acknowledgement for every queue get()/get_nowait().
                    for _ in range(dequeued_count):
                        self.audio_in_queue.task_done()

        finally:
            self._device_output_active = False
            try:
                if stream is not None:
                    await audio_call(close_stream)
            finally:
                audio_executor.shutdown(wait=True, cancel_futures=True)
                self.update_speaking_state(False)
                self._ui("update_mouth", 0.0, 0.0)

    # ------------------------------------------------------------------
    # Background services and optional hooks
    # ------------------------------------------------------------------

    async def deliver_startup_briefing(self) -> None:
        await asyncio.sleep(1.5)
        if not self._awake or self._briefing_sent:
            return

        prompt: str | None = None
        hooks = getattr(self, "service_hooks", None)
        hook = hooks.get("build_startup_greeting") if isinstance(hooks, dict) else None
        if hook is not None:
            try:
                res = await self._invoke_callable(hook, self)
                if isinstance(res, str) and res.strip():
                    prompt = res.strip()
            except Exception:
                _LOG.exception("Optional service hook failed: build_startup_greeting")

        if not prompt:
            try:
                from brain.awareness.proactive.startup import build_startup_greeting_prompt

                prompt = await asyncio.to_thread(build_startup_greeting_prompt, engine=self)
            except Exception:
                _LOG.debug("Proactive startup greeter unavailable; using minimal fallback.", exc_info=True)
                now = datetime.now()
                from core.config import get_user_callsign

                name = get_user_callsign()
                try:
                    from actions.user import get_user_name

                    resolved = str(get_user_name() or "").strip()
                    if resolved:
                        name = resolved
                except Exception:
                    pass
                prompt = (
                    f"[Human Companion Boot | {now:%A, %B %d, %Y, %H:%M}] "
                    f"Greet {name} briefly and naturally like a real human partner."
                )

        await self._send_text(prompt, record=False)
        self._briefing_sent = True

    async def monitor_system_health(self) -> None:
        try:
            import psutil
        except ImportError:
            return

        psutil.cpu_percent(interval=None)
        high_cpu_streak = 0

        while True:
            await asyncio.sleep(30.0)
            if not self._awake:
                high_cpu_streak = 0
                continue

            cpu = psutil.cpu_percent(interval=None)
            now = time.monotonic()
            if cpu >= 95.0:
                high_cpu_streak += 1
            else:
                high_cpu_streak = 0

            if (
                high_cpu_streak >= 2
                and not self.is_proactive_turn_busy
                and now - self._last_health_warning >= 300.0
            ):
                self._last_health_warning = now
                high_cpu_streak = 0
                self.inject_verbal_speech(
                    f"Briefly inform the user that host CPU utilization "
                    f"has stayed around {cpu:.0f}%."
                )

    async def _run_service_hook(
        self,
        name: str,
        interval: float,
    ) -> None:
        while True:
            await asyncio.sleep(interval)
            hook = self.service_hooks.get(name)
            if hook is None:
                continue
            try:
                await self._invoke_callable(hook, self)
            except asyncio.CancelledError:
                raise
            except Exception:
                _LOG.exception("Optional service hook failed: %s", name)

    async def monitor_background_services(self) -> None:
        await self._run_service_hook("monitor_background_services", 60.0)

    async def evaluate_proactive_assistance(self) -> None:
        while True:
            wakeup = getattr(self, "_proactive_wakeup", None)
            if isinstance(wakeup, asyncio.Event):
                try:
                    await asyncio.wait_for(wakeup.wait(), timeout=4.0)
                except TimeoutError:
                    pass
                wakeup.clear()
            else:
                await asyncio.sleep(5.0)
            hook = self.service_hooks.get("evaluate_proactive_assistance")
            if hook is None:
                continue
            try:
                await self._invoke_callable(hook, self)
            except asyncio.CancelledError:
                raise
            except Exception:
                _LOG.exception("Optional service hook failed: %s", "evaluate_proactive_assistance")

    async def relay_companion_device_audio(self) -> None:
        await self._run_service_hook("relay_companion_device_audio", 0.02)

    def handle_companion_device_connection(self) -> None:
        async def connected() -> None:
            hook = self.service_hooks.get(
                "handle_companion_device_connection"
            )
            if hook is not None:
                await self._invoke_callable(hook, self)

        self._schedule(connected, name="companion-connected")

    async def process_remote_dashboard_commands(self) -> None:
        await self._run_service_hook(
            "process_remote_dashboard_commands",
            0.1,
        )

    def resolve_engine_capabilities(self) -> dict[str, Any]:
        return {
            "audio_in": self._device_input_active,
            "audio_out": self._device_output_active,
            "vision": True,
            "vision_mode": (
                "webcam_snapshots"
                if self._vision_cam_active
                else "on_demand_snapshots"
            ),
            "tools": bool(fetch_active_tool_declarations()),
            "echo_guard_available": _ECHO_AVAILABLE,
            "headphone_mode": self._assume_headphones,
            "wake_word_available": WakeDetector is not None,
            "model": self._active_model,
            "connected": self.session is not None,
        }

    def get_engine_tuning_configuration(self) -> dict[str, Any]:
        return {
            "voice": self._active_voice,
            "sample_rate_in": SEND_SAMPLE_RATE,
            "sample_rate_out": RECEIVE_SAMPLE_RATE,
            "microphone_chunk_ms": 1000 * CHUNK_SIZE / SEND_SAMPLE_RATE,
            "output_latency_seconds": self._out_latency,
            "push_to_talk": self._ptt_enabled,
            "focus_mode": self._focus_mode,
            "wake_word": self._wake_enabled,
            "metrics": dict(self._metrics),
        }

    # ------------------------------------------------------------------
    # Session configuration
    # ------------------------------------------------------------------

    def build_live_connect_config(
        self,
        allow_resume: bool = True,
        *,
        model: str | None = None,
    ) -> types.LiveConnectConfig:
        target_model = model or self._active_model or LIVE_MODEL
        active_tools = fetch_active_tool_declarations()

        prompt = render_system_prompt_template(
            load_system_prompt_directive(),
            {
                "assistant_name": get_bot_callsign(),
                "platform": platform.platform(),
                "capabilities": render_tool_system_prompt_manifest(active_tools),
                "limits": format_operational_environment_limits(
                    has_visual_feed=True,
                    has_mic_capture=True,
                ),
            },
        )

        context_builder = getattr(self._memory, "build_system_context", None)
        if callable(context_builder):
            try:
                prompt = context_builder(base_prompt=prompt)
            except Exception:
                _LOG.exception("Memory prompt enrichment failed.")

        prompt_text = str(prompt)
        try:
            from helpers.ai.context import render_spatial_context_prompt
        except ImportError:
            pass
        else:
            try:
                spatial = render_spatial_context_prompt(
                    workspace_root=_WORKSPACE_ROOT
                )
                if spatial:
                    prompt_text += "\n\n" + spatial
            except Exception:
                _LOG.exception("Spatial prompt enrichment failed.")

        cb = getattr(self, "_cognitive_bridge", None)
        if cb is not None:
            try:
                briefing = cb.build_prompt_briefing()
                if briefing:
                    prompt_text += "\n\n" + briefing
            except Exception:
                _LOG.debug("Cognitive briefing enrichment skipped.", exc_info=True)

        try:
            from core.capabilities import build_codebase_capabilities_prompt

            cap_manifest = build_codebase_capabilities_prompt(
                workspace_root=_WORKSPACE_ROOT,
                active_tools=active_tools,
            )
            if cap_manifest:
                prompt_text += "\n\n" + cap_manifest
        except Exception:
            _LOG.debug("Capabilities manifest enrichment skipped.", exc_info=True)

        tone_engine = self._get_tone_engine()
        if tone_engine is not None:
            try:
                tone_block = tone_engine.format_system_instruction_block()
                if tone_block:
                    prompt_text += "\n\n" + tone_block
            except Exception:
                _LOG.debug("Tone instruction enrichment skipped.", exc_info=True)

        resume_handle = None
        if (
            allow_resume
            and self._resume_handle
            and self._resume_model == target_model
        ):
            resume_handle = self._resume_handle

        kwargs: dict[str, Any] = {
            "response_modalities": [types.Modality.AUDIO],
            "realtime_input_config": types.RealtimeInputConfig(
                automatic_activity_detection=types.AutomaticActivityDetection(
                    disabled=False,
                    silence_duration_ms=500,
                    prefix_padding_ms=150,
                    end_of_speech_sensitivity=(
                        types.EndSensitivity.END_SENSITIVITY_HIGH
                    ),
                )
            ),
            "input_audio_transcription": {},
            "output_audio_transcription": {},
            "context_window_compression": (
                types.ContextWindowCompressionConfig(
                    sliding_window=types.SlidingWindow()
                )
            ),
            # Configure resumption even when no handle exists yet.
            "session_resumption": types.SessionResumptionConfig(
                handle=resume_handle
            ),
            "speech_config": types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(
                        voice_name=self._active_voice
                    )
                )
            ),
            "system_instruction": types.Content(
                parts=[types.Part.from_text(text=prompt_text)]
            ),
        }

        api_version = os.environ.get("GEMINI_LIVE_API_VERSION", "v1beta").strip().lower()
        affective_flag = os.environ.get("AYU_ENABLE_AFFECTIVE_DIALOG", "1").strip().lower()
        if api_version == "v1alpha" and affective_flag not in ("0", "false", "no", "off"):
            kwargs["enable_affective_dialog"] = True

        if active_tools:
            kwargs["tools"] = [
                {"function_declarations": active_tools}
            ]

        if "extended-thinking" in target_model:
            thinking_lvl = getattr(types.ThinkingLevel, "LOW", None)
            kwargs["thinking_config"] = (
                types.ThinkingConfig(thinking_level=thinking_lvl)
                if thinking_lvl is not None
                else types.ThinkingConfig()
            )

        return types.LiveConnectConfig(**kwargs)

    # ------------------------------------------------------------------
    # Connection factory
    # ------------------------------------------------------------------

    @asynccontextmanager
    async def connect_live_websocket(
        self,
        live_model_endpoint: str,
        config: types.LiveConnectConfig,
    ) -> AsyncGenerator[AsyncSession, None]:
        key = resolve_gemini_api_key()
        if not key:
            raise RuntimeError(
                "Missing Gemini API key. Set GEMINI_API_KEY_MAIN, "
                "GEMINI_API_KEY, or GOOGLE_API_KEY."
            )

        client = genai.Client(
            api_key=key,
            http_options={
                "api_version": os.environ.get(
                    "GEMINI_LIVE_API_VERSION",
                    "v1beta",
                )
            },
        )

        # Resolve prioritized model ladder via speech.gemini, respecting failure cooldowns
        if _gemini is not None and hasattr(_gemini, "get_live_model_candidates"):
            candidates = _gemini.get_live_model_candidates(live_model_endpoint)
        else:
            candidates = list(
                dict.fromkeys((live_model_endpoint, *LIVE_MODELS))
            )
        stack = AsyncExitStack()
        connected: AsyncSession | None = None
        last_error: Exception | None = None

        try:
            for index, model in enumerate(candidates):
                candidate_config = (
                    config
                    if index == 0
                    else self.build_live_connect_config(
                        allow_resume=False,
                        model=model,
                    )
                )

                for attempt in range(2):
                    resume = candidate_config.session_resumption
                    attempted_handle = (
                        resume.handle if resume is not None else None
                    )

                    try:
                        _LOG.info("Connecting to Gemini Live model %s", model)

                        async with asyncio.timeout(CONNECT_TIMEOUT_SECONDS):
                            connected = await stack.enter_async_context(
                                client.aio.live.connect(
                                    model=model,
                                    config=candidate_config,
                                )
                            )

                        self._active_model = model
                        self._connection_was_resumed = bool(attempted_handle)

                        if not attempted_handle:
                            self._fresh_session_serial += 1
                            self._tool_response_cache.clear()
                            self._resume_handle = None
                            self._resume_model = None

                        break

                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        last_error = exc

                        if _is_network_offline_error(exc):
                            _LOG.warning(
                                "Live network/DNS unreachable (%s); waiting to reconnect.",
                                exc,
                            )
                            raise

                        if _gemini is not None and hasattr(_gemini, "handle_live_failure_cooldown"):
                            _gemini.handle_live_failure_cooldown(model, str(exc))

                        if attempted_handle and attempt == 0:
                            _LOG.warning(
                                "Session resumption rejected or failed (%s); falling back to fresh session on %s",
                                exc,
                                model,
                            )
                            self._resume_handle = None
                            self._resume_model = None
                            candidate_config = self.build_live_connect_config(
                                allow_resume=False,
                                model=model,
                            )
                            # await asyncio.sleep(1.0)
                            continue

                        _LOG.warning(
                            "Live model '%s' connection failed (%s). Falling back down model ladder...",
                            model,
                            exc,
                        )
                        self._ui("write_log", f"WARN: Model {model} failed ({exc}). Trying next ladder rung...")
                        break

                if connected is not None:
                    break

            if connected is None:
                if last_error is not None:
                    self._ui("write_log", f"ERR: Live API Connection Failed: {last_error}")
                    raise last_error
                err_msg = "No Gemini Live model could be connected."
                self._ui("write_log", f"ERR: Live API Connection Failed: {err_msg}")
                raise RuntimeError(err_msg)

            yield connected

        finally:
            try:
                await stack.aclose()
            finally:
                try:
                    await client.aio.aclose()
                finally:
                    client.close()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def stop_engine(self) -> None:
        def stop() -> None:
            self._running = False
            if self._addressee_pipeline:
                try:
                    self._addressee_pipeline.stop_input_monitor()
                except Exception:
                    pass
            task = self._runner_task
            if task is not None and not task.done():
                task.cancel()

        self._on_loop(stop)

    def _reset_connection_state(self) -> None:
        _drain_async_queue(self.out_queue)
        _drain_async_queue(self.audio_in_queue)

        self._turn_audio_needs_reset = True
        self._is_authorized_turn = False
        self._turn_biometrics_exempt = False
        self._text_turn_active = False
        self._text_prompt_authorized = False
        self._suppress_current_turn_audio = False
        self._turn_complete_received = False
        self._pending_output_tx_finished = False
        self._pending_turn_audio_slices.clear()
        self._pending_assistant_chunks.clear()
        self._authorized_voice_id = None
        self._turn_done_event = asyncio.Event()
        self._interrupted = False
        self._playback_generation += 1
        self._play_cursor = 0.0
        self._tail_until = 0.0
        self._local_turn_pending_ack = False
        self._local_turn_ended_at = 0.0
        self._unacked_voice_turns = 0
        self.clear_watchdog_timer()

        reset = getattr(
            self._echo,
            "reset_echo_state",
            getattr(self._echo, "reset", None),
        )
        if callable(reset):
            try:
                reset()
            except Exception:
                _LOG.debug("Echo reset failed.", exc_info=True)

        try:
            self._visemes.reset_viseme_queue()
        except Exception:
            _LOG.debug("Viseme reset failed.", exc_info=True)

    @staticmethod
    def _fatal_configuration_error(error: BaseException) -> bool:
        for leaf in _exception_leaves(error):
            if isinstance(leaf, (TypeError, AttributeError, ImportError)):
                return True

            text = str(leaf).casefold()
            if any(
                marker in text
                for marker in (
                    "api_key_invalid",
                    "api key not valid",
                    "unauthenticated",
                    "permission_denied",
                    "invalid api key",
                )
            ):
                return True

        return False

    async def run_live_session(self) -> None:
        if self._running:
            raise RuntimeError("This engine is already running.")

        if not resolve_gemini_api_key():
            err_msg = (
                "Gemini API key is missing. Set GEMINI_API_KEY_MAIN, "
                "GEMINI_API_KEY, or GOOGLE_API_KEY."
            )
            self._ui("write_log", f"ERR: {err_msg}")
            raise RuntimeError(err_msg)

        self._loop = asyncio.get_running_loop()
        self._runner_task = asyncio.current_task()
        self._running = True
        self.ensure_worker_thread_pool()

        if self._addressee_pipeline:
            try:
                self._addressee_pipeline.start_input_monitor()
            except Exception as e:
                _LOG.debug("Could not start input activity monitor: %s", e)

        retry_attempt = 0

        try:
            while self._running:
                connected_at: float | None = None

                self._reconnect_trigger.clear()
                self._reconnect_keep_context = True
                self._reconnect_reason = ""
                self._reset_connection_state()

                target_model = (
                    getattr(self, "model", None)
                    or self._resume_model
                    or (
                        _gemini.get_active_live_model().removeprefix("models/")
                        if _gemini is not None and hasattr(_gemini, "get_active_live_model")
                        else None
                    )
                    or self._active_model
                    or LIVE_MODEL
                )

                self._ui("set_state", "RECONNECTING")

                try:
                    config = self.build_live_connect_config(
                        model=target_model
                    )

                    async with self.connect_live_websocket(
                        target_model,
                        config,
                    ) as session:
                        self.session = session
                        self._session_generation += 1
                        connected_at = time.monotonic()

                        await self._restore_conversation(session)
                        self._refresh_state()
                        if not self._connection_was_resumed:
                            self._ui(
                                "write_log",
                                f"SYS: Connected to {self._active_model}.",
                            )

                        try:
                            async with asyncio.TaskGroup() as group:
                                self._task_group = group

                                workers = (
                                    (
                                        "audio-upstream",
                                        self.stream_audio_upstream,
                                    ),
                                    (
                                        "microphone",
                                        self.capture_microphone_audio,
                                    ),
                                    (
                                        "server-events",
                                        self.process_live_server_events,
                                    ),
                                    (
                                        "speaker",
                                        self.render_speaker_playback,
                                    ),
                                    (
                                        "watchdog",
                                        self.monitor_stream_stall_watchdog,
                                    ),
                                    (
                                        "reconnect-monitor",
                                        self.monitor_reconnection_trigger,
                                    ),
                                    (
                                        "sleep-monitor",
                                        self.monitor_inactivity_sleep_cycle,
                                    ),
                                    (
                                        "health-monitor",
                                        self.monitor_system_health,
                                    ),
                                    (
                                        "vision-monitor",
                                        self.monitor_visual_frames,
                                    ),
                                    (
                                        "background-services",
                                        self.monitor_background_services,
                                    ),
                                    (
                                        "proactive-assistance",
                                        self.evaluate_proactive_assistance,
                                    ),
                                    (
                                        "companion-audio",
                                        self.relay_companion_device_audio,
                                    ),
                                    (
                                        "dashboard-commands",
                                        self.process_remote_dashboard_commands,
                                    ),
                                )

                                for name, worker in workers:
                                    group.create_task(worker(), name=name)

                                if not self._briefing_sent and self._awake:
                                    group.create_task(
                                        self.deliver_startup_briefing(),
                                        name="startup-briefing",
                                    )

                        finally:
                            self._task_group = None
                            self._tool_tasks.clear()

                except asyncio.CancelledError:
                    if self._running:
                        raise
                    break

                except Exception as exc:
                    if not self._running:
                        break

                    if self._fatal_configuration_error(exc):
                        self._ui("write_log", f"ERR: Fatal Live API Error: {exc}")
                        raise

                    if is_reconnect_signal_exception(exc):
                        if not should_preserve_conversation_context(exc):
                            self._resume_handle = None
                            self._resume_model = None

                    err_str = str(exc).lower()
                    if "1008" in err_str or "already connected" in err_str:
                        self._resume_handle = None
                        self._resume_model = None

                    reason = _format_exception_summary(exc)
                    if _only_reconnect_signals(exc):
                        _LOG.info("Renewing Live session: %s", reason)
                        self._ui("write_log", f"SYS: Reconnecting session: {reason}")
                        delay = 0.5
                    elif _is_network_offline_error(exc):
                        if (
                            connected_at is not None
                            and time.monotonic() - connected_at >= 30.0
                        ):
                            retry_attempt = 0

                        retry_attempt += 1
                        delay = min(
                            30.0,
                            0.75 * (2 ** min(retry_attempt - 1, 6)),
                        )
                        delay *= random.uniform(0.8, 1.2)
                        _LOG.warning(
                            "Live connection unavailable (%s); reconnecting in %.1fs.",
                            reason,
                            delay,
                        )
                        self._ui("write_log", "SYS: Reconnecting (network unreachable)...")
                    else:
                        _LOG.exception("Live session failed.")
                        self._ui("write_log", f"ERR: Live session failed: {reason}")

                        if _gemini is not None and hasattr(_gemini, "handle_live_failure_cooldown"):
                            target_m = getattr(self, "_active_model", None) or target_model
                            _gemini.handle_live_failure_cooldown(target_m, str(exc))

                        if (
                            connected_at is not None
                            and time.monotonic() - connected_at >= 30.0
                        ):
                            retry_attempt = 0

                        retry_attempt += 1
                        delay = min(
                            30.0,
                            0.75 * (2 ** min(retry_attempt - 1, 6)),
                        )
                        delay *= random.uniform(0.8, 1.2)

                        # # Check for quota exhaustion / rate limiting (1011, 429, RESOURCE_EXHAUSTED)
                        # if any(marker in err_str for marker in ("quota", "exceeded", "1011", "429", "rate limit", "resource_exhausted")):
                        #     delay = max(delay, 15.0 + random.uniform(2.0, 8.0))
                        #     _LOG.warning("Rate limit / quota error detected; backing off for %.1fs", delay)
                        #     self._ui("write_log", f"SYS: Quota limit hit. Waiting {delay:.0f}s before retry.")

                    self._metrics["reconnections"] += 1
                    self._ui("set_state", "RECONNECTING")
                    await asyncio.sleep(delay)

                finally:
                    self.session = None
                    self._task_group = None
                    self.clear_watchdog_timer()
                    _drain_async_queue(self.out_queue)
                    _drain_async_queue(self.audio_in_queue)
                    self.update_speaking_state(False)

        except asyncio.CancelledError:
            if self._running:
                raise

        finally:
            self._running = False
            self.session = None
            self._task_group = None
            self._runner_task = None

            try:
                await self.persist_session_summary()
            except asyncio.CancelledError:
                raise
            except Exception:
                _LOG.exception("Session persistence failed.")
            finally:
                detector = self._wake_detector
                self._wake_detector = None

                if detector is not None:
                    closer = getattr(
                        detector,
                        "close",
                        getattr(detector, "stop", None),
                    )
                    if callable(closer):
                        try:
                            result = closer()
                            if inspect.isawaitable(result):
                                await result
                        except Exception:
                            _LOG.exception("Wake detector cleanup failed.")

                if self._addressee_pipeline:
                    try:
                        self._addressee_pipeline.stop_input_monitor()
                    except Exception:
                        pass

                try:
                    from actions.system.computer_controller import release_all_inputs

                    release_all_inputs()
                except Exception:
                    pass

                try:
                    from actions.system.browser_controller import close_browser_session

                    await close_browser_session()
                except Exception:
                    pass

                pool = self._thread_pool
                self._thread_pool = None
                if pool is not None:
                    # Pending work is cancelled. Already-running synchronous
                    # integrations are responsible for their own termination.
                    pool.shutdown(wait=False, cancel_futures=True)

                self._ui("set_audio_level", 0.0)
                self._ui("update_mouth", 0.0, 0.0)
                self._ui("set_state", "STOPPED")
                self._loop = None


# ---------------------------------------------------------------------------
# Standalone entry point
# ---------------------------------------------------------------------------

def run_standalone_engine() -> None:
    _configure_console()
    logging.basicConfig(
        level=os.environ.get("LIVE_LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    engine = LiveSessionEngine()

    try:
        asyncio.run(engine.run_live_session())
    except KeyboardInterrupt:
        _LOG.info("Shutdown requested.")
    except Exception:
        _LOG.exception("Engine terminated.")
        raise


__all__ = [
    "LiveSessionEngine",
    "HeadlessSessionUI",
    "SimpleMemoryStore",
    "SessionReconnectSignal",
    "get_application_root_dir",
    "calculate_signal_rms_energy",
    "extract_spectral_viseme_formants",
    "format_operational_environment_limits",
    "render_system_prompt_template",
    "resolve_gemini_api_key",
    "load_system_prompt_directive",
    "detect_repeated_transcript_segment",
    "clean_streamed_transcript_text",
    "join_transcript_chunks",
    "is_reconnect_signal_exception",
    "should_preserve_conversation_context",
    "quiet_popen",
    "run_standalone_engine",
    "SEND_SAMPLE_RATE",
    "RECEIVE_SAMPLE_RATE",
    "CHANNELS",
    "CHUNK_SIZE",
    "LIVE_MODELS",
    "LIVE_MODEL",
    "DEFAULT_ASSISTANT_VOICE",
]


if __name__ == "__main__":
    run_standalone_engine()
