"""
A.Y.U. Runtime Fault Classifier & In-Place Payload Repair (fault_handler.py)
════════════════════════════════════════════════════════════════════════════
Complements `routers/llm_router.py` and `providers/circuit_breaker.py` by handling
turn-level payload/context faults without duplicating provider failover:
1. `context_overflow` / `payload_too_large` (413) -> triggers forced compaction.
2. `unicode_encode` -> scrubs lone surrogates first, then high-ASCII bytes.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List

from helpers.agent.transcript_hygiene import (
    scrub_transcript_non_ascii,
    scrub_transcript_surrogates,
)

_CONTEXT_LIMIT_RE = re.compile(
    r"(context[_ ]length[_ ]exceeded|maximum context length|too many tokens|"
    r"prompt is too long|exceeds the context window|input is too long|"
    r"reduce the length of the messages)",
    re.IGNORECASE,
)
_HTTP_413_RE = re.compile(
    r"(payload too large|request entity too large|\b413\b)",
    re.IGNORECASE,
)


def categorize_runtime_fault(exc: Exception) -> str:
    """Classify an exception raised by `dispatch_llm_completion` for turn recovery."""
    if isinstance(exc, UnicodeEncodeError):
        return "unicode_encode"
    msg = str(exc or "")
    low = msg.lower()
    if "surrogate" in low or ("ascii" in low and "codec" in low and "encode" in low):
        return "unicode_encode"
    if _CONTEXT_LIMIT_RE.search(msg):
        return "context_overflow"
    if _HTTP_413_RE.search(msg):
        return "payload_too_large"
    if "429" in low or "rate limit" in low:
        return "rate_limit"
    if "401" in low or "402" in low or "403" in low or "insufficient" in low:
        return "auth_or_billing"
    return "unknown"


def repair_encoding_fault(
    exc: Exception,
    messages: List[Dict[str, Any]],
    *,
    passes_used: int,
) -> bool:
    """
    Attempt in-place Unicode repair:
    - Pass 0: replace lone UTF-16 surrogates.
    - Pass 1: strip non-ASCII characters (for narrow ASCII locales).
    """
    if passes_used >= 2:
        return False
    if passes_used == 0:
        scrub_transcript_surrogates(messages)
        return True
    scrub_transcript_non_ascii(messages)
    return True


__all__ = [
    "categorize_runtime_fault",
    "repair_encoding_fault",
]

