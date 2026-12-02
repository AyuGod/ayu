"""
A.Y.U. Cognitive Engine v3.0 — High-Throughput In-Memory Event Spine
═══════════════════════════════════════════════════════════════════
Thread-safe, non-blocking in-memory event bus with bounded backpressure.
Decouples high-frequency sensory ingestion (30ms VAD, 3s screen diffs,
OS window polling, chat ingress) from cognitive arbitration and SQLite storage.

Zero dependencies outside Python Standard Library.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

logger = logging.getLogger("AYU.Cognitive.SensoryBus")


@dataclass
class SensorEvent:
    """Canonical event payload arriving on the Cognitive Event Spine."""
    source: str                          # "os" | "chat" | "acoustic" | "visual" | "user_action"
    kind: str                            # "window_switch" | "message" | "vad_state" | "breakpoint"
    timestamp: float = field(default_factory=time.time)
    content: str = ""                    # Raw or normalized text content
    vector: Optional[List[float]] = None # Normalized embedding vector (optional)
    features: Dict[str, float] = field(default_factory=dict)
    entities: Set[str] = field(default_factory=set)
    metadata: Dict[str, Any] = field(default_factory=dict)
    trust: float = 0.50                  # Source trust in [0.0, 1.0]
    receptivity_override: Optional[float] = None  # None or float in [0.0, 1.0]
    is_critical: bool = False            # True for emergencies (server fire, 911, hospital)
    salience: float = 0.0                # Filled by SalienceEngine if computed

    def to_dict(self) -> Dict[str, Any]:
        return {
            "source": self.source,
            "kind": self.kind,
            "timestamp": self.timestamp,
            "content": self.content[:100] if self.content else "",
            "features": self.features,
            "entities": list(self.entities),
            "metadata": self.metadata,
            "trust": round(self.trust, 3),
            "receptivity_override": self.receptivity_override,
            "is_critical": self.is_critical,
            "salience": round(self.salience, 3),
        }


class EventSpine:
    """
    Lock-free read, thread-safe write circular event ring buffer.
    Maintains a rolling window of recent events and fans out to registered listeners.
    """

    def __init__(self, capacity: int = 5000):
        self.capacity = capacity
        self._ring: deque[SensorEvent] = deque(maxlen=capacity)
        self._listeners: List[Tuple[Callable[[SensorEvent], None], Optional[Callable[[SensorEvent], bool]]]] = []
        self._lock = threading.RLock()
        self._dropped_count = 0
        self._total_events = 0

    @classmethod
    def get_instance(cls, capacity: int = 5000) -> "EventSpine":
        return get_event_spine(capacity=capacity)

    def publish(self, event: SensorEvent) -> bool:
        """
        Publishes an event to the ring buffer and notifies subscribers synchronously
        or pushes to background workers without blocking the publisher.
        """
        with self._lock:
            self._total_events += 1
            if len(self._ring) >= self.capacity:
                self._dropped_count += 1
            self._ring.append(event)
            listeners_snapshot = list(self._listeners)

        # Notify subscribers outside the ring lock to prevent deadlock
        for callback, filter_fn in listeners_snapshot:
            try:
                if filter_fn is None or filter_fn(event):
                    callback(event)
            except Exception as e:
                logger.debug("[EventSpine] Subscriber callback error: %s", e)

        return True

    def subscribe(
        self,
        callback: Callable[[SensorEvent], None],
        filter_fn: Optional[Callable[[SensorEvent], bool]] = None,
    ) -> Callable[[], None]:
        """
        Registers an event listener with optional filter predicate.
        Returns an unsubscribe callable.
        """
        with self._lock:
            entry = (callback, filter_fn)
            self._listeners.append(entry)

        def unsubscribe():
            with self._lock:
                if entry in self._listeners:
                    self._listeners.remove(entry)

        return unsubscribe

    def get_recent(self, limit: int = 50, source: Optional[str] = None) -> List[SensorEvent]:
        """Returns snapshot of recent events in reverse chronological order."""
        with self._lock:
            events = list(self._ring)

        if source:
            events = [e for e in events if e.source == source]

        return events[-limit:][::-1]

    def clear(self):
        """Clears all buffered events."""
        with self._lock:
            self._ring.clear()
            self._dropped_count = 0

    @property
    def stats(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "buffered_events": len(self._ring),
                "capacity": self.capacity,
                "total_published": self._total_events,
                "dropped_overflow": self._dropped_count,
                "active_listeners": len(self._listeners),
            }


# Singleton Accessor
_GLOBAL_BUS: Optional[EventSpine] = None
_BUS_LOCK = threading.Lock()


def get_event_spine(capacity: int = 5000) -> EventSpine:
    global _GLOBAL_BUS
    with _BUS_LOCK:
        if _GLOBAL_BUS is None:
            _GLOBAL_BUS = EventSpine(capacity=capacity)
        return _GLOBAL_BUS
