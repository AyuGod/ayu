"""
AYU In-Place Payload Repair Engine (payload_repair.py).

Performs one-shot structural repairs on chat messages and tool schemas when
`FaultClassification` indicates a recoverable payload, template, or multimodal fault.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any

from routers.fault_taxonomy import FaultCategory, FaultClassification


@dataclass
class RepairAttemptState:
    """Tracks one-shot repairs applied in the current turn so none repeat infinitely."""

    applied: set[str] = field(default_factory=set)

    def mark_once(self, key: str) -> bool:
        if key in self.applied:
            return False
        self.applied.add(key)
        return True


def _strip_surrogates(text: str) -> str:
    return text.encode("utf-8", errors="replace").decode("utf-8", errors="replace")


def _sanitize_obj(obj: Any) -> Any:
    if isinstance(obj, str):
        return _strip_surrogates(obj)
    if isinstance(obj, list):
        return [_sanitize_obj(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _sanitize_obj(v) for k, v in obj.items()}
    return obj


def _merge_same_role_messages(messages: list[dict[str, Any]]) -> bool:
    if len(messages) < 2:
        return False
    merged: list[dict[str, Any]] = []
    changed = False
    for msg in messages:
        if (
            merged
            and msg.get("role") in ("user", "assistant")
            and merged[-1].get("role") == msg.get("role")
            and not merged[-1].get("tool_calls")
            and not msg.get("tool_calls")
            and isinstance(merged[-1].get("content"), str)
            and isinstance(msg.get("content"), str)
        ):
            merged[-1] = {**merged[-1], "content": f"{merged[-1]['content']}\n\n{msg['content']}"}
            changed = True
        else:
            merged.append(msg)
    if changed:
        messages[:] = merged
    return changed


def _strip_schema_patterns(tools: list[dict[str, Any]] | None) -> bool:
    if not tools:
        return False
    changed = False

    def _walk(node: Any) -> None:
        nonlocal changed
        if isinstance(node, dict):
            for bad_key in ("pattern", "format"):
                if bad_key in node:
                    node.pop(bad_key, None)
                    changed = True
            for v in node.values():
                _walk(v)
        elif isinstance(node, list):
            for item in node:
                _walk(item)

    for tool in tools:
        _walk(tool)
    return changed


def _flatten_multimodal_tool_messages(messages: list[dict[str, Any]]) -> bool:
    changed = False
    for msg in messages:
        if msg.get("role") == "tool" and isinstance(msg.get("content"), list):
            texts = [
                str(part.get("text") or "")
                for part in msg["content"]
                if isinstance(part, dict) and part.get("text")
            ]
            msg["content"] = "\n".join(texts) or "[non-text tool output omitted]"
            changed = True
    return changed


def _strip_media_parts(messages: list[dict[str, Any]], *, kind: str) -> bool:
    changed = False
    prefixes = ("image",) if kind == "image" else ("audio", "input_audio")
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, list):
            kept = [
                p
                for p in content
                if not (isinstance(p, dict) and str(p.get("type") or "").startswith(prefixes))
            ]
            if len(kept) != len(content):
                changed = True
                msg["content"] = kept if kept else f"[{kind} omitted after provider rejection]"
    return changed


def _strip_replay_blobs(messages: list[dict[str, Any]]) -> bool:
    changed = False
    for msg in messages:
        for key in ("reasoning_content", "thinking", "thinking_blocks", "encrypted_content"):
            if key in msg:
                msg.pop(key, None)
                changed = True
    return changed


def close_dangling_tool_calls(messages: list[dict[str, Any]]) -> bool:
    """Append synthetic tool responses for any `assistant.tool_calls` missing a `tool` reply."""
    answered = {str(m.get("tool_call_id") or "") for m in messages if m.get("role") == "tool"}
    changed = False
    rebuilt: list[dict[str, Any]] = []
    for idx, msg in enumerate(messages):
        rebuilt.append(msg)
        if msg.get("role") == "assistant" and msg.get("tool_calls"):
            next_is_tool = (idx + 1 < len(messages)) and messages[idx + 1].get("role") == "tool"
            if not next_is_tool:
                for tc in msg["tool_calls"]:
                    tc_id = str(tc.get("id") or "")
                    if tc_id and tc_id not in answered:
                        fn_name = str((tc.get("function") or {}).get("name") or "tool")
                        rebuilt.append({
                            "role": "tool",
                            "tool_call_id": tc_id,
                            "name": fn_name,
                            "content": "[interrupted tool execution recovered]",
                        })
                        answered.add(tc_id)
                        changed = True
    if changed:
        messages[:] = rebuilt
    return changed


class PayloadRepairEngine:
    """Applies one-shot, category-specific payload repairs before retrying an LLM call."""

    @staticmethod
    def repair_for_classification(
        classification: FaultClassification,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        state: RepairAttemptState,
    ) -> bool:
        cat = classification.category
        if cat == FaultCategory.ROLE_ALTERNATION and state.mark_once("role_alternation"):
            return _merge_same_role_messages(messages)
        if cat == FaultCategory.GRAMMAR_PATTERN_REJECTED and state.mark_once("grammar_pattern"):
            return _strip_schema_patterns(tools)
        if cat == FaultCategory.MULTIMODAL_TOOL_UNSUPPORTED and state.mark_once("mm_tool"):
            return _flatten_multimodal_tool_messages(messages)
        if cat in (FaultCategory.IMAGE_TOO_LARGE, FaultCategory.IMAGE_CORRUPT) and state.mark_once("strip_image"):
            return _strip_media_parts(messages, kind="image")
        if cat == FaultCategory.AUDIO_TOO_LARGE and state.mark_once("strip_audio"):
            return _strip_media_parts(messages, kind="audio")
        if cat in (FaultCategory.INVALID_REPLAY_STATE, FaultCategory.THINKING_SIGNATURE_INVALID) and state.mark_once("strip_replay"):
            return _strip_replay_blobs(messages)
        if cat == FaultCategory.FORMAT_ERROR and state.mark_once("format_sanitize"):
            c1 = close_dangling_tool_calls(messages)
            sanitized = _sanitize_obj(copy.deepcopy(messages))
            c2 = sanitized != messages
            if c2:
                messages[:] = sanitized
            return c1 or c2
        return False

