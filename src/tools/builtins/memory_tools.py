"""Self-registering memory vault and commitment tracking tools."""

from __future__ import annotations

import json
import logging
import time
from typing import Any

from tools.registry.registry import registry

logger = logging.getLogger("AYU.Tools.Memory")


def _resolve_memory(ctx: dict[str, Any]) -> Any:
    memory = ctx.get("memory")
    if not memory and ctx.get("session_engine"):
        memory = getattr(ctx["session_engine"], "_memory", None)
    if memory is None:
        try:
            from brain.memory.manager import get_memory_manager
            memory = get_memory_manager()
        except Exception:
            memory = None
    return memory


def execute_save_memory(
    args: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Stores key-value memory into persistent memory vaults (USER.md / MEMORIES.md)."""
    ctx = context or {}
    target = args.get("target") or args.get("category", "operator")
    section = args.get("section") or args.get("category", "")
    key = str(args.get("key", "")).strip()
    val = str(args.get("value", "")).strip()

    if not key or not val:
        return {
            "status": "error",
            "error": "Both 'key' and 'value' parameters are required for save_memory.",
            "success": False,
            "output": "Error: Both 'key' and 'value' parameters are required for save_memory.",
        }

    memory = _resolve_memory(ctx)
    sync_info: dict[str, Any] = {}
    try:
        from pathlib import Path

        from core.cognitive_bridge import get_cognitive_bridge

        vault_target = None
        if memory is not None:
            vault = getattr(memory, "vault", None)
            if vault is not None:
                t_low = str(target or "").lower()
                vault_target = getattr(vault, "user_file", None) if t_low in ("operator", "user", "profile") else getattr(vault, "memories_file", None)
        if vault_target is None:
            raw_dir = Path(__file__).resolve().parents[2] / "brain" / "memory" / "vault" / "raw"
            vault_target = raw_dir / ("USER.md" if str(target or "").lower() in ("operator", "user", "profile") else "MEMORIES.md")

        bridge = get_cognitive_bridge()
        sync_info = bridge.sync_memory_fact(
            key=key,
            value=val,
            target=str(target),
            section=str(section),
            vault_path=vault_target,
        )
    except Exception as sync_exc:
        logger.debug("[Memory:save_memory] Dynamic sync skipped: %s", sync_exc)

    if memory is not None:
        try:
            if hasattr(memory, "save_memory"):
                # Keep memory_kv updated; if DynamicSync already updated the Markdown
                # in place, prefer the canonical key so duplicates are never written.
                canon_key = str(sync_info.get("canonical_key") or key)
                res = memory.save_memory(
                    key=canon_key,
                    value=val,
                    target=target,
                    section=section,
                    category=args.get("category", target),
                )
                saved_loc = f"{target}/{canon_key}"
                action = str(sync_info.get("action") or "saved")
                sup_old = sync_info.get("superseded_object")
                out_msg = (
                    f"Memory updated ({action}, replaced '{sup_old}'): {saved_loc} = {val}"
                    if sup_old
                    else f"Memory {action}: {saved_loc} = {val}"
                )
                return {
                    "status": "ok",
                    "saved": saved_loc,
                    "action": action,
                    "superseded": sup_old,
                    "details": res,
                    "sync": sync_info,
                    "success": True,
                    "output": out_msg,
                }
            if hasattr(memory, "update"):
                memory.update({section or "general": {key: {"value": val}}})
            return {
                "status": "ok",
                "saved": f"{target}/{key}",
                "action": str(sync_info.get("action") or "saved"),
                "success": True,
                "output": f"Memory saved: {target}/{key}",
            }
        except Exception as exc:
            logger.error("[Memory:save_memory] Failed to save: %s", exc)
            return {
                "status": "error",
                "error": str(exc),
                "success": False,
                "output": f"Failed to save memory: {exc}",
            }

    return {
        "status": "error",
        "error": "No memory vault subsystem is available.",
        "success": False,
        "output": "Error: Memory vault subsystem is not initialized.",
    }


def execute_recall_memory(
    args: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Retrieves relevant facts and preferences matching query across memory vaults."""
    ctx = context or {}
    query = str(args.get("query", "")).strip()

    if not query:
        return {
            "status": "error",
            "query": "",
            "matches": "",
            "success": False,
            "output": "Error: 'query' parameter is required for recall_memory.",
        }

    memory = _resolve_memory(ctx)
    matches_text = ""
    if memory is not None:
        try:
            if hasattr(memory, "recall_memory"):
                mem_res = memory.recall_memory(query)
                matches_text = mem_res.get("matches", "") if isinstance(mem_res, dict) else str(mem_res)
            elif hasattr(memory, "search"):
                matches_text = str(memory.search(query))
        except Exception as exc:
            logger.warning("[Memory:recall_memory] Error: %s", exc)
            matches_text = f"Error during memory recall: {exc}"

    output_str = matches_text if matches_text else f"No memory entries found matching '{query}'."
    return {
        "status": "ok",
        "query": query,
        "matches": matches_text,
        "success": True,
        "output": output_str,
    }


def execute_manage_commitment(
    args: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Updates, reschedules, completes, or lists cognitive commitments."""
    try:
        from core.cognitive_bridge import get_cognitive_bridge

        bridge = get_cognitive_bridge()
        ledger = getattr(getattr(bridge.cognitive, "engine", None), "ledger", None)
        if ledger is None or not hasattr(ledger, "manage_commitment"):
            return {"success": False, "error": "Commitment ledger unavailable."}

        raw_off = args.get("offset_hours")
        offset_h = float(raw_off) if raw_off is not None else None
        res = ledger.manage_commitment(
            action=str(args.get("action") or "list"),
            commitment_id=str(args.get("commitment_id") or ""),
            new_due=str(args.get("new_due") or ""),
            offset_hours=offset_h,
            reason=str(args.get("reason") or ""),
        )
        if res.get("success") and res.get("cid") and bridge.proactive is not None:
            key = f"mem:sla:{res['cid']}"
            next_ts = res.get("next_eval_ts")
            if isinstance(next_ts, (int, float)) and next_ts > time.time():
                bridge.proactive.policy._cooldown_until[key] = float(next_ts)
            elif res.get("action") in ("complete", "dismiss"):
                bridge.proactive.policy._cooldown_until.pop(key, None)
        res.setdefault("output", json.dumps(res, ensure_ascii=False, default=str))
        return res
    except Exception as exc:
        return {"success": False, "error": str(exc), "output": f"Commitment action failed: {exc}"}


_MEMORY_TOOLS = (
    (
        {
            "name": "save_memory",
            "description": (
                "Records an important fact, preference, or system decision for persistent recall across sessions. "
                "Set target='operator' for facts about the human user/operator (saved to USER.md), "
                "or target='memory' for everything else not related to the operator itself, including codebase, architecture, bugs, notes, and general facts (saved to MEMORIES.md)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {
                        "type": "string",
                        "description": "'operator' for the human user (profile, habits, life facts, family, education) or 'memory' for everything else (codebase, architecture, bugs, notes, general knowledge).",
                        "enum": ["operator", "memory"],
                    },
                    "section": {
                        "type": "string",
                        "description": "Subtopic or category (e.g., 'identity', 'preferences', 'architecture', 'bugfix').",
                    },
                    "key": {
                        "type": "string",
                        "description": "Clear title or identifier for the fact (e.g. 'Favorite Editor', 'Python Version').",
                    },
                    "value": {
                        "type": "string",
                        "description": "The exact fact, preference, or decision to store.",
                    },
                    "category": {
                        "type": "string",
                        "description": "Legacy fallback category name.",
                    },
                },
                "required": ["target", "key", "value"],
            },
            "behavior": "NON_BLOCKING",
            "scope": "voice",
        },
        execute_save_memory,
    ),
    (
        {
            "name": "recall_memory",
            "description": "Searches stored user preferences, notes, and historical facts across memory vaults.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Search keyword or topic.",
                    },
                },
                "required": ["query"],
            },
            "behavior": "NON_BLOCKING",
            "scope": "voice",
        },
        execute_recall_memory,
    ),
    (
        {
            "name": "manage_commitment",
            "description": (
                "Updates or lists tracked commitments/promises from chat or proactive voice reminders. "
                "Use ONLY when the user explicitly responds to complete, dismiss, or reschedule a commitment "
                "(e.g. 'I will send it tomorrow' -> action='reschedule', new_due='tomorrow'). "
                "If the user ignores a reminder or changes topic, do NOT call this tool (commitments auto-snooze 1 hour)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["reschedule", "complete", "dismiss", "snooze", "list"],
                        "description": "Action to perform on the commitment ledger.",
                    },
                    "commitment_id": {
                        "type": "string",
                        "description": "Commitment ID (from [commitment_ids=...] context) for reschedule/complete/dismiss/snooze.",
                    },
                    "new_due": {
                        "type": "string",
                        "description": "Natural timeframe ('tomorrow', 'tonight', 'kal 6 pm') or ISO-8601 timestamp when rescheduling.",
                    },
                    "offset_hours": {
                        "type": "number",
                        "description": "Optional explicit hours from now to snooze/reschedule.",
                    },
                    "reason": {
                        "type": "string",
                        "description": "Brief note about why the commitment changed.",
                    },
                },
                "required": ["action"],
            },
            "behavior": "NON_BLOCKING",
            "scope": "voice",
            "tier": "primary_native",
            "mcp_mirror": None,
        },
        execute_manage_commitment,
    ),
)

def execute_session_search(
    args: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Search past DevAgent & conversation sessions using SQLite FTS5."""
    from brain.cognitive.memory.session_search import SessionSearchIndex
    from helpers.agent.memory.session_journal import DEFAULT_JOURNAL_DB

    query = str(args.get("query") or "").strip()
    limit = int(args.get("limit", 5))
    if not query:
        return {"success": False, "error": "query is required", "results": []}

    idx = SessionSearchIndex()
    idx.sync_from_journal_db(DEFAULT_JOURNAL_DB)
    hits = idx.search(query, limit=limit)
    if not hits:
        return {"success": True, "query": query, "count": 0, "results": [], "output": "No matching past sessions found."}
    lines = [f"- {h['session_id']} | {h['title']}: {h['snippet']}" for h in hits]
    return {"success": True, "query": query, "count": len(hits), "results": hits, "output": "\n".join(lines)}


for _schema, _handler in _MEMORY_TOOLS:
    registry.register(
        str(_schema["name"]),
        schema=_schema,
        handler=_handler,
        scope="voice",
        toolset="memory",
        source="voice",
    )

registry.register(
    "session_search",
    schema={
        "name": "session_search",
        "description": "Full-text FTS5 search across past DevAgent runs and conversation transcripts.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Keywords or topic to search in past sessions."},
                "limit": {"type": "integer", "description": "Max matching sessions to return (default 5)."},
            },
            "required": ["query"],
        },
        "behavior": "NON_BLOCKING",
        "scope": "all",
    },
    handler=execute_session_search,
    scope="all",
    toolset="memory",
    source="native",
)

