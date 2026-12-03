"""
DRONZER Server Package Entrypoint.
Starts the FastAPI Uvicorn ASGI server with dynamic environment verification,
port conflict resolution, and clean socket lifecycle management.
"""

import logging
import os
import subprocess
import sys
from pathlib import Path

# Add both package directory and parent directory to sys.path
CURRENT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = CURRENT_DIR.parent
SRC_DIR = CURRENT_DIR / "src"
for p in (
    str(CURRENT_DIR),
    str(SRC_DIR),
    str(SRC_DIR / "core"),
    str(SRC_DIR / "vault"),
    str(SRC_DIR / "dash"),
    str(SRC_DIR / "registry"),
    str(PROJECT_ROOT),
):
    if p not in sys.path:
        sys.path.insert(0, p)

import uvicorn
from app import app  # type: ignore
from src.core.logger_config import setup_logging
from src.core.port_manager import free_port

from src.core.config import DB_PATH, DEFAULT_TARGET_SERVER_URL, LOOT_DIR, SERVER_HOST, SERVER_PORT

setup_logging()
logger = logging.getLogger("dronzer_main")


def ensure_venv_and_deps():
    """Dynamically verifies .venv and required packages, auto-installing and switching to .venv if needed."""
    if os.environ.get("DRONZER_VENV_ACTIVE") == "1":
        return

    current_python = Path(sys.executable).resolve()
    venv_dir = CURRENT_DIR / ".venv"

    if sys.platform == "win32":
        venv_python = venv_dir / "Scripts" / "python.exe"
    else:
        venv_python = venv_dir / "bin" / "python"

    in_target_venv = False
    try:
        if venv_python.exists() and current_python.samefile(venv_python):
            in_target_venv = True
    except Exception:
        pass

    if in_target_venv:
        return

    # 1. Create .venv if it does not exist
    if not venv_python.exists():
        print(f"📦 [DRONZER] .venv not found. Creating virtual environment at {venv_dir}...")
        try:
            subprocess.check_call([sys.executable, "-m", "venv", str(venv_dir)])
            print("✅ [DRONZER] .venv created successfully.")
        except Exception as e:
            print(f"⚠️ [DRONZER] Notice: Could not create .venv ({e}). Continuing with active Python...")
            return

    # 2. Check dependencies in .venv
    check_cmd = [str(venv_python), "-c", "import fastapi, uvicorn, httpx, pydantic"]
    needs_install = False
    try:
        subprocess.check_call(check_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        needs_install = True

    if needs_install:
        print("📥 [DRONZER] Required dependencies missing in .venv. Installing requirements...")
        req_file = CURRENT_DIR / "requirements.txt"
        try:
            if req_file.exists():
                subprocess.check_call([str(venv_python), "-m", "pip", "install", "-r", str(req_file)])
            else:
                subprocess.check_call([
                    str(venv_python), "-m", "pip", "install",
                    "fastapi>=0.110.0", "uvicorn[standard]>=0.28.0", "httpx>=0.27.0", "pydantic>=2.6.0"
                ])
            print("✅ [DRONZER] Requirements installed successfully.")
        except Exception as e:
            print(f"⚠️ [DRONZER] Dependency installation notice: {e}")

    # 3. Re-exec current script using .venv python
    env = os.environ.copy()
    env["DRONZER_VENV_ACTIVE"] = "1"
    args = [str(venv_python), str(Path(__file__).resolve())] + sys.argv[1:]
    print(f"🚀 [DRONZER] Auto-selected virtual environment: {venv_python}")
    if sys.platform == "win32":
        try:
            code = subprocess.call(args, env=env)
            sys.exit(code)
        except KeyboardInterrupt:
            sys.exit(0)
    else:
        os.execve(str(venv_python), args, env)


def main():
    ensure_venv_and_deps()
    host = SERVER_HOST
    port = SERVER_PORT
    for i, arg in enumerate(sys.argv):
        if arg in ("--port", "-p") and i + 1 < len(sys.argv):
            try:
                port = int(sys.argv[i + 1])
            except ValueError:
                pass
        elif arg in ("--host", "-h") and i + 1 < len(sys.argv):
            host = sys.argv[i + 1]

    # Use Selector event loop on Windows to eliminate noisy WinError 10054 connection reset tracebacks
    if sys.platform == "win32":
        try:
            import asyncio
            asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
        except Exception:
            pass

    # Ensure port is clean and free of stale/hung processes before startup
    free_port(port, host=host)

    print("=" * 70)
    print(f"⚡ DRONZER FastAPI & WebSocket Bridge starting on {host}:{port}")
    print(f"📁 Local Storage Path: {LOOT_DIR}")
    print(f"💾 SQLite Database: {DB_PATH}")
    print(f"🎯 Default HTTP Target: {DEFAULT_TARGET_SERVER_URL}")
    print(f"🖥️  Web Dashboard: http://localhost:{port}/")
    print(f"📖 Swagger Docs: http://localhost:{port}/docs")
    print("=" * 70)

    loop_mode = "asyncio" if sys.platform == "win32" else "auto"
    try:
        uvicorn.run(app, host=host, port=port, loop=loop_mode, access_log=False, log_config=None)
    except (KeyboardInterrupt, SystemExit):
        print("\n🛑 DRONZER Server stopped by user (Ctrl+C). Port released cleanly.")
        free_port(port, host=host)
        sys.exit(0)
    except Exception as e:
        print(f"❌ Server error during execution: {e}")
        free_port(port, host=host)


if __name__ == "__main__":
    main()
