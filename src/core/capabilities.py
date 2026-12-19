"""
Dynamic Codebase & Capability Self-Knowledge Builder (`src/core/capabilities.py`).

Generates a concise, cached runtime manifest of A.Y.U.'s subsystems,
active tools, connected bridges (Android ADB, WhatsApp allowlist, MGC),
pre-flight DoubtEngine, mistake LearningEngine, and known limits so Gemini Live
always has accurate awareness of what it can and cannot do.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from core.config import PROJECT_ROOT

_CACHE_LOCK = threading.Lock()
_CACHED_MANIFEST: tuple[float, str, str] | None = None


def _discover_src_subsystems(root: Path) -> list[str]:
    src_dir = root / "src"
    if not src_dir.is_dir():
        return []
    items: list[str] = []
    for child in sorted(src_dir.iterdir(), key=lambda p: p.name):
        if not child.is_dir() or child.name.startswith((".", "_")):
            continue
        subs = [
            sub.name
            for sub in sorted(child.iterdir(), key=lambda p: p.name)
            if sub.is_dir() and not sub.name.startswith((".", "_"))
        ][:6]
        if subs:
            items.append(f"{child.name}/({', '.join(subs)})")
        else:
            items.append(f"{child.name}/")
    return items


def build_codebase_capabilities_prompt(
    workspace_root: Path | None = None,
    active_tools: Sequence[dict[str, Any]] | None = None,
    *,
    ttl_s: float = 60.0,
) -> str:
    """Return a cached, dynamically discovered summary of A.Y.U.'s codebase & capabilities."""
    global _CACHED_MANIFEST
    root = Path(workspace_root) if workspace_root is not None else PROJECT_ROOT
    root_key = str(root.resolve())
    now = time.monotonic()

    with _CACHE_LOCK:
        if (
            _CACHED_MANIFEST is not None
            and _CACHED_MANIFEST[1] == root_key
            and (now - _CACHED_MANIFEST[0]) < ttl_s
        ):
            return _CACHED_MANIFEST[2]

    subsystems = _discover_src_subsystems(root)
    tool_names = sorted(
        {
            str(t.get("name") or "").strip()
            for t in (active_tools or [])
            if isinstance(t, dict) and t.get("name")
        }
    )

    adb_status = "standby"
    try:
        from tools.registry.toolroute import _has_online_local_adb

        online, serials = _has_online_local_adb()
        if online and serials:
            adb_status = f"ONLINE ({', '.join(serials)})"
    except Exception:
        pass

    wa_contacts_count = 0
    try:
        from tools.builtins.whatsapp_allowlist_tool import load_whatsapp_config

        wa_cfg = load_whatsapp_config(root)
        wa_contacts_count = len(wa_cfg.get("allowed_contacts") or [])
    except Exception:
        pass

    lines = [
        "[A.Y.U. Codebase & Runtime Capabilities]",
        f"- Workspace: {root_key}",
        f"- Architecture packages (src/): {'; '.join(subsystems) if subsystems else 'core, brain, speech, tools, actions'}",
        "- Core Cognitive & Learning:",
        "  * `brain/cognitive/doubts` (`DoubtEngine`): Pre-flight universal clarification across ambiguous paths, apps, devices, contacts, tools, and intents.",
        "  * `helpers/ai/learning` (`LearningEngine`, `MistakeVault`, `ReflexionEngine`): Multilingual mistake detection and permanent alias learning.",
        "  * `brain/awareness/proactive` (`ProactiveAdapter`): Breakpoint-aware voice/HUD updates & PAD tone sync.",
        "- Phone & Messaging Bridges:",
        f"  * Android ADB (`phone_adb`, `open_app(target='phone')`): {adb_status}. Supports battery/status/notifications/screenshot/open_app/media/DND/tap/input_text; standard cellular carrier calls are NOT supported.",
        f"  * WhatsApp (`whatsapp_allowlist` + `whatsapp__*` via `tool_search`): Read-all enabled; {wa_contacts_count} trusted allowlisted contact(s) can receive messages without extra confirmation. Always check `whatsapp_allowlist(action='list')` first for named contacts.",
        "- Autonomous Coding & System:",
        "  * `spawn_dev_agent`, `read_file`, `locate_file`, `search_files`, `bash__run_script`, `python__run_script`, `system_status`, `clarify`.",
    ]
    if tool_names:
        lines.append(f"- Direct active tools ({len(tool_names)}): {', '.join(tool_names)}")

    try:
        from brain.awareness.self.context.self_graph import get_self_graph

        self_digest = get_self_graph(root).render_prompt_digest()
        if self_digest:
            lines.append(self_digest)
    except Exception:
        pass

    manifest = "\n".join(lines)
    with _CACHE_LOCK:
        _CACHED_MANIFEST = (now, root_key, manifest)
    return manifest


__all__ = ["build_codebase_capabilities_prompt"]
