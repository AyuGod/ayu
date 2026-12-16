"""
AYU Provider Fault Taxonomy (fault_taxonomy.py).

Classifies LLM provider / SDK exceptions into structured `FaultClassification`
verdicts so `LLMRouter` and `DevAgent` can repair payloads in-place, rotate
credentials, or fall back across models without blindly poisoning healthy keys.
"""

from __future__ import annotations

import enum
import re
from dataclasses import dataclass

_RE_STATUS = re.compile(r"\b(400|401|402|403|404|408|413|422|429|500|502|503|504|529)\b")
_RE_RETRY_AFTER = re.compile(
    r"(?:retry[- ]after|try again in|reset in|wait)\s*[:=]?\s*(\d+(?:\.\d+)?)\s*(s|sec|seconds|ms|m|min|minutes)?",
    re.IGNORECASE,
)


class FaultCategory(enum.Enum):
    """Granular API / transport fault categories governing recovery strategy."""

    AUTH_TRANSIENT = "auth_transient"
    AUTH_PERMANENT = "auth_permanent"
    BILLING_EXHAUSTED = "billing_exhausted"
    RATE_LIMIT_KEY = "rate_limit_key"
    RATE_LIMIT_UPSTREAM = "rate_limit_upstream"
    WAF_BLOCKED = "waf_blocked"
    REGION_BLOCKED = "region_blocked"
    OVERLOADED = "overloaded"
    SERVER_ERROR = "server_error"
    TIMEOUT = "timeout"
    SSL_ERROR = "ssl_error"
    CONTEXT_OVERFLOW = "context_overflow"
    PAYLOAD_TOO_LARGE = "payload_too_large"
    IMAGE_TOO_LARGE = "image_too_large"
    IMAGE_CORRUPT = "image_corrupt"
    AUDIO_TOO_LARGE = "audio_too_large"
    MODEL_NOT_FOUND = "model_not_found"
    MODEL_ENTITLEMENT = "model_entitlement"
    PROVIDER_POLICY_BLOCKED = "provider_policy_blocked"
    DATA_POLICY_DENIED = "data_policy_denied"
    CONTENT_POLICY_BLOCKED = "content_policy_blocked"
    GUARDRAIL_BLOCKED = "guardrail_blocked"
    INCOMPLETE_RESPONSE = "incomplete_response"
    FORMAT_ERROR = "format_error"
    ROLE_ALTERNATION = "role_alternation"
    INVALID_REPLAY_STATE = "invalid_replay_state"
    MULTIMODAL_TOOL_UNSUPPORTED = "multimodal_tool_unsupported"
    REASONING_MANDATORY = "reasoning_mandatory"
    REASONING_CONFIG = "reasoning_configuration"
    THINKING_SIGNATURE_INVALID = "thinking_signature_invalid"
    LONG_CONTEXT_TIER = "long_context_tier"
    OAUTH_LONG_CONTEXT_FORBIDDEN = "oauth_long_context_forbidden"
    GRAMMAR_PATTERN_REJECTED = "grammar_pattern_rejected"
    STREAM_NON_JSON = "stream_non_json"
    STREAM_EMPTY_FRAME = "stream_empty_frame"
    UNKNOWN = "unknown"


TRANSIENT_FAULT_CATEGORIES = frozenset({
    FaultCategory.TIMEOUT,
    FaultCategory.OVERLOADED,
    FaultCategory.SERVER_ERROR,
    FaultCategory.STREAM_NON_JSON,
    FaultCategory.STREAM_EMPTY_FRAME,
})

POLICY_REFUSAL_CATEGORIES = frozenset({
    FaultCategory.DATA_POLICY_DENIED,
    FaultCategory.CONTENT_POLICY_BLOCKED,
    FaultCategory.GUARDRAIL_BLOCKED,
})

CONTEXT_PRESSURE_CATEGORIES = frozenset({
    FaultCategory.CONTEXT_OVERFLOW,
    FaultCategory.PAYLOAD_TOO_LARGE,
})

PAYLOAD_REPAIR_CATEGORIES = frozenset({
    FaultCategory.ROLE_ALTERNATION,
    FaultCategory.GRAMMAR_PATTERN_REJECTED,
    FaultCategory.MULTIMODAL_TOOL_UNSUPPORTED,
    FaultCategory.IMAGE_TOO_LARGE,
    FaultCategory.IMAGE_CORRUPT,
    FaultCategory.AUDIO_TOO_LARGE,
    FaultCategory.INVALID_REPLAY_STATE,
    FaultCategory.THINKING_SIGNATURE_INVALID,
    FaultCategory.FORMAT_ERROR,
    FaultCategory.REASONING_MANDATORY,
})


