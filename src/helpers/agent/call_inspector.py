"""
A.Y.U. Pre-Execution Tool Call Inspector & Deduplicator (call_inspector.py)
═══════════════════════════════════════════════════════════════════════════
Validates proposed tool calls before execution or cycle-breaker tracking:
1. Uniquifies `tool_call_id`s and normalizes dict/empty arguments.
2. Catches unknown tool names (halting after 3 consecutive all-invalid turns).
3. Flags malformed or length-truncated JSON arguments for self-correction.
4. Supports mixed batches: valid calls execute while invalid ones receive
   inline `role="tool"` errors to preserve strict role alternation.
5. Collapses exact duplicate `(name, canonical_args)` calls in a single batch.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

from helpers.agent.transcript_hygiene import assign_unique_call_ids, resolve_call_id

MAX_INVALID_CALL_STREAK = 3


@dataclass
class InspectedToolCall:
    """Validated tool call ready for dispatch or inline error feedback."""

    tool_call: Any
    call_id: str
    name: str
    args: Dict[str, Any]
    error: Optional[str] = None
    is_truncated_args: bool = False


@dataclass
class CallInspectionReport:
    """Aggregate inspection outcome for one assistant tool-call batch."""

    valid_calls: List[InspectedToolCall] = field(default_factory=list)
    invalid_calls: List[InspectedToolCall] = field(default_factory=list)
    truncated_args_detected: bool = False
    should_halt: bool = False
    halt_reason: str = ""


def collect_declared_tool_names(tools: Optional[List[Dict[str, Any]]]) -> Set[str]:
    """Extract canonical tool names from OpenAI-format tool declarations."""
    names: Set[str] = set()
    for item in tools or ():
        if not isinstance(item, dict):
            continue
        fn = item.get("function")
        if isinstance(fn, dict) and fn.get("name"):
            names.add(str(fn["name"]).strip())
        elif item.get("name"):
            names.add(str(item["name"]).strip())
    return names


def collapse_duplicate_calls(tool_calls: List[Any]) -> List[Any]:
    """Drop exact duplicate `(name, canonical_args)` calls within a single turn batch."""
    if len(tool_calls) <= 1:
        return list(tool_calls)
    seen: Set[Tuple[str, str]] = set()
    unique_calls: List[Any] = []
    for tc in tool_calls:
        fn = getattr(tc, "function", None)
        name = str(getattr(fn, "name", "") or "").strip()
        raw_args = getattr(fn, "arguments", "")
        if isinstance(raw_args, dict):
            canon = json.dumps(raw_args, sort_keys=True)
        else:
            try:
                parsed = json.loads(raw_args or "{}")
                canon = json.dumps(parsed, sort_keys=True) if isinstance(parsed, dict) else str(raw_args)
            except Exception:
                canon = str(raw_args or "").strip()
        key = (name, canon)
        if key in seen:
            continue
        seen.add(key)
        unique_calls.append(tc)
    return unique_calls


def inspect_proposed_calls(
    tool_calls: List[Any],
    *,
    valid_names: Optional[Set[str]] = None,
    finish_reason: str = "stop",
    invalid_streak: int = 0,
) -> Tuple[CallInspectionReport, int]:
    """
    Validate a batch of tool calls and return `(CallInspectionReport, updated_streak)`.
    `invalid_streak` only increments when a batch contains ZERO valid calls.
    """
    assign_unique_call_ids(tool_calls)
    report = CallInspectionReport()

    for idx, tc in enumerate(tool_calls):
        cid = resolve_call_id(tc, fallback_idx=idx)
        fn = getattr(tc, "function", None)
        name = str(getattr(fn, "name", "") or "").strip()
        raw_args = getattr(fn, "arguments", None)

        if valid_names is not None and name not in valid_names:
            preview = name[:80] + "..." if len(name) > 80 else name
            sample = ", ".join(sorted(valid_names)[:15])
            report.invalid_calls.append(
                InspectedToolCall(
                    tool_call=tc,
                    call_id=cid,
                    name=name or "unknown",
                    args={},
                    error=(
                        f"[TOOL ERROR] Unknown tool '{preview}'. "
                        f"Available tools include: {sample}"
                    ),
                )
            )
            continue

        if isinstance(raw_args, dict):
            parsed_args = raw_args
        elif raw_args is None or (isinstance(raw_args, str) and not raw_args.strip()):
            parsed_args = {}
        else:
            try:
                loaded = json.loads(str(raw_args))
                if not isinstance(loaded, dict):
                    report.invalid_calls.append(
                        InspectedToolCall(
                            tool_call=tc,
                            call_id=cid,
                            name=name,
                            args={},
                            error=f"[TOOL ERROR] Arguments for '{name}' must be a JSON object, got {type(loaded).__name__}.",
                        )
                    )
                    continue
                parsed_args = loaded
            except json.JSONDecodeError as exc:
                is_trunc = finish_reason == "length"
                if is_trunc:
                    report.truncated_args_detected = True
                report.invalid_calls.append(
                    InspectedToolCall(
                        tool_call=tc,
                        call_id=cid,
                        name=name,
                        args={},
                        error=(
                            f"[TOOL ERROR] Malformed JSON arguments for '{name}': {exc.msg}. "
                            "Emit valid JSON arguments."
                        ),
                        is_truncated_args=is_trunc,
                    )
                )
                continue

        report.valid_calls.append(
            InspectedToolCall(
                tool_call=tc,
                call_id=cid,
                name=name,
                args=parsed_args,
            )
        )

    if report.valid_calls:
        new_streak = 0
    else:
        new_streak = invalid_streak + 1
        if new_streak >= MAX_INVALID_CALL_STREAK:
            report.should_halt = True
            report.halt_reason = (
                f"Halted after {new_streak} consecutive invalid tool-call batches "
                "with zero valid calls."
            )

    return report, new_streak


__all__ = [
    "CallInspectionReport",
    "InspectedToolCall",
    "MAX_INVALID_CALL_STREAK",
    "collapse_duplicate_calls",
    "collect_declared_tool_names",
    "inspect_proposed_calls",
]

