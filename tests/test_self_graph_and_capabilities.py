from __future__ import annotations

import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))


def test_self_graph_indexes_exports_edges_and_skills(tmp_path: Path) -> None:
    from brain.awareness.self.context.self_graph import AyuSelfGraph

    (tmp_path / "src" / "core").mkdir(parents=True)
    (tmp_path / "src" / "routers").mkdir(parents=True)
    (tmp_path / "src" / "packages" / "skills" / "sys").mkdir(parents=True)
    (tmp_path / "src" / "dashboard.ts" / "web").mkdir(parents=True)

    (tmp_path / "src" / "core" / "cfg.py").write_text(
        '"""Core config module."""\n\nDEFAULT_PORT = 8080\n\ndef load_cfg():\n    return {}\n',
        encoding="utf-8",
    )
    (tmp_path / "src" / "routers" / "router.py").write_text(
        '"""LLM router."""\n\nfrom core.cfg import load_cfg\n\nclass SmartRouter:\n    pass\n',
        encoding="utf-8",
    )
    (tmp_path / "src" / "packages" / "skills" / "sys" / "demo_skill.py").write_text(
        '"""Demo vessel tracker skill."""\n\ndef run():\n    return True\n',
        encoding="utf-8",
    )
    (tmp_path / "src" / "dashboard.ts" / "web" / "panel.tsx").write_text(
        "import React from 'react';\nexport function LivePanel() { return null; }\n",
        encoding="utf-8",
    )

    graph = AyuSelfGraph(workspace_root=tmp_path, cache_path=tmp_path / "self_graph.json")
    count = graph.refresh(force=True)
    assert count == 4

    cfg_info = graph.inspect_file("src/core/cfg.py")
    assert cfg_info is not None
    assert "load_cfg" in cfg_info["exports"]
    assert "src/routers/router.py" in cfg_info["inbound_deps"]

    router_info = graph.inspect_file("src/routers/router.py")
    assert router_info is not None
    assert "SmartRouter" in router_info["exports"]
    assert "src/core/cfg.py" in router_info["outbound_deps"]

    hits = graph.lookup("SmartRouter")
    assert hits and hits[0]["path"] == "src/routers/router.py"

    skills = graph.list_skills()
    assert len(skills) == 1
    assert skills[0]["name"] == "demo_skill"

    digest = graph.render_prompt_digest()
    assert "Self-Graph Index: 4 source files" in digest
    assert "demo_skill" in digest


def test_capabilities_and_self_inspect_tool(tmp_path: Path) -> None:
    from core import capabilities
    from core.guardrails import authorize_tool_safe
    from tools.builtins.system_tools import execute_self_inspect

    (tmp_path / "src" / "core").mkdir(parents=True)
    (tmp_path / "src" / "core" / "alpha.py").write_text(
        '"""Alpha subsystem."""\n\ndef alpha_fn():\n    pass\n',
        encoding="utf-8",
    )

    capabilities._CACHED_MANIFEST = None
    manifest = capabilities.build_codebase_capabilities_prompt(workspace_root=tmp_path, ttl_s=0.0)
    assert "Self-Graph Index:" in manifest
    assert "self_inspect" in manifest

    res_sum = execute_self_inspect({"action": "summary"}, context={"workspace_root": str(tmp_path)})
    assert res_sum["success"] is True

    res_lookup = execute_self_inspect({"action": "lookup", "query": "alpha_fn"}, context={"workspace_root": str(tmp_path)})
    assert res_lookup["success"] is True
    assert res_lookup["results"][0]["path"] == "src/core/alpha.py"

    res_deps = execute_self_inspect({"action": "deps", "path": "src/core/alpha.py"}, context={"workspace_root": str(tmp_path)})
    assert res_deps["success"] is True
    assert "alpha_fn" in res_deps["exports"]

    auth = authorize_tool_safe("self_inspect", {"action": "summary"}, context={})
    assert auth["allowed"] is True

