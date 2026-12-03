# mgc/ui.py
"""
MGC Gateway Terminal UI & Styling Engine.
Provides cross-platform ANSI styling, animated spinners, status badges,
clean table formatting, and enhanced logging.
"""

from __future__ import annotations

import ctypes
import logging
import os
import re
import sys
import threading
import time
from collections.abc import Callable
from typing import Any


# =====================================================================
# 1. WINDOWS VIRTUAL TERMINAL ANSI ENABLER
# =====================================================================
def _enable_windows_vt() -> bool:
    if os.name != "nt":
        return True
    try:
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE = -11
        mode = ctypes.c_ulong()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            # 0x0004 = ENABLE_VIRTUAL_TERMINAL_PROCESSING
            kernel32.SetConsoleMode(handle, mode.value | 0x0004)
            return True
    except Exception:
        pass
    return False

_VT_ENABLED = _enable_windows_vt()
_NO_COLOR = bool(os.environ.get("NO_COLOR") or not sys.stdout.isatty())


# =====================================================================
# 2. COLOR & STYLE CODES
# =====================================================================
class Style:
    RESET = "\033[0m"
    BOLD = "\033[1m"
    DIM = "\033[2m"
    UNDERLINE = "\033[4m"

    # Foreground
    BLACK = "\033[30m"
    RED = "\033[31m"
    GREEN = "\033[32m"
    YELLOW = "\033[33m"
    BLUE = "\033[34m"
    MAGENTA = "\033[35m"
    CYAN = "\033[36m"
    WHITE = "\033[37m"
    GRAY = "\033[90m"

    # Bright Foreground
    BRIGHT_RED = "\033[91m"
    BRIGHT_GREEN = "\033[92m"
    BRIGHT_YELLOW = "\033[93m"
    BRIGHT_BLUE = "\033[94m"
    BRIGHT_MAGENTA = "\033[95m"
    BRIGHT_CYAN = "\033[96m"
    BRIGHT_WHITE = "\033[97m"

    # Background
    BG_DARK_GRAY = "\033[100m"
    BG_BLUE = "\033[44m"


def colorize(text: str, *styles: str) -> str:
    if _NO_COLOR:
        return text
    return "".join(styles) + text + Style.RESET


def bold(text: str) -> str:
    return colorize(text, Style.BOLD)


def dim(text: str) -> str:
    return colorize(text, Style.DIM)


def cyan(text: str) -> str:
    return colorize(text, Style.BRIGHT_CYAN)


def green(text: str) -> str:
    return colorize(text, Style.BRIGHT_GREEN)


def yellow(text: str) -> str:
    return colorize(text, Style.BRIGHT_YELLOW)


def red(text: str) -> str:
    return colorize(text, Style.BRIGHT_RED)


def magenta(text: str) -> str:
    return colorize(text, Style.BRIGHT_MAGENTA)


def blue(text: str) -> str:
    return colorize(text, Style.BRIGHT_BLUE)


def gray(text: str) -> str:
    return colorize(text, Style.GRAY)


def white(text: str) -> str:
    return colorize(text, Style.BRIGHT_WHITE)


def badge(label: str, color_name: str = "cyan") -> str:
    """Render a styled badge e.g. [ACTIVE] in bold color."""
    colors = {
        "green": Style.BRIGHT_GREEN,
        "cyan": Style.BRIGHT_CYAN,
        "yellow": Style.BRIGHT_YELLOW,
        "red": Style.BRIGHT_RED,
        "blue": Style.BRIGHT_BLUE,
        "magenta": Style.BRIGHT_MAGENTA,
        "gray": Style.GRAY,
    }
    c = colors.get(color_name.lower(), Style.BRIGHT_CYAN)
    if _NO_COLOR:
        return f"[{label}]"
    return f"{Style.DIM}[{Style.RESET}{Style.BOLD}{c}{label}{Style.RESET}{Style.DIM}]{Style.RESET}"


# =====================================================================
# 3. ICONS & SYMBOLS
# =====================================================================
class Icons:
    CHECK = "✔" if not _NO_COLOR else "[OK]"
    CROSS = "✖" if not _NO_COLOR else "[FAIL]"
    WARN = "▲" if not _NO_COLOR else "[!]"
    ARROW = "➜" if not _NO_COLOR else "->"
    DOT = "●" if not _NO_COLOR else "*"
    ROCKET = "⚡"
    INBOX = "📥"
    SHIELD = "🛡"
    DROP = "🚫"
    SPARK = "✨"
    DOCTOR = "🩺"