@dataclass(frozen=True)
class FaultClassification:
    """Structured classification of an API exception with recovery directives."""

    category: FaultCategory
    status_code: int | None = None
    provider: str | None = None
    model: str | None = None
    message: str = ""
    retry_after_s: float | None = None
    should_retry_same_route: bool = False
    should_repair_payload: bool = False
    should_compress: bool = False
    should_rotate_key: bool = False
    should_fallback_model: bool = False
    should_disable_streaming: bool = False
    should_abort: bool = False
    poison_provider_key: bool = False


def _extract_status_code(exc: BaseException) -> int | None:
    for attr in ("status_code", "code", "status"):
        val = getattr(exc, attr, None)
        if isinstance(val, int) and 100 <= val <= 599:
            return val
    resp = getattr(exc, "response", None)
    if resp is not None:
        sc = getattr(resp, "status_code", None)
        if isinstance(sc, int) and 100 <= sc <= 599:
            return sc
    m = _RE_STATUS.search(str(exc))
    return int(m.group(1)) if m else None


def _extract_retry_after(text: str) -> float | None:
    m = _RE_RETRY_AFTER.search(text)
    if not m:
        return None
    val = float(m.group(1))
    unit = (m.group(2) or "s").lower()
    if unit == "ms":
        return val / 1000.0
    if unit.startswith("m"):
        return val * 60.0
    return val


