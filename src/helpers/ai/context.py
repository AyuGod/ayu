"""
Runtime Sensory Matrix and Spatial Context Resolver for AYU & Gemini Live.
Provides zero-latency (<2ms) system and workspace coordinate discovery.
"""

from __future__ import annotations

import os
import platform
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Optional


from core.config import PROJECT_ROOT as _WORKSPACE_ROOT


def find_workspace_root() -> Path:
    """Discovers the active project root directory."""
    return _WORKSPACE_ROOT


def get_git_branch(root: Path) -> Optional[str]:
    """Lightweight git branch resolver reading HEAD directly without spawning git.exe."""
    head_file = root / ".git" / "HEAD"
    if head_file.is_file():
        try:
            content = head_file.read_text(encoding="utf-8").strip()
            if content.startswith("ref: refs/heads/"):
                return content.replace("ref: refs/heads/", "")
            return content[:8]
        except Exception:
            pass
    return None


def get_runtime_context(workspace_root: Optional[Path] = None) -> Dict[str, Any]:
    """
    Assembles real-time environmental coordinates.
    Zero external network calls; sub-millisecond execution.
    """
    root = Path(workspace_root) if workspace_root else _WORKSPACE_ROOT
    user_home = Path.home()
    desktop = user_home / "OneDrive" / "Desktop"
    downloads = user_home / "Downloads"
    documents = user_home / "Documents"

    venv_path = None
    if sys.prefix != sys.base_prefix:
        venv_path = sys.prefix
    elif (root / ".venv").is_dir():
        venv_path = str(root / ".venv")

    git_branch = get_git_branch(root)

    return {
        "workspace_root": str(root.resolve()),
        "user_home": str(user_home.resolve()),
        "z_drive": "Z:\\",
        "desktop": str(desktop.resolve()) if desktop.is_dir() else None,
        "downloads": str(downloads.resolve()) if downloads.is_dir() else None,
        "documents": str(documents.resolve()) if documents.is_dir() else None,
        "venv_path": venv_path,
        "git_branch": git_branch,
        "platform": platform.platform(),
        "python_version": platform.python_version(),
    }


def render_spatial_context_prompt(workspace_root: Optional[Path] = None) -> str:
    """
    Renders a compact, human- and LLM-readable prompt block informing Gemini Live
    of its exact physical and project coordinates.
    """
    ctx = get_runtime_context(workspace_root)
    lines = [
        "### Operational Environment & Spatial Coordinates",
        f"- Active Workspace Root: `{ctx['workspace_root']}` (All project code, tests, tools, and relative paths anchor here)",
        f"- User Home Directory: `{ctx['user_home']}`",
    ]
    if ctx.get("git_branch"):
        lines.append(f"- Active Git Branch: `{ctx['git_branch']}`")
    if ctx.get("venv_path"):
        lines.append(f"- Active Python Environment: `{ctx['venv_path']}`")
    lines.extend([
        "- Execution Directive: Always assume commands, file searches, and path queries target the Active Workspace Root unless the user explicitly requests system-wide or user-profile files.",
        "- Do NOT perform unconstrained drive scans. Constrain lookups to the Active Workspace first.",
    ])
    return "\n".join(lines)


__all__ = [
    "find_workspace_root",
    "get_runtime_context",
    "render_spatial_context_prompt",
]
