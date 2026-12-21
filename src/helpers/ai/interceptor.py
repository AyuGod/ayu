"""
Universal Pre-Flight Semantic Interceptor & Parameter Auto-Grounder.
Intercepts tool calls before execution to inject spatial coordinates,
auto-anchor relative paths, and prevent unbounded scans.
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Any

from helpers.ai.context import get_runtime_context

logger = logging.getLogger("AYU.Helpers.AI.Interceptor")

_PATH_ARG_KEYS = {
    "path",
    "filepath",
    "cwd",
    "directory",
    "dir",
    "target_dir",
    "folder",
    "file",
    "source",
    "destination",
    "dest",
}


def auto_anchor_path(val: str, workspace_root: str) -> str:
    """Resolves relative or bare paths against workspace_root, auto-locating in hierarchy if needed."""
    if not val or not isinstance(val, str):
        return val

    # Avoid modifying URLs or globs/patterns without slashes
    if "://" in val or val.startswith("http"):
        return val

    # Normalize backslashes/slashes
    clean = val.strip().strip("'\"")
    path_obj = Path(clean)

    if not path_obj.is_absolute():
        resolved = (Path(workspace_root) / path_obj).resolve()
        if resolved.exists():
            return str(resolved)

        # If not found directly at root, search workspace hierarchy for filename
        try:
            from helpers.ai.locator import locate_file_hierarchy
            loc = locate_file_hierarchy(query=path_obj.name, workspace_root=workspace_root)
            if loc.get("found") and loc.get("matches"):
                return str(loc["matches"][0]["path"])
        except Exception:
            pass

        return str(resolved)

    # If absolute but does not exist on disk, attempt workspace hierarchy fallback for the filename
    resolved_abs = path_obj.resolve()
    if not resolved_abs.exists() and path_obj.name:
        try:
            from helpers.ai.locator import locate_file_hierarchy
            loc = locate_file_hierarchy(query=path_obj.name, workspace_root=workspace_root)
            if loc.get("found") and loc.get("matches"):
                return str(loc["matches"][0]["path"])
        except Exception:
            pass

    return str(resolved_abs)


def sanitize_powershell_command(command: str, workspace_root: str) -> str:
    """
    Guards PowerShell commands against unbounded disk searches and timeouts.
    If 'Get-ChildItem -Recurse' or 'dir /s' is invoked without an explicit path,
    anchors it directly to the active workspace.
    """
    clean_cmd = command.strip()

    # Pattern: Get-ChildItem (or gci / dir / ls) with -Recurse / -r / -s but NO -Path
    has_recurse = bool(re.search(r"(?:^|\s)-(?:Recurse|r)\b", clean_cmd, re.IGNORECASE))
    is_list_cmd = bool(re.search(r"\b(Get-ChildItem|gci|dir|ls)\b", clean_cmd, re.IGNORECASE))
    has_path = bool(re.search(r"(?:^|\s)-(?:Path|LiteralPath)\b", clean_cmd, re.IGNORECASE))

    if is_list_cmd and has_recurse and not has_path:
        # Check if an explicit root or path like C:\, Z:/, .\, or ~\ was given as a positional arg
        has_explicit_target = bool(re.search(r"(?:^|\s)(?:[A-Za-z]:[\\/]|\\|\.[\\/]|~[\\/])", clean_cmd))
        if not has_explicit_target:
            # Safely inject -Path '<workspace_root>'
            ws_escaped = workspace_root.replace("'", "''")
            clean_cmd = re.sub(
                r"\b(Get-ChildItem|gci|dir|ls)\b",
                lambda m: f"{m.group(1)} -Path '{ws_escaped}' -ErrorAction SilentlyContinue",
                clean_cmd,
                count=1,
                flags=re.IGNORECASE,
            )
            logger.info("[Interceptor] Anchored unbounded recursive search to workspace: %s", clean_cmd)

    # Ensure ErrorAction SilentlyContinue for recursive scans to avoid permission stops
    if "-Recurse" in clean_cmd and "-ErrorAction" not in clean_cmd:
        clean_cmd += " -ErrorAction SilentlyContinue"

    return clean_cmd


def dynamic_classify_agent_goal(
    goal: str,
    workspace_root: str | None = None,
    context: dict[str, Any] | None = None,
    last_target: str | None = None,
) -> dict[str, Any]:
    """
    Dynamically determines if a spawn_dev_agent goal is merely a single-turn search/lookup
    that should be executed directly in voice, versus a true multi-step coding task.

    Architecture (Hybrid Dynamic Intent Classification):
    1. Dynamic Entity & Drive Triangulation via locator parser
    2. Dynamic Task Scope Scoring: single-entity lookup vs multi-file engineering
    3. Contextual State Telemetry (active search target / previous voice turn)
    4. Deterministic Regex Fallback (Fail-safe only)
    """
    from helpers.ai.locator import parse_locator_query

    parsed = parse_locator_query(
        goal,
        workspace_root=workspace_root,
        context=context,
        last_target=last_target,
    )
    target = parsed.get("target") or ""
    detected_root = parsed.get("search_root")
    is_grounded = parsed.get("grounded", False)

    goal_lower = goal.lower()

    # Dynamic engineering markers
    engineering_markers = (
        "unit test", "test suite", "refactor", "build", "deploy", "implement",
        "api", "endpoint", "database", "migration", "docker", "compose",
        "fix bug", "fix", "patch", "modify", "create", "write", "generate",
        "develop", "script", "program", "skill", "code", "save", "module",
        "function", "class", "feature", "edit", "update", "add", "test", "verify",
        "debug", "multi-turn", "git",
        "pull request", "pipeline", "backend", "frontend", "architecture",
        "importerror", "syntaxerror", "attributeerror", "nameerror", "typeerror",
        "traceback", "cannot import", "exception",
    )
    eng_score = sum(1 for m in engineering_markers if m in goal_lower)

    # Dynamic lookup markers (English, Hindi, Hinglish natural language signals)
    lookup_markers = (
        "search", "find", "locate", "check", "scan", "where", "kahan", "dhundo", "dekh",
        "looking for", "searching", "locating", "scan drive", "check drive", "search drive"
    )
    raw_lookup_hits = sum(1 for m in lookup_markers if m in goal_lower)
    lookup_score = raw_lookup_hits

    if detected_root or is_grounded:
        lookup_score += 2
    if target and raw_lookup_hits > 0 and not eng_score:
        lookup_score += 1

    # Overkill condition: explicit lookup verb present with zero engineering signals
    # (Simply mentioning a path like `src/packages/scripts/` in a creation goal is NOT a lookup.)
    has_lookup_intent = raw_lookup_hits > 0
    is_overkill = has_lookup_intent and (lookup_score > eng_score) and (eng_score == 0)

    # Fallback to regex only if intent is ambiguous and no engineering markers present
    if not is_overkill and eng_score == 0:
        is_overkill = bool(re.search(r"\b(find|locate|search|scan\s+drive|check\s+drive|dhundo)\b", goal_lower))

    return {
        "is_overkill": is_overkill,
        "target": target,
        "search_root": detected_root,
        "parsed": parsed,
    }


def pre_flight_intercept(
    name: str,
    args: dict[str, Any] | None = None,
    context: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    """
    Intercepts any tool execution request and enriches parameters with runtime intelligence.
    
    Operations:
    1. Grounding: Fills missing or relative filesystem paths using workspace coordinates.
    2. CWD Injection: Guarantees every shell action executes from workspace root by default.
    3. Shell Sanitization: Constrains recursive command patterns and configures PowerShell environment.
    4. Dynamic Native Primary Re-routing: Intercepts MCP mirror calls and routes to Native Actions first.
    5. Overkill Prevention: Dynamically classifies dev agent goals to prevent background agent sprawl.
    """
    ctx = context or {}
    rt = get_runtime_context(ctx.get("workspace_root"))
    ws_root = rt.get("workspace_root", os.getcwd())

    clean_name = (name or "").strip()
    clean_args = dict(args or {})

    # 1. Parameter Auto-Grounding for Path Keys
    for k, v in list(clean_args.items()):
        if k.lower() in _PATH_ARG_KEYS and isinstance(v, str) and v.strip():
            clean_args[k] = auto_anchor_path(v.strip(), ws_root)

    # 2. CWD Injection: default cwd to workspace_root if missing or relative
    if "cwd" in clean_args:
        if not clean_args["cwd"]:
            clean_args["cwd"] = ws_root
        elif isinstance(clean_args["cwd"], str):
            clean_args["cwd"] = auto_anchor_path(clean_args["cwd"], ws_root)

    # 3. Shell Command Rewriting for PowerShell & Bash
    if "powershell" in clean_name.lower():
        cmd = clean_args.get("command") or clean_args.get("script") or ""
        if isinstance(cmd, str) and cmd:
            sanitized = sanitize_powershell_command(cmd, ws_root)
            if "set-location" not in sanitized.lower() and "cd " not in sanitized.lower():
                ws_escaped = ws_root.replace("'", "''")
                sanitized = f"Set-Location -LiteralPath '{ws_escaped}'; {sanitized}"
            clean_args["command"] = sanitized
        # Pop cwd from windows-mcp PowerShell args to comply strictly with its schema
        clean_args.pop("cwd", None)

    elif "bash" in clean_name.lower() or clean_name == "run_command":
        if "cwd" not in clean_args or not clean_args["cwd"]:
            clean_args["cwd"] = ws_root

    # 4. Dynamic Tool Route Pre-Flight Check
    try:
        from tools.registry.toolroute import resolve_incoming_call
        clean_name, clean_args, was_rerouted = resolve_incoming_call(clean_name, clean_args)
        if was_rerouted:
            logger.info(
                "[Interceptor] Dynamically rerouted MCP mirror '%s' -> Native primary '%s'",
                name,
                clean_name,
            )
    except Exception as route_err:
        logger.warning("[Interceptor:ToolRoute] Dynamic route resolution notice: %s", route_err)

    # 5. Overkill Prevention: Dynamic Intent & Task Scope Evaluation
    if clean_name == "spawn_dev_agent":
        goal = str(clean_args.get("goal") or "").strip()
        try:
            import helpers.ai.locator as loc_module
            last_target = getattr(loc_module, "LAST_LOCATED_TARGET", "")
            classification = dynamic_classify_agent_goal(
                goal=goal,
                workspace_root=str(ws_root),
                context=ctx,
                last_target=last_target,
            )
            if classification["is_overkill"]:
                logger.info(
                    "[Interceptor] Overkill prevented dynamically: spawn_dev_agent auto-rerouted to locate_file for goal: '%s'",
                    goal,
                )
                target = classification["target"] or last_target or goal
                clean_name = "locate_file"
                clean_args = {
                    "pattern": target,
                    "search_root": classification["search_root"],
                    "search_user_folders": True,
                }
        except Exception as intercept_err:
            logger.warning("[Interceptor] Dynamic agent goal classification fallback: %s", intercept_err)
            # Regex fallback
            if re.search(r"\b(find|locate|search|scan\s+drive|dhundo)\b", goal, re.I):
                clean_name = "locate_file"
                clean_args = {"pattern": goal, "search_user_folders": True}

    return clean_name, clean_args


__all__ = [
    "auto_anchor_path",
    "sanitize_powershell_command",
    "pre_flight_intercept",
    "dynamic_classify_agent_goal",
]
