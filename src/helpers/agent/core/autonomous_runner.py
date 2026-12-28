"""
A.Y.U. Autonomous Developer Agent Runner (autonomous_runner.py)
═══════════════════════════════════════════════════════════════
`DevAgent` orchestrates autonomous multi-step coding, research, and verification:
- Multi-provider routing via `routers/llm_router.py`
- Isolated execution via `CodeSandboxTool` & `tools/registry/tool.py`
- Full agentic invariants: transcript hygiene, call inspection/dedup, output sentinel
  (echo/cutoff/blank-reply), cycle breaker, step/wall-clock quotas, fault recovery,
  scoped subdirectory guides, proactive pruning, inline checklist/notes/plan mode,
  bounded subagent delegation, mid-turn steering, side-questions, and SQLite journal.
"""

from __future__ import annotations

import copy
import logging
import re
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from core.config import (
    AGENT_EXEC_CACHE_DIR,
    AGENT_MEMORY_DIR,
    AGENT_SPILL_DIR,
    AGENT_WORKSPACE_DIR,
    HELPERS_DIR,
)

_CURRENT_DIR = HELPERS_DIR / "agent"

from helpers.agent.context.cache_keepalive import (
    KEEPALIVE_TOOL_NAMES,
    run_with_cache_keepalive,
)
from helpers.agent.guards.call_inspector import (
    collapse_duplicate_calls,
    collect_declared_tool_names,
    inspect_proposed_calls,
)
from helpers.agent.guards.progress_monitor import SilenceProgressMonitor
from helpers.agent.core.profiles import AgentProfile, resolve_profile
from helpers.agent.guards.cycle_breaker import ActionCycleBreaker
from helpers.agent.guards.execution_ledger import AttemptRecoveryFlags, StepQuota
from helpers.agent.guards.fault_handler import categorize_runtime_fault, repair_encoding_fault
from helpers.agent.core.inline_capabilities import (
    INLINE_TOOL_SCHEMAS,
    MUTATING_TOOL_NAMES,
    AyuTaskChecklist,
    AyuWorkingNotes,
    build_plan_mode_directive,
    execute_inline_tool,
)
from helpers.agent.guards.output_sentinel import (
    BlankReplyMonitor,
    LengthCutoffMonitor,
    extract_visible_reply,
)
from helpers.agent.memory.goal_tracker import (
    GOAL_MANAGE_SCHEMA,
    AgentGoalStore,
    execute_goal_manage_tool,
)
from helpers.agent.core.parallel_dispatch import (
    partition_tool_batches,
    run_parallel_bounded,
)
from helpers.agent.core.plugin_host import PLUGIN_TOOL_SCHEMAS, DevPluginHost
from helpers.agent.core.scoped_guides import DirectoryGuideLoader
from helpers.agent.memory.session_journal import AgentRunJournal
from helpers.agent.orchestration.subagent_spawner import (
    DELEGATE_SUBTASK_SCHEMA,
    MAX_DELEGATION_DEPTH,
    AyuSubagentSpawner,
    SubtaskRequest,
)
from helpers.agent.orchestration.task_board import (
    TEAM_BOARD_SCHEMA,
    SharedTaskBoard,
    execute_team_board_tool,
)
from helpers.agent.context.context_engine import (
    AyuContextCompactor,
    offload_images_on_overflow,
)
from helpers.agent.memory.session_recall import (
    RECALL_PAST_RUNS_SCHEMA,
    SessionRecallIndex,
    execute_recall_tool,
)
from helpers.agent.memory.working_memory import (
    WORKING_MEMORY_SCHEMA,
    WorkingMemoryFile,
    execute_working_memory_tool,
)
from helpers.agent.tools.diagnostics.verification_ledger import (
    check_completion_readiness,
    get_verification_ledger,
)
from helpers.agent.context.transcript_hygiene import (
    scrub_transcript_surrogates,
    seal_dangling_tool_calls,
)
from helpers.agent.guards.watchdog import (
    StepDeadlineError,
    WallClockQuota,
    await_with_deadline,
)
from providers.base import read_env_var
from routers.llm_router import (
    dispatch_llm_completion,
    get_provider_registry,
)
from tools.mcp.code_sandbox import CodeSandboxTool
from tools.registry.tool import dispatch_tool, get_tools

logger = logging.getLogger("AYU.Agent.Runner")

_DESTRUCTIVE_PATTERN = re.compile(
    r"\b(rm\s+-[a-z]*r[a-z]*f|rm\s+-r\s+-f|rmdir\s+/[sq]|Remove-Item\s+.*-(?:Recurse|Force)|del\s+/[fqs]|git\s+reset\s+--hard|git\s+clean\s+-[fxd]+|shutil\.rmtree|format\s+[a-z]:|diskpart|taskkill\s+/f)\b",
    re.IGNORECASE,
)

