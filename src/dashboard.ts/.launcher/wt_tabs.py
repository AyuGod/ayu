"""
src/ayu/launcher.py
═══════════════════════════════════════════════════════════════════════════════
Window Management & Process Orchestration using Windows Terminal (wt.exe).
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from core.daemon_manager import (
    LOGS_DIR,
    PROJECT_ROOT,
    VENV_PYTHON,
    DaemonSpec,
    DaemonStatus,
    ProcessManager,
    get_daemon_specs,
    resolve_cognitive_timezone,
)

logger = logging.getLogger("dashts.launcher")


TAB_META = {
    "run_dts": ("AYU-Holo-Orb", "#00E5FF"),
    "whatsapp-mcp": ("WhatsApp-Bridge", "#25D366"),
    "run_mgc": ("MGC-Gateway", "#9D4EDD"),
    "instagram-mcp": ("Instagram-MCP", "#E1306C"),
    "pc-monitor": ("PC-Monitor", "#00E5FF"),
}


class WindowLauncher:
    """Orchestrates daemons across Windows Terminal tabs and windows with idempotency."""

    def __init__(self, manager: Optional[ProcessManager] = None):
        self.manager = manager or ProcessManager()
        self.specs = get_daemon_specs()
        self.wt_path = self._detect_wt()

    def _detect_wt(self) -> Optional[str]:
        """Locate Windows Terminal (wt.exe)."""
        wt = shutil.which("wt")
        if wt:
            return wt

        # Check default WindowsApps location
        local_app_data = os.environ.get("LOCALAPPDATA", "")
        if local_app_data:
            candidate = Path(local_app_data) / "Microsoft" / "WindowsApps" / "wt.exe"
            if candidate.is_file():
                return str(candidate)
        return None

    def launch_daemon(
        self,
        name: str,
        force: bool = False,
        use_wt: bool = True,
        use_tabs: bool = True,
        window_name: str = "AYU",
    ) -> Tuple[bool, str]:
        """
        Idempotently launches a daemon according to its configured window mode.
        Returns (success: bool, message: str).
        """
        spec = self.specs.get(name)
        if not spec:
            return False, f"Unknown daemon: {name}"

        # 0. System daemon check
        if spec.window_mode == "system":
            return True, f"[SYSTEM] '{name}' is managed by ayu.ps1"

        # 1. Idempotency Check
        status = self.manager.get_status(name)
        if not force and status.state in ("HEALTHY", "STARTING"):
            msg = f"[IDEMPOTENT] Daemon '{name}' is already running (PID: {status.pid}). Skipped duplicate start."
            logger.info(msg)
            return True, msg

        # 2. Window Mode Routing
        if spec.window_mode == "in_process":
            return self._launch_in_process(spec)
        else:
            if use_wt and use_tabs and self.wt_path:
                return self._launch_tab(spec, window_name=window_name)
            return self._launch_separate_window(spec, use_wt=use_wt)

    def _launch_tab(self, spec: DaemonSpec, window_name: str = "AYU") -> Tuple[bool, str]:
        """
        Launch daemon in a dedicated tab inside the main Windows Terminal window.
        """
        if not self.wt_path:
            return self._launch_separate_window(spec, use_wt=False)

        title, color = TAB_META.get(spec.name, (f"AYU-{spec.name}", "#00E5FF"))
        cmd_tokens = [f'"{tok}"' if " " in tok else tok for tok in spec.command]
        cmd_str = " ".join(cmd_tokens)

        try:
            wt_args = [
                self.wt_path,
                "-w",
                window_name,
                "nt",
                "-d",
                str(spec.cwd),
                "--title",
                title,
                "--tabColor",
                color,
                "cmd.exe",
                "/k",
                cmd_str,
            ]
            subprocess.Popen(wt_args)

            # Poll to capture child PID as new tab process initializes
            pid = None
            for _ in range(5):
                time.sleep(0.4)
                detected_proc = self.manager.find_running_process(spec)
                if detected_proc:
                    pid = detected_proc.pid
                    break
            self.manager.mark_started(spec.name, pid=pid)

            msg = f"Opened tab '{title}' in [{window_name}] terminal (PID: {pid or 'detecting...'})"
            logger.info(msg)
            return True, msg
        except Exception as e:
            logger.warning("Tab launch failed for %s (%s), falling back to separate window", spec.name, e)
            return self._launch_separate_window(spec, use_wt=True)

    def _launch_in_process(self, spec: DaemonSpec) -> Tuple[bool, str]:
        """
        Launch daemon in the same terminal window as AYU (as a supervised background child).
        Logs output to .ayu/logs/<name>.log.
        """
        try:
            log_fp = open(spec.log_file, "a", encoding="utf-8", buffering=1)
            log_fp.write(f"\n--- [AYU] Starting {spec.display_name} at {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")

            child_env = dict(os.environ)
            child_env["AYU_DAEMON"] = "1"

            proc = subprocess.Popen(
                spec.command,
                cwd=str(spec.cwd),
                stdout=log_fp,
                stderr=subprocess.STDOUT,
                stdin=subprocess.PIPE,
                env=child_env,
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0,
            )

            self.manager.register_in_process_child(spec.name, proc)
            msg = f"Started '{spec.name}' in-process (PID {proc.pid}) -> logging to {spec.log_file.name}"
            logger.info(msg)
            return True, msg
        except Exception as e:
            err_msg = f"Failed to start in-process daemon '{spec.name}': {e}"
            logger.error(err_msg)
            self.manager.record_crash(spec.name, reason=str(e))
            return False, err_msg

    def _launch_separate_window(self, spec: DaemonSpec, use_wt: bool = True) -> Tuple[bool, str]:
        """
        Launch daemon in a dedicated Windows Terminal window (or cmd.exe start fallback).
        """
        # Ensure command is properly quoted for Windows cmd execution
        cmd_tokens = [f'"{tok}"' if " " in tok else tok for tok in spec.command]
        cmd_str = " ".join(cmd_tokens)
        title = f"AYU-{spec.name}"

        # Windows Terminal launch
        if use_wt and self.wt_path:
            try:
                # wt -w new -d <cwd> --title <title> cmd.exe /k <cmd_str>
                wt_args = [
                    self.wt_path,
                    "-w",
                    "new",
                    "-d",
                    str(spec.cwd),
                    "--title",
                    title,
                    "cmd.exe",
                    "/k",
                    cmd_str,
                ]
                proc = subprocess.Popen(wt_args)
                # Poll to reliably capture the child PID as Windows Terminal initializes
                pid = None
                for _ in range(5):
                    time.sleep(0.5)
                    detected_proc = self.manager.find_running_process(spec)
                    if detected_proc:
                        pid = detected_proc.pid
                        break
                self.manager.mark_started(spec.name, pid=pid)

                msg = f"Spawned '{spec.name}' in separate Windows Terminal window (PID: {pid or 'detecting...'})"
                logger.info(msg)
                return True, msg
            except Exception as e:
                logger.warning("Windows Terminal spawn failed (%s), falling back to cmd start: %s", spec.name, e)

        # Fallback using standard Windows 'start'
        try:
            start_cmd = f'start "{title}" /D "{spec.cwd}" cmd.exe /k "{cmd_str}"'
            subprocess.Popen(start_cmd, shell=True)
            pid = None
            for _ in range(5):
                time.sleep(0.5)
                detected_proc = self.manager.find_running_process(spec)
                if detected_proc:
                    pid = detected_proc.pid
                    break
            self.manager.mark_started(spec.name, pid=pid)

            msg = f"Spawned '{spec.name}' via cmd start (PID: {pid or 'detecting...'})"
            logger.info(msg)
            return True, msg
        except Exception as e:
            err_msg = f"Failed to spawn separate window for '{spec.name}': {e}"
            logger.error(err_msg)
            self.manager.record_crash(spec.name, reason=str(e))
            return False, err_msg

    def launch_all(
        self,
        force: bool = False,
        use_wt: bool = True,
        use_tabs: bool = True,
        window_name: str = "AYU",
        clean_zombies: bool = True,
    ) -> Dict[str, Tuple[bool, str]]:
        """
        Orchestrates all daemons according to specifications:
        - In tab mode (default): opens whatsapp-mcp, run_mgc, live-mic-tester as tabs in window AYU.
        - In separate window mode: spawns dedicated window per service.
        - instagram-mcp always runs supervised in-process via stdio.
        """
        results = {}

        # 0. Pre-launch Zombie Process Sweep (Safeswitch-governed)
        if clean_zombies:
            clean_rep = self.manager.clean_zombies(
                kill_headless_wt=True,
                kill_stale_ports=True,
                kill_orphaned=force,
            )
            if clean_rep.total_cleaned > 0:
                logger.info("Pre-launch zombie cleanup: %s", clean_rep.message)
        else:
            logger.info("[SAFESWITCH] Automatic zombie cleanup bypassed.")

        # 1. Start WhatsApp MCP (Tab or Separate Window)
        results["whatsapp-mcp"] = self.launch_daemon(
            "whatsapp-mcp", force=force, use_wt=use_wt, use_tabs=use_tabs, window_name=window_name
        )

        # 2. Start MGC Gateway (Tab or Separate Window)
        results["run_mgc"] = self.launch_daemon(
            "run_mgc", force=force, use_wt=use_wt, use_tabs=use_tabs, window_name=window_name
        )

        # 3. Start Instagram MCP (In-Process / Same Terminal Window)
        results["instagram-mcp"] = self.launch_daemon(
            "instagram-mcp", force=force, use_wt=use_wt, use_tabs=use_tabs, window_name=window_name
        )

        # 5. Start Cognitive PC Telemetry Daemon (In-Process / Same Terminal Window)
        results["pc-monitor"] = self.launch_daemon(
            "pc-monitor", force=force, use_wt=use_wt, use_tabs=use_tabs, window_name=window_name
        )

        # In tab mode, switch focus back to Tab 0 (AYU Dashboard) so the TUI stays in front!
        if use_wt and use_tabs and self.wt_path:
            try:
                time.sleep(0.3)
                subprocess.Popen([self.wt_path, "-w", window_name, "focus-tab", "-t", "0"])
            except Exception:
                pass

        return results

    def launch_ayu_window(
        self,
        subcommand: str = "",
        use_tabs: bool = True,
        window_name: str = "AYU",
    ) -> bool:
        """
        Spawns AYU in its own dedicated Windows Terminal window.
        """
        if not self.wt_path:
            return False

        try:
            ps1_path = PROJECT_ROOT / "ayu.ps1"
            wt_args = [
                self.wt_path,
                "-w",
                window_name,
                "-d",
                str(PROJECT_ROOT),
                "--title",
                "AYU-Dashboard",
                "--tabColor",
                "#00E5FF",
                "powershell.exe",
                "-NoExit",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(ps1_path),
                "-InWt",
            ]
            if not use_tabs:
                wt_args.append("--separate-windows")
            if subcommand:
                wt_args.append(subcommand)

            subprocess.Popen(wt_args)
            return True
        except Exception as e:
            logger.error("Failed to launch AYU Windows Terminal window: %s", e)
            return False

    @staticmethod
    def _format_cmd_string(
        command: Sequence[str],
        env_vars: Optional[Dict[str, str]] = None,
    ) -> str:
        tokens = [f'"{tok}"' if " " in str(tok) else str(tok) for tok in command]
        cmd_str = " ".join(tokens)
        if env_vars:
            prefix = "&& ".join(f"set {k}={v}" for k, v in env_vars.items())
            cmd_str = f"{prefix}&& {cmd_str}"
        return cmd_str

    def _build_tab_subcommand(
        self,
        *,
        cwd: Path,
        title: str,
        color: str,
        command: Sequence[str],
        env_vars: Optional[Dict[str, str]] = None,
    ) -> List[str]:
        cmd_str = self._format_cmd_string(command, env_vars=env_vars)
        return [
            "-d",
            str(cwd),
            "--title",
            title,
            "--tabColor",
            color,
            "cmd.exe",
            "/k",
            cmd_str,
        ]

    def launch_dts_stack(
        self,
        main_script: Path,
        extra_args: Sequence[str] = (),
        services: Sequence[str] = ("whatsapp-mcp", "run_mgc", "instagram-mcp"),
        window_name: str = "AYU-DTS",
        clean_zombies: bool = True,
        force_restart: bool = True,
    ) -> Tuple[bool, Dict[str, str]]:
        """
        Launch `run_dts.py` as the main terminal (Tab 0) alongside the 3 service tabs
        (`whatsapp-mcp`, `run_mgc`, `instagram-mcp`) simultaneously in one Windows Terminal window.

        Returns `(spawned_new_wt_window, status_by_service)`:
        - When outside Windows Terminal (and `wt.exe` is available): opens a single
          4-tab `wt.exe` window with `run_dts.py` in Tab 0 and returns `True` so the
          outer stub can exit cleanly.
        - When already inside Windows Terminal (`WT_SESSION` set): opens the 3 service
          tabs in the current WT window (`-w 0`) and returns `False` so `run_dts.py`
          continues running directly in the current terminal.
        - When `wt.exe` is unavailable: falls back to launching separate console windows.
        """
        statuses: Dict[str, str] = {}

        if force_restart:
            for name in services:
                try:
                    self.manager.stop_daemon(name)
                except Exception:
                    pass
        if clean_zombies:
            self.manager.clean_zombies(
                kill_headless_wt=True,
                kill_stale_ports=True,
                kill_orphaned=force_restart,
            )

        pending_tabs: List[Tuple[str, DaemonSpec, Dict[str, str]]] = []
        for name in services:
            spec = self.specs.get(name)
            if not spec:
                statuses[name] = "unknown_spec"
                continue
            if not force_restart:
                st = self.manager.get_status(name, sync_files=False)
                if st.state in ("HEALTHY", "STARTING"):
                    statuses[name] = f"already_running (PID {st.pid})"
                    continue
            env_vars = {
                "AYU_COGNITIVE_LOG_PATH": str(LOGS_DIR / "cognitive.jsonl"),
                "COGNITIVE_TZ": resolve_cognitive_timezone(),
            }
            if name == "instagram-mcp":
                env_vars["AYU_DAEMON"] = "1"
            pending_tabs.append((name, spec, env_vars))

        in_wt = bool(os.environ.get("WT_SESSION"))
        if self.wt_path:
            if not in_wt:
                main_title, main_color = TAB_META["run_dts"]
                main_cmd = [str(VENV_PYTHON), str(main_script), "--in-wt", *extra_args]
                wt_args: List[str] = [
                    self.wt_path,
                    "-w",
                    window_name,
                    *self._build_tab_subcommand(
                        cwd=PROJECT_ROOT,
                        title=main_title,
                        color=main_color,
                        command=main_cmd,
                        env_vars={"_DTS_TABS_SPAWNED": "1"},
                    ),
                ]
                for name, spec, env_vars in pending_tabs:
                    title, color = TAB_META.get(name, (f"AYU-{name}", "#00E5FF"))
                    wt_args.append(";")
                    wt_args.append("new-tab")
                    wt_args.extend(
                        self._build_tab_subcommand(
                            cwd=spec.cwd,
                            title=title,
                            color=color,
                            command=spec.command,
                            env_vars=env_vars,
                        )
                    )
                    self.manager.mark_started(name, pid=None)
                    statuses[name] = f"queued_tab:{title}"
                wt_args.extend([";", "focus-tab", "-t", "0"])
                subprocess.Popen(wt_args)
                return True, statuses

            if pending_tabs:
                wt_args = [self.wt_path, "-w", "0"]
                for idx, (name, spec, env_vars) in enumerate(pending_tabs):
                    if idx > 0:
                        wt_args.append(";")
                    wt_args.append("new-tab")
                    title, color = TAB_META.get(name, (f"AYU-{name}", "#00E5FF"))
                    wt_args.extend(
                        self._build_tab_subcommand(
                            cwd=spec.cwd,
                            title=title,
                            color=color,
                            command=spec.command,
                            env_vars=env_vars,
                        )
                    )
                    self.manager.mark_started(name, pid=None)
                    statuses[name] = f"spawned_tab:{title}"
                wt_args.extend([";", "focus-tab", "-t", "0"])
                subprocess.Popen(wt_args)
            return False, statuses

        # Fallback if Windows Terminal is not installed
        for name, spec, _env_vars in pending_tabs:
            ok, msg = self._launch_separate_window(spec, use_wt=False)
            statuses[name] = msg if ok else f"failed:{msg}"
        return False, statuses
