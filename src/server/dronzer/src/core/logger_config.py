"""
Industrial-Grade Structured Logging Configuration for DRONZER Server.
Provides unified tabular console formatting with ANSI colors, rotating file persistence,
third-party noise suppression (httpx, httpcore, duplicate uvicorn WS frames),
and clean component tagging.
"""

import os
import sys
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Dict

try:
    from src.core.config import SERVER_DIR
except (ImportError, ModuleNotFoundError):
    from .config import SERVER_DIR  # type: ignore

LOG_DIR = Path(os.environ.get("DRONZER_LOG_DIR", SERVER_DIR / "logs"))
LOG_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = LOG_DIR / "dronzer.log"

# Map internal logger names to clean 6-char industrial component tags
_COMPONENT_MAP: Dict[str, str] = {
    "dronzer_main": "CORE",
    "dronzer_api": "SERVER",
    "dronzer_http": "HTTP",
    "dronzer_auth": "AUTH",
    "dronzer_commands": "CMD",
    "dronzer_devices": "DEV",
    "dronzer_websockets": "WS",
    "dronzer_ws": "WS",
    "dronzer_forwarder": "FWD",
    "dronzer_storage": "VAULT",
    "dronzer_port": "PORT",
    "uvicorn": "SERVER",
    "uvicorn.error": "SERVER",
}

_ANSI_RESET = "\033[0m"
_ANSI_DIM = "\033[90m"
_ANSI_BOLD = "\033[1m"
_LEVEL_COLORS: Dict[int, str] = {
    logging.DEBUG: "\033[36m",     # Cyan
    logging.INFO: "\033[32m",      # Green
    logging.WARNING: "\033[33m",   # Yellow
    logging.ERROR: "\033[31m",     # Red
    logging.CRITICAL: "\033[41m",  # Red background
}
_COMP_COLOR = "\033[34m"           # Blue


def _enable_windows_ansi() -> bool:
    """Enables ANSI escape sequences on Windows terminals if supported."""
    if sys.platform != "win32":
        return sys.stdout.isatty()
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_uint32()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            kernel32.SetConsoleMode(handle, mode.value | 0x0004)  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
            return True
    except Exception:
        pass
    return sys.stdout.isatty()


_LEVEL_SHORT: Dict[int, str] = {
    logging.DEBUG: "DEBUG",
    logging.INFO: "INFO ",
    logging.WARNING: "WARN ",
    logging.ERROR: "ERROR",
    logging.CRITICAL: "CRIT ",
}


class _NoiseFilter(logging.Filter):
    """Suppresses redundant Uvicorn WebSocket duplicates and noisy httpx INFO logs."""

    _SUPPRESSED_SNIPPETS = (
        '"WebSocket /ws/',
        "connection open",
        "connection closed",
    )

    def filter(self, record: logging.LogRecord) -> bool:
        if record.name.startswith(("httpx", "httpcore")) and record.levelno < logging.WARNING:
            return False
        if record.name.startswith("uvicorn"):
            msg = record.getMessage()
            for snippet in self._SUPPRESSED_SNIPPETS:
                if snippet in msg:
                    return False
        return True


class DronzerFormatter(logging.Formatter):
    """Unified industrial tabular formatter for DRONZER Server."""

    def __init__(self, use_color: bool = True):
        super().__init__(datefmt="%Y-%m-%d %H:%M:%S")
        self.use_color = use_color

    def format(self, record: logging.LogRecord) -> str:
        ts = self.formatTime(record, self.datefmt)
        level_name = _LEVEL_SHORT.get(record.levelno, record.levelname[:5].ljust(5))
        comp = _COMPONENT_MAP.get(record.name, record.name.split(".")[-1].upper()[:6]).ljust(6)
        msg = record.getMessage()

        if record.exc_info and not record.exc_text:
            record.exc_text = self.formatException(record.exc_info)
        if record.exc_text:
            msg = f"{msg}\n{record.exc_text}"

        if self.use_color:
            lvl_col = _LEVEL_COLORS.get(record.levelno, "")
            return (
                f"{_ANSI_DIM}{ts}{_ANSI_RESET} │ "
                f"{lvl_col}{level_name}{_ANSI_RESET} │ "
                f"{_COMP_COLOR}{comp}{_ANSI_RESET} │ "
                f"{msg}"
            )
        return f"{ts} │ {level_name} │ {comp} │ {msg}"


_LOGGING_CONFIGURED = False


def setup_logging(level: int = logging.INFO) -> None:
    """Configures unified root, component, and rotating file logging for DRONZER."""
    global _LOGGING_CONFIGURED
    if _LOGGING_CONFIGURED:
        return

    use_color = _enable_windows_ansi() or os.environ.get("FORCE_COLOR") == "1"

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(level)
    console_handler.setFormatter(DronzerFormatter(use_color=use_color))
    console_handler.addFilter(_NoiseFilter())

    file_handler = RotatingFileHandler(
        LOG_FILE,
        maxBytes=10 * 1024 * 1024,  # 10 MB per file
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setLevel(level)
    file_handler.setFormatter(DronzerFormatter(use_color=False))
    file_handler.addFilter(_NoiseFilter())

    root_logger = logging.getLogger()
    root_logger.setLevel(level)
    root_logger.handlers.clear()
    root_logger.addHandler(console_handler)
    root_logger.addHandler(file_handler)

    # Silence noisy third-party HTTP/async client loggers
    for noisy in ("httpx", "httpcore", "asyncio", "watchfiles"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    # Route uvicorn loggers cleanly through root handlers without duplicate propagation
    for uv_name in ("uvicorn", "uvicorn.error"):
        uv_logger = logging.getLogger(uv_name)
        uv_logger.handlers.clear()
        uv_logger.propagate = True
        uv_logger.setLevel(level)

    # Disable uvicorn's raw access logger (replaced by industrial HTTP middleware)
    uv_access = logging.getLogger("uvicorn.access")
    uv_access.handlers.clear()
    uv_access.propagate = False
    uv_access.disabled = True

    _LOGGING_CONFIGURED = True
