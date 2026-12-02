"""
src/dashboard.ts/.launcher/cli/main.py
═══════════════════════════════════════════════════════════════════════════════
Unified CLI for:
  - `doctor`  : Run AyuDoctor system & daemon health diagnostics
  - `status`  : Show live status of all managed daemons
  - `logs`    : View or tail (`-f`) logs for one daemon or all daemons together
  - `start` / `stop` / `restart` : Manage headless daemon processes
"""

from __future__ import annotations

import argparse
import difflib
import importlib.util
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, Optional, Sequence

from rich.console import Console
from rich.table import Table
from rich.text import Text

# Ensure `src/` is on sys.path when executed directly as a script
_THIS_FILE = Path(__file__).resolve()
_LAUNCHER_DIR = _THIS_FILE.parent.parent
_PROJECT_ROOT = _LAUNCHER_DIR.parent.parent.parent
_SRC_DIR = _PROJECT_ROOT / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from core.config import LOGS_DIR  # noqa: E402
from core.daemon_manager import ProcessManager, get_daemon_specs  # noqa: E402

# Load parent `.launcher` package cleanly despite leading dot in folder name
if "dts_launcher" not in sys.modules:
    _spec = importlib.util.spec_from_file_location(
        "dts_launcher",
        str(_LAUNCHER_DIR / "__init__.py"),
        submodule_search_locations=[str(_LAUNCHER_DIR)],
    )
    if _spec is not None and _spec.loader is not None:
        _mod = importlib.util.module_from_spec(_spec)
        sys.modules["dts_launcher"] = _mod
        _spec.loader.exec_module(_mod)

AyuDoctor = sys.modules["dts_launcher"].AyuDoctor  # noqa: E402
ensure_global_shims = sys.modules["dts_launcher"].ensure_global_shims  # noqa: E402

console = Console()

SERVICE_COLORS: Dict[str, str] = {
    "cognitive.jsonl": "bright_cyan",
    "whatsapp-mcp": "green",
    "run_mgc": "magenta",
    "instagram-mcp": "bright_red",
    "pc-monitor": "cyan",
    "ayu-boot": "yellow",
}

TAB_SERVICE_MAP: Dict[int, str] = {
    0: "cognitive.jsonl",
    1: "whatsapp-mcp",
    2: "run_mgc",
    3: "instagram-mcp",
    4: "pc-monitor",
}


def _resolve_log_files(service: Optional[str], tab: Optional[int] = None) -> Dict[str, Path]:
    if tab is not None:
        service = TAB_SERVICE_MAP[tab]
    elif service is not None and service.isdigit():
        idx = int(service)
        if idx not in TAB_SERVICE_MAP:
            valid_tabs = ", ".join(f"{k}={v}" for k, v in TAB_SERVICE_MAP.items())
            raise ValueError(f"Invalid log index '{service}'. Valid indices: {valid_tabs}")
        service = TAB_SERVICE_MAP[idx]

    specs = get_daemon_specs()
    if service and service != "all":
        spec = specs.get(service)
        if spec:
            return {service: spec.log_file}
        candidate = LOGS_DIR / (service if service.endswith((".log", ".jsonl")) else f"{service}.log")
        if candidate.is_file():
            return {service: candidate}
        valid_names = ", ".join([*specs.keys(), "cognitive.jsonl", "all", "0..4"])
        raise ValueError(f"Unknown log target '{service}'. Valid targets: {valid_names}")
    return {name: spec.log_file for name, spec in specs.items()}


def cmd_doctor() -> int:
    return AyuDoctor().print_report()


def cmd_setup(*, check_only: bool = False) -> int:
    from dts_launcher.bootstrap import run_onboarding_preflight

    res = run_onboarding_preflight(check_only=check_only)
    m = res["models"]
    console.print(
        f"[bold cyan]Models ready:[/bold cyan] {len(m['present']) + len(m['downloaded'])} "
        f"(present={len(m['present'])}, downloaded={len(m['downloaded'])}, missing={len(m['missing'])})"
    )
    return 0 if m["all_ready"] else 1


