"""
═════════════════════════════════════════════════════════════════════════
 MGC Gateway — All-In-One Unified Launcher
═════════════════════════════════════════════════════════════════════════
Executes discovery, pre-flight health checks, source activation, and starts
the MGC Gateway HTTP & Webhook server with real-time logging and UI dashboard.

Usage:
  python run_mgc.py                  # All-in-one auto scan + test + start server
  python run_mgc.py --ai             # Run with online AI LLM classification
  python run_mgc.py --offline        # Force pure offline AST heuristics
  python run_mgc.py scan             # Scan repository without starting server
  python run_mgc.py status           # View status table of all sources
  python run_mgc.py doctor           # Check missing credentials / configs
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from src.core.config import ENV_FILE, PROJECT_ROOT as ROOT_DIR, SRC_DIR

# Auto-link local .venv packages if running under global/system Python
venv_site = ROOT_DIR / ".venv" / "Lib" / "site-packages"
if venv_site.is_dir() and str(venv_site) not in sys.path:
    sys.path.append(str(venv_site))

KEY_VARS = (
    "MGC_API_KEY",
    "GEMINI_API_KEY",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "OPENROUTER_API_KEY",
)


def load_env_file() -> dict[str, str]:
    """Parse .env file and export variables into os.environ if not already present."""
    loaded = {}
    if not ENV_FILE.is_file():
        return loaded
    try:
        content = ENV_FILE.read_text(encoding="utf-8", errors="ignore")
        for line in content.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip("'\"")
            if k and v:
                loaded[k] = v
                if k not in os.environ:
                    os.environ[k] = v
    except Exception:
        pass
    return loaded


def find_configured_key() -> tuple[str | None, str | None]:
    """Check if any valid API key is present in os.environ or .env."""
    load_env_file()
    for var in KEY_VARS:
        val = os.environ.get(var, "").strip().strip("'\"")
        if val and not val.lower().startswith("your_") and len(val) > 10:
            return var, val
    return None, None


def save_key_to_env(key_value: str) -> None:
    """Save or update MGC_API_KEY in .env cleanly."""
    lines: list[str] = []
    found = False
    if ENV_FILE.is_file():
        content = ENV_FILE.read_text(encoding="utf-8", errors="ignore")
        for line in content.splitlines():
            if line.strip().startswith("MGC_API_KEY="):
                lines.append(f"MGC_API_KEY={key_value}")
                found = True
            else:
                lines.append(line)
    if not found:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append("# MGC Gateway Online AI Provider Key")
        lines.append(f"MGC_API_KEY={key_value}")

    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.environ["MGC_API_KEY"] = key_value


def ensure_api_key_configured(is_offline_flag: bool) -> bool:
    """
    Ensure an AI key is available. If missing and not offline:
    1. Prompts user interactively to configure token.
    2. Saves key to .env on input.
    3. If user runs without key (empty or skipped), aborts with clear setup error.
    """
    if is_offline_flag or os.environ.get("MGC_MODE", "").lower() == "offline":
        return True

    var_name, val = find_configured_key()
    if var_name and val:
        return True

    from mgc.ui import (
        Icons,
        badge,
        bold,
        cyan,
        dim,
        gray,
        green,
        red,
        white,
        yellow,
    )

    print()
    print(f"  {cyan('┌────────────────────────────────────────────────────────────────────────┐')}")
    print(f"  {cyan('│')}        {bold('MGC GATEWAY')} • {yellow('API Key Configuration Required')}               {cyan('│')}")
    print(f"  {cyan('└────────────────────────────────────────────────────────────────────────┘')}")
    print(f"  {gray('MGC requires an AI provider key for online code analysis & routing.')}")
    print(f"  {gray('Supported providers:')}")
    print(f"    {cyan('●')} {bold('Google Gemini')}   {dim('(starts with AQ. or AIza...)')}")
    print(f"    {cyan('●')} {bold('OpenAI')}          {dim('(starts with sk-...)')}")
    print(f"    {cyan('●')} {bold('Anthropic')}       {dim('(starts with sk-ant-...)')}")
    print(f"    {cyan('●')} {bold('OpenRouter')}      {dim('(starts with sk-or-...)')}")
    print()

    # If stdin is interactive, prompt the user
    if sys.stdin.isatty():
        try:
            prompt_str = f"  {yellow(Icons.ARROW)} {bold('Enter your API Key')} (or press Enter to exit): "
            entered = input(prompt_str).strip().strip("'\"")
        except (KeyboardInterrupt, EOFError):
            print(f"\n  {red(Icons.CROSS)} Setup cancelled.")
            sys.exit(1)

        if entered:
            save_key_to_env(entered)
            from mgc.providers import detect_provider
            prov_name, _ = detect_provider(api_key=entered)
            prov_str = prov_name.capitalize() if prov_name else "Generic AI"
            print(f"  {green(Icons.CHECK)} {bold('Saved')} {cyan('MGC_API_KEY')} {bold('to .env!')}")
            print(f"  {green(Icons.CHECK)} Detected provider: {green(bold(prov_str))}\n")
            return True

    # If key was not provided or empty:
    print(f"  {red(Icons.CROSS)} {bold('Error:')} No API key configured.\n")
    print(f"  MGC Gateway cannot proceed in online mode without an API key.")
    print(f"  Please add your API key to {cyan('.env')}:")
    print(f"    {white('MGC_API_KEY=your_api_key_here')}\n")
    print(f"  {dim('Alternatively, run in offline AST heuristics mode:')}")
    print(f"    {yellow('python run_mgc.py --offline')}\n")
    sys.exit(1)


if __name__ == "__main__":
    # Check if cognitive TUI is requested
    if any(arg in sys.argv for arg in ("cog", "cognitive")):
        from brain.cognitive.tui import main as tui_main
        tui_main()
        sys.exit(0)

    from mgc.cli import main

    # Check command-line flags
    args = sys.argv[1:]
    is_offline = "--offline" in args

    # Check / prompt for API key unless offline is requested
    # Skip prompt for simple status/doctor commands that don't invoke AI
    needs_key = not is_offline and (not args or any(cmd in args for cmd in ("start", "serve", "scan")))
    if needs_key:
        ensure_api_key_configured(is_offline)
    else:
        load_env_file()

    subcommands = {
        "status", "doctor", "new", "token", "test", "send", "sinks",
        "verify", "check-config", "scan", "bandit", "run", "gate", "serve", "start"
    }

    # If first argument is not a known subcommand or help flag, prepend 'start'
    if not args or (args and not any(arg in subcommands for arg in args) and not any(h in args for h in ("-h", "--help"))):
        sys.argv.insert(1, "start")

    main()
