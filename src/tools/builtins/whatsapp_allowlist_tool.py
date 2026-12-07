"""
Built-in WhatsApp Allowlist Management Tool (`whatsapp_allowlist`).
Allows A.Y.U. to list, add, or remove trusted WhatsApp contacts in
`.config/config/whatsapp.json` so outbound messages to them skip confirmation
while keeping read-all enabled and unknown recipients gated.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from core.config import resolve_whatsapp_config_path
from tools.registry.registry import registry

logger = logging.getLogger("AYU.Tools.WhatsAppAllowlist")


def _digits_only(text: str) -> str:
    return "".join(ch for ch in (text or "") if ch.isdigit())


def load_whatsapp_config(workspace_root: Path | None = None) -> dict[str, Any]:
    path = resolve_whatsapp_config_path(workspace_root)
    default_cfg: dict[str, Any] = {"allow_read_all": True, "allowed_contacts": []}
    if not path.is_file():
        return default_cfg
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return default_cfg
        data.setdefault("allow_read_all", True)
        if not isinstance(data.get("allowed_contacts"), list):
            data["allowed_contacts"] = []
        return data
    except Exception as exc:
        logger.debug("[WhatsAppAllowlist] Failed to read %s: %s", path, exc)
        return default_cfg


def save_whatsapp_config(data: dict[str, Any], workspace_root: Path | None = None) -> Path:
    path = resolve_whatsapp_config_path(workspace_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def is_whatsapp_contact_allowed(
    recipient: str,
    *,
    workspace_root: Path | None = None,
) -> bool:
    """Return True if `recipient` (JID, phone number, or name) is in `allowed_contacts`."""
    raw = (recipient or "").strip()
    if not raw:
        return False
    raw_low = raw.lower()
    raw_digits = _digits_only(raw.split("@", 1)[0])

    cfg = load_whatsapp_config(workspace_root)
    for entry in cfg.get("allowed_contacts") or []:
        if not isinstance(entry, dict):
            continue
        jid = str(entry.get("jid") or "").strip().lower()
        num = _digits_only(str(entry.get("number") or ""))
        name = str(entry.get("name") or "").strip().lower()
        if jid and raw_low == jid:
            return True
        if num and raw_digits and raw_digits == num:
            return True
        if name and raw_low == name:
            return True
    return False


async def execute_whatsapp_allowlist(
    args: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """List, add, or remove trusted WhatsApp contacts in `.config/config/whatsapp.json`."""
    ctx = context or {}
    ws_raw = ctx.get("workspace_root")
    ws_root = Path(ws_raw) if ws_raw else None

    action = str(args.get("action") or "list").strip().lower()
    name = str(args.get("name") or "").strip()
    number = _digits_only(str(args.get("number") or ""))
    jid = str(args.get("jid") or "").strip()

    cfg = load_whatsapp_config(ws_root)
    contacts: list[dict[str, Any]] = [
        c for c in (cfg.get("allowed_contacts") or []) if isinstance(c, dict)
    ]

    if action == "list":
        return {
            "success": True,
            "allow_read_all": bool(cfg.get("allow_read_all", True)),
            "count": len(contacts),
            "allowed_contacts": contacts,
            "output": json.dumps(
                {"allow_read_all": bool(cfg.get("allow_read_all", True)), "allowed_contacts": contacts},
                ensure_ascii=False,
            ),
        }

    if action == "add":
        if not jid and number:
            jid = f"{number}@s.whatsapp.net"
        elif jid and not number and "@" in jid:
            number = _digits_only(jid.split("@", 1)[0])

        if not (jid or number or name):
            return {
                "success": False,
                "error": "Provide at least 'number', 'jid', or 'name' to add.",
                "output": "Error: Provide at least 'number', 'jid', or 'name' to add.",
            }

        for existing in contacts:
            ex_jid = str(existing.get("jid") or "").strip().lower()
            ex_num = _digits_only(str(existing.get("number") or ""))
            if (jid and ex_jid == jid.lower()) or (number and ex_num == number):
                if name:
                    existing["name"] = name
                if number:
                    existing["number"] = number
                if jid:
                    existing["jid"] = jid
                cfg["allowed_contacts"] = contacts
                save_whatsapp_config(cfg, ws_root)
                return {
                    "success": True,
                    "updated": True,
                    "contact": existing,
                    "output": f"Updated WhatsApp allowlist contact: {existing.get('name') or existing.get('number') or existing.get('jid')}.",
                }

        new_entry = {"name": name or number or jid, "number": number, "jid": jid}
        contacts.append(new_entry)
        cfg["allowed_contacts"] = contacts
        save_whatsapp_config(cfg, ws_root)
        return {
            "success": True,
            "added": True,
            "contact": new_entry,
            "output": f"Added '{new_entry['name']}' ({new_entry['jid'] or new_entry['number']}) to WhatsApp allowlist.",
        }

    if action == "remove":
        target_low = (jid or name or number).strip().lower()
        target_digits = number or _digits_only(jid.split("@", 1)[0] if "@" in jid else name)
        if not target_low and not target_digits:
            return {
                "success": False,
                "error": "Provide 'name', 'number', or 'jid' to remove.",
                "output": "Error: Provide 'name', 'number', or 'jid' to remove.",
            }

        kept: list[dict[str, Any]] = []
        removed: list[dict[str, Any]] = []
        for entry in contacts:
            ex_jid = str(entry.get("jid") or "").strip().lower()
            ex_num = _digits_only(str(entry.get("number") or ""))
            ex_name = str(entry.get("name") or "").strip().lower()
            if (
                (target_low and ex_jid == target_low)
                or (target_digits and ex_num == target_digits)
                or (target_low and ex_name == target_low)
            ):
                removed.append(entry)
            else:
                kept.append(entry)

        if not removed:
            return {
                "success": False,
                "error": "No matching contact found in WhatsApp allowlist.",
                "output": "No matching contact found in WhatsApp allowlist.",
            }

        cfg["allowed_contacts"] = kept
        save_whatsapp_config(cfg, ws_root)
        return {
            "success": True,
            "removed": removed,
            "remaining_count": len(kept),
            "output": f"Removed {len(removed)} contact(s) from WhatsApp allowlist.",
        }

    return {
        "success": False,
        "error": f"Unknown action '{action}'. Use 'list', 'add', or 'remove'.",
        "output": f"Error: Unknown action '{action}'. Use 'list', 'add', or 'remove'.",
    }


_WHATSAPP_ALLOWLIST_SCHEMA: dict[str, Any] = {
    "name": "whatsapp_allowlist",
    "description": (
        "Manage and look up trusted WhatsApp contacts (.config/config/whatsapp/whatsapp.json). "
        "ALWAYS call whatsapp_allowlist(action='list') FIRST when the user asks to send a WhatsApp "
        "message to a named contact — it already contains their saved name, number, and JID, avoiding "
        "extra contact searches. Contacts on this list receive messages without extra confirmation. "
        "Use action='list', 'add', or 'remove'."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["list", "add", "remove"],
                "description": "Operation to perform on the WhatsApp allowlist.",
            },
            "name": {
                "type": "string",
                "description": "Contact display name (e.g. 'Kiran ❤️').",
            },
            "number": {
                "type": "string",
                "description": "Phone number with country code (e.g. '916394624739').",
            },
            "jid": {
                "type": "string",
                "description": "WhatsApp JID (e.g. '916394624739@s.whatsapp.net').",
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
    "whatsapp_allowlist",
    schema=_WHATSAPP_ALLOWLIST_SCHEMA,
    handler=execute_whatsapp_allowlist,
    scope="voice",
    toolset="core",
    source="voice",
)

__all__ = [
    "execute_whatsapp_allowlist",
    "is_whatsapp_contact_allowed",
    "load_whatsapp_config",
    "resolve_whatsapp_config_path",
    "save_whatsapp_config",
]

