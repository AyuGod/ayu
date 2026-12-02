"""
A.Y.U. Unified Memory Manager (Central Brain Interface).
═════════════════════════════════════════════════════════
Facade coordinating SQLite `memory.db` and Markdown `vault/`.
Provides conversation logging, long-term semantic memory,
tool specs for Gemini Function Calling, and drop-in compatibility
with `SimpleMemoryStore` for live audio/voice sessions.
"""

from __future__ import annotations

import datetime
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from brain.memory.manager.database_manager import DatabaseManager
from brain.memory.manager.structured_logger import get_logger
from brain.memory.manager.vault_manager import VaultManager

logger = get_logger("MemoryManager")


class MemoryManager:
    """Unified coordinator connecting SQLite `memory.db` and Markdown `vault/`.

    Provides:
    - Verbatim conversation logging and FTS5 search (SQLite)
    - Distilled long-term semantic memory (Markdown Vault)
    - Full drop-in compatibility with `SimpleMemoryStore` for `LiveSessionEngine`
    """

    def __init__(
        self,
        db_path: Optional[Union[str, Path]] = None,
        vault_dir: Optional[Union[str, Path]] = None,
        map_path: Optional[Union[str, Path]] = None,
    ):
        self.db = DatabaseManager(db_path)
        self.vault = VaultManager(vault_dir, map_path=map_path)
        self._active_session_id: Optional[str] = None
        self._lock = threading.RLock()

    # ── Active Session Tracking ───────────────────────────────────────────────

    @property
    def active_session_id(self) -> str:
        """Returns or initializes the active conversation session ID."""
        with self._lock:
            if not self._active_session_id:
                now_str = datetime.datetime.now(
                    datetime.timezone.utc
                ).strftime("%Y%m%d_%H%M%S")
                self._active_session_id = self.db.start_conversation(
                    conversation_id=f"live_{now_str}",
                    title="A.Y.U Live Voice Session",
                )
            return self._active_session_id

    def set_active_session_id(self, session_id: str) -> None:
        """Sets the active conversation session identifier."""
        with self._lock:
            self._active_session_id = session_id
            self.db.start_conversation(conversation_id=session_id)

    # ── Conversation Turn Logging ─────────────────────────────────────────────

    def log_message(
        self,
        role: str,
        content: str,
        session_id: Optional[str] = None,
        tokens: int = 0,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> int:
        """Logs a message from user, assistant, system, or tool."""
        target_session = session_id or self.active_session_id
        return self.db.log_message(
            conversation_id=target_session,
            role=role,
            content=content,
            tokens=tokens,
            metadata=metadata,
        )

    def log_turn(
        self,
        user_text: str,
        assistant_text: str,
        session_id: Optional[str] = None,
    ) -> None:
        """Convenience helper to record a full user-assistant dialogue turn."""
        target_session = session_id or self.active_session_id
        if user_text:
            self.log_message("user", user_text, session_id=target_session)
        if assistant_text:
            self.log_message(
                "assistant", assistant_text, session_id=target_session
            )

    # ── High-Level Memory Functions (Gemini Function Calling API) ──────────────

    def save_memory(
        self,
        category: Optional[str] = None,
        key: str = "",
        value: str = "",
        target: Optional[str] = None,
        section: Optional[str] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """Saves a persistent fact.

        Updates both:
        1. SQLite KV store for fast query.
        2. Markdown Vault (`USER.md` for Operator profile,
           `MEMORIES.md` for facts & system knowledge).
        """
        k = (key or kwargs.get("k", "")).strip()
        v = (value or kwargs.get("v", "")).strip()

        # Resolve target: explicit target > inferred from category/section > default
        resolved_target = (target or "").strip().lower()
        if not resolved_target:
            sec_or_cat = (category or section or "").strip().lower()
            if sec_or_cat in (
                "memory",
                "memories",
                "system",
                "architecture",
                "arch",
                "bugfix",
                "bug",
                "fix",
                "fixes",
                "troubleshoot",
                "runtime",
                "config",
                "roadmap",
                "milestone",
                "tasks",
                "notes",
            ):
                resolved_target = "memory"
            else:
                resolved_target = "operator"
        elif resolved_target in ("system", "memories"):
            resolved_target = "memory"

        # Resolve section
        resolved_section = (
            (section or category or "").strip().lower()
        )

        # Resolve category for SQLite Key-Value storage
        cat_for_kv = (
            (category or resolved_section or resolved_target or "general")
            .strip()
            .lower()
        )

        # 1. Update SQLite Key-Value table
        self.db.kv_set(cat_for_kv, k, v)

        # 2. Route strictly according to target
        if resolved_target in ("operator", "user"):
            # Update human Operator profile in USER.md
            self.vault.update_user_preference(
                key=k,
                value=v,
                section=resolved_section,
                category=category,
            )
            # ALSO record chronologically into MEMORIES.md
            display_title = k.replace("_", " ").title() if "_" in k else k
            self.vault.append_memory(
                title=display_title,
                content=v,
                section="facts",
                tag="OPERATOR",
            )
        else:
            # Codebase decisions, architecture, bugfixes, system metrics
            self.vault.append_memory(
                title=k,
                content=v,
                section=resolved_section,
                category=category,
            )

        return {
            "status": "ok",
            "saved": f"{cat_for_kv}/{k}",
            "value": v,
            "target": resolved_target,
        }

    def recall_memory(
        self, query: str, limit: int = 5
    ) -> Dict[str, Any]:
        """Comprehensive search across SQLite dialogues, KV store, and Markdown vault."""
        matches = []

        # 1. Search Vault Markdown files
        vault_hits = self.vault.search_vault(query, limit=limit)
        for h in vault_hits:
            matches.append(f"[{h['source']}] {h['snippet']}")

        # 2. Search SQLite KV store
        kv_hits = self.db.kv_search(query, limit=limit)
        for item in kv_hits:
            matches.append(
                f"[KV:{item['category']}] {item['key']}: {item['value']}"
            )

        # 3. Search past conversation messages via FTS5
        msg_hits = self.db.search_messages(query, limit=limit)
        for msg in msg_hits:
            clean_snip = re.sub(r"<[^>]+>", "", msg.get("snippet", ""))
            matches.append(f"[History:{msg['role']}] {clean_snip}")

        # 4. Hybrid Cognitive Associative Recall (Semantic + Episodic + Epistemic Graph)
        try:
            from core.cognitive_bridge import get_cognitive_bridge
            cog_hits = get_cognitive_bridge().recall_hybrid(query, limit=limit)
            matches.extend(cog_hits)
        except Exception:
            pass

        # Limit and deduplicate
        seen: set = set()
        deduped: List[str] = []
        for m in matches:
            if m not in seen:
                seen.add(m)
                deduped.append(m)
            if len(deduped) >= limit:
                break

        formatted = (
            "\n".join(deduped)
            if deduped
            else "No relevant memory items found."
        )
        return {"query": query, "matches": formatted, "count": len(deduped)}

    # ── Drop-In Compatibility with SimpleMemoryStore ──────────────────────────

    def update(self, entries: Dict[str, Any]) -> None:
        """Drop-in adapter for SimpleMemoryStore.update."""
        for cat, items in entries.items():
            if isinstance(items, dict):
                for k, v in items.items():
                    val = v.get("value", v) if isinstance(v, dict) else v
                    self.save_memory(str(cat), str(k), str(val))
            else:
                self.save_memory("general", str(cat), str(items))

    def search(self, query: str, limit: int = 5) -> str:
        """Drop-in adapter for SimpleMemoryStore.search."""
        res = self.recall_memory(query, limit=limit)
        return str(res.get("matches", "No relevant memory items stored."))

    def get_all(self) -> Dict[str, Any]:
        """Drop-in adapter for SimpleMemoryStore.get_all."""
        return self.db.kv_get_all()

    # ── System Prompt & Context Synthesis ────────────────────────────────────

    def build_system_context(
        self, base_prompt: Optional[str] = None
    ) -> str:
        """Assembles prompt directives from SOUL.md, USER.md, and MEMORIES.md."""
        soul_text = self.vault.read_soul()
        user_text = self.vault.read_user()
        memories_text = self.vault.read_memories()

        # Clean HTML comments for clean token density
        def strip_comments(md: str) -> str:
            return re.sub(r"<!--.*?-->", "", md, flags=re.DOTALL).strip()

        clean_soul = strip_comments(soul_text)
        clean_user = strip_comments(user_text)
        clean_memories = strip_comments(memories_text)

        parts = []
        if base_prompt:
            parts.append(base_prompt.strip())
        elif clean_soul:
            parts.append(clean_soul)

        if base_prompt and clean_soul:
            if (
                "A.Y.U Core Soul" not in base_prompt
                and "OPERATIONAL LAWS" not in base_prompt
            ):
                parts.append(
                    f"\n[A.Y.U SOUL & OPERATIONAL LAWS]\n{clean_soul}"
                )

        if clean_user:
            parts.append(f"\n[USER PROFILE & PREFERENCES]\n{clean_user}")

        if clean_memories:
            parts.append(f"\n[LONG-TERM MEMORY VAULT]\n{clean_memories}")

        return "\n\n".join(parts)

    def get_status(self) -> Dict[str, Any]:
        """Returns comprehensive diagnostic status of DB and Vault."""
        db_exists = self.db.db_path.exists()
        db_size = self.db.db_path.stat().st_size if db_exists else 0
        total_msgs = 0
        total_convs = 0

        if db_exists:
            try:
                conn = self.db.get_connection()
                total_msgs = conn.execute(
                    "SELECT count(*) FROM messages"
                ).fetchone()[0]
                total_convs = conn.execute(
                    "SELECT count(*) FROM conversations"
                ).fetchone()[0]
            except Exception:
                pass

        return {
            "status": "healthy",
            "active_session_id": self._active_session_id,
            "database": {
                "path": str(self.db.db_path),
                "exists": db_exists,
                "size_bytes": db_size,
                "total_conversations": total_convs,
                "total_messages": total_msgs,
            },
            "vault": self.vault.get_vault_status(),
        }


# ── Global Singleton Accessor ────────────────────────────────────────────────

_GLOBAL_MEMORY_MANAGER: Optional[MemoryManager] = None
_INIT_LOCK = threading.Lock()


def get_memory_manager(
    db_path: Optional[Union[str, Path]] = None,
    vault_dir: Optional[Union[str, Path]] = None,
    map_path: Optional[Union[str, Path]] = None,
) -> MemoryManager:
    """Retrieves or creates the global MemoryManager instance."""
    global _GLOBAL_MEMORY_MANAGER
    with _INIT_LOCK:
        if _GLOBAL_MEMORY_MANAGER is None:
            _GLOBAL_MEMORY_MANAGER = MemoryManager(
                db_path=db_path, vault_dir=vault_dir, map_path=map_path
            )
    return _GLOBAL_MEMORY_MANAGER


# ── Tool Specifications (Matching tools.registry.tooldef) ────────────────────

MEMORY_TOOL_SPECS: List[Dict[str, Any]] = [
    {
        "name": "save_memory",
        "description": (
            "Records an important fact, preference, or system decision "
            "for persistent recall across sessions. "
            "Set target='operator' for facts about the human user/operator "
            "(saved to USER.md), or target='memory' for everything else "
            "not related to the operator itself, including codebase, "
            "architecture, bugs, notes, and general facts "
            "(saved to MEMORIES.md)."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "target": {
                    "type": "STRING",
                    "description": (
                        "'operator' for the human user (profile, habits, "
                        "favorites, life facts) or 'memory' for everything "
                        "else (codebase, architecture, bugs, notes, "
                        "general knowledge)."
                    ),
                    "enum": ["operator", "memory"],
                },
                "section": {
                    "type": "STRING",
                    "description": (
                        "Specific subtopic or heading (e.g., 'identity', "
                        "'preferences', 'environment', 'habits', "
                        "'architecture', 'bugfix', 'roadmap')."
                    ),
                },
                "key": {
                    "type": "STRING",
                    "description": (
                        "Clear title or identifier for the fact "
                        "(e.g. 'Favorite Fruit', 'Python Version', "
                        "'Database Port')."
                    ),
                },
                "value": {
                    "type": "STRING",
                    "description": (
                        "The exact fact, preference, or decision "
                        "to remember."
                    ),
                },
                "category": {
                    "type": "STRING",
                    "description": "Legacy fallback category name.",
                },
            },
            "required": ["target", "key", "value"],
        },
    },
    {
        "name": "recall_memory",
        "description": (
            "Searches stored user preferences, notes, "
            "and historical facts."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {
                    "type": "STRING",
                    "description": "Search keyword or topic",
                },
            },
            "required": ["query"],
        },
    },
]


