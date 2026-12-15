"""
A.Y.U. 3D Holographic Orbital Overlay Tool (orbital_tools.py).

Allows AYU to store information (logs, images, telemetry) into the 3D orbital
cards revolving around the Helios Dyson-Iris Core and summon any card to fly out
from the core rotation into a floating mini-window overlay on screen.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any

from tools.registry.registry import registry

logger = logging.getLogger("AYU.Tools.Orbital")

_DASH_DIR = Path(__file__).resolve().parents[2] / "dashboard.ts"


def _get_store():
    if str(_DASH_DIR) not in sys.path:
        sys.path.insert(0, str(_DASH_DIR))
    from orbital_store import get_orbital_store  # type: ignore[import-not-found]
    return get_orbital_store()


def execute_orbital_overlay(
    args: dict[str, Any] | str = "summon",
    context: dict[str, Any] | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Store, list, summon, or dismiss 3D Holographic Orbital Cards."""
    try:
        if isinstance(args, dict):
            params = args
        else:
            params = {"action": args, **kwargs}

        store = _get_store()
        act = str(params.get("action") or "summon").strip().lower()
        query = str(params.get("query") or "").strip()
        card_id = str(params.get("card_id") or "").strip()
        kind = str(params.get("kind") or "telemetry").strip().lower()
        title = str(params.get("title") or "").strip()
        subtitle = str(params.get("subtitle") or "").strip()
        content = params.get("content") if isinstance(params.get("content"), dict) else None
        source = str(params.get("source") or "ayu").strip()

        if act == "list":
            cards = store.list_cards()
            return {
                "success": True,
                "count": len(cards),
                "cards": [
                    {
                        "id": c["id"],
                        "kind": c["kind"],
                        "title": c["title"],
                        "subtitle": c["subtitle"],
                        "source": c["source"],
                    }
                    for c in cards
                ],
            }

        if act == "dismiss":
            store.dismiss(card_id or None)
            return {"success": True, "action": "dismiss", "card_id": card_id or "all"}

        if act == "store":
            card = store.upsert_card(
                {
                    "id": card_id or (query.lower().replace(" ", "-") if query else None),
                    "kind": kind,
                    "title": title or query or "ORBITAL DATA",
                    "subtitle": subtitle or source.upper(),
                    "source": source,
                    "content": content or {},
                },
                broadcast=True,
            )
            return {"success": True, "action": "store", "card_id": card["id"], "title": card["title"]}

        # Default: summon
        target = card_id or query
        if content and target:
            store.upsert_card(
                {
                    "id": card_id or target.lower().replace(" ", "-"),
                    "kind": kind,
                    "title": title or target.upper(),
                    "subtitle": subtitle or source.upper(),
                    "source": source,
                    "content": content,
                },
                broadcast=True,
            )

        if not target:
            cards = store.list_cards()
            if not cards:
                return {"success": False, "error": "No orbital cards available to summon."}
            target = cards[-1]["id"]

        card = store.summon(target)
        if not card:
            return {
                "success": False,
                "error": f"No orbital card matched '{target}'.",
                "available": [c["id"] for c in store.list_cards()],
            }
        return {
            "success": True,
            "action": "summon",
            "card_id": card["id"],
            "title": card["title"],
            "kind": card["kind"],
        }
    except Exception as exc:
        logger.warning("[OrbitalTool] Error: %s", exc)
        return {"success": False, "error": str(exc)}


_ORBITAL_SCHEMA: dict[str, Any] = {
    "name": "orbital_overlay",
    "description": (
        "Controls the 3D Holographic Orbital Cards revolving around the A.Y.U. Core. "
        "Use action='summon' when the user asks to see logs (e.g. 'dronzer logs', 'ayu logs'), "
        "fetched Dronzer images (e.g. 'dronzer image', 'c1', 'c2', 'ss'), or system telemetry "
        "so the matching card flies out from the 3D core into a mini-window overlay on screen. "
        "Multiple mini-windows can be open simultaneously. Use action='store' to push new "
        "logs/images/telemetry into orbit, action='dismiss' to return cards to orbit, or "
        "action='list' to inspect stored orbital cards."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["summon", "store", "dismiss", "list"],
                "description": "Operation to perform on orbital cards. Default: 'summon'.",
            },
            "query": {
                "type": "string",
                "description": "Search query or card topic to summon (e.g. 'dronzer logs', 'dronzer image', 'ayu logs', 'telemetry').",
            },
            "card_id": {
                "type": "string",
                "description": "Exact card ID to store, summon, or dismiss.",
            },
            "kind": {
                "type": "string",
                "enum": ["log", "image", "telemetry"],
                "description": "Card content type when storing a new card.",
            },
            "title": {"type": "string", "description": "Card title when storing."},
            "subtitle": {"type": "string", "description": "Card subtitle when storing."},
            "content": {
                "type": "object",
                "description": "Structured card payload ({lines: [...]} for log, {url, caption} for image, {format, body} for telemetry).",
            },
        },
        "required": ["action"],
    },
    "behavior": "NON_BLOCKING",
    "scope": "all",
    "tier": "primary_native",
    "mcp_mirror": None,
}

registry.register(
    name="orbital_overlay",
    schema=_ORBITAL_SCHEMA,
    handler=execute_orbital_overlay,
    scope="all",
    toolset="core",
    source="native",
)