# =====================================================================
# 4. ANIMATED CLI SPINNER
# =====================================================================
class Spinner:
    """Clean animated terminal spinner with thread-safe updates."""

    FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")

    def __init__(self, message: str = "") -> None:
        self.message = message
        self._running = False
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._stream = sys.stdout

    def _spin(self) -> None:
        idx = 0
        while self._running:
            frame = self.FRAMES[idx % len(self.FRAMES)]
            with self._lock:
                if self._running:
                    line = f"\r{cyan(frame)} {self.message}"
                    self._stream.write(line)
                    self._stream.flush()
            idx += 1
            time.sleep(0.08)

    def start(self) -> Spinner:
        if not self._stream.isatty() or _NO_COLOR:
            if self.message:
                print(f"-> {self.message}...")
            return self

        self._running = True
        self._thread = threading.Thread(target=self._spin, daemon=True)
        self._thread.start()
        return self

    def update(self, message: str) -> None:
        with self._lock:
            self.message = message

    def stop(self, final_line: str = "") -> None:
        if not self._running:
            return
        self._running = False
        if self._thread:
            self._thread.join(timeout=0.3)
        with self._lock:
            self._stream.write("\r\033[K")  # Clear line
            if final_line:
                self._stream.write(final_line + "\n")
            self._stream.flush()

    def succeed(self, message: str) -> None:
        self.stop(f"{green(Icons.CHECK)} {message}")

    def fail(self, message: str) -> None:
        self.stop(f"{red(Icons.CROSS)} {message}")

    def warn(self, message: str) -> None:
        self.stop(f"{yellow(Icons.WARN)} {message}")

    def __enter__(self) -> Spinner:
        return self.start()

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        if exc_type is not None:
            self.fail(f"{self.message} failed: {exc_val}")
        else:
            self.stop()


# =====================================================================
# 5. TABLES, BANNERS & DASHBOARD
# =====================================================================
def print_alert(code: str, target: str, detail: str) -> None:
    """Render a dynamic, styled alert card replacing legacy exclamation banners."""
    is_bypass = "BYPASS" in code
    badge_color = "red" if is_bypass else "yellow"
    icon = yellow(Icons.WARN)
    border_fn = yellow if is_bypass else cyan

    border = border_fn("─" * 68)
    print(f"\n  {border}")
    print(f"  {icon} {badge(f'MGC {code}', badge_color)} {bold(target)}")
    for line in detail.strip().splitlines():
        if line.strip():
            print(f"    {dim(line.strip())}")
    print(f"  {border}\n", flush=True)


def print_banner(mode_text: str | None = None) -> None:
    """Print the striking MGC Gateway modern ASCII banner."""
    header = (
        f"{cyan('╔═══════════════════════════════════════════════════════════════════════════╗')}\n"
        f"{cyan('║')}   {bold('MGC GATEWAY')} {gray('v2.4.0')}  •  {white('Unified Autonomous Inbound Message Hub')}   {cyan('║')}\n"
        f"{cyan('╚═══════════════════════════════════════════════════════════════════════════╝')}"
    )
    print(header)
    if mode_text:
        print(f" {Icons.DOT} {mode_text}\n")


ANSI_RX = re.compile(r"\033\[[0-9;]*m")


def _visible_len(text: Any) -> int:
    return len(ANSI_RX.sub("", str(text)))


def print_table(
    headers: list[str],
    rows: list[list[Any]],
    alignments: list[str] | None = None,
    color_map: dict[int, Callable[[str], str]] | None = None,
) -> None:
    """Render a clean, aligned console table respecting ANSI escapes."""
    if not rows:
        return

    # Calculate column widths using visible character lengths (ignoring ANSI escapes)
    cols = len(headers)
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row[:cols]):
            vlen = _visible_len(cell)
            if vlen > widths[i]:
                widths[i] = vlen

    # Header
    header_line = "  ".join(
        bold(h.ljust(widths[i])) for i, h in enumerate(headers)
    )
    divider = "  ".join("-" * widths[i] for i in range(cols))
    print(f"\n{header_line}")
    print(dim(divider))

    # Rows
    for row in rows:
        cells = []
        for i, val in enumerate(row[:cols]):
            s_val = str(val)
            vlen = _visible_len(s_val)
            pad = max(0, widths[i] - vlen)
            align = alignments[i] if alignments and i < len(alignments) else "left"
            if align == "right":
                formatted = (" " * pad) + s_val
            else:
                formatted = s_val + (" " * pad)
            if color_map and i in color_map:
                formatted = color_map[i](formatted)
            cells.append(formatted)
        print("  ".join(cells))
    print()


# =====================================================================
# 6. ENHANCED LOGGING FORMATTER
# =====================================================================
class MGCLogFormatter(logging.Formatter):
    """Clean, high-legibility log formatter with ANSI level badges and component names."""

    def format(self, record: logging.LogRecord) -> str:
        t = time.strftime("%H:%M:%S", time.localtime(record.created))
        level = record.levelname

        # Color-coded level badge
        if level == "INFO":
            lvl_str = blue("INFO ")
        elif level == "WARNING":
            lvl_str = yellow("WARN ")
        elif level == "ERROR":
            lvl_str = red("ERROR")
        else:
            lvl_str = gray(level.ljust(5))

        # Component tag from logger name (e.g. mgc.server -> [SERVER], mgc.core -> [CORE])
        name = record.name
        if name.startswith("mgc."):
            comp = badge(name.split(".", 1)[1].upper(), "cyan")
        elif name == "mgc":
            comp = badge("MGC", "cyan")
        else:
            comp = gray(f"[{name}]")

        msg = record.getMessage()
        return f"{gray(t)} {lvl_str} {comp} {msg}"


def setup_cli_logging(level: int = logging.INFO) -> None:
    """Configure the root or MGC logger with the clean MGCLogFormatter."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(MGCLogFormatter())
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)

    # Silence verbose HTTP connection logs from httpx and httpcore
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
