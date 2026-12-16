from __future__ import annotations

import asyncio
import importlib.util
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

_REPO = Path(__file__).resolve().parents[1]
_SRC = _REPO / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))


def _load_orbital_store_cls():
    p = _REPO / "src" / "dashboard.ts" / "orbital_store.py"
    spec = importlib.util.spec_from_file_location("test_orbital_store", p)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod.get_orbital_store


def test_orbital_store_summon_with_focus_window() -> None:
    get_orbital_store = _load_orbital_store_cls()
    store = get_orbital_store()
    events: list[tuple[str, dict]] = []
    emitter = lambda ev_type, payload: events.append((ev_type, payload))
    store.register_emitter(emitter)
    try:
        store.upsert_card(
            {
                "id": "dev-agent-live",
                "kind": "dev_agent",
                "title": "DEVAGENT LIVE",
                "content": {"lines": ["[INFO] started"], "metadata": {"status": "RUNNING"}},
            },
            broadcast=False,
        )
        card = store.summon("dev-agent-live", focus_window=True)
        assert card is not None
        ev_names = [e[0] for e in events]
        assert "focus_window" in ev_names
        assert "summon_orbital_card" in ev_names
    finally:
        store.unregister_emitter(emitter)


def test_spawn_dev_agent_streams_live_card_and_focuses(tmp_path: Path) -> None:
    from tools.builtins.system_tools import execute_spawn_dev_agent

    get_orbital_store = _load_orbital_store_cls()
    store = get_orbital_store()
    events: list[tuple[str, dict]] = []
    emitter = lambda ev_type, payload: events.append((ev_type, payload))
    store.register_emitter(emitter)

    async def _fake_run(goal: str, on_step_callback=None, **kwargs):
        if on_step_callback:
            on_step_callback({"turn": 1, "tool": "read_file", "args": {"path": "a.py"}, "output": "ok"})
            on_step_callback({"turn": 2, "tool": "skill_creation", "args": {"skill_name": "demo"}, "output": "saved"})
        return {"success": True, "turns": 2, "summary": "Built demo skill."}

    async def _run():
        import helpers.agent  # pre-import before timing-sensitive sleep

        with patch("helpers.agent.DevAgent") as mock_cls:
            inst = MagicMock()
            inst.run = AsyncMock(side_effect=_fake_run)
            mock_cls.return_value = inst

            res = await execute_spawn_dev_agent(
                {"goal": "Build demo skill", "max_turns": 5},
                context={"workspace_root": str(tmp_path)},
            )
            assert res["status"] == "started"
            await asyncio.sleep(0.3)

    try:
        asyncio.run(_run())
        ev_names = [e[0] for e in events]
        assert "focus_window" in ev_names
        assert "summon_orbital_card" in ev_names
        card = store.find_card("dev-agent-live")
        assert card is not None
        assert card["kind"] == "dev_agent"
        assert card["content"]["metadata"]["status"] == "COMPLETED"
        assert card["content"]["metadata"]["turn"] == "2 / 5"
        joined = "\n".join(card["content"]["lines"])
        assert "read_file" in joined
        assert "skill_creation" in joined
        assert "[DEV_AGENT_DONE]" in joined
    finally:
        store.unregister_emitter(emitter)

