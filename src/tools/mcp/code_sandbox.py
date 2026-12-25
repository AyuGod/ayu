"""
Custom Code Execution Sandbox for AYU and MCP Bridge.
Provides controlled asynchronous execution of Python snippets and shell commands (Bash / PowerShell)
with stdout/stderr capturing, execution timing, and error feedback for LLM self-correction.
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any


class CodeSandboxTool:
    """Executes arbitrary code or shell scripts in a workspace-isolated sandbox."""

    def __init__(self, workspace_root: Path | None = None, timeout: float = 30.0):
        self.workspace_root = workspace_root or Path.cwd()
        self.default_timeout = timeout

    @property
    def tools(self) -> list[dict[str, Any]]:
        """Returns standard MCP-style tool definitions for the code execution capabilities."""
        return [
            {
                "name": "bash__run_script",
                "description": (
                    "Executes a shell command or script (PowerShell on Windows, Bash on Linux) "
                    "in the workspace environment and returns stdout, stderr, and exit code logs."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "command": {
                            "type": "string",
                            "description": "Shell command or script string to execute.",
                        },
                        "cwd": {
                            "type": "string",
                            "description": "Optional working directory path relative to workspace root.",
                        },
                        "background": {
                            "type": "boolean",
                            "description": "If true, runs asynchronously in background and returns session_id for manage_process.",
                        },
                    },
                    "required": ["command"],
                },
            },
            {
                "name": "python__run_script",
                "description": (
                    "Executes Python code in the AYU virtual environment and returns stdout, "
                    "stderr, return values, and execution logs for analysis or self-correction."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "code": {
                            "type": "string",
                            "description": "Executable Python source code string.",
                        },
                    },
                    "required": ["code"],
                },
            },
        ]

    async def execute_bash(
        self,
        command: str,
        cwd: str | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Runs a shell command asynchronously and returns structured logs."""
        t_limit = timeout or self.default_timeout
        start_time = time.monotonic()
        target_dir = Path(cwd) if cwd else self.workspace_root

        from tools.registry.runtime_utils import build_shell_command
        shell_cmd = build_shell_command(command, text_stdin=False)

        sub_env = self._build_subprocess_env()

        try:
            proc = await asyncio.create_subprocess_exec(
                *shell_cmd,
                cwd=str(target_dir),
                env=sub_env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            from tools.mcp.bridge.process_reaper import get_process_reaper
            reaper = get_process_reaper()
            reaper.register(proc.pid, "sandbox_bash")

            try:
                stdout_data, stderr_data = await asyncio.wait_for(
                    proc.communicate(),
                    timeout=t_limit,
                )
            except TimeoutError:
                reaper.terminate_tree(proc.pid)
                duration = time.monotonic() - start_time
                return {
                    "success": False,
                    "exit_code": -1,
                    "duration_seconds": round(duration, 2),
                    "error": f"Command timed out after {t_limit} seconds.",
                    "output": f"[Execution Timeout] Process killed after {t_limit}s.",
                }
            finally:
                reaper.unregister(proc.pid)

            exit_code = proc.returncode or 0
            stdout_text = stdout_data.decode("utf-8", errors="replace").strip()
            stderr_text = stderr_data.decode("utf-8", errors="replace").strip()
            duration = round(time.monotonic() - start_time, 2)

            is_success = exit_code == 0
            combined = []
            if stdout_text:
                combined.append(stdout_text)
            if stderr_text:
                combined.append(f"[STDERR]\n{stderr_text}")

            output_str = "\n".join(combined) if combined else "[No output returned]"

            return {
                "success": is_success,
                "exit_code": exit_code,
                "duration_seconds": duration,
                "stdout": stdout_text,
                "stderr": stderr_text,
                "output": output_str,
                "error": stderr_text if not is_success else None,
            }

        except Exception as exc:
            duration = round(time.monotonic() - start_time, 2)
            return {
                "success": False,
                "exit_code": 1,
                "duration_seconds": duration,
                "error": str(exc),
                "output": f"[Sandbox Execution Error] {exc}",
            }

    def _build_subprocess_env(self) -> dict[str, str]:
        """Return a subprocess env with TEMP/TMP redirected to a writable workspace directory."""
        sub_env = os.environ.copy()
        tmp_dir = self.workspace_root / ".cache" / "tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        sub_env["TEMP"] = str(tmp_dir)
        sub_env["TMP"] = str(tmp_dir)
        return sub_env

    async def execute_python(
        self,
        code: str,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Runs Python code in a temporary file using the current Python environment."""
        t_limit = timeout or self.default_timeout
        start_time = time.monotonic()

        sub_env = self._build_subprocess_env()
        with tempfile.NamedTemporaryFile(
            "w",
            suffix=".py",
            delete=False,
            encoding="utf-8",
            dir=sub_env["TEMP"],
        ) as tmp:
            tmp.write(code)
            tmp_path = tmp.name

        try:
            python_bin = sys.executable
            proc = await asyncio.create_subprocess_exec(
                python_bin,
                tmp_path,
                cwd=str(self.workspace_root),
                env=sub_env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            from tools.mcp.bridge.process_reaper import get_process_reaper
            reaper = get_process_reaper()
            reaper.register(proc.pid, "sandbox_python")

            try:
                stdout_data, stderr_data = await asyncio.wait_for(
                    proc.communicate(),
                    timeout=t_limit,
                )
            except TimeoutError:
                reaper.terminate_tree(proc.pid)
                duration = round(time.monotonic() - start_time, 2)
                return {
                    "success": False,
                    "exit_code": -1,
                    "duration_seconds": duration,
                    "error": f"Python execution timed out after {t_limit} seconds.",
                    "output": f"[Python Timeout] Execution exceeded {t_limit}s limit.",
                }
            finally:
                reaper.unregister(proc.pid)

            exit_code = proc.returncode or 0
            stdout_text = stdout_data.decode("utf-8", errors="replace").strip()
            stderr_text = stderr_data.decode("utf-8", errors="replace").strip()
            duration = round(time.monotonic() - start_time, 2)

            is_success = exit_code == 0
            combined = []
            if stdout_text:
                combined.append(stdout_text)
            if stderr_text:
                combined.append(f"[TRACEBACK / ERROR]\n{stderr_text}")

            output_str = "\n".join(combined) if combined else "[Script completed with no stdout]"

            return {
                "success": is_success,
                "exit_code": exit_code,
                "duration_seconds": duration,
                "stdout": stdout_text,
                "stderr": stderr_text,
                "output": output_str,
                "error": stderr_text if not is_success else None,
            }

        except Exception as exc:
            duration = round(time.monotonic() - start_time, 2)
            return {
                "success": False,
                "exit_code": 1,
                "duration_seconds": duration,
                "error": str(exc),
                "output": f"[Sandbox Execution Error] {exc}",
            }
        finally:
            if os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except Exception:
                    pass

    async def execute_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Routes execution to bash or python based on tool name."""
        clean_name = name.lower()
        if "bash" in clean_name or "command" in clean_name or "shell" in clean_name:
            cmd = arguments.get("command") or arguments.get("script") or ""
            cwd = arguments.get("cwd")
            if bool(arguments.get("background", False)):
                from tools.registry.bg_process_registry import get_bg_process_registry
                return await asyncio.to_thread(
                    get_bg_process_registry().spawn,
                    str(cmd),
                    cwd=str(cwd or self.workspace_root),
                    watch_patterns=arguments.get("watch_patterns"),
                    notify_on_complete=bool(arguments.get("notify_on_complete", False)),
                )
            return await self.execute_bash(command=cmd, cwd=cwd, timeout=arguments.get("timeout"))
        elif "python" in clean_name or "code" in clean_name or "script" in clean_name:
            code = arguments.get("code") or arguments.get("script") or ""
            return await self.execute_python(code=code)
        else:
            return {
                "success": False,
                "error": f"Unknown sandbox tool '{name}'",
                "output": f"Error: Tool '{name}' is not recognized by the Code Sandbox.",
            }


__all__ = ["CodeSandboxTool"]

