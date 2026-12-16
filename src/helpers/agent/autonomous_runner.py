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
    HELPERS_DIR,
)
from core.config import (
    PROJECT_ROOT as _WORKSPACE_ROOT,
)

_CURRENT_DIR = HELPERS_DIR / "agent"

from helpers.agent.call_inspector import (
    collapse_duplicate_calls,
    collect_declared_tool_names,
    inspect_proposed_calls,
)
from helpers.agent.cycle_breaker import ActionCycleBreaker
from helpers.agent.execution_ledger import AttemptRecoveryFlags, StepQuota
from helpers.agent.fault_handler import categorize_runtime_fault, repair_encoding_fault
from helpers.agent.inline_capabilities import (
    INLINE_TOOL_SCHEMAS,
    MUTATING_TOOL_NAMES,
    AyuTaskChecklist,
    AyuWorkingNotes,
    build_plan_mode_directive,
    execute_inline_tool,
)
from helpers.agent.output_sentinel import (
    BlankReplyMonitor,
    LengthCutoffMonitor,
    extract_visible_reply,
)
from helpers.agent.scoped_guides import DirectoryGuideLoader
from helpers.agent.session_journal import AgentRunJournal
from helpers.agent.subagent_spawner import (
    DELEGATE_SUBTASK_SCHEMA,
    MAX_DELEGATION_DEPTH,
    AyuSubagentSpawner,
    SubtaskRequest,
)
from helpers.agent.context_engine import AyuContextCompactor
from helpers.agent.tools.diagnostics.verification_ledger import (
    check_completion_readiness,
    get_verification_ledger,
)
from helpers.agent.transcript_hygiene import (
    scrub_transcript_surrogates,
    seal_dangling_tool_calls,
)
from helpers.agent.watchdog import (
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
    r"\b(rm\s+-rf|rmdir\s+/[sq]|Remove-Item\s+.*-Recurse|del\s+/[fqs]|git\s+reset\s+--hard|git\s+clean\s+-[fxd]+|format\s+[a-z]:|diskpart|taskkill\s+/f)\b",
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
- bash__run_script(command, cwd, background, watch_patterns, notify_on_complete): Execute shell commands.
- manage_process(action, session_id, data, timeout, offset, limit): Manage background processes.
- python__run_script(code): Fast stateless single-shot Python execution.
- ayu_exec_code(code, reset, timeout): Persistent stateful Python kernel.
- workspace_checkpoint(action, ...): Capture or restore isolated shadow-git snapshots.
- clarify(question, options): Ask the operator a concise clarifying question.
- todo_manage(action, item, item_id): Track structured subtasks (`add`, `complete`, `fail`, `list`).
- scratchpad_note(action, key, value): Store/recall working notes for this run.
- delegate_subtask(goal, max_turns, read_only): Delegate a bounded subtask to a child DevAgent.

STRICT EXECUTION PROTOCOL:
1. INVESTIGATE FIRST: Inspect files using read_file or search_files before making changes.
2. PREFER DEDICATED FILE TOOLS: Use read_file and write_file/edit_file instead of shell string hacks. If edit_file/write_file reports a partial-read or stale-read block, immediately call read_file(path) with NO start_line/end_line before retrying.
3. TEST & VERIFY: Run targeted tests with bash__run_script to verify code functionality.
4. REPETITION FORBIDDEN: If an action fails, adjust your hypothesis before retrying.
5. TERMINATION: When verified complete, emit [GOAL_ACHIEVED] followed by an executive summary.
6. BLOCKERS: If blocked by an unresolvable roadblock, emit [GOAL_FAILED] and explain why.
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
    ) -> None:
        self.workspace_root = workspace_root or _WORKSPACE_ROOT
        self.sandbox = CodeSandboxTool(workspace_root=self.workspace_root, timeout=timeout_seconds)
        self.cycle_breaker = ActionCycleBreaker(max_consecutive_errors=3, history_window=8)
        self.token_window = AyuContextCompactor(
            context_budget_tokens=context_budget_tokens,
            spill_dir=self.workspace_root / ".logs" / ".ayu" / "exec_cache",
        )
        self.guide_loader = DirectoryGuideLoader(self.workspace_root)
        self.checklist = AyuTaskChecklist()
        self.working_notes = AyuWorkingNotes()
        self.verify_on_stop = verify_on_stop
        self.max_turns = max_turns
        self.confirm_callback = confirm_callback
        self.max_tokens_per_turn = max_tokens_per_turn
        self.max_wall_seconds = max_wall_seconds
        self.step_timeout_seconds = step_timeout_seconds
        self.delegation_depth = int(delegation_depth)
        self.task_id = f"dev_{id(self)}"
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
        if self.delegation_depth < MAX_DELEGATION_DEPTH:
            inline_tools.append(DELEGATE_SUBTASK_SCHEMA)
        self.tools = list(base_tools) + inline_tools
        self.valid_tool_names = collect_declared_tool_names(self.tools)
        self.registry = get_provider_registry()

        self.spawner = AyuSubagentSpawner(
            workspace_root=self.workspace_root,
            depth=self.delegation_depth,
            preferred_provider=self.preferred_provider,
            preferred_model=self.preferred_model,
        )
        self.journal = AgentRunJournal(db_path=journal_db_path) if enable_journal else None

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

    def _persist_journal(self, run_id: str, goal: str, status: str, messages: list[dict[str, Any]], turn_log: list[dict[str, Any]]) -> None:
        if status in ("completed", "failed", "interrupted"):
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
                step_log=turn_log,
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

        run_id = resume_run_id or self.task_id
        messages: list[dict[str, Any]] = []
        turn_log: list[dict[str, Any]] = []

        if resume_run_id and self.journal is not None:
            loaded = self.journal.load_for_resume(resume_run_id)
            if loaded and loaded.get("transcript"):
                messages = loaded["transcript"]
                self.checklist.load_items(loaded.get("checklist") or [])
                turn_log = loaded.get("step_log") or []

        if not messages:
            system_inst = AUTONOMOUS_SYSTEM_PROMPT.format(goal=goal)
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
        pending_verification_reply: str | None = None
        effective_max_tokens = self.max_tokens_per_turn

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
            messages = await self.token_window.compact_transcript(messages, summarizer=_compact_digest)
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
                    logger.warning("[DevAgent] Overflow (%s); forcing compaction and retrying.", fault_kind)
                    messages = await self.token_window.compact_transcript(
                        messages, summarizer=_compact_digest, force=True
                    )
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
                    self._persist_journal(run_id, goal, "completed", messages, turn_log)
                    return {
                        "success": True,
                        "turns": turn,
                        "summary": summary or full_text,
                        "history": turn_log,
                    }

                if "[GOAL_FAILED]" in full_text:
                    summary = full_text.split("[GOAL_FAILED]", 1)[1].strip()
                    self._persist_journal(run_id, goal, "failed", messages, turn_log)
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
            for idx_tc, v_call in enumerate(report.valid_calls):
                if self._interrupt_requested:
                    seal_dangling_tool_calls(messages, "[Interrupted by operator before tool execution.]")
                    self._persist_journal(run_id, goal, "interrupted", messages, turn_log)
                    return {
                        "success": False,
                        "turns": turn,
                        "summary": "Task interrupted by operator.",
                        "history": turn_log,
                    }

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
                    elif fn_name.strip().lower() == "delegate_subtask":
                        sub_res = await self.spawner.spawn(
                            SubtaskRequest(
                                goal=str(fn_args.get("goal") or ""),
                                max_turns=int(fn_args.get("max_turns") or 6),
                                read_only=bool(fn_args.get("read_only", False)),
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
                                    exec_res = await await_with_deadline(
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
                                except StepDeadlineError as t_err:
                                    logger.warning("[DevAgent:Timeout] %s", t_err)
                                    tool_output = f"[TOOL TIMEOUT] {t_err}"
                                    self.cycle_breaker.record_outcome(
                                        exit_code=1,
                                        has_error=True,
                                        tool_name=fn_name,
                                        args=fn_args,
                                    )

                guide_block = self.guide_loader.load_for_call(fn_name, fn_args)
                if guide_block:
                    tool_output = f"{tool_output.rstrip()}\n\n{guide_block}" if tool_output.strip() else guide_block

                if idx_tc == n_valid - 1:
                    tool_output = self.token_window.fold_advisory_into_observation(tool_output)

                step_record = {
                    "turn": turn,
                    "tool": fn_name,
                    "args": fn_args,
                    "output": tool_output[:300],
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
                    "name": fn_name,
                    "content": tool_output,
                })

            # Inject any live operator steering instructions after tool round (role-safe)
            for steer_text in self._drain_steer_messages():
                messages.append({"role": "user", "content": f"[LIVE STEER] {steer_text}"})

            self._persist_journal(run_id, goal, "running", messages, turn_log)

        seal_dangling_tool_calls(messages, "[Max step quota reached.]")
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

