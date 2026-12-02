"""Console script entrypoint forwarding `uv run ayu` / `ayu` to `.launcher/cli/main.py`."""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Sequence
from pathlib import Path


def main(argv: Sequence[str] | None = None) -> int:
    if argv is None and len(sys.argv) <= 1:
        argv = ["launch"]
    cli_path = Path(__file__).resolve().parent / "main.py"
    spec = importlib.util.spec_from_file_location("dts_launcher_cli", str(cli_path))
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load AYU CLI from {cli_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["dts_launcher_cli"] = mod
    spec.loader.exec_module(mod)
    return int(mod.main(argv))


if __name__ == "__main__":
    raise SystemExit(main())
