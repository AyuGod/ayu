"""
A.Y.U. v4.0 Cognitive Engine — Interactive Terminal Configuration Launcher
═══════════════════════════════════════════════════════════════════════════
Launches the full interactive TUI for configuring the Cognitive Chief of Staff,
viewing the 7 memory subsystems, adjusting the 3 Master Knobs, inspecting
commitments, simulating messages, and running verification tests.

Usage:
  python run_cognitive_tui.py
"""

from __future__ import annotations

import sys

from src.core.config import PROJECT_ROOT as ROOT_DIR

# 2. Link virtualenv site-packages if running under global python
venv_site = ROOT_DIR / ".venv" / "Lib" / "site-packages"
if venv_site.is_dir() and str(venv_site) not in sys.path:
    sys.path.append(str(venv_site))

if __name__ == "__main__":
    from brain.cognitive.tui import main
    try:
        from core.cognitive_bridge import AyuCognitiveBridge, build_ayu_cognitive_config
        from brain.cognitive.core.config import set_cognitive_config
        set_cognitive_config(build_ayu_cognitive_config())
        watcher = AyuCognitiveBridge.create_call_watcher()
    except Exception:
        watcher = None
    main(call_watcher=watcher)