def classify_provider_fault(
    exc: BaseException,
    *,
    provider_name: str | None = None,
    model_name: str | None = None,
) -> FaultClassification:
    """Classify an exception from any LLM provider into an actionable `FaultClassification`."""
    raw = str(exc or "").strip()
    low = raw.lower()
    status = _extract_status_code(exc)
    retry_after = _extract_retry_after(raw)

    def _make(
        cat: FaultCategory,
        *,
        retry_same: bool = False,
        repair: bool = False,
        compress: bool = False,
        rotate: bool = False,
        fallback: bool = False,
        disable_stream: bool = False,
        abort: bool = False,
        poison_key: bool = False,
    ) -> FaultClassification:
        return FaultClassification(
            category=cat,
            status_code=status,
            provider=provider_name,
            model=model_name,
            message=raw[:400],
            retry_after_s=retry_after,
            should_retry_same_route=retry_same,
            should_repair_payload=repair,
            should_compress=compress,
            should_rotate_key=rotate,
            should_fallback_model=fallback,
            should_disable_streaming=disable_stream,
            should_abort=abort,
            poison_provider_key=poison_key,
        )

    # 1. Stream / transport / TLS faults
    if "provider_stream_empty_frame" in low or ("empty" in low and "sse" in low):
        return _make(FaultCategory.STREAM_EMPTY_FRAME, retry_same=True, disable_stream=True)
    if "provider_stream_non_json" in low or ("sse" in low and "json" in low):
        return _make(FaultCategory.STREAM_NON_JSON, retry_same=True, disable_stream=True)
    if "certificate_verify_failed" in low or "ssl" in low and "cert" in low:
        return _make(FaultCategory.SSL_ERROR, abort=True)
    if isinstance(exc, TimeoutError) or any(tok in low for tok in ("timed out", "timeout", "readtimeout", "connecttimeout")):
        return _make(FaultCategory.TIMEOUT, retry_same=True, fallback=True)

    # 2. Context & payload size faults (repair/compress, do NOT poison provider key)
    if any(tok in low for tok in ("context_length_exceeded", "maximum context length", "too many tokens", "context window", "exceeds the maximum number of tokens", "prompt is too long")):
        return _make(FaultCategory.CONTEXT_OVERFLOW, compress=True)
    if status == 413 or any(tok in low for tok in ("payload too large", "request entity too large", "body size limit")):
        return _make(FaultCategory.PAYLOAD_TOO_LARGE, compress=True)

    # 3. Multimodal & schema / template payload faults (repair in place, retry same route)
    if any(tok in low for tok in ("image_too_large", "image exceeds", "image dimensions", "image size exceeds")):
        return _make(FaultCategory.IMAGE_TOO_LARGE, retry_same=True, repair=True)
    if any(tok in low for tok in ("could not process image", "invalid image", "corrupt image", "unable to decode image")):
        return _make(FaultCategory.IMAGE_CORRUPT, retry_same=True, repair=True)
    if ("audio" in low and "too large" in low) or any(tok in low for tok in ("audio duration", "audio_too_large")):
        return _make(FaultCategory.AUDIO_TOO_LARGE, retry_same=True, repair=True)
    if any(tok in low for tok in ("roles must alternate", "conversation roles must alternate", "adjacent same role")):
        return _make(FaultCategory.ROLE_ALTERNATION, retry_same=True, repair=True)
    if any(tok in low for tok in ("invalid encrypted_content", "invalid_encrypted_content", "replay")):
        return _make(FaultCategory.INVALID_REPLAY_STATE, retry_same=True, repair=True)
    if any(tok in low for tok in ("thinking", "signature")) and "invalid" in low:
        return _make(FaultCategory.THINKING_SIGNATURE_INVALID, retry_same=True, repair=True)
    if "tool" in low and "content" in low and any(tok in low for tok in ("list", "array", "multimodal")):
        return _make(FaultCategory.MULTIMODAL_TOOL_UNSUPPORTED, retry_same=True, repair=True)
    if ("grammar" in low or "gbnf" in low) and any(tok in low for tok in ("pattern", "format", "unsupported")):
        return _make(FaultCategory.GRAMMAR_PATTERN_REJECTED, retry_same=True, repair=True)
    if "reasoning" in low and any(tok in low for tok in ("mandatory", "required", "cannot be disabled")):
        return _make(FaultCategory.REASONING_MANDATORY, retry_same=True, repair=True)

    # 4. Policy / safety refusals
    if any(tok in low for tok in ("guardrail", "prompt injection")):
        return _make(FaultCategory.GUARDRAIL_BLOCKED, abort=True)
    if "data policy" in low or "zero data retention" in low:
        return _make(FaultCategory.DATA_POLICY_DENIED, fallback=True)
    if any(tok in low for tok in ("content_policy", "safety filter", "content management policy", "blocked by safety")):
        return _make(FaultCategory.CONTENT_POLICY_BLOCKED, abort=True)

    # 5. Billing, rate-limit, auth, region, WAF
    if status == 402 or any(tok in low for tok in ("insufficient_quota", "insufficient credits", "exceeded your current quota", "payment required", "billing")):
        return _make(FaultCategory.BILLING_EXHAUSTED, rotate=True, fallback=True, poison_key=True)
    if status == 429 or "rate limit" in low or "too many requests" in low:
        if "upstream" in low:
            return _make(FaultCategory.RATE_LIMIT_UPSTREAM, fallback=True)
        return _make(FaultCategory.RATE_LIMIT_KEY, rotate=True, fallback=True)
    if status == 401 or "invalid_api_key" in low or "unauthorized" in low:
        if any(tok in low for tok in ("revoked", "expired", "permanently", "invalid api key")):
            return _make(FaultCategory.AUTH_PERMANENT, rotate=True, fallback=True, poison_key=True)
        return _make(FaultCategory.AUTH_TRANSIENT, rotate=True, fallback=True)
    if status == 403:
        if any(tok in low for tok in ("region", "territory", "country", "not available in your")):
            return _make(FaultCategory.REGION_BLOCKED, fallback=True)
        if any(tok in low for tok in ("cloudflare", "waf", "forbidden")):
            return _make(FaultCategory.WAF_BLOCKED, fallback=True)
        if "entitlement" in low or "not allowed to use model" in low:
            return _make(FaultCategory.MODEL_ENTITLEMENT, rotate=True, fallback=True)
        return _make(FaultCategory.PROVIDER_POLICY_BLOCKED, fallback=True)
    if status == 404 or "model_not_found" in low or "does not exist" in low:
        return _make(FaultCategory.MODEL_NOT_FOUND, fallback=True)
    if status in (503, 529) or "overloaded" in low or "service unavailable" in low:
        return _make(FaultCategory.OVERLOADED, retry_same=True, fallback=True)
    if status in (500, 502) or "internal server error" in low or "bad gateway" in low:
        return _make(FaultCategory.SERVER_ERROR, retry_same=True, fallback=True)
    if status in (400, 422):
        return _make(FaultCategory.FORMAT_ERROR, retry_same=True, repair=True, fallback=True)

    return _make(FaultCategory.UNKNOWN, retry_same=True, fallback=True)
