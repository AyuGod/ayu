"""
Configuration settings for the DRONZER C2 & WebSocket Bridge Server.
"""

import os
from pathlib import Path

# Paths
SERVER_DIR = Path(__file__).resolve().parents[2]

# Automatically load .env if present
_env_file = SERVER_DIR / ".env"
if _env_file.is_file():
    try:
        from dotenv import load_dotenv
        load_dotenv(_env_file, override=False)
    except ImportError:
        pass

SRC_DIR = SERVER_DIR / "src"
ASSETS_DIR = SERVER_DIR / "assets"

LOOT_DEFAULT = ASSETS_DIR / "loot"
VAULT_DEFAULT = (SRC_DIR / "vault") if (SRC_DIR / "vault").exists() else (SERVER_DIR / "vault")

LOOT_DIR = Path(os.environ.get("DRONZER_LOOT_DIR", LOOT_DEFAULT))
VAULT_DIR = Path(os.environ.get("DRONZER_VAULT_DIR", VAULT_DEFAULT))
DB_PATH = Path(os.environ.get("DRONZER_DB_PATH", VAULT_DIR / "dronzer_c2.db"))

# Ensure directories exist
ASSETS_DIR.mkdir(parents=True, exist_ok=True)
LOOT_DIR.mkdir(parents=True, exist_ok=True)
VAULT_DIR.mkdir(parents=True, exist_ok=True)

# Network settings
SERVER_HOST = os.environ.get("DRONZER_HOST", "0.0.0.0")
SERVER_PORT = int(os.environ.get("DRONZER_PORT", "5000"))
API_SECRET_KEY = os.environ.get("DRONZER_API_KEY", "").strip()

# HTTP Forwarding destination (opt-in external webhook; empty = local DB/loot persistence only)
DEFAULT_TARGET_SERVER_URL = os.environ.get("TARGET_SERVER_URL", "").strip()

