"""Runtime loader & tool bridge for `src/helpers/agent/.packages/plugins/`.

Handles the leading-dot `.packages` directory cleanly via `importlib.util` and
unifies rules, lazy skill loading, deliverables tracking, output spilling,
background jobs, AST symbol lookup, and session recall for `DevAgent`.
"""

from __future__ import annotations

import importlib.util
import json
import logging
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

from core.config import AGENT_SPILL_DIR

logger = logging.getLogger("AYU.Agent.Plugins")

_PLUGINS_ROOT = Path(__file__).resolve().parents[1] / ".packages" / "plugins"
_RULES_AGENTS_MD = _PLUGINS_ROOT / "rules" / "AGENTS.md"
_MODULE_CACHE: dict[str, ModuleType] = {}

PLUGIN_TOOL_NAMES = frozenset({"load_skill", "ast_lookup", "dev_job", "query_sessions"})

PLUGIN_TOOL_SCHEMAS: tuple[dict[str, Any], ...] = (
    {
        "type": "function",
        "function": {
            "name": "load_skill",
            "description": "Load the full instructions of a DevAgent skill listed in the Skills Catalog (SKILL.md).",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Skill name from the catalog (e.g. 'root-cause-debugging')."},
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ast_lookup",
            "description": "Fast AST-backed Python symbol lookup ('definitions' or 'references') without spawning a shell.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["definitions", "references"]},
                    "symbol": {"type": "string", "description": "Function or class name to locate."},
                    "limit": {"type": "integer", "description": "Max hits to return (default 15)."},
                },
                "required": ["action", "symbol"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "dev_job",
            "description": "Manage background PowerShell jobs ('start', 'status', 'logs', 'stop').",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["start", "status", "logs", "stop"]},
                    "command": {"type": "string", "description": "PowerShell command (required for action='start')."},
                    "job_id": {"type": "string", "description": "Job ID (required for status/logs/stop)."},
                    "tail": {"type": "integer", "description": "Trailing log lines (default 80)."},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "query_sessions",
            "description": "Search past journaled DevAgent runs for prior fixes, decisions, or file paths.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query."},
                    "limit": {"type": "integer", "description": "Max matches (default 5)."},
                },
                "required": ["query"],
            },
        },
    },
)


def _load_module(name: str, rel_file: str) -> ModuleType | None:
    cached = _MODULE_CACHE.get(name)
    if cached is not None:
        return cached
    target = _PLUGINS_ROOT / rel_file
    if not target.is_file():
        return None
    try:
        spec = importlib.util.spec_from_file_location(f"ayu_dev_plugin_{name}", target)
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        _MODULE_CACHE[name] = mod
        return mod
    except Exception as exc:
        logger.debug("[DevPlugins] Failed loading %s: %s", rel_file, exc)
        return None


