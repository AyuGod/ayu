"""
Shared Registry & Runtime Safety Utilities (runtime_utils.py).

Centralizes cross-module primitives shared across ``src/tools/registry``,
``src/tools/mcp``, and ``src/helpers/agent/tools`` to avoid duplicate logic:
- ANSI escape stripping & credential/secret redaction
- Subprocess secret-scrubbed environment builder
- Unified ``config.yaml`` ``tools.<section>`` loader
- Cross-platform shell invocation builder (PowerShell / Bash)
- Canonical ignored workspace directories, binary extensions & root resolution
"""

from __future__ import annotations

import logging
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from core.config import PROJECT_ROOT

logger = logging.getLogger("AYU.Tools.RuntimeUtils")

_IS_WINDOWS = sys.platform == "win32"

ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
SECRET_MASK_RE = re.compile(
    r"(?i)((?:api[_-]?key|secret|token|password|bearer|authorization)\s*[:=]\s*['\"]?)([A-Za-z0-9_\-\.]{10,})(['\"]?)"
)

SCRUB_ENV_EXACT = frozenset({
    "OPENAI_API_KEY",
    "OPENROUTER_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "ANTHROPIC_API_KEY",
    "GROQ_API_KEY",
    "NASA_API_KEY",
    "MAPBOX_ACCESS_TOKEN",
    "DISCORD_BOT_TOKEN",
    "WEBHOOK_URL",
    "INSTAGRAM_PASSWORD",
})
SCRUB_ENV_SUFFIXES = ("_API_KEY", "_SECRET", "_TOKEN", "_PASSWORD", "_PRIVATE_KEY")

IGNORED_WORKSPACE_DIRS: frozenset[str] = frozenset({
    ".git", ".venv", "venv", "__pycache__", "node_modules", ".pytest_cache",
    ".idea", ".vscode", "target", "build", "dist", ".mypy_cache", ".logs", ".cache",
})

IGNORED_BINARY_EXTS: frozenset[str] = frozenset({
    ".pyc", ".pyd", ".pyo", ".exe", ".dll", ".so", ".dylib", ".bin", ".iso",
    ".zip", ".tar", ".gz", ".png", ".jpg", ".jpeg", ".gif", ".ico",
    ".glb", ".gltf", ".onnx", ".wav", ".mp3", ".ogg", ".db", ".sqlite",
    ".db-wal", ".db-shm",
})


def redact_secrets(text: str, *, strip_ansi: bool = False) -> str:
    """Redact API keys/tokens/secrets in logs or stdout; optionally strip ANSI escapes."""
    if not text:
        return ""
    cleaned = ANSI_ESCAPE_RE.sub("", text) if strip_ansi else text
    return SECRET_MASK_RE.sub(lambda m: f"{m.group(1)}***REDACTED***{m.group(3)}", cleaned)


def build_scrubbed_env(
    extra: Optional[Dict[str, str]] = None,
    *,
    pythonpath_entries: Iterable[str] = (),
) -> Dict[str, str]:
    """Copy ``os.environ`` omitting API keys/secrets and prepend optional PYTHONPATH entries."""
    env: Dict[str, str] = {}
    for k, v in os.environ.items():
        ku = k.upper()
        if ku in SCRUB_ENV_EXACT or ku.endswith(SCRUB_ENV_SUFFIXES):
            continue
        env[k] = v

    existing_pp = env.get("PYTHONPATH", "")
    pp_parts = [p for p in pythonpath_entries if p]
    if existing_pp:
        pp_parts.append(existing_pp)
    if pp_parts:
        env["PYTHONPATH"] = os.pathsep.join(pp_parts)

    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if extra:
        env.update(extra)
    return env


def load_tools_config_section(section: str, config_path: Optional[Path] = None) -> Any:
    """Load ``config.yaml -> tools.<section>`` safely, returning ``None`` if absent/invalid."""
    target = config_path or (PROJECT_ROOT / "config.yaml")
    try:
        if target.is_file():
            import yaml  # pyrefly: ignore[untyped-import]

            with open(target, "r", encoding="utf-8") as fh:
                parsed = yaml.safe_load(fh) or {}
            if isinstance(parsed, dict):
                tools_sec = parsed.get("tools")
                if isinstance(tools_sec, dict) and section in tools_sec:
                    return tools_sec.get(section)
    except Exception as exc:
        logger.debug("[RuntimeUtils] Failed reading tools.%s from %s: %s", section, target, exc)
    return None


def build_shell_command(command: str, *, text_stdin: bool = False) -> List[str]:
    """Return platform-appropriate non-interactive shell command argv."""
    if _IS_WINDOWS:
        cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass"]
        if text_stdin:
            cmd.extend(["-InputFormat", "Text"])
        cmd.extend(["-Command", command])
        return cmd
    return ["/bin/bash", "-c", command]


def resolve_workspace_root(start_dir: Optional[Path] = None) -> Path:
    """Resolve active workspace/project root cleanly, falling back to ``PROJECT_ROOT``."""
    if start_dir is None:
        cwd = Path.cwd().resolve()
        for p in [cwd] + list(cwd.parents):
            if (p / "src").is_dir() or (p / ".git").is_dir() or (p / ".env").is_file():
                return p
        return PROJECT_ROOT
    curr = Path(start_dir).resolve()
    for p in [curr] + list(curr.parents):
        if (p / "src").is_dir() or (p / ".git").is_dir() or (p / ".env").is_file():
            return p
    return curr


__all__ = [
    "ANSI_ESCAPE_RE",
    "IGNORED_BINARY_EXTS",
    "IGNORED_WORKSPACE_DIRS",
    "SCRUB_ENV_EXACT",
    "SCRUB_ENV_SUFFIXES",
    "SECRET_MASK_RE",
    "build_scrubbed_env",
    "build_shell_command",
    "load_tools_config_section",
    "redact_secrets",
    "resolve_workspace_root",
]