AUTONOMOUS_SYSTEM_PROMPT = """\
OPERATIONAL DIRECTIVE: A.Y.U. AUTONOMOUS DEVELOPER AGENT

You are an autonomous senior developer agent executing directly in this environment.
Your goal: {goal}

ENVIRONMENT: Windows | Default Shell: PowerShell
- Never use bash syntax (e.g. 'VAR=val cmd') or cmd flags (e.g. '/s /q'); use PowerShell syntax ('$env:VAR="val"; cmd', 'Remove-Item -Recurse -Force').

AVAILABLE CAPABILITIES:
- read_file(path, start_line, end_line): Inspect exact line ranges in files.
- write_file(path, content, append): Cleanly create or overwrite files.
- edit_file(path, target, replacement, replace_all): Surgically replace code/text blocks.
- patch_files(patch): Apply multi-file V4A patches atomically.
- search_web(query, max_results): Search live internet and documentation.
- search_files(pattern, path, file_pattern): Fast grep search across the codebase.
- self_inspect(action, query, path, limit): Query the cached AST Self-Knowledge Graph ('summary', 'lookup', 'deps', 'refresh') to find real modules, exported symbols, callers, imports, and existing skills before grepping or writing code.
- bash__run_script(command, cwd, background, watch_patterns, notify_on_complete): Execute shell commands.
- manage_process(action, session_id, data, timeout, offset, limit): Manage background processes.
- python__run_script(code): Fast stateless single-shot Python execution.
- ayu_exec_code(code, reset, timeout): Persistent stateful Python kernel.
- workspace_checkpoint(action, ...): Capture or restore isolated shadow-git snapshots.
- clarify(question, options): Ask the operator a concise clarifying question.
- todo_manage(action, item, item_id): Track structured subtasks (`add`, `complete`, `fail`, `list`).
- scratchpad_note(action, key, value): Store/recall working notes for this run.
- delegate_subtask(goal, max_turns, read_only): Delegate a bounded subtask to a child DevAgent.
- tool_search(query) / tool_describe(names) / tool_call(name, arguments): Discover and invoke deferred external MCP tools on demand.
- team_board(action, title, task_id, blocked_by, result): Coordinate shared subtasks with dependencies across parent and child agents.
- working_memory(action, content): Read/write/append persistent working_memory.md (survives compaction).
- recall_past_runs(query, limit): Search past journaled runs via SQLite FTS5 (when journaling is enabled).

STRICT EXECUTION PROTOCOL (EVIDENCE-FIRST HARNESS):
1. CHECK REFERENCES FIRST: Before creating or editing any file, query `self_inspect(action="lookup", query=...)` and `self_inspect(action="deps", path=...)` (plus targeted `search_files` in parallel) to find existing helpers, callers, tests, and config. Reuse existing codebase logic instead of duplicating it.
2. READ BEFORE EDITING: Batch parallel `read_file` calls on exact target files so every edit is grounded in real code, never guessed. Prefer `read_file`/`write_file`/`edit_file` over shell string hacks. If `edit_file`/`write_file` reports a partial-read or stale-read block, immediately call `read_file(path)` with NO `start_line`/`end_line` before retrying.
3. SURGICAL EDITS & REAL VERIFICATION: Keep changes minimal and run targeted tests/checks (`pytest`, `unittest`, or `py_compile`) via `bash__run_script`. Read failures carefully and fix the root cause before finishing.
4. REPETITION FORBIDDEN: If an action fails, adjust your hypothesis before retrying.
5. TERMINATION: When verified complete, emit [GOAL_ACHIEVED] followed by a concise executive summary.
6. BLOCKERS: If blocked by an unresolvable roadblock, emit [GOAL_FAILED] and explain why.
7. OUTPUT DIRECTORY CONVENTION (NEVER DUMP NEW FILES IN WORKSPACE ROOT):
   - Newly created skills -> `src/packages/skills/created/<skill_name>.py`
   - Newly created standalone scripts/utilities -> `src/packages/scripts/<script_name>.py`
   - Only place files elsewhere if the user explicitly names a different path or you are editing an existing project module.
   - Always run a syntax/smoke test on every created script or skill before declaring completion.
"""


def _serialize_tool_calls(tool_calls: list[Any]) -> list[dict[str, Any]]:
    return [
        {
            "id": tc.id,
            "type": "function",
            "function": {
                "name": tc.function.name,
                "arguments": tc.function.arguments,
            },
        }
        for tc in tool_calls
    ]


