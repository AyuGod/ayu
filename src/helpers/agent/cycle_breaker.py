"""
A.Y.U. Coding-Aware Action Cycle Breaker (cycle_breaker.py)
═══════════════════════════════════════════════════════════
1. Separates `ITERATIVE_TOOL_ALLOWLIST` (shell/test/search commands that tolerate
   iterative red-green debugging) from exact non-progressing replays.
2. `PROGRESS_TOOL_ALLOWLIST`: clean file edits/patches/checkpoints reset failure
   streaks so normal `edit -> re-test` workflows never trip false halts.
3. Stubs byte-identical bulky (>= 512 char) non-error repeat outputs.
4. Detects ping-pong cycles (`A -> B -> A -> B`), stagnation escalation, and
   per-run runaway caps (`max_web_searches`).
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("AYU.Agent.CycleBreaker")

REPEAT_STUB_THRESHOLD_CHARS = 512

ITERATIVE_TOOL_ALLOWLIST = frozenset({
    "bash__run_script",
    "python__run_script",
    "ayu_exec_code",
    "manage_process",
    "search_web",
    "search_files",
    "locate_file",
})

PROGRESS_TOOL_ALLOWLIST = frozenset({
    "write_file",
    "edit_file",
    "patch_files",
    "workspace_checkpoint",
    "ayu_exec_code",
    "bash__run_script",
})


class ActionCycleBreaker:
    """Monitors action history for duplicate replays, cycles, progress resets, and runaway caps."""

    def __init__(
        self,
        max_consecutive_errors: int = 3,
        history_window: int = 8,
        cycle_threshold: int = 2,
        same_tool_failure_halt_after: int = 8,
        duplicate_stub_min_chars: int = REPEAT_STUB_THRESHOLD_CHARS,
    ) -> None:
        self.max_consecutive_errors = max_consecutive_errors
        self.history_window = history_window
        self.cycle_threshold = cycle_threshold
        self.same_tool_failure_halt_after = same_tool_failure_halt_after
        self.duplicate_stub_min_chars = duplicate_stub_min_chars
        self.max_web_searches = 50

        self.action_history: List[str] = []
        self.action_details: List[Dict[str, Any]] = []
        self.consecutive_failures: int = 0
        self.iterative_tool_failures: Dict[str, int] = {}
        self.exact_failure_counts: Dict[str, int] = {}
        self.seen_outputs: Dict[Tuple[str, str], str] = {}
        self.total_actions: int = 0
        self.web_search_count: int = 0
        self._last_tool_name: str = ""
        self._last_action_hash: str = ""

    @staticmethod
    def _normalize_args(args: Dict[str, Any]) -> Dict[str, Any]:
        normalized: Dict[str, Any] = {}
        for k, v in args.items():
            if isinstance(v, str):
                normalized[k] = re.sub(r"\s+", " ", v).strip()
            elif isinstance(v, dict):
                normalized[k] = json.dumps(v, sort_keys=True)
            else:
                normalized[k] = v
        return normalized

    def fingerprint_action(self, tool_name: str, args: Dict[str, Any]) -> str:
        clean_args = self._normalize_args(args)
        serialized = f"{tool_name.lower().strip()}:{json.dumps(clean_args, sort_keys=True)}"
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:16]

    def check_and_record(
        self,
        tool_name: str,
        args: Dict[str, Any],
    ) -> Tuple[bool, Optional[str]]:
        """Check duplicate replays, oscillating cycles, failure bounds, and runaway caps."""
        clean_tool = tool_name.strip().lower()
        action_hash = self.fingerprint_action(clean_tool, args)
        clean_args = self._normalize_args(args)
        cmd_summary = clean_args.get("command") or clean_args.get("code") or str(clean_args)[:80]

        is_poller = clean_tool == "manage_process" and str(args.get("action") or "").lower() in (
            "poll",
            "log",
            "list",
            "wait",
        )
        if not is_poller and self.action_history and self.action_history[-1] == action_hash:
            logger.warning("[CycleBreaker] Immediate duplicate blocked: %s ('%s')", clean_tool, cmd_summary)
            return False, (
                f"[LOOP BLOCKED] You just executed '{tool_name}' with identical parameters without an intervening edit. "
                "Inspect the previous output/error or modify code before retrying."
            )

        if not is_poller:
            recent_window = self.action_history[-self.history_window :]
            occurrences = recent_window.count(action_hash)
            if occurrences >= self.cycle_threshold:
                logger.warning("[CycleBreaker] Cycle detected: %s ('%s') x%d", clean_tool, cmd_summary, occurrences + 1)
                return False, (
                    f"[CYCLE BLOCKED] Action '{tool_name}' repeated {occurrences + 1} times in recent turns. "
                    "Re-verify assumptions, read target files directly, and pick a genuinely new step."
                )

        if (
            clean_tool in ITERATIVE_TOOL_ALLOWLIST
            and self.iterative_tool_failures.get(clean_tool, 0) >= self.same_tool_failure_halt_after
        ):
            return False, (
                f"[TDD FAILURE CEILING] '{tool_name}' failed {self.iterative_tool_failures[clean_tool]} times without an intervening code fix. "
                "Inspect failing code files directly before running more failing commands."
            )

        if clean_tool == "search_web":
            if self.web_search_count >= self.max_web_searches:
                return False, (
                    f"[RUNAWAY CAP] Reached maximum search_web limit ({self.max_web_searches}) for this task. "
                    "Synthesize findings from already retrieved sources."
                )
            self.web_search_count += 1

        self.action_history.append(action_hash)
        self.action_details.append({"tool": clean_tool, "args": clean_args, "hash": action_hash})
        self.total_actions += 1
        self._last_tool_name = clean_tool
        self._last_action_hash = action_hash
        return True, None

    def stub_duplicate_output(
        self,
        tool_name: str,
        args: Dict[str, Any],
        output: str,
        *,
        is_error: bool = False,
    ) -> str:
        """Replace byte-identical bulky (>= 512 char) non-error repeat outputs with a short reference stub."""
        if is_error or not output or len(output) < self.duplicate_stub_min_chars:
            return output
        clean_tool = tool_name.strip().lower()
        action_hash = self.fingerprint_action(clean_tool, args)
        out_hash = hashlib.sha256(output.encode("utf-8", errors="replace")).hexdigest()[:16]
        key = (clean_tool, action_hash)
        prev_hash = self.seen_outputs.get(key)
        self.seen_outputs[key] = out_hash
        if prev_hash == out_hash:
            return (
                f"[Duplicate output omitted — `{tool_name}` with identical args returned the exact same "
                f"{len(output)}-char result seen earlier; reuse prior observation or adjust target.]"
            )
        return output

    def record_outcome(
        self,
        exit_code: int = 0,
        has_error: bool = False,
        *,
        tool_name: str = "",
        args: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Update failure streaks with coding-aware iterative tolerance and edit progress resets."""
        clean_tool = (tool_name or self._last_tool_name).strip().lower()
        failed = (exit_code != 0) or has_error

        if not failed:
            if clean_tool in PROGRESS_TOOL_ALLOWLIST:
                self.consecutive_failures = 0
                self.iterative_tool_failures.clear()
                self.exact_failure_counts.clear()
                self.action_history.clear()
            elif self.consecutive_failures > 0:
                self.consecutive_failures = 0
            return

        action_hash = self.fingerprint_action(clean_tool, args) if args is not None else self._last_action_hash
        if action_hash:
            self.exact_failure_counts[action_hash] = self.exact_failure_counts.get(action_hash, 0) + 1

        if clean_tool in ITERATIVE_TOOL_ALLOWLIST:
            self.iterative_tool_failures[clean_tool] = self.iterative_tool_failures.get(clean_tool, 0) + 1
            if self.exact_failure_counts.get(action_hash, 0) >= 2 or self.iterative_tool_failures[clean_tool] >= 3:
                self.consecutive_failures += 1
        else:
            self.consecutive_failures += 1

    @property
    def is_stagnant(self) -> bool:
        return self.consecutive_failures >= self.max_consecutive_errors

    def reset(self) -> None:
        self.action_history.clear()
        self.action_details.clear()
        self.consecutive_failures = 0
        self.iterative_tool_failures.clear()
        self.exact_failure_counts.clear()
        self.seen_outputs.clear()
        self.total_actions = 0
        self.web_search_count = 0
        self._last_tool_name = ""
        self._last_action_hash = ""


__all__ = [
    "ActionCycleBreaker",
    "ITERATIVE_TOOL_ALLOWLIST",
    "PROGRESS_TOOL_ALLOWLIST",
    "REPEAT_STUB_THRESHOLD_CHARS",
]

