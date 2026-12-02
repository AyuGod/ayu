"""
src/ayu/doctor.py
═══════════════════════════════════════════════════════════════════════════════
CLI Doctor: Comprehensive diagnostic engine for daemons, crashed states & prerequisites.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from core.daemon_manager import (
    LOGS_DIR,
    PROJECT_ROOT,
    VENV_PYTHON,
    ProcessManager,
    get_daemon_specs,
)


@dataclass
class DiagnosticItem:
    category: str
    target: str
    status: str  # "PASS", "WARN", "FAIL", "CRASHED"
    details: str
    action: str = ""


class AyuDoctor:
    """Diagnostic suite to detect crashed daemons, configuration gaps, and environment health."""

    def __init__(self, manager: Optional[ProcessManager] = None):
        self.manager = manager or ProcessManager()
        self.specs = get_daemon_specs()
        self.console = Console()

    def run_diagnostics(self) -> List[DiagnosticItem]:
        """Runs all diagnostic checks and returns the list of results."""
        items: List[DiagnosticItem] = []

        # 1. Environment & Python checks
        uv_exe = shutil.which("uv") or (
            str(Path.home() / ".local" / "bin" / "uv.exe")
            if (Path.home() / ".local" / "bin" / "uv.exe").is_file()
            else None
        )
        if uv_exe:
            items.append(
                DiagnosticItem(
                    category="Environment",
                    target="uv Package Manager",
                    status="PASS",
                    details=f"uv detected at {uv_exe}",
                )
            )
        else:
            items.append(
                DiagnosticItem(
                    category="Environment",
                    target="uv Package Manager",
                    status="WARN",
                    details="uv not found on PATH; launcher will auto-install uv or fall back to pip.",
                    action="Install uv: irm https://astral.sh/uv/install.ps1 | iex",
                )
            )

        if VENV_PYTHON.is_file():
            items.append(
                DiagnosticItem(
                    category="Environment",
                    target="Python Virtualenv",
                    status="PASS",
                    details=f"Python interpreter verified at {VENV_PYTHON}",
                )
            )
        else:
            items.append(
                DiagnosticItem(
                    category="Environment",
                    target="Python Virtualenv",
                    status="FAIL",
                    details=f"Missing virtualenv interpreter at {VENV_PYTHON}",
                    action="Run: uv sync (or .\\src\\.launcher\\ayu.bat)",
                )
            )

        # 2. Windows Terminal check
        wt = shutil.which("wt")
        local_app_data = os.environ.get("LOCALAPPDATA", "")
        if not wt and local_app_data:
            cand = Path(local_app_data) / "Microsoft" / "WindowsApps" / "wt.exe"
            if cand.is_file():
                wt = str(cand)

        if wt:
            items.append(
                DiagnosticItem(
                    category="Orchestration",
                    target="Windows Terminal (wt.exe)",
                    status="PASS",
                    details=f"Windows Terminal detected at {wt}",
                )
            )
        else:
            items.append(
                DiagnosticItem(
                    category="Orchestration",
                    target="Windows Terminal (wt.exe)",
                    status="WARN",
                    details="Windows Terminal not found on PATH; fallback to cmd.exe will be used.",
                    action="Install Windows Terminal from Microsoft Store or Winget: winget install Microsoft.WindowsTerminal",
                )
            )

        # Check for Headless Windows Terminal instances
        from core.daemon_manager import find_headless_terminal_pids
        headless_wt = find_headless_terminal_pids()
        if headless_wt:
            items.append(
                DiagnosticItem(
                    category="Orchestration",
                    target="Headless Windows Terminal",
                    status="WARN",
                    details=f"Detected {len(headless_wt)} headless WindowsTerminal process(es) without a window (PIDs: {headless_wt})",
                    action="Run: ayu clean",
                )
            )

        # 3. Global Accessibility check
        local_bin_ayu = Path.home() / ".local" / "bin" / "ayu.cmd"
        in_path = any("local\\bin" in p.lower() for p in os.environ.get("PATH", "").split(";"))
        if local_bin_ayu.is_file() and in_path:
            items.append(
                DiagnosticItem(
                    category="Accessibility",
                    target="Global 'ayu' Command",
                    status="PASS",
                    details=f"Globally accessible via {local_bin_ayu} in system PATH",
                )
            )
        else:
            items.append(
                DiagnosticItem(
                    category="Accessibility",
                    target="Global 'ayu' Command",
                    status="WARN",
                    details=f"Global shim missing or PATH not loaded ({local_bin_ayu})",
                    action="Run: ayu install-global",
                )
            )

        # 4. Check each Daemon's status, crashes, and ports
        statuses = self.manager.get_all_statuses()

        for name, spec in self.specs.items():
            st = statuses.get(name)
            if not st:
                continue

            if spec.window_mode == "system":
                if spec.log_file.is_file():
                    items.append(
                        DiagnosticItem(
                            category="System Preflight",
                            target=name,
                            status="PASS",
                            details=f"Host pre-flight log verified ({spec.log_file.name})",
                        )
                    )
                else:
                    items.append(
                        DiagnosticItem(
                            category="System Preflight",
                            target=name,
                            status="WARN",
                            details="No boot log detected yet; will be recorded on next ayu startup.",
                        )
                    )
                continue

            # Binary / Target existence check
            cmd_target = Path(spec.command[0])
            target_exists = cmd_target.is_file() or shutil.which(spec.command[0]) is not None
            if not target_exists:
                items.append(
                    DiagnosticItem(
                        category="Daemon Prereq",
                        target=name,
                        status="FAIL",
                        details=f"Executable or script missing: {cmd_target}",
                        action=f"Verify files under {spec.cwd}",
                    )
                )
                continue

            # Daemon Health / Crash Analysis
            if st.state == "HEALTHY":
                port_str = f" [Port {st.port}: OPEN]" if st.port else ""
                items.append(
                    DiagnosticItem(
                        category="Daemon Health",
                        target=name,
                        status="PASS",
                        details=f"Running (PID {st.pid}){port_str} - Uptime: {int(st.uptime_seconds)}s, CPU: {st.cpu_percent}%, RAM: {st.memory_mb} MB",
                    )
                )
            elif st.state == "STARTING":
                items.append(
                    DiagnosticItem(
                        category="Daemon Health",
                        target=name,
                        status="WARN",
                        details=f"Process is currently warming up (PID {st.pid})",
                        action="Allow 5-10 seconds for service socket initialization.",
                    )
                )
            elif st.state == "DEGRADED":
                items.append(
                    DiagnosticItem(
                        category="Daemon Health",
                        target=name,
                        status="WARN",
                        details=f"Process alive (PID {st.pid}) but port {st.port} is unreachable.",
                        action=f"Inspect log: {spec.log_file} or run: ayu restart --daemon {name}",
                    )
                )
            elif st.state == "CRASHED":
                log_tail = self._get_recent_log_tail(spec.log_file)
                items.append(
                    DiagnosticItem(
                        category="Daemon Health",
                        target=name,
                        status="CRASHED",
                        details=f"Daemon terminated unexpectedly. Exit code: {st.exit_code or 'Unknown'}. {log_tail}",
                        action=f"Inspect log at {spec.log_file} and run: ayu restart --daemon {name}",
                    )
                )
            else:  # STOPPED
                items.append(
                    DiagnosticItem(
                        category="Daemon Health",
                        target=name,
                        status="WARN",
                        details="Daemon is currently stopped (not running).",
                        action=f"Start with: ayu start --daemon {name}",
                    )
                )

        # 5. .env & Local AI Models Check
        try:
            from .bootstrap import ensure_all_models, ensure_env_initialized

            env_info = ensure_env_initialized(PROJECT_ROOT)
            if env_info.get("has_frontend_key"):
                items.append(
                    DiagnosticItem(
                        category="Configuration",
                        target="Frontend Live AI",
                        status="PASS",
                        details="GEMINI_API_KEY_MAIN is configured for Holo-Orb voice/chat.",
                    )
                )
            else:
                items.append(
                    DiagnosticItem(
                        category="Configuration",
                        target="Frontend Live AI",
                        status="FAIL",
                        details="Missing GEMINI_API_KEY_MAIN in .env (required to talk to AYU).",
                        action="Add GEMINI_API_KEY_MAIN=... to .env or run `ayu setup`.",
                    )
                )

            if env_info["has_llm_key"]:
                provs = ", ".join(env_info["configured_providers"])
                items.append(
                    DiagnosticItem(
                        category="Configuration",
                        target="DevAgent Providers",
                        status="PASS",
                        details=f"Active DevAgent provider(s): {provs}",
                    )
                )
            else:
                items.append(
                    DiagnosticItem(
                        category="Configuration",
                        target="DevAgent Providers",
                        status="WARN",
                        details="No DevAgent LLM provider key configured in .env.",
                        action="Add GEMINI_API_KEY, CLOUDFLARE_API_KEY, OPENROUTER_API_KEY, or GROQ_API_KEY to .env.",
                    )
                )

            model_info = ensure_all_models(download=False, quiet=True)
            if model_info["all_ready"]:
                items.append(
                    DiagnosticItem(
                        category="Local Models",
                        target="ONNX & MediaPipe",
                        status="PASS",
                        details=f"All {len(model_info['present'])} local model(s) verified in .config/models/.",
                    )
                )
            else:
                missing_list = ", ".join(model_info["missing"])
                items.append(
                    DiagnosticItem(
                        category="Local Models",
                        target="ONNX & MediaPipe",
                        status="WARN",
                        details=f"Missing local model(s): {missing_list}",
                        action="Run: ayu models",
                    )
                )
        except Exception as exc:
            items.append(
                DiagnosticItem(
                    category="Configuration",
                    target="Preflight Check",
                    status="WARN",
                    details=f"Could not inspect .env/models: {exc}",
                )
            )

        return items

    def _get_recent_log_tail(self, log_path: Path, max_lines: int = 2) -> str:
        """Extract last non-empty lines from log for diagnostic context."""
        if not log_path.is_file():
            return "No log file found."
        try:
            lines = [l.strip() for l in log_path.read_text(encoding="utf-8", errors="ignore").splitlines() if l.strip()]
            if lines:
                return "Last log: " + " | ".join(lines[-max_lines:])
        except Exception:
            pass
        return "Log file empty or unreadable."

    def print_report(self) -> int:
        """Renders the diagnostic table and returns 0 (healthy) or 1 (issues found)."""
        diagnostics = self.run_diagnostics()

        table = Table(
            title="[bold cyan]AYU SYSTEM & DAEMON DIAGNOSTICS[/bold cyan]",
            border_style="cyan",
            header_style="bold white on navy_blue",
            expand=True,
        )
        table.add_column("Category", style="cyan", ratio=1)
        table.add_column("Component", style="white", ratio=1)
        table.add_column("Status", ratio=1, justify="center")
        table.add_column("Findings & Metrics", style="dim white", ratio=3)
        table.add_column("Action / Fix", style="yellow", ratio=2)

        has_failures = False
        has_crashes = False

        for diag in diagnostics:
            if diag.status == "PASS":
                status_badge = "[bold green]✔ HEALTHY[/bold green]"
            elif diag.status == "WARN":
                status_badge = "[bold yellow]▲ WARNING[/bold yellow]"
            elif diag.status == "CRASHED":
                status_badge = "[bold red on black]✖ CRASHED[/bold red on black]"
                has_crashes = True
                has_failures = True
            else:
                status_badge = "[bold red]✖ FAILED[/bold red]"
                has_failures = True

            table.add_row(
                diag.category,
                diag.target,
                status_badge,
                diag.details,
                diag.action or "[dim]-[/dim]",
            )

        self.console.print()
        self.console.print(table)
        self.console.print()

        if has_crashes:
            self.console.print(
                Panel(
                    "[bold red]CRITICAL: One or more managed daemons have CRASHED.[/bold red]\n"
                    "Use [bold cyan]ayu restart[/bold cyan] to auto-heal, or inspect individual logs in [bold].ayu/logs/[/bold].",
                    border_style="red",
                )
            )
            return 1
        elif has_failures:
            self.console.print(
                Panel(
                    "[bold yellow]WARNING: Some environment prerequisites or daemons are missing or failed.[/bold yellow]",
                    border_style="yellow",
                )
            )
            return 1
        else:
            self.console.print(
                Panel(
                    "[bold green]ALL SYSTEMS OPERATIONAL: All prerequisites and daemons are healthy.[/bold green]",
                    border_style="green",
                )
            )
            return 0