class DevAgent:
    """Autonomous developer agent powered by multi-provider routing and full agentic invariants."""

    def __init__(
        self,
        workspace_root: Path | None = None,
        max_turns: int = 15,
        timeout_seconds: float = 45.0,
        confirm_callback: Callable[[str, str], bool] | None = None,
        primary_models: list[str] | None = None,
        escalation_models: list[str] | None = None,
        max_tokens_per_turn: int = 4096,
        preferred_provider: str | None = None,
        preferred_model: str | None = None,
        include_mcp: bool = True,
        deferred_tools: bool | None = True,
        verify_on_stop: bool = True,
        context_budget_tokens: int = 48_000,
        max_wall_seconds: float | None = None,
        step_timeout_seconds: float | None = 120.0,
        delegation_depth: int = 0,
        enable_journal: bool = False,
        journal_db_path: Path | None = None,
        enable_meter_line: bool = True,
        enable_progress_reminders: bool = True,
        enable_cache_keepalive: bool = True,
        keepalive_interval_s: float = 240.0,
        task_board: SharedTaskBoard | None = None,
        goal_store: AgentGoalStore | None = None,
        active_goal_id: str | None = None,
        profile: str | AgentProfile | None = None,
        enable_working_memory: bool = True,
        run_id: str | None = None,
        enable_parallel_reads: bool = True,
        max_parallel_reads: int = 4,
    ) -> None:
        resolved_profile = resolve_profile(profile)
        self.profile = resolved_profile
        self.workspace_root = Path(workspace_root) if workspace_root is not None else AGENT_WORKSPACE_DIR
        self.workspace_root.mkdir(parents=True, exist_ok=True)
        self.sandbox = CodeSandboxTool(workspace_root=self.workspace_root, timeout=timeout_seconds)
        self.cycle_breaker = ActionCycleBreaker(max_consecutive_errors=3, history_window=8)
        self.token_window = AyuContextCompactor(
            context_budget_tokens=context_budget_tokens,
            spill_dir=AGENT_EXEC_CACHE_DIR,
        )
        self.progress_monitor = SilenceProgressMonitor()
        self.enable_meter_line = enable_meter_line and resolved_profile.enable_meter_line
        self.enable_progress_reminders = (
            enable_progress_reminders and resolved_profile.enable_progress_reminders
        )
        self.enable_cache_keepalive = enable_cache_keepalive
        self.keepalive_interval_s = keepalive_interval_s
        self.task_board: SharedTaskBoard = task_board if task_board is not None else SharedTaskBoard()
        self.goal_store = goal_store
        self.active_goal_id = active_goal_id
        self.enable_working_memory = enable_working_memory
        self.enable_parallel_reads = enable_parallel_reads
        self.max_parallel_reads = max(1, max_parallel_reads)
        self._stable_run_id = (run_id or "").strip() or f"dev_{id(self)}"
        self.working_memory = WorkingMemoryFile(
            AGENT_MEMORY_DIR / f"{self._stable_run_id}.md"
        )
        self.guide_loader = DirectoryGuideLoader(self.workspace_root)
        self.checklist = AyuTaskChecklist()
        self.working_notes = AyuWorkingNotes()
        self.verify_on_stop = verify_on_stop and resolved_profile.verify_on_stop
        self.max_turns = max_turns
        self.confirm_callback = confirm_callback
        self.max_tokens_per_turn = max_tokens_per_turn
        self.max_wall_seconds = max_wall_seconds
        self.step_timeout_seconds = step_timeout_seconds
        self.delegation_depth = int(delegation_depth)
        self.task_id = self._stable_run_id
        self._interrupt_requested = False

        self._steer_lock = threading.Lock()
        self._steer_queue: list[str] = []
        self._live_messages: list[dict[str, Any]] = []

        self.preferred_provider = preferred_provider or read_env_var("PRIMARY_LLM_PROVIDER")
        self.preferred_model = preferred_model or read_env_var("PRIMARY_LLM_MODEL")
        self.primary_models = primary_models or []
        self.escalation_models = escalation_models or []

        base_tools = get_tools(
            scope="dev",
            format_type="openai",
            include_mcp=include_mcp,
            deferred=deferred_tools,
        )
        inline_tools = list(INLINE_TOOL_SCHEMAS)
        inline_tools.extend(PLUGIN_TOOL_SCHEMAS)
        inline_tools.append(TEAM_BOARD_SCHEMA)
        if self.enable_working_memory:
            inline_tools.append(WORKING_MEMORY_SCHEMA)
        if self.goal_store is not None and self.active_goal_id:
            inline_tools.append(GOAL_MANAGE_SCHEMA)
        if enable_journal:
            inline_tools.append(RECALL_PAST_RUNS_SCHEMA)
        if self.delegation_depth < MAX_DELEGATION_DEPTH:
            inline_tools.append(DELEGATE_SUBTASK_SCHEMA)
        combined_tools = list(base_tools) + inline_tools
        if resolved_profile.allowed_tools is not None:
            combined_tools = [
                t
                for t in combined_tools
                if ((t.get("function") or {}).get("name") or t.get("name")) in resolved_profile.allowed_tools
            ]
        self.tools = combined_tools
        self.valid_tool_names = collect_declared_tool_names(self.tools)
        self.registry = get_provider_registry()

        self.spawner = AyuSubagentSpawner(
            workspace_root=self.workspace_root,
            depth=self.delegation_depth,
            preferred_provider=self.preferred_provider,
            preferred_model=self.preferred_model,
            task_board=self.task_board,
        )
        self.journal = AgentRunJournal(db_path=journal_db_path) if enable_journal else None
        self.recall_index = SessionRecallIndex(db_path=self.journal.db_path) if self.journal is not None else None
        self.plugin_host = DevPluginHost(
            self.workspace_root,
            spill_dir=AGENT_SPILL_DIR,
            journal_db_path=self.journal.db_path if self.journal is not None else None,
        )

    def request_interrupt(self) -> None:
        """Signal cooperative cancellation to this agent and any active child agents."""
        self._interrupt_requested = True
        self.spawner.interrupt_all()

    def steer(self, instruction: str) -> None:
        """Queue a live operator correction to be injected after the active tool round."""
        clean = (instruction or "").strip()
        if not clean:
            return
        with self._steer_lock:
            self._steer_queue.append(clean)

    def _drain_steer_messages(self) -> list[str]:
        with self._steer_lock:
            if not self._steer_queue:
                return []
            drained = list(self._steer_queue)
            self._steer_queue.clear()
            return drained

    async def ask_side_question(self, question: str) -> str:
        """Answer a side question using a read-only snapshot without mutating live context."""
        snapshot = copy.deepcopy(self._live_messages)
        while snapshot and snapshot[-1].get("role") != "assistant":
            snapshot.pop()
        while snapshot and snapshot[-1].get("role") == "assistant" and snapshot[-1].get("tool_calls"):
            snapshot.pop()
        if not snapshot:
            snapshot = [{"role": "system", "content": "Answer concisely based on the current goal."}]
        snapshot.append({
            "role": "user",
            "content": f"[SIDE QUESTION — answer concisely without tools]\n{question.strip()}",
        })
        resp = await dispatch_llm_completion(
            messages=snapshot,
            tools=None,
            max_tokens=512,
            temperature=0.1,
            preferred_provider=self.preferred_provider,
            preferred_model=self.preferred_model,
        )
        visible, _ = extract_visible_reply(str(resp.content or ""))
        return visible or str(resp.content or "")

    def _check_safety(self, tool_name: str, args: dict[str, Any]) -> tuple[bool, str | None]:
        """Tier 3 Safety Gate: Blocks destructive actions without explicit user approval."""
        cmd = args.get("command") or args.get("code") or ""
        if _DESTRUCTIVE_PATTERN.search(cmd):
            logger.warning("[DevAgent:Safety] Destructive command identified: '%s'", cmd)
            if self.confirm_callback is not None:
                approved = self.confirm_callback(
                    "Destructive Operation Confirmation",
                    f"DevAgent requests permission to execute:\n{cmd}",
                )
                if not approved:
                    return False, "[USER REJECTED] The operator denied authorization for this destructive action."
            else:
                return False, (
                    f"[SAFETY INTERCEPTION] Command '{cmd[:60]}' matches a destructive deletion or reset pattern. "
                    "Find a non-destructive alternative."
                )
        return True, None

    def _persist_journal(
        self,
        run_id: str,
        goal: str,
        status: str,
        messages: list[dict[str, Any]],
        turn_log: list[dict[str, Any]],
        *,
        summary: str = "",
    ) -> None:
        if status in ("completed", "failed", "interrupted", "timeout", "exhausted"):
            try:
                from brain.awareness.proactive.system.runtime_signals import (
                    emit_job_completion_signal,
                )
                emit_job_completion_signal(
                    f"autonomous:{run_id}",
                    f"Goal '{goal[:120]}' {status} after {len(turn_log)} steps.",
                    success=(status == "completed"),
                )
            except Exception:
                pass
        if self.journal is None:
            return
        try:
            self.journal.save_snapshot(
                run_id,
                goal=goal,
                status=status,
                transcript=messages,
                checklist=self.checklist.to_list(),
                task_board=self.task_board.to_list(),
                step_log=turn_log,
                summary=summary,
            )
        except Exception as exc:
            logger.debug("[DevAgent:Journal] Snapshot skipped: %s", exc)

    async def run(
        self,
        goal: str,
        on_step_callback: Callable[[dict[str, Any]], None] | None = None,
        *,
        plan_only: bool = False,
        resume_run_id: str | None = None,
    ) -> dict[str, Any]:
        """Execute the autonomous `DevAgent` loop until completion, failure, or quota expiry."""
        logger.info("[DevAgent] Starting task: '%s' (plan_only=%s)", goal, plan_only)
        self._interrupt_requested = False
        self.cycle_breaker.reset()
        self.guide_loader.reset()
        self.checklist.reset()
        self.working_notes.reset()
        self.progress_monitor.reset()
        get_verification_ledger().reset_task(self.task_id, self.workspace_root)

        active_providers = self.registry.get_active_providers(preferred_provider=self.preferred_provider)
        if not active_providers:
            return {
                "success": False,
                "turns": 0,
                "summary": (
                    "Cannot start DevAgent: No active LLM provider credentials configured in .env. "
                    "Please configure at least one API key."
                ),
                "history": [],
            }

        run_id = resume_run_id or self._stable_run_id
        messages: list[dict[str, Any]] = []
        turn_log: list[dict[str, Any]] = []

        if resume_run_id and self.journal is not None:
            loaded = self.journal.load_for_resume(resume_run_id)
            if loaded and loaded.get("transcript"):
                messages = loaded["transcript"]
                self.checklist.load_items(loaded.get("checklist") or [])
                self.task_board.load_items(loaded.get("task_board") or [])
                turn_log = loaded.get("step_log") or []

        if not messages:
            prompt_tpl = self.profile.system_prompt_override or AUTONOMOUS_SYSTEM_PROMPT
            system_inst = prompt_tpl.format(goal=goal)
            if self.goal_store is not None and self.active_goal_id:
                system_inst = (
                    f"{system_inst}\n- goal_manage(action, progress_summary): "
                    "Read or update the active multi-round goal."
                )
            try:
                from brain.awareness.self.context.self_graph import get_self_graph

                graph_digest = get_self_graph(self.workspace_root).render_prompt_digest(max_chars=1800)
                if graph_digest:
                    system_inst = f"{system_inst}\n\nCODEBASE SELF-GRAPH DIGEST:\n{graph_digest}"
            except Exception:
                pass
            try:
                from core.capabilities import build_codebase_capabilities_prompt

                cap_digest = build_codebase_capabilities_prompt(workspace_root=self.workspace_root)
                if cap_digest:
                    system_inst = f"{system_inst}\n\n{cap_digest}"
            except Exception:
                pass
            try:
                plugin_block = self.plugin_host.render_startup_block()
                if plugin_block:
                    system_inst = f"{system_inst}\n\n{plugin_block}"
            except Exception:
                pass
            if plan_only:
                system_inst = f"{system_inst}\n\n{build_plan_mode_directive(goal)}"
            messages = [
                {"role": "system", "content": system_inst},
                {"role": "user", "content": f"Please execute and verify this goal: {goal}"},
            ]

        self._live_messages = messages
        quota = StepQuota(self.max_turns)
        wall_clock = WallClockQuota(self.max_wall_seconds)
        recovery_flags = AttemptRecoveryFlags()
        blank_monitor = BlankReplyMonitor(max_retries=2)
        cutoff_monitor = LengthCutoffMonitor(max_continuations=3)
        invalid_tool_streak = 0
        last_provider_used = ""
        last_model_used = ""
        pending_verification_reply: str | None = None
        has_written_code = False
        write_nudge_sent = False
        effective_max_tokens = self.max_tokens_per_turn
        _verify_cmd_tools = frozenset({
            "bash__run_script",
            "windows_mcp__powershell",
            "python__run_script",
            "ayu_exec_code",
        })
        _write_code_tools = frozenset({"write_file", "edit_file", "patch_files"})

        def _build_result(success: bool, turns: int, summary: str) -> dict[str, Any]:
            return {
                "success": success,
                "turns": turns,
                "summary": summary,
                "deliverables": self.plugin_host.list_deliverables(),
                "history": turn_log,
                "provider": last_provider_used,
                "model": last_model_used,
                "token_usage": {
                    "last_prompt_tokens": self.token_window.last_prompt_tokens,
                    "total_prompt_tokens": self.token_window.total_prompt_tokens,
                    "total_cached_tokens": self.token_window.total_cached_tokens,
                    "total_completion_tokens": self.token_window.total_completion_tokens,
                },
            }

        async def _compact_digest(summary_msgs: list[dict[str, Any]]) -> tuple[str, str]:
            resp = await dispatch_llm_completion(
                messages=summary_msgs,
                tools=None,
                max_tokens=900,
                temperature=0.1,
                preferred_provider=self.preferred_provider,
                preferred_model=self.preferred_model,
            )
            return str(resp.content or ""), str(resp.finish_reason or "stop")

        while quota.consume():
            turn = quota.used
            if self._interrupt_requested:
                seal_dangling_tool_calls(messages, "[Interrupted by operator.]")
                self._persist_journal(run_id, goal, "interrupted", messages, turn_log)
                return {
                    "success": False,
                    "turns": turn - 1,
                    "summary": "Task interrupted by operator.",
                    "history": turn_log,
                }

            if wall_clock.is_expired():
                seal_dangling_tool_calls(messages, "[Wall-clock run budget expired.]")
                self._persist_journal(run_id, goal, "timeout", messages, turn_log)
                return {
                    "success": False,
                    "turns": turn - 1,
                    "summary": f"Exceeded wall-clock run budget ({wall_clock.max_wall_seconds:.0f}s).",
                    "history": turn_log,
                }

            logger.info("[DevAgent] === Step %d / %d ===", turn, self.max_turns)
            try:
                from helpers.agent.tools.checkpoints import get_checkpoint_store
                get_checkpoint_store().new_turn()
            except Exception:
                pass

            if self.cycle_breaker.is_stagnant:
                logger.warning("[DevAgent] Stagnation active (>=3 failures). Escalating step.")
                self.token_window.queue_advisory(
                    "[STAGNATION ADVISORY] Multiple consecutive actions failed. "
                    "Do NOT retry identical commands — inspect files and change strategy."
                )

            quota_warn = quota.pop_checkpoint_notice()
            if quota_warn:
                self.token_window.queue_advisory(quota_warn)

            wall_warn = wall_clock.pop_wrapup_notice()
            if wall_warn:
                self.token_window.queue_advisory(wall_warn)

            scrub_transcript_surrogates(messages)
            messages = self.token_window.proactive_prune(messages)
            pre_compact_len = len(messages)
            messages = await self.token_window.compact_transcript(messages, summarizer=_compact_digest)
            if self.enable_working_memory and len(messages) < pre_compact_len:
                wm_block = self.working_memory.render_injection_block()
                if wm_block:
                    self.token_window.queue_advisory(wm_block)
            self._live_messages = messages

            try:
                assistant_msg = await await_with_deadline(
                    dispatch_llm_completion(
                        messages=messages,
                        tools=self.tools,
                        max_tokens=effective_max_tokens,
                        temperature=0.2,
                        escalate=self.cycle_breaker.is_stagnant,
                        preferred_provider=self.preferred_provider,
                        preferred_model=self.preferred_model,
                    ),
                    timeout_s=self.step_timeout_seconds,
                    label="LLM completion",
                )
                self.token_window.record_usage(assistant_msg.usage_tokens)
                last_provider_used = str(getattr(assistant_msg, "provider_name", "") or last_provider_used)
                last_model_used = str(getattr(assistant_msg, "model_name", "") or last_model_used)
                effective_max_tokens = self.max_tokens_per_turn
            except Exception as gen_err:
                fault_kind = categorize_runtime_fault(gen_err)
                if fault_kind == "unknown":
                    from routers.fault_taxonomy import classify_provider_fault
                    if classify_provider_fault(gen_err).should_compress:
                        fault_kind = "context_overflow"
                if fault_kind == "unicode_encode" and repair_encoding_fault(
                    gen_err, messages, passes_used=recovery_flags.encoding_repairs
                ):
                    recovery_flags.encoding_repairs += 1
                    quota.refund()
                    continue
                if fault_kind in ("context_overflow", "payload_too_large") and recovery_flags.overflow_compactions < 2:
                    logger.warning("[DevAgent] Overflow (%s); attempting image offload / compaction.", fault_kind)
                    offloaded, n_evicted = offload_images_on_overflow(messages)
                    if n_evicted > 0:
                        logger.info("[DevAgent] Offloaded %d image/media part(s); retrying without summarization.", n_evicted)
                        messages = offloaded
                    else:
                        messages = await self.token_window.compact_transcript(
                            messages, summarizer=_compact_digest, force=True
                        )
                        if self.enable_working_memory:
                            wm_block = self.working_memory.render_injection_block()
                            if wm_block:
                                self.token_window.queue_advisory(wm_block)
                    self._live_messages = messages
                    recovery_flags.overflow_compactions += 1
                    quota.refund()
                    continue

                logger.error("[DevAgent] Step %d generation failed: %s", turn, gen_err)
                seal_dangling_tool_calls(messages, "[Aborted due to model generation error.]")
                self._persist_journal(run_id, goal, "failed", messages, turn_log)
                return {
                    "success": False,
                    "turns": turn,
                    "summary": f"DevAgent failed during model generation: {gen_err}",
                    "history": turn_log,
                }

            response_text = assistant_msg.content or ""
            raw_tool_calls = assistant_msg.tool_calls or []
            finish_reason = str(getattr(assistant_msg, "finish_reason", "stop") or "stop")

            # ── Path A: Text-only response ──────────────────────────────────────
            if not raw_tool_calls:
                cutoff_verdict = cutoff_monitor.evaluate(response_text, finish_reason)
                if cutoff_verdict.action == "abort":
                    self._persist_journal(run_id, goal, "failed", messages, turn_log)
                    return {
                        "success": False,
                        "turns": turn,
                        "summary": cutoff_verdict.reason,
                        "history": turn_log,
                    }
                if cutoff_verdict.action == "continue":
                    messages.append({"role": "assistant", "content": response_text})
                    messages.append({
                        "role": "user",
                        "content": "Your previous response was cut off by the output length limit. Continue seamlessly from where you stopped.",
                    })
                    continue

                full_text = cutoff_verdict.assembled_text
                visible_text, _ = extract_visible_reply(full_text)
                messages.append({"role": "assistant", "content": full_text})

                if "[GOAL_ACHIEVED]" in full_text:
                    blank_monitor.reset()
                    ready, verify_nudge = check_completion_readiness(
                        self.task_id,
                        self.workspace_root,
                        enabled=self.verify_on_stop and not plan_only,
                        max_nudges=2,
                    )
                    if not ready and verify_nudge:
                        logger.info("[DevAgent] Verification Stop-Gate held completion at step %d.", turn)
                        pending_verification_reply = full_text.split("[GOAL_ACHIEVED]", 1)[1].strip()
                        messages.append({"role": "user", "content": verify_nudge})
                        continue
                    summary = full_text.split("[GOAL_ACHIEVED]", 1)[1].strip()
                    self._persist_journal(run_id, goal, "completed", messages, turn_log, summary=summary or full_text)
                    return _build_result(True, turn, summary or full_text)

                if "[GOAL_FAILED]" in full_text:
                    summary = full_text.split("[GOAL_FAILED]", 1)[1].strip()
                    self._persist_journal(run_id, goal, "failed", messages, turn_log, summary=summary or full_text)
                    return {
                        "success": False,
                        "turns": turn,
                        "summary": summary or full_text,
                        "history": turn_log,
                    }

                if not visible_text:
                    blank_action = blank_monitor.record_blank(
                        model=getattr(assistant_msg, "model_name", "") or (self.preferred_model or ""),
                        provider=getattr(assistant_msg, "provider_name", "") or (self.preferred_provider or ""),
                        finish_reason=finish_reason,
                        usage_tokens=getattr(assistant_msg, "usage_tokens", None),
                    )
                    if blank_action == "abort":
                        self._persist_journal(run_id, goal, "failed", messages, turn_log)
                        return {
                            "success": False,
                            "turns": turn,
                            "summary": "Model returned repeated blank responses with no actionable output.",
                            "history": turn_log,
                        }
                else:
                    blank_monitor.reset()

                nudge_extra = self.token_window.drain_advisories()
                prompt_next = (
                    "Proceed with the next concrete tool action to make progress, "
                    "or emit [GOAL_ACHIEVED] with a summary if verification is complete."
                )
                messages.append({
                    "role": "user",
                    "content": f"{prompt_next}\n\n{nudge_extra}" if nudge_extra else prompt_next,
                })
                continue

            # ── Path B: Tool-calling round ──────────────────────────────────────
            blank_monitor.reset()
            cutoff_monitor.reset()
            if self.enable_progress_reminders:
                visible_progress, _ = extract_visible_reply(response_text)
                self.progress_monitor.observe(visible_progress)

            deduped_calls = collapse_duplicate_calls(raw_tool_calls)
            report, invalid_tool_streak = inspect_proposed_calls(
                deduped_calls,
                valid_names=self.valid_tool_names if self.valid_tool_names else None,
                finish_reason=finish_reason,
                invalid_streak=invalid_tool_streak,
            )

            if report.truncated_args_detected and recovery_flags.truncated_arg_retries < 1:
                recovery_flags.truncated_arg_retries += 1
                effective_max_tokens = min(16384, max(self.max_tokens_per_turn * 2, 4096))
                quota.refund()
                continue

            msg_dict: dict[str, Any] = {
                "role": "assistant",
                "tool_calls": _serialize_tool_calls(deduped_calls),
            }
            if response_text:
                msg_dict["content"] = response_text
            messages.append(msg_dict)

            for invalid_call in report.invalid_calls:
                messages.append({
                    "role": "tool",
                    "tool_call_id": invalid_call.call_id,
                    "name": invalid_call.name,
                    "content": invalid_call.error or "[TOOL ERROR] Invalid tool call.",
                })

            if report.should_halt:
                seal_dangling_tool_calls(messages, report.halt_reason)
                self._persist_journal(run_id, goal, "failed", messages, turn_log)
                return {
                    "success": False,
                    "turns": turn,
                    "summary": report.halt_reason,
                    "history": turn_log,
                }

            n_valid = len(report.valid_calls)

            def _finalize_tool_result(
                idx_tc: int,
                v_call: Any,
                tool_output: str,
            ) -> None:
                fn_name_f = v_call.name
                fn_args_f = v_call.args
                tool_output = self.plugin_host.spill_output(tool_output, label=fn_name_f)
                guide_block = self.guide_loader.load_for_call(fn_name_f, fn_args_f)
                if guide_block:
                    tool_output = f"{tool_output.rstrip()}\n\n{guide_block}" if tool_output.strip() else guide_block

                if idx_tc == n_valid - 1:
                    if self.enable_progress_reminders:
                        reminder = self.progress_monitor.pop_reminder()
                        if reminder:
                            self.token_window.queue_advisory(reminder)
                    if self.enable_meter_line:
                        self.token_window.queue_advisory(
                            self.token_window.format_meter_line(
                                turn=turn,
                                max_turns=self.max_turns,
                                elapsed_s=wall_clock.elapsed_seconds,
                            )
                        )
                    tool_output = self.token_window.fold_advisory_into_observation(tool_output)

                step_record = {
                    "turn": turn,
                    "turn_max": self.max_turns,
                    "tool": fn_name_f,
                    "args": fn_args_f,
                    "output": tool_output[:300],
                    "provider": last_provider_used,
                    "model": last_model_used,
                    "elapsed_s": round(wall_clock.elapsed_seconds, 1),
                    "is_stagnant": self.cycle_breaker.is_stagnant,
                    "context_budget_tokens": self.token_window.context_budget_tokens,
                    "token_usage": {
                        "last_prompt_tokens": self.token_window.last_prompt_tokens,
                        "total_prompt_tokens": self.token_window.total_prompt_tokens,
                        "total_cached_tokens": self.token_window.total_cached_tokens,
                        "total_completion_tokens": self.token_window.total_completion_tokens,
                    },
                }
                turn_log.append(step_record)
                if on_step_callback:
                    try:
                        on_step_callback(step_record)
                    except Exception:
                        pass

                messages.append({
                    "role": "tool",
                    "tool_call_id": v_call.call_id,
                    "name": fn_name_f,
                    "content": tool_output,
                })

            batches = (
                partition_tool_batches(report.valid_calls, name_fn=lambda c: c.name)
                if self.enable_parallel_reads
                else [(False, [(i, c)]) for i, c in enumerate(report.valid_calls)]
            )

            for is_parallel, group in batches:
                if self._interrupt_requested:
                    seal_dangling_tool_calls(messages, "[Interrupted by operator before tool execution.]")
                    self._persist_journal(run_id, goal, "interrupted", messages, turn_log)
                    return {
                        "success": False,
                        "turns": turn,
                        "summary": "Task interrupted by operator.",
                        "history": turn_log,
                    }

                if is_parallel:
                    to_run: list[tuple[int, Any]] = []
                    pre_outputs: dict[int, str] = {}
                    for idx_tc, v_call in group:
                        fn_name = v_call.name
                        fn_args = v_call.args
                        print(f"[DevAgent:Turn {turn}] Action proposed (parallel): {fn_name}({fn_args})")
                        is_allowed, loop_warning = self.cycle_breaker.check_and_record(fn_name, fn_args)
                        if not is_allowed:
                            pre_outputs[idx_tc] = str(loop_warning or "Cycle breaker blocked repetitive call.")
                            self.cycle_breaker.record_outcome(exit_code=1, has_error=True, tool_name=fn_name, args=fn_args)
                            continue
                        is_safe, safety_warning = self._check_safety(fn_name, fn_args)
                        if not is_safe:
                            pre_outputs[idx_tc] = str(safety_warning or "Blocked by safety policy.")
                            self.cycle_breaker.record_outcome(exit_code=1, has_error=True, tool_name=fn_name, args=fn_args)
                            continue
                        to_run.append((idx_tc, v_call))

                    async def _exec_read(entry: tuple[int, Any]) -> dict[str, Any]:
                        _, vc = entry
                        return await await_with_deadline(
                            dispatch_tool(
                                name=vc.name,
                                args=vc.args,
                                context={
                                    "sandbox": self.sandbox,
                                    "workspace_root": self.workspace_root,
                                    "tool_scope": "dev",
                                    "task_id": self.task_id,
                                    "session_id": self.task_id,
                                },
                            ),
                            timeout_s=self.step_timeout_seconds,
                            label=f"tool:{vc.name}",
                        )

                    raw_results = await run_parallel_bounded(
                        to_run,
                        _exec_read,
                        max_concurrency=self.max_parallel_reads,
                    )
                    by_idx: dict[int, Any] = {
                        entry[0]: result for entry, result in zip(to_run, raw_results)
                    }

                    for idx_tc, v_call in group:
                        if idx_tc in pre_outputs:
                            _finalize_tool_result(idx_tc, v_call, pre_outputs[idx_tc])
                            continue
                        fn_name = v_call.name
                        fn_args = v_call.args
                        raw_res = by_idx[idx_tc]
                        if isinstance(raw_res, StepDeadlineError):
                            logger.warning("[DevAgent:Timeout] %s", raw_res)
                            tool_output = f"[TOOL TIMEOUT] {raw_res}"
                            self.cycle_breaker.record_outcome(exit_code=1, has_error=True, tool_name=fn_name, args=fn_args)
                        elif isinstance(raw_res, BaseException):
                            tool_output = f"[TOOL ERROR] {raw_res}"
                            self.cycle_breaker.record_outcome(exit_code=1, has_error=True, tool_name=fn_name, args=fn_args)
                        else:
                            is_success = bool(raw_res.get("success", False))
                            exit_code = int(raw_res.get("exit_code", 0 if is_success else 1))
                            tool_output = self.cycle_breaker.stub_duplicate_output(
                                fn_name,
                                fn_args,
                                str(raw_res.get("output") or ""),
                                is_error=(not is_success or exit_code != 0),
                            )
                            self.cycle_breaker.record_outcome(
                                exit_code=exit_code,
                                has_error=not is_success,
                                tool_name=fn_name,
                                args=fn_args,
                            )
                            fn_low = fn_name.strip().lower()
                            if fn_low in _write_code_tools and is_success:
                                has_written_code = True
                                self.plugin_host.record_deliverable(
                                    str(fn_args.get("path") or fn_args.get("file_path") or ""),
                                    action="created" if fn_low == "write_file" else "modified",
                                    tool=fn_name,
                                )
                                try:
                                    from brain.awareness.self.context.self_graph import get_self_graph

                                    get_self_graph(self.workspace_root).refresh(force=False)
                                except Exception:
                                    pass
                            if fn_low in _verify_cmd_tools:
                                cmd_str = str(fn_args.get("command") or fn_args.get("code") or "")
                                if cmd_str:
                                    get_verification_ledger().observe_command_run(
                                        self.task_id,
                                        cmd_str,
                                        exit_code=exit_code,
                                        workspace_root=self.workspace_root,
                                    )
                        _finalize_tool_result(idx_tc, v_call, tool_output)
                    continue

                idx_tc, v_call = group[0]
                fn_name = v_call.name
                fn_args = v_call.args
                print(f"[DevAgent:Turn {turn}] Action proposed: {fn_name}({fn_args})")

                if plan_only and fn_name.strip().lower() in MUTATING_TOOL_NAMES:
                    tool_output = f"[PLAN MODE] Tool '{fn_name}' is blocked in read-only plan mode."
                else:
                    inline_res = execute_inline_tool(
                        fn_name,
                        fn_args,
                        checklist=self.checklist,
                        notes=self.working_notes,
                    )
                    if inline_res is not None:
                        tool_output = str(inline_res.get("output") or "")
                    elif (plugin_res := self.plugin_host.execute_tool(fn_name, fn_args)) is not None:
                        tool_output = str(plugin_res.get("output") or "")
                    elif fn_name.strip().lower() == "team_board":
                        board_res = execute_team_board_tool(
                            fn_args,
                            board=self.task_board,
                            agent_id=self.task_id,
                        )
                        tool_output = str(board_res.get("output") or "")
                    elif (
                        fn_name.strip().lower() == "goal_manage"
                        and self.goal_store is not None
                        and self.active_goal_id
                    ):
                        goal_res = execute_goal_manage_tool(
                            fn_args,
                            goal_store=self.goal_store,
                            goal_id=self.active_goal_id,
                        )
                        tool_output = str(goal_res.get("output") or "")
                    elif fn_name.strip().lower() == "working_memory" and self.enable_working_memory:
                        wm_res = execute_working_memory_tool(fn_args, memory=self.working_memory)
                        tool_output = str(wm_res.get("output") or "")
                    elif fn_name.strip().lower() == "recall_past_runs" and self.recall_index is not None:
                        rec_res = execute_recall_tool(fn_args, recall=self.recall_index)
                        tool_output = str(rec_res.get("output") or "")
                    elif fn_name.strip().lower() == "delegate_subtask":
                        sub_res = await self.spawner.spawn(
                            SubtaskRequest(
                                goal=str(fn_args.get("goal") or ""),
                                max_turns=int(fn_args.get("max_turns") or 6),
                                read_only=True if plan_only else bool(fn_args.get("read_only", False)),
                            )
                        )
                        tool_output = str(sub_res.get("output") or "")
                    else:
                        is_allowed, loop_warning = self.cycle_breaker.check_and_record(fn_name, fn_args)
                        if not is_allowed:
                            tool_output = str(loop_warning or "Cycle breaker blocked repetitive call.")
                            self.cycle_breaker.record_outcome(exit_code=1, has_error=True, tool_name=fn_name, args=fn_args)
                        else:
                            is_safe, safety_warning = self._check_safety(fn_name, fn_args)
                            if not is_safe:
                                tool_output = str(safety_warning or "Blocked by safety policy.")
                                self.cycle_breaker.record_outcome(exit_code=1, has_error=True, tool_name=fn_name, args=fn_args)
                            else:
                                try:
                                    tool_coro = await_with_deadline(
                                        dispatch_tool(
                                            name=fn_name,
                                            args=fn_args,
                                            context={
                                                "sandbox": self.sandbox,
                                                "workspace_root": self.workspace_root,
                                                "tool_scope": "dev",
                                                "task_id": self.task_id,
                                                "session_id": self.task_id,
                                            },
                                        ),
                                        timeout_s=self.step_timeout_seconds,
                                        label=f"tool:{fn_name}",
                                    )
                                    if self.enable_cache_keepalive and fn_name.strip().lower() in KEEPALIVE_TOOL_NAMES:
                                        _keep_provider = str(
                                            getattr(assistant_msg, "provider_name", "")
                                            or (self.preferred_provider or "")
                                        )
                                        _keep_model = str(
                                            getattr(assistant_msg, "model_name", "")
                                            or (self.preferred_model or "")
                                        )
                                        _keep_msgs = copy.deepcopy(messages)

                                        async def _ping_cache() -> None:
                                            await dispatch_llm_completion(
                                                messages=_keep_msgs,
                                                tools=self.tools,
                                                max_tokens=1,
                                                temperature=0.0,
                                                preferred_provider=_keep_provider or None,
                                                preferred_model=_keep_model or None,
                                            )

                                        exec_res = await run_with_cache_keepalive(
                                            tool_coro,
                                            enabled=True,
                                            provider_name=_keep_provider,
                                            model_name=_keep_model,
                                            ping_fn=_ping_cache,
                                            interval_s=self.keepalive_interval_s,
                                            is_interrupted=lambda: self._interrupt_requested,
                                        )
                                    else:
                                        exec_res = await tool_coro
                                    is_success = bool(exec_res.get("success", False))
                                    exit_code = int(exec_res.get("exit_code", 0 if is_success else 1))
                                    tool_output = self.cycle_breaker.stub_duplicate_output(
                                        fn_name,
                                        fn_args,
                                        str(exec_res.get("output") or ""),
                                        is_error=(not is_success or exit_code != 0),
                                    )
                                    self.cycle_breaker.record_outcome(
                                        exit_code=exit_code,
                                        has_error=not is_success,
                                        tool_name=fn_name,
                                        args=fn_args,
                                    )
                                    fn_low = fn_name.strip().lower()
                                    if fn_low in _write_code_tools and is_success:
                                        has_written_code = True
                                        self.plugin_host.record_deliverable(
                                            str(fn_args.get("path") or fn_args.get("file_path") or ""),
                                            action="created" if fn_low == "write_file" else "modified",
                                            tool=fn_name,
                                        )
                                        try:
                                            from brain.awareness.self.context.self_graph import get_self_graph

                                            get_self_graph(self.workspace_root).refresh(force=False)
                                        except Exception:
                                            pass
                                    if fn_low in _verify_cmd_tools:
                                        cmd_str = str(fn_args.get("command") or fn_args.get("code") or "")
                                        if cmd_str:
                                            get_verification_ledger().observe_command_run(
                                                self.task_id,
                                                cmd_str,
                                                exit_code=exit_code,
                                                workspace_root=self.workspace_root,
                                            )
                                except StepDeadlineError as t_err:
                                    logger.warning("[DevAgent:Timeout] %s", t_err)
                                    tool_output = f"[TOOL TIMEOUT] {t_err}"
                                    self.cycle_breaker.record_outcome(
                                        exit_code=1,
                                        has_error=True,
                                        tool_name=fn_name,
                                        args=fn_args,
                                    )

                _finalize_tool_result(idx_tc, v_call, tool_output)

            # Write-early guardrail: nudge once if half the budget is spent with zero file edits.
            if (
                not plan_only
                and not has_written_code
                and not write_nudge_sent
                and turn >= max(6, self.max_turns // 2)
            ):
                write_nudge_sent = True
                messages.append({
                    "role": "user",
                    "content": (
                        "[BUDGET CHECK] You have used half your turn budget without writing or editing any file. "
                        "Stop further probing, write the cleanest working implementation now, and spend remaining turns testing it."
                    ),
                })

            # Inject any live operator steering instructions after tool round (role-safe)
            for steer_text in self._drain_steer_messages():
                messages.append({"role": "user", "content": f"[LIVE STEER] {steer_text}"})

            self._persist_journal(run_id, goal, "running", messages, turn_log)

        seal_dangling_tool_calls(messages, "[Max step quota reached.]")
        goal_completed_via_tool = False
        goal_done_summary = ""
        if self.goal_store is not None and self.active_goal_id:
            try:
                _g = self.goal_store.get(self.active_goal_id)
                if _g is not None and _g.status == "completed":
                    goal_completed_via_tool = True
                    goal_done_summary = _g.progress_summary or "Goal marked complete via goal_manage."
            except Exception:
                pass
        if goal_completed_via_tool:
            self._persist_journal(run_id, goal, "completed", messages, turn_log, summary=goal_done_summary)
            return _build_result(True, self.max_turns, goal_done_summary)
        self._persist_journal(run_id, goal, "exhausted", messages, turn_log)
        summary = f"Exceeded maximum turn budget ({self.max_turns} turns) before goal completion."
        if pending_verification_reply:
            summary = f"{summary}\n\n[Last unverified candidate summary]\n{pending_verification_reply}"
        return {
            "success": False,
            "turns": self.max_turns,
            "summary": summary,
            "history": turn_log,
        }


__all__ = ["AUTONOMOUS_SYSTEM_PROMPT", "DevAgent"]