class DevPluginHost:
    """Per-DevAgent instance uniting all installed `.packages/plugins/` modules."""

    def __init__(self, workspace_root: Path, *, spill_dir: Path | None = None, journal_db_path: Path | None = None) -> None:
        self.workspace_root = Path(workspace_root).resolve()
        self.spill_dir = Path(spill_dir) if spill_dir is not None else AGENT_SPILL_DIR
        self.journal_db_path = Path(journal_db_path) if journal_db_path is not None else None

        self._deliv_mod = _load_module("deliverables", "deliverables/plugin.py")
        self._spill_mod = _load_module("spill", "spill/plugin.py")
        self._skill_mod = _load_module("skill_loader", "skill_loader/plugin.py")
        self._jobs_mod = _load_module("jobs", "jobs/plugin.py")
        self._lsp_mod = _load_module("lsp", "lsp/plugin.py")
        self._sq_mod = _load_module("session_query", "session_query/plugin.py")

        self.deliverables = self._deliv_mod.DeliverablesTracker(self.workspace_root) if self._deliv_mod else None
        self.skills = self._skill_mod.LazySkillCatalog(_PLUGINS_ROOT / "rules" / "skills") if self._skill_mod else None
        self.jobs = self._jobs_mod.JobController() if self._jobs_mod else None

    def render_startup_block(self) -> str:
        """Render AGENTS.md rules + compact SKILL.md catalog for DevAgent's system prompt."""
        parts: list[str] = []
        if _RULES_AGENTS_MD.is_file():
            try:
                rules_txt = _RULES_AGENTS_MD.read_text(encoding="utf-8", errors="replace").strip()
                if rules_txt:
                    parts.append(rules_txt)
            except OSError:
                pass
        if self.skills is not None:
            catalog = self.skills.render_catalog()
            if catalog and catalog != "No skills available.":
                parts.append(
                    "AVAILABLE SKILLS (call `load_skill(name)` to read full instructions on demand):\n"
                    f"{catalog}"
                )
        return "\n\n".join(parts)

    def spill_output(self, text: str, *, label: str = "tool_output") -> str:
        if self._spill_mod is None:
            return text
        try:
            return self._spill_mod.spill_large_output(
                text,
                spill_dir=self.spill_dir,
                max_chars=8_000,
                head_chars=3_000,
                tail_chars=1_500,
                label=label,
            )
        except Exception:
            return text

    def record_deliverable(self, path: str, *, action: str = "modified", tool: str = "") -> None:
        if self.deliverables is not None and path:
            self.deliverables.record(path, action=action, tool=tool)

    def list_deliverables(self) -> list[dict[str, Any]]:
        return self.deliverables.list_all() if self.deliverables is not None else []

    def execute_tool(self, tool_name: str, args: dict[str, Any]) -> dict[str, Any] | None:
        """Execute one of the inline plugin tools, or return None if not a plugin tool."""
        name = (tool_name or "").strip().lower()
        if name not in PLUGIN_TOOL_NAMES:
            return None

        if name == "load_skill":
            skill_name = str(args.get("name") or "").strip()
            if not self.skills:
                return {"success": False, "output": "Skill loader plugin unavailable."}
            body = self.skills.load(skill_name)
            if body is None:
                return {"success": False, "output": f"Skill '{skill_name}' not found."}
            return {"success": True, "output": body}

        if name == "ast_lookup":
            if not self._lsp_mod:
                return {"success": False, "output": "AST lookup plugin unavailable."}
            action = str(args.get("action") or "definitions").strip().lower()
            symbol = str(args.get("symbol") or "").strip()
            limit = int(args.get("limit") or 15)
            if action == "references":
                hits = self._lsp_mod.find_references(self.workspace_root, symbol, limit=limit)
            else:
                hits = self._lsp_mod.find_definitions(self.workspace_root, symbol, limit=limit)
            return {"success": True, "output": json.dumps(hits, indent=2)}

        if name == "dev_job":
            if not self.jobs:
                return {"success": False, "output": "Job controller plugin unavailable."}
            action = str(args.get("action") or "").strip().lower()
            if action == "start":
                res = self.jobs.start(str(args.get("command") or ""), cwd=self.workspace_root)
                return {"success": True, "output": json.dumps(res)}
            job_id = str(args.get("job_id") or "").strip()
            if action == "status":
                return {"success": True, "output": json.dumps(self.jobs.status(job_id))}
            if action == "logs":
                return {"success": True, "output": json.dumps(self.jobs.logs(job_id, tail=int(args.get("tail") or 80)))}
            if action == "stop":
                return {"success": True, "output": json.dumps(self.jobs.stop(job_id))}
            return {"success": False, "output": f"Unknown dev_job action: {action}"}

        if name == "query_sessions":
            if not self._sq_mod:
                return {"success": False, "output": "Session query plugin unavailable."}
            hits = self._sq_mod.query_past_sessions(
                str(args.get("query") or ""),
                db_path=self.journal_db_path,
                limit=int(args.get("limit") or 5),
            )
            return {"success": True, "output": json.dumps(hits, indent=2)}

        return None
