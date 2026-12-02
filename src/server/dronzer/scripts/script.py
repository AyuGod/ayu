#!/data/data/com.termux/files/usr/bin/env python3
"""
DRONZER Termux Boot & Dual-Terminal Supervisor (Version 2.0).

Manages persistent Termux background terminals with WakeLock:
  1. Terminal 1 (`dronzer_server`): Logs into Debian via `proot-distro`, enters
     `dronzer-vps`, and runs the DRONZER launcher (`./dronzer` / `python3 main.py`).
  2. Terminal 2 (`dronzer_tunnel`): Runs `cloudflared tunnel run --token ...`
     with automatic network-recovery restarts.
  3. SSH Watchdog (`ssh_bg`): Preserves auto-reconnecting local SSH access on port 8022.

Placement:
  /data/data/com.termux/files/home/.termux/boot/script.py  (chmod +x)

Usage:
  python script.py           # Ensure all services + launch SSH watchdog
  python script.py --boot    # Headless boot entrypoint (starts all tmux sessions)
  python script.py --split   # Open a 2-pane live tmux view (Server + Tunnel)
  python script.py --status  # Print status of wake-lock and running terminals
"""

import os
import shlex
import shutil
import socket
import subprocess
import sys
import time

# ── Configuration ─────────────────────────────────────────────────────────────
PASSWORD = os.environ.get("DRONZER_SSH_PASS", "")
PORT = os.environ.get("DRONZER_SSH_PORT", "8022")
CHECK_INTERVAL = 3

PROOT_DISTRO = os.environ.get("DRONZER_PROOT_DISTRO", "debian")
VPS_DIR = os.environ.get("DRONZER_VPS_DIR", "dronzer-vps")

CLOUDFLARED_TOKEN = os.environ.get("DRONZER_CF_TOKEN", "")

SESSION_SERVER = "dronzer_server"
SESSION_TUNNEL = "dronzer_tunnel"
SESSION_SSH = "ssh_bg"
SESSION_SPLIT = "dronzer_split"


# ── System & WakeLock Helpers ─────────────────────────────────────────────────

def acquire_wakelock() -> None:
    """Acquires Android CPU wake lock via Termux API."""
    if shutil.which("termux-wake-lock"):
        subprocess.run(["termux-wake-lock"], stderr=subprocess.DEVNULL)
        print("[OK] Termux wake-lock acquired.")
    else:
        print("[!] termux-wake-lock not found; continuing without wake-lock.")


def ensure_packages() -> None:
    """Ensures required Termux packages are installed."""
    for pkg in ("tmux", "sshpass", "proot-distro"):
        if not shutil.which(pkg):
            print(f"[*] Installing missing package: {pkg}...")
            subprocess.run(["pkg", "install", pkg, "-y"], check=False)


