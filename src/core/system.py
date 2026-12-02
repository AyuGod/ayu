"""
A.Y.U Core System Orchestrator.

Acts as the central coordination hub connecting the cognitive memory vault,
relational dialogue database, live voice/speech engine, 3D avatar face server,
and registered tool systems.
"""

from __future__ import annotations

from pathlib import Path
import threading
from typing import Any, Dict, Optional, Union

# Ensure workspace root and src are in sys.path
from core.config import (
    PROJECT_ROOT as _ROOT,
)

from brain.memory.manager import MemoryManager, get_memory_manager


class CoreSystem:
    """Central engine unifying memory, voice, visuals, and tools for A.Y.U."""

    def __init__(
        self,
        memory: Optional[MemoryManager] = None,
        workspace_root: Optional[Union[str, Path]] = None,
    ):
        self.workspace_root = Path(workspace_root) if workspace_root else _ROOT
        self._lock = threading.RLock()

        # Connect Memory Subsystem (Brain Vault + SQLite memory.db)
        self.memory = memory if memory is not None else get_memory_manager()

        # Lazy references to peripheral subsystems
        self._speech_engine: Optional[Any] = None
        self._face_server: Optional[Any] = None
        self._cognitive_bridge: Optional[Any] = None

    # ── Subsystem Accessors ───────────────────────────────────────────────────

    @property
    def cognitive_bridge(self) -> Any:
        """Retrieves or creates the unified CognitiveAdapter + MgcAdapter host bridge."""
        if self._cognitive_bridge is None:
            with self._lock:
                if self._cognitive_bridge is None:
                    try:
                        from core.cognitive_bridge import get_cognitive_bridge
                        self._cognitive_bridge = get_cognitive_bridge(workspace_root=self.workspace_root)
                    except Exception as err:
                        print(f"[CoreSystem] Cognitive bridge unattached: {err}")
                        self._cognitive_bridge = None
        return self._cognitive_bridge

    @property
    def speech_engine(self) -> Any:
        """Retrieves or creates the live speech session engine."""
        if self._speech_engine is None:
            with self._lock:
                if self._speech_engine is None:
                    try:
                        from speech.live_session_main import LiveSessionEngine
                        self._speech_engine = LiveSessionEngine()
                        # Ensure speech engine shares this core memory instance
                        self._speech_engine._memory = self.memory
                        if self.cognitive_bridge is not None:
                            self.cognitive_bridge.attach_speech_engine(self._speech_engine)
                    except Exception as err:
                        print(f"[CoreSystem] Speech engine unattached: {err}")
                        self._speech_engine = None
        return self._speech_engine

    @property
    def face_server(self) -> Any:
        """Retrieves or creates the 3D face avatar HTTP server."""
        if self._face_server is None:
            with self._lock:
                if self._face_server is None:
                    try:
                        from face.face_server import get_face_server
                        self._face_server = get_face_server()
                    except Exception as err:
                        print(f"[CoreSystem] Face server unattached: {err}")
                        self._face_server = None
        return self._face_server

    # ── Memory & Prompt Synthesis ─────────────────────────────────────────────

    def build_system_prompt(self, base_directive: Optional[str] = None) -> str:
        """Synthesizes the complete prompt context incorporating Vault directives."""
        if base_directive is None:
            candidates = (
                self.workspace_root / "src" / "brain" / "memory" / "vault" / "raw" / "SOUL.md",
                self.workspace_root / "src" / "brain" / "memory" / "vault" / "SOUL.md",
                self.workspace_root / "brain" / "memory" / "vault" / "raw" / "SOUL.md",
                self.workspace_root / "brain" / "memory" / "vault" / "SOUL.md",
            )
            for candidate in candidates:
                if candidate.exists():
                    try:
                        base_directive = candidate.read_text(encoding="utf-8")
                        break
                    except Exception:
                        pass
        ctx = self.memory.build_system_context(base_prompt=base_directive)
        if self.cognitive_bridge is not None:
            try:
                briefing = self.cognitive_bridge.build_prompt_briefing(query="")
                if briefing:
                    ctx = f"{ctx}\n\n{briefing}"
            except Exception:
                pass
        return ctx

    def log_interaction(
        self,
        role: str,
        content: str,
        session_id: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> int:
        """Logs an interaction directly into memory.db."""
        return self.memory.log_message(
            role=role,
            content=content,
            session_id=session_id,
            metadata=metadata,
        )

    def log_turn(
        self,
        user_message: str,
        assistant_response: str,
        session_id: Optional[str] = None,
    ) -> None:
        """Convenience method to record a complete user-assistant exchange."""
        self.memory.log_turn(
            user_text=user_message,
            assistant_text=assistant_response,
            session_id=session_id,
        )

    def save_memory(
        self,
        category: Optional[str] = None,
        key: str = "",
        value: str = "",
        target: Optional[str] = None,
        section: Optional[str] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """Saves a memory item into both SQLite KV and the Markdown Vault."""
        return self.memory.save_memory(
            category=category,
            key=key,
            value=value,
            target=target,
            section=section,
            **kwargs,
        )

    def recall_memory(self, query: str, limit: int = 5) -> Dict[str, Any]:
        """Recalls facts across Vault and SQLite conversation history."""
        return self.memory.recall_memory(query, limit=limit)

    # ── Diagnostic & System Status ────────────────────────────────────────────

    def get_status(self) -> Dict[str, Any]:
        """Returns consolidated diagnostic health across all core subsystems."""
        status: Dict[str, Any] = {
            "system": "A.Y.U Core",
            "workspace": str(self.workspace_root),
            "memory": self.memory.get_status(),
            "speech": {
                "available": self._speech_engine is not None,
                "active_voice": getattr(self._speech_engine, "_active_voice", "Default") if self._speech_engine else "Unloaded",
            },
            "face": {
                "available": self._face_server is not None,
                "running": getattr(self._face_server, "is_running", False) if self._face_server else False,
            },
        }
        if self._cognitive_bridge is not None:
            try:
                status["cognitive"] = self._cognitive_bridge.get_status()
            except Exception:
                pass
        return status


# ── Global Singleton Accessor ────────────────────────────────────────────────

_GLOBAL_CORE_SYSTEM: Optional[CoreSystem] = None
_CORE_LOCK = threading.Lock()


def get_core_system(
    memory: Optional[MemoryManager] = None,
    workspace_root: Optional[Union[str, Path]] = None,
) -> CoreSystem:
    """Retrieves or creates the global CoreSystem instance."""
    global _GLOBAL_CORE_SYSTEM
    if _GLOBAL_CORE_SYSTEM is None:
        with _CORE_LOCK:
            if _GLOBAL_CORE_SYSTEM is None:
                _GLOBAL_CORE_SYSTEM = CoreSystem(
                    memory=memory, workspace_root=workspace_root
                )
    return _GLOBAL_CORE_SYSTEM
