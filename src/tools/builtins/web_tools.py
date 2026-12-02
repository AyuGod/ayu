"""Self-registering live web search tool."""

from __future__ import annotations

import asyncio
from typing import Any, Dict, Optional

from tools.registry.registry import registry


async def _handle_search_web(args: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from helpers.agent.tools.file_workspace import execute_search_web
    return await asyncio.to_thread(
        execute_search_web,
        query=str(args.get("query", "")),
        max_results=int(args.get("max_results", 5)),
    )


_SEARCH_WEB_SCHEMA: Dict[str, Any] = {
    "name": "search_web",
    "description": (
        "Searches the live internet and online documentation using DuckDuckGo. "
        "Returns titles, snippets, and URLs for queries regarding libraries, APIs, error messages, and documentation."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "Search query or technical question.",
            },
            "max_results": {
                "type": "integer",
                "description": "Maximum number of search results to return (default 5, max 10).",
            },
        },
        "required": ["query"],
    },
    "behavior": "NON_BLOCKING",
    "scope": "all",
}

registry.register(
    "search_web",
    schema=_SEARCH_WEB_SCHEMA,
    handler=_handle_search_web,
    scope="all",
    toolset="web",
    source="native",
)