def check_termux_boot() -> bool:
    """Checks whether Termux:Boot companion app is installed."""
    try:
        output = subprocess.check_output(
            ["pm", "list", "packages", "com.termux.boot"],
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        is_installed = "package:com.termux.boot" in output
    except Exception:
        is_installed = os.path.exists("/data/data/com.termux.boot")

    if not is_installed:
        print("[!] Termux:Boot is NOT installed (required only for Android power-on auto-start).")
        return False

    if not os.path.exists("/data/data/com.termux.boot"):
        subprocess.run(
            ["monkey", "-p", "com.termux.boot", "-c", "android.intent.category.LAUNCHER", "1"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    else:
        print("[OK] Termux:Boot is installed and ready.")
    return True


def tmux_session_exists(session_name: str) -> bool:
    """Checks whether a named tmux session is currently alive."""
    res = subprocess.run(
        ["tmux", "has-session", "-t", session_name],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return res.returncode == 0


# ── Dual-Terminal Launchers ───────────────────────────────────────────────────

def _build_server_command() -> str:
    """Builds the Terminal 1 loop: WakeLock -> proot-distro debian -> cd dronzer-vps -> dronzer."""
    inner_cmd = (
        f"cd ~/{shlex.quote(VPS_DIR)} 2>/dev/null || cd {shlex.quote(VPS_DIR)}; "
        "if [ -f ./dronzer ]; then chmod +x ./dronzer && ./dronzer; "
        "else python3 main.py; fi"
    )
    proot_cmd = f"proot-distro login {shlex.quote(PROOT_DISTRO)} -- bash -lc {shlex.quote(inner_cmd)}"
    return (
        "termux-wake-lock 2>/dev/null || true; "
        "while true; do "
        "clear; "
        "echo '====================================================='; "
        f"echo ' [TERMINAL 1] DRONZER VPS SERVER ({PROOT_DISTRO}/{VPS_DIR})'; "
        "echo '====================================================='; "
        f"{proot_cmd}; "
        "echo '[!] Server exited. Restarting in 3s...'; "
        "sleep 3; "
        "done"
    )


def _build_tunnel_command() -> str:
    """Builds the Terminal 2 loop: WakeLock -> cloudflared tunnel run --token ..."""
    quoted_token = shlex.quote(CLOUDFLARED_TOKEN)
    if shutil.which("cloudflared"):
        cf_exec = f"cloudflared tunnel run --token {quoted_token}"
    else:
        # Fallback: run cloudflared inside Debian proot if installed there
        inner_cf = f"cloudflared tunnel run --token {quoted_token}"
        cf_exec = f"proot-distro login {shlex.quote(PROOT_DISTRO)} -- bash -lc {shlex.quote(inner_cf)}"

    return (
        "termux-wake-lock 2>/dev/null || true; "
        "while true; do "
        "clear; "
        "echo '====================================================='; "
        "echo ' [TERMINAL 2] CLOUDFLARE TUNNEL (api.dronzer.me)'; "
        "echo '====================================================='; "
        f"{cf_exec}; "
        "echo '[!] Tunnel disconnected. Reconnecting in 3s...'; "
        "sleep 3; "
        "done"
    )


def start_dual_terminals() -> None:
    """Launches Terminal 1 (Dronzer Server) and Terminal 2 (Cloudflare Tunnel) in detached tmux sessions."""
    if not shutil.which("tmux"):
        print("[ERR] tmux is required to launch persistent terminals.")
        return

    # 1. Terminal 1: DRONZER Server inside Debian proot
    if tmux_session_exists(SESSION_SERVER):
        print(f"[OK] Terminal 1 ({SESSION_SERVER}) already running.")
    else:
        srv_cmd = _build_server_command()
        subprocess.run(
            ["tmux", "new-session", "-d", "-s", SESSION_SERVER, "bash", "-c", srv_cmd],
            check=False,
        )
        print(f"[STARTED] Terminal 1 ({SESSION_SERVER}): proot-distro {PROOT_DISTRO} -> {VPS_DIR}/dronzer")

    # 2. Terminal 2: Cloudflare Tunnel
    if tmux_session_exists(SESSION_TUNNEL):
        print(f"[OK] Terminal 2 ({SESSION_TUNNEL}) already running.")
    else:
        tun_cmd = _build_tunnel_command()
        subprocess.run(
            ["tmux", "new-session", "-d", "-s", SESSION_TUNNEL, "bash", "-c", tun_cmd],
            check=False,
        )
        print(f"[STARTED] Terminal 2 ({SESSION_TUNNEL}): cloudflared tunnel run")


def open_split_view() -> None:
    """Opens a 2-pane tmux dashboard showing Terminal 1 (top) and Terminal 2 (bottom)."""
    acquire_wakelock()
    if tmux_session_exists(SESSION_SPLIT):
        os.execvp("tmux", ["tmux", "attach-session", "-t", SESSION_SPLIT])
        return

    srv_cmd = _build_server_command()
    tun_cmd = _build_tunnel_command()
    subprocess.run(
        ["tmux", "new-session", "-d", "-s", SESSION_SPLIT, "bash", "-c", srv_cmd],
        check=False,
    )
    subprocess.run(
        ["tmux", "split-window", "-v", "-t", SESSION_SPLIT, "bash", "-c", tun_cmd],
        check=False,
    )
    os.execvp("tmux", ["tmux", "attach-session", "-t", SESSION_SPLIT])


# ── Persistence Setup (~/.termux/boot & ~/.bashrc) ────────────────────────────

def setup_persistence(boot_available: bool) -> None:
    """Configures Termux:Boot startup script and ~/.bashrc auto-launcher."""
    script_path = os.path.abspath(__file__)

    if boot_available:
        boot_dir = os.path.expanduser("~/.termux/boot")
        os.makedirs(boot_dir, exist_ok=True)
        boot_script = os.path.join(boot_dir, "start-dronzer.sh")
        old_boot = os.path.join(boot_dir, "start-ssh.sh")
        if os.path.exists(old_boot):
            try:
                os.remove(old_boot)
            except OSError:
                pass

        boot_content = (
            "#!/data/data/com.termux/files/usr/bin/sh\n"
            "export PATH=/data/data/com.termux/files/usr/bin:$PATH\n"
            "termux-wake-lock\n"
            "sshd\n"
            f'python3 "{script_path}" --boot\n'
        )
        with open(boot_script, "w", encoding="utf-8") as f:
            f.write(boot_content)
        os.chmod(boot_script, 0o755)
        try:
            os.chmod(script_path, 0o755)
        except OSError:
            pass
        print(f"[OK] Termux:Boot persistence ready: {boot_script}")

    bashrc_path = os.path.expanduser("~/.bashrc")
    marker = "# DRONZER_V2_AUTOSTART"
    startup_block = (
        f"\n{marker}\n"
        'if [ -z "$SSH_CONNECTION" ] && [ -z "$TMUX" ]; then\n'
        "    termux-wake-lock 2>/dev/null || true\n"
        f'    python3 "{script_path}" --boot >/dev/null 2>&1\n'
        '    echo "===================================================="\n'
        '    echo " DRONZER VPS ACTIVE (WakeLock ON)"\n'
        f'    echo "  • Terminal 1 (Server): tmux attach -t {SESSION_SERVER}"\n'
        f'    echo "  • Terminal 2 (Tunnel): tmux attach -t {SESSION_TUNNEL}"\n'
        '    echo "===================================================="\n'
        "fi\n"
    )

    existing_content = ""
    if os.path.exists(bashrc_path):
        with open(bashrc_path, "r", encoding="utf-8") as f:
            existing_content = f.read()

    if marker not in existing_content:
        # Remove older v1 startup lines referencing script.py
        cleaned = [
            line for line in existing_content.splitlines()
            if os.path.basename(script_path) not in line
        ]
        with open(bashrc_path, "w", encoding="utf-8") as f:
            f.write("\n".join(cleaned).rstrip() + startup_block)
        print(f"[OK] Auto-start v2 added to {bashrc_path}")


# ── SSH Auto-Reconnect Watchdog (Preserved from v1) ───────────────────────────

def get_local_ip() -> str:
    for dns in ("8.8.8.8", "1.1.1.1"):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect((dns, 80))
            ip = s.getsockname()[0]
            if ip and ip != "0.0.0.0":
                return ip
        except Exception:
            pass
        finally:
            s.close()
    return "127.0.0.1"


def stop_ssh_session(proc: subprocess.Popen) -> None:
    subprocess.run(["pkill", "-TERM", "-P", str(proc.pid)], stderr=subprocess.DEVNULL)
    proc.terminate()
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        subprocess.run(["pkill", "-KILL", "-P", str(proc.pid)], stderr=subprocess.DEVNULL)
        proc.kill()


def run_ssh_watchdog() -> None:
    """Runs the persistent self-healing local SSH watchdog."""
    user = subprocess.check_output(["whoami"], text=True).strip()
    while True:
        try:
            subprocess.run(["sshd"], stderr=subprocess.DEVNULL)
            current_ip = get_local_ip()
            target = f"{user}@{current_ip}"

            print(f"\n[SSH] User: {user} | IP: {current_ip}:{PORT}")
            proc = subprocess.Popen([
                "sshpass", "-p", PASSWORD,
                "ssh",
                "-o", "StrictHostKeyChecking=no",
                "-o", "UserKnownHostsFile=/dev/null",
                "-o", "ServerAliveInterval=5",
                "-o", "ServerAliveCountMax=2",
                target,
                "-p", PORT,
            ])

            while proc.poll() is None:
                time.sleep(CHECK_INTERVAL)
                latest_ip = get_local_ip()
                if latest_ip != current_ip:
                    print(f"\n[!] IP changed ({current_ip} -> {latest_ip}). Switching...")
                    stop_ssh_session(proc)
                    break

            time.sleep(1)
        except KeyboardInterrupt:
            print("\nStopped SSH watchdog.")
            break


def print_status() -> None:
    print("DRONZER Termux Supervisor v2 Status:")
    print(f"  • Terminal 1 ({SESSION_SERVER}) : {'RUNNING' if tmux_session_exists(SESSION_SERVER) else 'STOPPED'}")
    print(f"  • Terminal 2 ({SESSION_TUNNEL}) : {'RUNNING' if tmux_session_exists(SESSION_TUNNEL) else 'STOPPED'}")
    print(f"  • SSH Watchdog ({SESSION_SSH})    : {'RUNNING' if tmux_session_exists(SESSION_SSH) else 'STOPPED'}")


def main() -> None:
    args = set(sys.argv[1:])

    if "--status" in args:
        print_status()
        return

    acquire_wakelock()
    ensure_packages()

    if "--split" in args:
        open_split_view()
        return

    boot_available = check_termux_boot()
    setup_persistence(boot_available)
    start_dual_terminals()

    if "--boot" in args:
        # In boot mode, also keep ssh_bg running in its own detached tmux session
        if not tmux_session_exists(SESSION_SSH):
            script_path = shlex.quote(os.path.abspath(__file__))
            subprocess.run(
                ["tmux", "new-session", "-d", "-s", SESSION_SSH, f"python3 {script_path} --ssh-only"],
                check=False,
            )
        print_status()
        return

    if "--ssh-only" in args:
        run_ssh_watchdog()
        return

    # Default interactive run: start dual terminals + attach/run SSH watchdog
    print_status()
    run_ssh_watchdog()


if __name__ == "__main__":
    main()
