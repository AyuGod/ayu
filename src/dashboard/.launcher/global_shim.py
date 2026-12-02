"""
src/dashboard.ts/.launcher/global_shim.py
═══════════════════════════════════════════════════════════════════════════════
Dynamically creates/updates global `ayu` CLI shims in `~/.local/bin/` and
ensures `~/.local/bin` is registered on the user's PATH.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Dict, List

def _build_windows_cmd(project_root: Path, launcher_dir: Path) -> str:
    venv_py = project_root / ".venv" / "Scripts" / "python.exe"
    cli_main = launcher_dir / "cli" / "main.py"
    ps1_path = launcher_dir / "ayu.ps1"
    return (
        "@echo off\r\n"
        "setlocal\r\n"
        f'set "AYU_ROOT={project_root}"\r\n'
        f'set "AYU_PY={venv_py}"\r\n'
        'if not exist "%AYU_PY%" set "AYU_PY=python"\r\n'
        f'set "AYU_CLI={cli_main}"\r\n'
        f'set "AYU_PS1={ps1_path}"\r\n'
        "\r\n"
        'if "%~1"=="" goto run_ps1\r\n'
        "\r\n"
        ":run_cli\r\n"
        '"%AYU_PY%" "%AYU_CLI%" %*\r\n'
        'set "EXIT_CODE=%errorlevel%"\r\n'
        "endlocal & exit /b %EXIT_CODE%\r\n"
        "\r\n"
        ":run_ps1\r\n"
        "where pwsh >nul 2>nul\r\n"
        "if %errorlevel% equ 0 (\r\n"
        '    pwsh -ExecutionPolicy Bypass -File "%AYU_PS1%" -ProjectRoot "%AYU_ROOT%" %*\r\n'
        ") else (\r\n"
        '    powershell -ExecutionPolicy Bypass -File "%AYU_PS1%" -ProjectRoot "%AYU_ROOT%" %*\r\n'
        ")\r\n"
        'set "EXIT_CODE=%errorlevel%"\r\n'
        "endlocal & exit /b %EXIT_CODE%\r\n"
    )


def _build_posix_shim(project_root: Path, launcher_dir: Path, cmd_path: Path) -> str:
    root_posix = project_root.as_posix()
    py_posix = (project_root / ".venv" / "Scripts" / "python.exe").as_posix()
    cli_posix = (launcher_dir / "cli" / "main.py").as_posix()
    cmd_win = str(cmd_path)
    return (
        "#!/usr/bin/env bash\n"
        f'AYU_ROOT="{root_posix}"\n'
        f'AYU_PY="{py_posix}"\n'
        'if [ ! -x "$AYU_PY" ]; then AYU_PY="python"; fi\n'
        f'AYU_CLI="{cli_posix}"\n'
        'if [ "$#" -eq 0 ]; then\n'
        f'  exec cmd.exe /c "{cmd_win}"\n'
        "fi\n"
        'exec "$AYU_PY" "$AYU_CLI" "$@"\n'
    )


def _ensure_user_path_contains(bin_dir: Path) -> bool:
    """Ensure `bin_dir` is in current process PATH and Windows User PATH (HKCU)."""
    target = str(bin_dir.resolve())
    norm_target = target.rstrip("\\/").lower()
    curr_path = os.environ.get("PATH", "")
    curr_parts = [p for p in curr_path.split(os.pathsep) if p]
    if not any(p.rstrip("\\/").lower() == norm_target for p in curr_parts):
        os.environ["PATH"] = f"{target}{os.pathsep}{curr_path}" if curr_path else target

    if sys.platform != "win32":
        return False

    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Environment",
            0,
            winreg.KEY_READ | winreg.KEY_WRITE,
        ) as key:
            try:
                user_path, reg_type = winreg.QueryValueEx(key, "Path")
            except FileNotFoundError:
                user_path, reg_type = "", winreg.REG_EXPAND_SZ
            parts = [p for p in str(user_path).split(";") if p.strip()]
            if any(p.strip().rstrip("\\/").lower() == norm_target for p in parts):
                return False
            parts.append(target)
            winreg.SetValueEx(key, "Path", 0, reg_type or winreg.REG_EXPAND_SZ, ";".join(parts))
            return True
    except Exception:
        return False


def ensure_global_shims(*, force: bool = False) -> Dict[str, Any]:
    """
    Create or refresh `~/.local/bin/ayu.{cmd,bat}` and `~/.local/bin/ayu`
    dynamically from the current repository & `.launcher` location.
    """
    launcher_dir = Path(__file__).resolve().parent
    project_root = launcher_dir.parent.parent.parent
    bin_dir = Path.home() / ".local" / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)

    cmd_path = bin_dir / "ayu.cmd"
    bat_path = bin_dir / "ayu.bat"
    sh_path = bin_dir / "ayu"

    cmd_content = _build_windows_cmd(project_root, launcher_dir)
    sh_content = _build_posix_shim(project_root, launcher_dir, cmd_path)

    updated: List[str] = []
    for path, content in ((cmd_path, cmd_content), (bat_path, cmd_content), (sh_path, sh_content)):
        existing = ""
        if path.is_file():
            try:
                existing = path.read_text(encoding="utf-8")
            except Exception:
                existing = ""
        if force or existing != content:
            path.write_text(content, encoding="utf-8", newline="")
            updated.append(path.name)

    path_added = _ensure_user_path_contains(bin_dir)
    return {
        "bin_dir": str(bin_dir),
        "updated": updated,
        "path_added": path_added,
    }


__all__ = ["ensure_global_shims"]

