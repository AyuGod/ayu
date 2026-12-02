"""
CI / Dev Guard: Verify all self-registering tool modules are discovered by ``registry.py``.

Checks:
1. Importing ``tools.registry.registry`` alone does NOT import ``tool.py`` or ``dispatcher.py`` (cycle-safe).
2. Every module under ``src/tools/builtins/*.py`` that calls ``registry.register`` is listed
   in ``tools.registry.registry._BUILTIN_TOOL_MODULES``.
3. ``registry.discover_builtin_tools()`` loads all modules cleanly with no duplicate tool names.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_SRC = _PROJECT_ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))


def _calls_registry_register(py_file: Path) -> bool:
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "register" and isinstance(node.func.value, ast.Name) and node.func.value.id == "registry":
                return True
    return False


def main() -> int:
    # 1. Cycle-safety check
    from tools.registry.registry import _BUILTIN_TOOL_MODULES, registry

    forbidden = {"tools.registry.tool", "tools.registry.dispatcher"}
    loaded_forbidden = forbidden.intersection(sys.modules.keys())
    if loaded_forbidden:
        print(f"FAIL: Importing tools.registry.registry pulled in {sorted(loaded_forbidden)}")
        return 1

    # 2. Builtins completeness check
    builtins_dir = _SRC / "tools" / "builtins"
    missing = []
    for py_file in sorted(builtins_dir.glob("*.py")):
        if py_file.name.startswith("__"):
            continue
        if _calls_registry_register(py_file):
            mod_name = f"tools.builtins.{py_file.stem}"
            if mod_name not in _BUILTIN_TOOL_MODULES:
                missing.append(mod_name)

    if missing:
        print(f"FAIL: Unlisted self-registering modules in _BUILTIN_TOOL_MODULES: {missing}")
        return 1

    # 3. Discovery check
    count = registry.discover_builtin_tools()
    if count < 30:
        print(f"FAIL: Expected >= 30 registered tools, got {count}")
        return 1

    print(f"OK: {count} tools discovered cleanly across {len(_BUILTIN_TOOL_MODULES)} builtin modules (cycle-safe).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

