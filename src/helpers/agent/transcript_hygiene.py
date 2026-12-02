"""
A.Y.U. Transcript Hygiene & Role-Alternation Invariants (transcript_hygiene.py)
════════════════════════════════════════════════════════════════════════════════
Maintains provider-safe OpenAI-format transcripts for `DevAgent`:
1. `scrub_lone_surrogates` / `scrub_transcript_surrogates`: Replaces lone UTF-16
   surrogates before JSON serialization crashes upstream SDKs.
2. `strip_high_ascii_bytes`: Narrow-locale ASCII fallback sanitizer.
3. `assign_unique_call_ids` / `resolve_call_id`: Guarantees unique non-empty IDs.
4. `seal_dangling_tool_calls`: Appends synthetic `role="tool"` error rows for any
   unanswered `assistant(tool_calls)` on abort, timeout, or budget exhaustion.
5. `align_compaction_slice`: Keeps `assistant(tool_calls)` paired with its tool rows.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any, Callable, Dict, List, Set, Tuple

_LONE_SURROGATE_RE = re.compile(r"[\ud800-\udfff]")
_CORE_MSG_FIELDS = frozenset({"content", "name", "tool_calls", "role"})


def scrub_lone_surrogates(text: str) -> str:
    """Replace lone UTF-16 surrogate code points with U+FFFD."""
    return _LONE_SURROGATE_RE.sub("\ufffd", text)


def strip_high_ascii_bytes(text: str) -> str:
    """Strip non-ASCII characters as a last-resort locale encoding fallback."""
    return text.encode("ascii", errors="ignore").decode("ascii")


def _apply_field_fix(container: Any, key: Any, transform: Callable[[str], str]) -> bool:
    value = container.get(key) if isinstance(container, dict) else container[key]
    if not isinstance(value, str):
        return False
    updated = transform(value)
    if updated == value:
        return False
    container[key] = updated
    return True


def _walk_nested_strings(payload: Any, transform: Callable[[str], str]) -> bool:
    changed = False
    stack: List[Any] = [payload]
    while stack:
        node = stack.pop()
        pairs = (
            list(node.items())
            if isinstance(node, dict)
            else list(enumerate(node))
            if isinstance(node, list)
            else []
        )
        for key, value in pairs:
            if isinstance(value, str):
                changed |= _apply_field_fix(node, key, transform)
            elif isinstance(value, (dict, list)):
                stack.append(value)
    return changed


def _scrub_messages(
    messages: List[Dict[str, Any]],
    transform: Callable[[str], str],
    *,
    deep: bool,
) -> bool:
    changed = False
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        content = msg.get("content")
        if isinstance(content, list):
            targets: List[Tuple[Any, Any]] = [
                (part, "text") for part in content if isinstance(part, dict)
            ]
        else:
            targets = [(msg, "content")]
        targets.append((msg, "name"))

        tool_calls = msg.get("tool_calls")
        if isinstance(tool_calls, list):
            for tc in tool_calls:
                if not isinstance(tc, dict):
                    continue
                if deep:
                    targets.append((tc, "id"))
                fn = tc.get("function")
                if isinstance(fn, dict):
                    if deep:
                        targets.append((fn, "name"))
                    targets.append((fn, "arguments"))

        for container, key in targets:
            changed |= _apply_field_fix(container, key, transform)

        for key, value in list(msg.items()):
            if key in _CORE_MSG_FIELDS:
                continue
            if isinstance(value, str):
                changed |= _apply_field_fix(msg, key, transform)
            elif deep and isinstance(value, (dict, list)):
                changed |= _walk_nested_strings(value, transform)
    return changed


def scrub_transcript_surrogates(messages: List[Dict[str, Any]]) -> bool:
    """In-place deep surrogate sanitization across all transcript message dicts."""
    return _scrub_messages(messages, scrub_lone_surrogates, deep=True)


def scrub_transcript_non_ascii(messages: List[Dict[str, Any]]) -> bool:
    """In-place shallow non-ASCII stripping across transcript message dicts."""
    return _scrub_messages(messages, strip_high_ascii_bytes, deep=False)


def resolve_call_id(tc: Any, fallback_idx: int = 0) -> str:
    """Return a non-empty string tool_call_id from a NormalizedToolCall or dict."""
    if isinstance(tc, dict):
        raw_id = tc.get("id")
        fn = tc.get("function") or {}
        name = fn.get("name") or tc.get("name") or "tool"
        args = fn.get("arguments") or ""
    else:
        raw_id = getattr(tc, "id", None)
        fn = getattr(tc, "function", None)
        name = getattr(fn, "name", None) or getattr(tc, "name", None) or "tool"
        args = getattr(fn, "arguments", None) or ""

    clean = str(raw_id or "").strip()
    if clean:
        return clean
    digest = hashlib.sha256(f"{name}:{args}:{fallback_idx}".encode("utf-8", errors="replace")).hexdigest()[:12]
    synthesized = f"ayu_call_{digest}"
    if isinstance(tc, dict):
        tc["id"] = synthesized
    else:
        try:
            setattr(tc, "id", synthesized)
        except Exception:
            pass
    return synthesized


def assign_unique_call_ids(tool_calls: List[Any]) -> None:
    """Ensure every tool_call in a batch carries a unique, non-empty ID."""
    seen: Set[str] = set()
    for idx, tc in enumerate(tool_calls):
        cid = resolve_call_id(tc, fallback_idx=idx)
        if cid in seen:
            suffix = 2
            while f"{cid}_{suffix}" in seen:
                suffix += 1
            cid = f"{cid}_{suffix}"
            if isinstance(tc, dict):
                tc["id"] = cid
            else:
                try:
                    setattr(tc, "id", cid)
                except Exception:
                    pass
        seen.add(cid)


def seal_dangling_tool_calls(
    messages: List[Dict[str, Any]],
    reason_text: str = "[Tool execution interrupted before completion.]",
) -> int:
    """
    Append synthetic `role="tool"` error rows for any unanswered `tool_call_id`
    at the tail of `messages` so transcripts remain valid across resumes.
    """
    if not messages:
        return 0

    idx = len(messages) - 1
    answered_ids: Set[str] = set()
    while idx >= 0 and isinstance(messages[idx], dict) and messages[idx].get("role") == "tool":
        tid = messages[idx].get("tool_call_id")
        if tid:
            answered_ids.add(str(tid))
        idx -= 1

    if idx < 0 or not isinstance(messages[idx], dict) or messages[idx].get("role") != "assistant":
        return 0

    tool_calls = messages[idx].get("tool_calls")
    if not isinstance(tool_calls, list) or not tool_calls:
        return 0

    added = 0
    for tc_idx, tc in enumerate(tool_calls):
        cid = resolve_call_id(tc, fallback_idx=tc_idx)
        if cid in answered_ids:
            continue
        fn = tc.get("function") if isinstance(tc, dict) else getattr(tc, "function", None)
        t_name = (
            (fn.get("name") if isinstance(fn, dict) else getattr(fn, "name", None))
            or "tool"
        )
        messages.append({
            "role": "tool",
            "tool_call_id": cid,
            "name": str(t_name),
            "content": reason_text,
        })
        answered_ids.add(cid)
        added += 1
    return added


def align_compaction_slice(
    messages: List[Dict[str, Any]],
    lo: int,
    hi: int,
) -> Tuple[int, int]:
    """
    Adjust `[lo, hi)` compaction bounds so an `assistant(tool_calls)` message
    is never separated from its matching `role="tool"` observation rows.
    """
    n = len(messages)
    lo = max(0, min(lo, n))
    hi = max(lo, min(hi, n))

    while lo < hi and isinstance(messages[lo], dict) and messages[lo].get("role") == "tool":
        lo += 1

    while hi > lo:
        prev = messages[hi - 1]
        if not isinstance(prev, dict):
            break
        if hi < n and isinstance(messages[hi], dict) and messages[hi].get("role") == "tool":
            hi -= 1
            continue
        if prev.get("role") == "assistant" and prev.get("tool_calls"):
            hi -= 1
            continue
        break

    return lo, hi


__all__ = [
    "align_compaction_slice",
    "assign_unique_call_ids",
    "resolve_call_id",
    "scrub_lone_surrogates",
    "scrub_transcript_non_ascii",
    "scrub_transcript_surrogates",
    "seal_dangling_tool_calls",
    "strip_high_ascii_bytes",
]

