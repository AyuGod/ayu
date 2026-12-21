from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))


def test_skill_creation_is_registered() -> None:
    from tools.registry.registry import registry

    registry.discover_builtin_tools()
    entry = registry.get("skill_creation")
    assert entry is not None
    assert entry.handler is not None


def test_skill_creation_saves_with_link_context_and_llm(tmp_path: Path) -> None:
    from tools.builtins.skill_creation_tool import execute_skill_creation

    generated = (
        "```python\n"
        '"""Locate vessels on the sea."""\n\n'
        "def locate_vessels() -> list[dict]:\n"
        "    return []\n\n"
        "if __name__ == '__main__':\n"
        "    print(locate_vessels())\n"
        "```"
    )
    mock_dispatch = AsyncMock(return_value=SimpleNamespace(content=generated))

    with (
        patch("tools.builtins.skill_creation_tool._fetch_url_text", return_value="AIS Vessel API docs endpoint /v1/vessels") as mock_fetch,
        patch("routers.llm_router.dispatch_llm_completion", mock_dispatch),
    ):
        res = asyncio.run(
            execute_skill_creation(
                {
                    "goal": "Create a skill to locate all vessels on the sea",
                    "context": "Use docs at https://example.com/ais-docs",
                },
                context={"workspace_root": str(tmp_path)},
            )
        )

    assert res["success"] is True
    assert res["skill_name"] == "locate_all_vessels_sea"
    assert res["relative_path"] == "src/packages/skills/created/locate_all_vessels_sea.py"
    assert res["links_fetched"] == ["https://example.com/ais-docs"]
    mock_fetch.assert_called_once_with("https://example.com/ais-docs")
    saved = tmp_path / "src" / "packages" / "skills" / "created" / "locate_all_vessels_sea.py"
    assert saved.is_file()
    assert "def locate_vessels()" in saved.read_text(encoding="utf-8")


def test_skill_creation_rejects_invalid_syntax_code(tmp_path: Path) -> None:
    from tools.builtins.skill_creation_tool import execute_skill_creation

    res = asyncio.run(
        execute_skill_creation(
            {"goal": "Broken skill", "skill_name": "broken_skill", "code": "def oops(:\n  pass"},
            context={"workspace_root": str(tmp_path)},
        )
    )
    assert res["success"] is False
    assert "syntax error" in res["error"].lower()
    assert not (tmp_path / "src" / "packages" / "skills" / "created" / "broken_skill.py").exists()