# ── Standalone Tool Call Handlers ─────────────────────────────────────────────


def save_memory(
    category: Optional[str] = None,
    key: str = "",
    value: str = "",
    target: Optional[str] = None,
    section: Optional[str] = None,
    **kwargs: Any,
) -> Dict[str, Any]:
    """Records an important fact, preference, or system decision
    for persistent recall across sessions.

    Directly implements the 'save_memory' tool declared in tools.registry.tooldef.
    """
    return get_memory_manager().save_memory(
        category=category,
        key=key,
        value=value,
        target=target,
        section=section,
        **kwargs,
    )


def recall_memory(query: str, limit: int = 5) -> Dict[str, Any]:
    """Searches stored user preferences, notes, and historical facts.

    Directly implements the 'recall_memory' tool declared in tools.registry.tooldef.
    """
    return get_memory_manager().recall_memory(query, limit=limit)


def handle_memory_tool(
    tool_name: str, arguments: Dict[str, Any]
) -> Dict[str, Any]:
    """Routes and executes memory tool calls matching
    tools.registry.tooldef declarations.
    """
    if tool_name == "save_memory":
        target = arguments.get("target")
        section = arguments.get("section")
        cat = arguments.get("category")
        key = arguments.get("key", "")
        val = arguments.get("value", "")
        return save_memory(
            category=cat,
            key=key,
            value=val,
            target=target,
            section=section,
        )
    elif tool_name == "recall_memory":
        q = arguments.get("query", "")
        limit = arguments.get("limit", 5)
        return recall_memory(query=q, limit=limit)
    else:
        raise ValueError(f"Unrecognized memory tool: '{tool_name}'")

