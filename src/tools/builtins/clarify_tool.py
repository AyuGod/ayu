"""Self-registering operator clarification tool."""

from __future__ import annotations

from typing import Any, Dict, Optional

from tools.registry.registry import registry


def _handle_clarify(args: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from helpers.agent.tools.file_workspace import execute_clarify
    return execute_clarify(args, context=context or {})


_CLARIFY_SCHEMA: Dict[str, Any] = {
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
                "description": "Optional unresolved path, app, or entity name for DoubtClarifier.",
            },
            "entity_type": {
                "type": "string",
                "enum": ["PATH", "APP", "GENERAL"],
                "description": "Target entity type ('PATH', 'APP', or 'GENERAL').",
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