def cmd_install_global() -> int:
    res = ensure_global_shims(force=True)
    updated = ", ".join(res["updated"]) if res["updated"] else "already up to date"
    console.print(f"[bold green]✔ Global 'ayu' shims ready[/bold green] in [cyan]{res['bin_dir']}[/cyan] ({updated})")
    if res["path_added"]:
        console.print("[yellow]Added ~/.local/bin to User PATH (open a new terminal if not yet active).[/yellow]")
    return 0


def cmd_status() -> int:
    mgr = ProcessManager()
    statuses = mgr.get_all_statuses()
    table = Table(title="[bold cyan]AYU DAEMON STATUS[/bold cyan]", border_style="cyan", expand=True)
    table.add_column("Daemon", style="bold white", width=18)
    table.add_column("State", width=12, justify="center")
    table.add_column("PID", width=8, justify="right")
    table.add_column("Port", width=10, justify="center")
    table.add_column("CPU / RAM", width=16, justify="right")
    table.add_column("Condition", style="dim white")

    for name, st in statuses.items():
        color = "green" if st.state == "HEALTHY" else "red" if st.state == "CRASHED" else "yellow"
        port_txt = f"{st.port} ({'OPEN' if st.port_open else 'CLOSED'})" if st.port else "-"
        res_txt = f"{st.cpu_percent:.1f}% / {st.memory_mb:.1f}MB" if st.pid else "-"
        table.add_row(
            name,
            f"[bold {color}]{st.state}[/bold {color}]",
            str(st.pid or "-"),
            port_txt,
            res_txt,
            st.working_condition,
        )

    console.print(table)
    return 0


def _print_log_line(name: str, line: str, color: str) -> None:
    msg = Text(f"[{name}] ", style=f"bold {color}")
    msg.append(line)
    console.print(msg, highlight=False)


def cmd_logs(
    service: Optional[str],
    *,
    tab: Optional[int] = None,
    lines: int = 30,
    follow: bool = False,
) -> int:
    try:
        log_map = _resolve_log_files(service, tab=tab)
    except ValueError as exc:
        console.print(f"[bold red]Error:[/bold red] {exc}")
        return 2

    # Print initial tail for each selected log
    offsets: Dict[str, int] = {}
    for name, path in log_map.items():
        color = SERVICE_COLORS.get(name, "white")
        if not path.is_file():
            console.print(f"[bold {color}]\\[{name}][/bold {color}] [dim]Log file not created yet ({path.name})[/dim]")
            offsets[name] = 0
            continue
        try:
            content = path.read_text(encoding="utf-8", errors="ignore")
            tail_lines = content.splitlines()[-lines:] if lines > 0 else []
            for line in tail_lines:
                _print_log_line(name, line, color)
            offsets[name] = path.stat().st_size
        except Exception as exc:
            _print_log_line(name, f"Read error: {exc}", "red")
            offsets[name] = 0

    if not follow:
        return 0

    console.print("[dim]Streaming live daemon logs (Ctrl+C to stop)...[/dim]")
    try:
        while True:
            had_data = False
            for name, path in log_map.items():
                if not path.is_file():
                    continue
                try:
                    size = path.stat().st_size
                    prev = offsets.get(name, 0)
                    if size < prev:
                        prev = 0  # file truncated/rotated
                    if size > prev:
                        with open(path, "r", encoding="utf-8", errors="ignore") as fp:
                            fp.seek(prev)
                            chunk = fp.read()
                            offsets[name] = fp.tell()
                        for line in chunk.splitlines():
                            if line.strip():
                                color = SERVICE_COLORS.get(name, "white")
                                _print_log_line(name, line, color)
                                had_data = True
                except Exception:
                    pass
            if not had_data:
                time.sleep(0.4)
    except KeyboardInterrupt:
        console.print("\n[dim]Stopped log stream.[/dim]")
        return 0


