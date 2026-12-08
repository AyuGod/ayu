"""
Voice/Chat Tool for Managing Priority Call Categories & Spam List (`calls.json`).
═════════════════════════════════════════════════════════════════════════════════
Allows AYU to add/remove contacts in `family`, `friends`, `business`, or `others`,
block spam callers, and ask clarifying questions when category or aliases are omitted.
"""

from __future__ import annotations

import logging
from typing import Any

from connections.phone.call_policy import get_call_policy_evaluator
from tools.registry import registry

logger = logging.getLogger("AYU.Tools.CallPriority")

_VALID_CATEGORIES = ("family", "friends", "business", "others")
_LAST_CALLER_TOKENS = frozenset({
    "",
    "this",
    "this contact",
    "this caller",
    "this number",
    "last caller",
    "last contact",
    "him",
    "her",
    "them",
    "they",
})


def _resolve_target_name(raw_name: str, evaluator: Any) -> tuple[str, list[str]]:
    cleaned = (raw_name or "").strip()
    if cleaned.lower() in _LAST_CALLER_TOKENS:
        last = evaluator.get_last_caller()
        if last and last.get("sender_title"):
            sender = str(last["sender_title"]).strip()
            nums = [sender] if evaluator._is_raw_phone_number(sender) else []
            return sender, nums
        return "", []
    return cleaned, []


async def execute_manage_call_priority(
    action: str,
    category: str = "",
    name: str = "",
    aliases: list[str] | None = None,
    numbers: list[str] | None = None,
    **_: Any,
) -> dict[str, Any]:
    """Manage priority call categories and spam blocklist in calls.json."""
    act = (action or "").strip().lower()
    ev = get_call_policy_evaluator()

    if act == "get_last_caller":
        last = ev.get_last_caller()
        if not last:
            return {"success": True, "last_caller": None, "output": "No recent incoming call recorded yet."}
        return {
            "success": True,
            "last_caller": last,
            "output": f"Last incoming caller was '{last.get('sender_title') or 'Unknown'}'.",
        }

    if act == "list":
        cats = ev.list_contacts()
        return {
            "success": True,
            "categories": cats,
            "output": f"Priority contacts: {cats}",
        }

    resolved_name, inferred_nums = _resolve_target_name(name, ev)
    merged_nums = list(numbers or [])
    for n in inferred_nums:
        if n not in merged_nums:
            merged_nums.append(n)

    if act == "add_priority":
        if not resolved_name:
            return {
                "success": False,
                "needs_clarification": True,
                "question": "Who should I add to your priority call list (saved contact name or phone number)?",
                "output": "Clarification needed: Who should I add to your priority call list?",
            }

        cat = (category or "").strip().lower()
        if cat not in _VALID_CATEGORIES:
            return {
                "success": False,
                "needs_clarification": True,
                "target_name": resolved_name,
                "question": (
                    f"Which category should I add '{resolved_name}' to: "
                    "family, friends, business, or others? And would you like to add any aliases (optional)?"
                ),
                "output": (
                    f"Clarification needed: Which category should I add '{resolved_name}' to "
                    "(family, friends, business, or others), and any optional aliases?"
                ),
            }

        entry = ev.add_priority_contact(
            category=cat,
            name=resolved_name,
            aliases=aliases,
            numbers=merged_nums,
        )
        has_aliases = bool(entry.get("aliases"))
        if not has_aliases:
            return {
                "success": True,
                "category": cat,
                "entry": entry,
                "ask_optional_alias": True,
                "output": (
                    f"Added '{resolved_name}' to {cat}. "
                    "Would you like to add any aliases (optional) for how I should announce them?"
                ),
            }
        return {
            "success": True,
            "category": cat,
            "entry": entry,
            "ask_optional_alias": False,
            "output": f"Added '{resolved_name}' to {cat} with aliases {entry['aliases']}.",
        }

    if act == "remove_priority":
        if not resolved_name:
            return {
                "success": False,
                "needs_clarification": True,
                "question": "Which contact name or number should I remove from your priority list?",
                "output": "Clarification needed: Which contact should I remove?",
            }
        removed = ev.remove_priority_contact(resolved_name)
        return {
            "success": removed,
            "output": (
                f"Removed '{resolved_name}' from priority calls."
                if removed
                else f"'{resolved_name}' was not found in your priority call list."
            ),
        }

    if act == "block_spam":
        if not resolved_name:
            return {
                "success": False,
                "needs_clarification": True,
                "question": "Which caller name or number should I block as spam?",
                "output": "Clarification needed: Which caller should I block as spam?",
            }
        mode = ev.block_spam_caller(resolved_name)
        return {
            "success": True,
            "mode": mode,
            "output": f"Blocked '{resolved_name}' in {mode}; future calls from them will be silently ignored.",
        }

    return {"success": False, "error": f"Unknown action '{action}'."}


_MANAGE_CALL_PRIORITY_SCHEMA: dict[str, Any] = {
    "name": "manage_call_priority",
    "description": (
        "Add, update, remove, or list priority call contacts (family, friends, business, others) "
        "and spam-blocked callers in calls.json. "
        "If the user says 'add this contact' or 'block this caller' without a name, pass name='this contact' "
        "to resolve the last incoming caller. If the user did not specify a category, omit category so "
        "the tool asks them which category (family/friends/business/others) and optional aliases."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["add_priority", "remove_priority", "block_spam", "get_last_caller", "list"],
                "description": "Action to perform on calls.json.",
            },
            "category": {
                "type": "string",
                "enum": ["family", "friends", "business", "others"],
                "description": "Priority category for add_priority. Omit if the user has not specified it yet.",
            },
            "name": {
                "type": "string",
                "description": "Saved contact name or phone number (or 'this contact' for the most recent caller).",
            },
            "aliases": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Optional spoken aliases (e.g. ['your Dad', 'Papa']) that AI randomly picks when announcing calls.",
            },
            "numbers": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Optional phone numbers for the contact.",
            },
        },
        "required": ["action"],
    },
    "behavior": "NON_BLOCKING",
    "scope": "voice",
    "tier": "primary_native",
    "mcp_mirror": None,
}

registry.register(
    "manage_call_priority",
    schema=_MANAGE_CALL_PRIORITY_SCHEMA,
    handler=execute_manage_call_priority,
    scope="voice",
    toolset="phone",
    source="voice",
)

__all__ = ["execute_manage_call_priority"]

