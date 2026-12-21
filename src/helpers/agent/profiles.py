"""
A.Y.U. Composable Agent Mode Profiles (profiles.py)
═══════════════════════════════════════════════════
Switch `DevAgent` behavior cleanly between:
- `guarded` (default): Full structured prompt, safety/verification gates, all tools.
- `minimal-frontier`: FreeHand-inspired lean prompt, trusts frontier model completion.
- `research`: Read-only exploration & reporting toolset.
- `verifier`: Read + test/execution verification toolset.
"""

from __future__ import annotations

from dataclasses import dataclass

MINIMAL_FRONTIER_PROMPT = """\
You are an autonomous coding agent running directly in a Windows (PowerShell) environment.
Goal: {goal}

Available tools: read_file, write_file, edit_file, patch_files, search_files, search_web,
bash__run_script, manage_process, python__run_script, ayu_exec_code, workspace_checkpoint,
clarify, todo_manage, scratchpad_note, team_board, working_memory, delegate_subtask,
and deferred MCP tools via tool_search / tool_describe / tool_call.

Use PowerShell syntax for shell commands (never bash-only syntax). Manage your approach,
tool choices, and verification efficiently. When finished, reply with [GOAL_ACHIEVED] and a
concise summary of what changed and where. If blocked, reply with [GOAL_FAILED] and why.
"""


@dataclass(frozen=True)
class AgentProfile:
    name: str
    system_prompt_override: str | None = None
    allowed_tools: frozenset[str] | None = None
    verify_on_stop: bool = True
    enable_meter_line: bool = True
    enable_progress_reminders: bool = True
    default_max_turns: int | None = None


RESEARCH_TOOLS = frozenset({
    "read_file",
    "search_files",
    "locate_file",
    "search_web",
    "todo_manage",
    "scratchpad_note",
    "team_board",
    "working_memory",
    "recall_past_runs",
    "goal_manage",
    "clarify",
})

_VERIFIER_TOOLS = frozenset({
    "read_file",
    "search_files",
    "locate_file",
    "bash__run_script",
    "python__run_script",
    "ayu_exec_code",
    "manage_process",
    "todo_manage",
    "scratchpad_note",
    "team_board",
    "working_memory",
    "goal_manage",
})

PROFILES: dict[str, AgentProfile] = {
    "guarded": AgentProfile(
        name="guarded",
        system_prompt_override=None,
        allowed_tools=None,
        verify_on_stop=True,
        enable_meter_line=True,
        enable_progress_reminders=True,
    ),
    "minimal-frontier": AgentProfile(
        name="minimal-frontier",
        system_prompt_override=MINIMAL_FRONTIER_PROMPT,
        allowed_tools=None,
        verify_on_stop=False,
        enable_meter_line=True,
        enable_progress_reminders=False,
    ),
    "research": AgentProfile(
        name="research",
        system_prompt_override=None,
        allowed_tools=RESEARCH_TOOLS,
        verify_on_stop=False,
        enable_meter_line=True,
        enable_progress_reminders=True,
    ),
    "verifier": AgentProfile(
        name="verifier",
        system_prompt_override=None,
        allowed_tools=_VERIFIER_TOOLS,
        verify_on_stop=True,
        enable_meter_line=True,
        enable_progress_reminders=True,
    ),
}


def resolve_profile(profile: str | AgentProfile | None) -> AgentProfile:
    """Resolve a profile name or `AgentProfile` instance, raising `ValueError` if unknown."""
    if profile is None:
        return PROFILES["guarded"]
    if isinstance(profile, AgentProfile):
        return profile
    key = str(profile).strip().lower()
    if not key:
        return PROFILES["guarded"]
    if key not in PROFILES:
        valid = ", ".join(sorted(PROFILES))
        raise ValueError(f"Unknown agent profile '{profile}'. Valid profiles: {valid}")
    return PROFILES[key]


__all__ = [
    "AgentProfile",
    "MINIMAL_FRONTIER_PROMPT",
    "PROFILES",
    "RESEARCH_TOOLS",
    "resolve_profile",
]