def cmd_lifecycle(action: str, target: str) -> int:
    mgr = ProcessManager()
    services = ("whatsapp-mcp", "run_mgc", "instagram-mcp", "pc-monitor") if target == "all" else (target,)
    if action == "start":
        res = mgr.launch_headless_services(services)
        for k, v in res.items():
            console.print(f"[cyan]{k}[/cyan]: {v}")
    elif action == "stop":
        for svc in services:
            ok = mgr.stop_daemon(svc)
            console.print(f"[cyan]{svc}[/cyan]: {'stopped' if ok else 'not running'}")
    elif action == "restart":
        for svc in services:
            mgr.stop_daemon(svc)
        res = mgr.launch_headless_services(services, clean_zombies=False)
        for k, v in res.items():
            console.print(f"[cyan]{k}[/cyan]: {v}")
    return 0


LAUNCH_FLAGS = frozenset({
    "--tabs", "-tabs",
    "--no-tabs", "-notabs",
    "--no-services", "-noservices",
    "--no-wt", "-nowt",
    "--in-wt", "-inwt",
    "--separate-windows", "-separatewindows",
    "--no-clean", "-noclean",
    "--keep-zombies", "-keepzombies",
    "--clean", "--clean-zombies", "-cleanzombies",
    "--setup-only", "-setuponly",
    "--skip-dependencies", "-skipdependencies",
})


_PS1_SWITCH_MAP = {
    "--tabs": "-Tabs",
    "-tabs": "-Tabs",
    "--no-wt": "-NoWt",
    "-nowt": "-NoWt",
    "--in-wt": "-InWt",
    "-inwt": "-InWt",
    "--separate-windows": "-SeparateWindows",
    "-separatewindows": "-SeparateWindows",
    "--no-clean": "-NoClean",
    "-noclean": "-NoClean",
    "--keep-zombies": "-KeepZombies",
    "-keepzombies": "-KeepZombies",
    "--clean": "-CleanZombies",
    "--clean-zombies": "-CleanZombies",
    "-cleanzombies": "-CleanZombies",
    "--setup-only": "-SetupOnly",
    "-setuponly": "-SetupOnly",
    "--skip-dependencies": "-SkipDependencies",
    "-skipdependencies": "-SkipDependencies",
}


def cmd_launch(extra_args: Sequence[str]) -> int:
    """Delegate AYU app launch to ayu.ps1 with translated PowerShell switches."""
    ps1_path = _LAUNCHER_DIR / "ayu.ps1"
    shell = shutil.which("pwsh") or shutil.which("powershell") or "powershell"
    ps_args = []
    for arg in extra_args:
        mapped = _PS1_SWITCH_MAP.get(arg.lower())
        ps_args.append(mapped if mapped is not None else arg)
    cmd = [shell, "-ExecutionPolicy", "Bypass", "-File", str(ps1_path), "-ProjectRoot", str(_PROJECT_ROOT), *ps_args]
    return subprocess.call(cmd, cwd=str(_PROJECT_ROOT))


class _DynamicAyuParser(argparse.ArgumentParser):
    """ArgumentParser with typo suggestions and clean non-zero exits (never launches AYU on errors)."""

    def error(self, message: str) -> None:  # type: ignore[override]
        console.print(f"[bold red]Error:[/bold red] {message}")
        # Suggest closest command if first token looks like a mistyped subcommand
        sub_actions = [a for a in self._actions if isinstance(a, argparse._SubParsersAction)]
        choices = list(sub_actions[0].choices.keys()) if sub_actions else []
        bad_token = next((tok for tok in sys.argv[1:] if not tok.startswith("-")), "")
        if bad_token and choices:
            matches = difflib.get_close_matches(bad_token.lower(), choices, n=2, cutoff=0.5)
            if matches:
                console.print(f"[yellow]Did you mean:[/yellow] [bold cyan]{', '.join(matches)}[/bold cyan]?")
        console.print("[dim]Run 'ayu --help' to see all available commands and flags.[/dim]")
        raise SystemExit(2)


