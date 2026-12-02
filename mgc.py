"""MGC Root Dispatcher & Auto-Env Bootstrapper.
═════════════════════════════════════════════════════════════════════════
Enables seamless execution of `python -m mgc <command>` or `python mgc.py <command>`
from anywhere without requiring manual PYTHONPATH configuration or virtualenv activation.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from src.core.config import PROJECT_ROOT as ROOT_DIR, SRC_DIR

# Define package search path so submodules (mgc.server, mgc.cli) resolve seamlessly
__path__ = [str(SRC_DIR / "mgc")]

# 3. If running under a system Python without local venv site-packages, auto-link .venv site-packages
venv_site = ROOT_DIR / ".venv" / "Lib" / "site-packages"
if venv_site.is_dir() and str(venv_site) not in sys.path:
    sys.path.append(str(venv_site))

if __name__ == "__main__":
    from mgc.cli import main
    main()
