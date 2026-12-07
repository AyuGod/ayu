"""Self-registering operator clarification tool."""

from __future__ import annotations

from typing import Any

from tools.registry.registry import registry


def _handle_clarify(args: dict[str, Any], context: dict[str, Any] | None = None) -> dict[str, Any]:
    from helpers.agent.tools.file_workspace import execute_clarify
    return execute_clarify(args, context=context or {})


_CLARIFY_SCHEMA: dict[str, Any] = {
    "name": "clarify",
    "description": (
        "Ask the user/operator a concise, structured clarifying question when an intent, target path/app, "
        "or destructive/ambiguous request cannot be resolved safely from context."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "question": {
                "type": "string",
                "description": "Clear question to ask the operator.",
            },
            "options": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Optional candidate choices to present.",
            },
            "target": {
                "type": "string",
                "description": "Optional unresolved path, app, device, contact, tool, symbol, or entity name for DoubtClarifier.",
            },
            "confirmed_target": {
                "type": "string",
                "description": "Optional confirmed canonical target to permanently save via LearningEngine.resolve_doubt.",
            },
            "entity_type": {
                "type": "string",
                "enum": ["PATH", "APP", "DEVICE", "CONTACT", "TOOL", "SYMBOL", "INTENT", "GENERAL"],
                "description": "Target entity type ('PATH', 'APP', 'DEVICE', 'CONTACT', 'TOOL', 'SYMBOL', 'INTENT', or 'GENERAL').",
            },
        },
        "required": ["question"],
    },
    "behavior": "NON_BLOCKING",
    "scope": "all",
}

registry.register(
    "clarify",
    schema=_CLARIFY_SCHEMA,
    handler=_handle_clarify,
    scope="all",
    toolset="clarify",
    source="native",
)

