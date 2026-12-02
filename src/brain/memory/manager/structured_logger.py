"""
A.Y.U. Structured Logging for the Memory Subsystem.
════════════════════════════════════════════════════
Provides JSON-formatted structured logging for the AYU.Memory
logger hierarchy, with optional plain-text fallback.
"""

from __future__ import annotations

import datetime
import json
import logging
from typing import Any, Dict, Optional


class StructuredFormatter(logging.Formatter):
    """Formats log records as single-line JSON objects for machine parsing."""

    def format(self, record: logging.LogRecord) -> str:
        log_entry: Dict[str, Any] = {
            "timestamp": datetime.datetime.fromtimestamp(
                record.created, tz=datetime.timezone.utc
            ).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }

        # Include extra fields passed via the `extra` kwarg
        extra: Dict[str, Any] = {}
        for key, val in record.__dict__.items():
            if key not in (
                "name", "msg", "args", "created", "relativeCreated",
                "exc_info", "exc_text", "stack_info", "lineno", "funcName",
                "levelno", "levelname", "pathname", "filename", "module",
                "thread", "threadName", "process", "processName", "message",
                "msecs", "taskName",
            ):
                extra[key] = val
        if extra:
            log_entry["extra"] = extra

        if record.exc_info and record.exc_info[1] is not None:
            log_entry["exception"] = self.formatException(record.exc_info)

        return json.dumps(log_entry, default=str, ensure_ascii=False)


_PLAIN_FORMAT = "%(asctime)s [%(name)s] %(levelname)s: %(message)s"
_initialized = False


def setup_memory_logging(
    level: int = logging.INFO,
    json_output: bool = True,
) -> logging.Logger:
    """Configures the AYU.Memory root logger with structured or plain formatting.

    Calling this multiple times is safe; handlers are only added once.

    Args:
        level: Logging level (default: INFO).
        json_output: If True, use JSON formatter; otherwise plain text.

    Returns:
        The configured AYU.Memory root logger.
    """
    global _initialized
    root_logger = logging.getLogger("AYU.Memory")

    if not _initialized:
        root_logger.setLevel(level)
        handler = logging.StreamHandler()
        handler.setLevel(level)

        if json_output:
            handler.setFormatter(StructuredFormatter())
        else:
            handler.setFormatter(logging.Formatter(_PLAIN_FORMAT))

        root_logger.addHandler(handler)
        root_logger.propagate = False
        _initialized = True

    return root_logger


def get_logger(name: str) -> logging.Logger:
    """Returns a child logger under the AYU.Memory hierarchy.

    Example:
        logger = get_logger("DatabaseManager")
        # Returns logging.getLogger("AYU.Memory.DatabaseManager")
    """
    return logging.getLogger(f"AYU.Memory.{name}")