def build_parser() -> argparse.ArgumentParser:
    parser = _DynamicAyuParser(
        prog="ayu",
        description="A.Y.U. CLI — Launch, Diagnostics, Daemon Control & Live Log Tailing",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("launch", help="Launch A.Y.U. Holo Orb (accepts --tabs, --no-wt, --no-services, etc.)")
    sub.add_parser("doctor", help="Run AyuDoctor environment & daemon diagnostics")
    sub.add_parser("setup", help="Initialize .env from .env.example, download missing models & guide setup")
    p_models = sub.add_parser("models", help="Verify and download missing local AI models (.config/models/)")
    p_models.add_argument("--check", action="store_true", help="Check only without downloading")
    sub.add_parser("status", help="Show live status table for all managed daemons")
    sub.add_parser("install-global", help="Install/refresh global `ayu` CLI shims in ~/.local/bin")
    sub.add_parser("help", help="Show this help message and exit")

    p_logs = sub.add_parser("logs", help="View or tail logs for one daemon, tab (0-4), or all daemons")
    p_logs.add_argument("service", nargs="?", default="all", help="Daemon name, tab index (0-4), or 'all'")
    p_logs.add_argument("-t", "--tab", type=int, choices=[0, 1, 2, 3, 4], default=None, help="Tail specific tab: 0=cognitive.jsonl, 1=whatsapp-mcp, 2=run_mgc, 3=instagram-mcp, 4=pc-monitor")
    p_logs.add_argument("-n", "--lines", type=int, default=30, help="Initial tail lines per daemon (default: 30)")
    p_logs.add_argument("-f", "--follow", action="store_true", help="Follow/stream live log updates")

    p_tail = sub.add_parser(
        "tail",
        help="Live-stream (tail -f) logs by index 0-4 (0=cognitive, 1=whatsapp, 2=mgc, 3=instagram, 4=pc-monitor) or 'all'",
    )
    p_tail.add_argument("target", nargs="?", default="all", help="Tab index (0-4), daemon name, or 'all'")
    p_tail.add_argument("-n", "--lines", type=int, default=30, help="Initial tail lines (default: 30)")
    p_tail.add_argument("--no-follow", action="store_true", help="Print tail and exit without following")

    valid_daemons = [*get_daemon_specs().keys(), "all"]
    for act in ("start", "stop", "restart"):
        p_act = sub.add_parser(act, help=f"{act.capitalize()} one or all headless daemons")
        p_act.add_argument("target", nargs="?", default="all", choices=valid_daemons, help="Daemon name or 'all'")

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)

    # Allow `ayu --tabs` / `ayu --no-wt` etc. directly as launch flags when no subcommand is given
    if raw_args and raw_args[0].lower() in LAUNCH_FLAGS:
        invalid = [a for a in raw_args if a.startswith("-") and a.lower() not in LAUNCH_FLAGS]
        if invalid:
            console.print(f"[bold red]Error:[/bold red] Unknown launch flag(s): {', '.join(invalid)}")
            console.print(f"[dim]Valid launch flags: {', '.join(sorted(LAUNCH_FLAGS))}[/dim]")
            return 2
        return cmd_launch(raw_args)

    if raw_args and raw_args[0].lower() in ("launch", "run", "ui", "dashboard"):
        return cmd_launch(raw_args[1:])

    parser = build_parser()
    args = parser.parse_args(raw_args)
    if args.command == "help":
        parser.print_help()
        return 0
    if args.command == "doctor":
        return cmd_doctor()
    if args.command == "setup":
        return cmd_setup(check_only=False)
    if args.command == "models":
        return cmd_setup(check_only=bool(args.check))
    if args.command == "status":
        return cmd_status()
    if args.command == "install-global":
        return cmd_install_global()
    if args.command == "logs":
        return cmd_logs(args.service, tab=args.tab, lines=args.lines, follow=args.follow)
    if args.command == "tail":
        return cmd_logs(args.target, lines=args.lines, follow=not args.no_follow)
    if args.command in ("start", "stop", "restart"):
        return cmd_lifecycle(args.command, args.target)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
