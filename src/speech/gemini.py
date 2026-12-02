"""
Unified Gemini API Model Gateway and Fallback Orchestrator.

Manages one-shot multimodal generation and background operations across a priority
ladder of Gemini Live and REST endpoints. Employs quota-aware fallback routing,
temporary error cooldowns, concurrency bounding, and JSON extraction resilience.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from core.config import PROJECT_ROOT as _PROJECT_ROOT, SPEECH_DIR as _SPEECH_DIR, SRC_DIR as _SRC

# Operational tier identifiers
FAST = "fast"
SMART = "smart"
SEARCH = "search"

# Live WebSocket endpoint selector
LIVE = "live"

# Third-party local provider prefix
PROVIDER_PREFIX = "prov:"

# Default endpoint execution ladders
_LADDERS: Dict[str, Tuple[str, ...]] = {
    FAST: (
        LIVE,
        "gemini-3.8-flash",
        "gemini-3.7-flash",
        "gemini-3.6-flash",
        "gemini-3.5-flash",
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
        "gemini-3.1-flash-lite-preview",
        "gemini-3-flash",
        "gemini-3-flash-preview",
        "gemini-2.5-flash",
        "gemini-2.5-flash-lite",
        "gemini-flash-latest",
        "gemini-flash-lite-latest",
        "gemma-4-31b-it",
        "gemma-4-26b-a4b-it",
    ),
    SMART: (
        LIVE,
        "gemini-3.8-flash",
        "gemini-3.7-flash",
        "gemini-3.6-flash",
        "gemini-3.5-flash",
        "gemini-3-flash",
        "gemini-3-flash-preview",
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
        "gemini-3.1-flash-lite-preview",
        "gemini-2.5-flash",
        "gemini-2.5-flash-lite",
        "gemini-flash-latest",
        "gemma-4-31b-it",
        "gemma-4-26b-a4b-it",
    ),
    SEARCH: (
        "gemini-3.8-flash",
        "gemini-3.7-flash",
        "gemini-3.6-flash",
        "gemini-3.5-flash",
        "gemini-3-flash",
        "gemini-3-flash-preview",
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
        "gemini-2.5-flash",
        "gemini-2.5-flash-lite",
        "gemini-flash-latest",
        "gemma-4-31b-it",
        "gemma-4-26b-a4b-it",
    ),
}

LIVE_MODELS: Tuple[str, ...] = (
    "gemini-3.8-live",
    "gemini-3.8-live-extended-thinking",
    "gemini-3.1-flash-live-preview",
    "gemini-2.5-flash-native-audio-latest",
    "gemini-2.5-flash-native-audio-preview-12-2025",
    "gemini-2.5-flash-native-audio-preview-09-2025",
)

_FLASH_TO_LIVE_MAP: Dict[str, str] = {
    "gemini-3.8-flash": "gemini-3.8-live",
    "gemini-3.7-flash": "gemini-3.8-live",
    "gemini-3.6-flash": "gemini-3.8-live",
    "gemini-3.5-flash": "gemini-3.8-live",
    "gemini-3.5-flash-lite": "gemini-3.1-flash-live-preview",
    "gemini-3.1-flash-lite": "gemini-3.1-flash-live-preview",
    "gemini-3.1-flash-lite-preview": "gemini-3.1-flash-live-preview",
    "gemini-3-flash": "gemini-3.1-flash-live-preview",
    "gemini-3-flash-preview": "gemini-3.1-flash-live-preview",
    "gemini-2.5-flash": "gemini-2.5-flash-native-audio-latest",
    "gemini-2.5-flash-lite": "gemini-2.5-flash-native-audio-latest",
}

_LIVE_FALLBACK = "gemini-3.8-live"

# Concurrency throttling for background Live sessions
_LIVE_SLOTS = threading.BoundedSemaphore(3)
_LIVE_SLOT_WAIT = 3.0

_ONE_SHOT_SYSTEM = (
    "You are a data-processing function, not an assistant and not in a "
    "conversation. There is no person listening to you. Produce exactly the "
    "output the request asks for and nothing else: no greeting, no "
    "acknowledgement, no 'Understood', no explanation, no closing remark, no "
    "restating of the question. If the request asks for JSON, emit only the "
    "JSON. If it asks for code, emit only the code. If it asks for one word, "
    "emit that one word. Preserve the exact spelling, punctuation, capitals "
    "and whitespace of anything you are asked to copy or return."
)

DEFAULT_TIMEOUT_MS = 10_000
MIN_TIMEOUT_MS = 10_000

_KEY_LOCK = threading.Lock()
_CACHED_API_KEY: Optional[str] = None

# Failure cooldown configuration
_COOLDOWN_SECONDS = 300
_GONE_SECONDS = 6 * 60 * 60
_UNAVAILABLE_SECONDS = 30 * 60

_COOLDOWN_REGISTRY: Dict[str, float] = {}
_REGISTRY_LOCK = threading.Lock()


def apply_endpoint_cooldown(model: str, seconds: float = _COOLDOWN_SECONDS) -> None:
    """Mark a model endpoint as temporarily resting until the cooldown timestamp."""
    clean = model.strip().removeprefix("models/")
    with _REGISTRY_LOCK:
        expiry = time.monotonic() + seconds
        _COOLDOWN_REGISTRY[clean] = expiry
        _COOLDOWN_REGISTRY[f"models/{clean}"] = expiry


def is_quota_exhaustion_error(err: str) -> bool:
    """Detect rate limiting or quota exhaustion codes."""
    return "429" in err or "RESOURCE_EXHAUSTED" in err or "1011" in err or "quota" in err.lower()


def is_service_unavailable_error(err: str) -> bool:
    """Detect transient server unavailability or gateway deadlines."""
    err_lower = err.lower()
    return ("503" in err or "504" in err or "unavailable" in err_lower or "deadline_exceeded" in err_lower)


def is_endpoint_unsupported_error(err: str) -> bool:
    """Detect deprecated, unsupported, or unauthorized model endpoints."""
    err_lower = err.lower()
    return ("404" in err or "not found" in err_lower or "is not supported" in err_lower
            or "permission" in err_lower or "403" in err or "1008" in err)


def get_live_model_ladder() -> Tuple[str, ...]:
    """Returns the ordered tuple of candidate Gemini Live WebSocket models."""
    configured = tuple(
        value.strip().removeprefix("models/")
        for value in os.environ.get("GEMINI_LIVE_MODELS", "").split(",")
        if value.strip()
    )
    if configured:
        return configured
    return tuple(m.removeprefix("models/") for m in LIVE_MODELS)


def get_live_model_candidates(requested_model: Optional[str] = None) -> List[str]:
    """
    Returns prioritized list of live models starting with requested_model,
    skipping any endpoints resting in cooldown. Automatically maps Flash models
    to their Live equivalents while maintaining fallback progression.
    """
    clean_req = (requested_model or "").strip().removeprefix("models/")
    prefix_candidates: List[str] = []
    if clean_req:
        mapped = _FLASH_TO_LIVE_MAP.get(clean_req)
        if mapped and mapped != clean_req:
            prefix_candidates.extend([mapped, clean_req])
        else:
            prefix_candidates.append(clean_req)

    ladder = list(dict.fromkeys(prefix_candidates + list(get_live_model_ladder())))
    active = [m for m in ladder if not is_endpoint_cooling(m)]
    return active if active else ladder


def get_active_live_model() -> str:
    """Return the first active Live model that is not resting in cooldown."""
    env_target = os.environ.get("GEMINI_LIVE_MODEL", "").strip().removeprefix("models/")
    candidates = get_live_model_candidates(env_target)
    return candidates[0] if candidates else LIVE_MODELS[0].removeprefix("models/")


def handle_live_failure_cooldown(model: str, err: str) -> bool:
    """Assess Live model runtime error and trigger appropriate cooldown duration."""
    clean_m = model.strip().removeprefix("models/")
    if is_quota_exhaustion_error(err):
        apply_endpoint_cooldown(clean_m, _COOLDOWN_SECONDS)
        print(f"[Gemini] Live model {clean_m} rate-limited — cooling for {_COOLDOWN_SECONDS // 60}m.")
        return True
    if is_endpoint_unsupported_error(err):
        apply_endpoint_cooldown(clean_m, _GONE_SECONDS)
        print(f"[Gemini] Live model {clean_m} not supported on this credential — sidelined.")
        return True
    if is_service_unavailable_error(err):
        apply_endpoint_cooldown(clean_m, _UNAVAILABLE_SECONDS)
        print(f"[Gemini] Live model {clean_m} service unavailable — cooling for {_UNAVAILABLE_SECONDS // 60}m.")
        return True
    return False


def is_endpoint_cooling(model: str) -> bool:
    """Check if model is currently in an active cooldown window."""
    clean = model.strip().removeprefix("models/")
    with _REGISTRY_LOCK:
        expiry = _COOLDOWN_REGISTRY.get(clean) or _COOLDOWN_REGISTRY.get(f"models/{clean}", 0.0)
        if expiry and time.monotonic() < expiry:
            return True
        _COOLDOWN_REGISTRY.pop(clean, None)
        _COOLDOWN_REGISTRY.pop(f"models/{clean}", None)
        return False


def get_gemini_api_key(refresh: bool = False) -> str:
    """Retrieve Gemini credential for AYU from environment or workspace .env.
    Prioritizes GEMINI_API_KEY_MAIN, then GEMINI_API_KEY, then GOOGLE_API_KEY.
    """
    global _CACHED_API_KEY
    with _KEY_LOCK:
        if _CACHED_API_KEY and not refresh:
            return _CACHED_API_KEY

        # 1. Environment variables
        env_val = (
            os.environ.get("GEMINI_API_KEY_MAIN")
            or os.environ.get("GEMINI_API_KEY")
            or os.environ.get("GOOGLE_API_KEY")
        )
        if env_val:
            _CACHED_API_KEY = env_val.strip()
            return _CACHED_API_KEY

        # 2. Workspace .env file
        env_file = _PROJECT_ROOT / ".env"
        if env_file.exists():
            try:
                lines = env_file.read_text(encoding="utf-8").splitlines()
                # Pass 1: Prioritize GEMINI_API_KEY_MAIN
                for line in lines:
                    line_s = line.strip()
                    if line_s.startswith("GEMINI_API_KEY_MAIN="):
                        k = line_s.split("=", 1)[1].strip().strip('"').strip("'")
                        if k:
                            _CACHED_API_KEY = k
                            return _CACHED_API_KEY
                # Pass 2: Fallback to GEMINI_API_KEY
                for line in lines:
                    line_s = line.strip()
                    if line_s.startswith("GEMINI_API_KEY="):
                        k = line_s.split("=", 1)[1].strip().strip('"').strip("'")
                        if val := k:
                            _CACHED_API_KEY = val
                            return _CACHED_API_KEY
                # Pass 3: Fallback to GOOGLE_API_KEY
                for line in lines:
                    line_s = line.strip()
                    if line_s.startswith("GOOGLE_API_KEY="):
                        k = line_s.split("=", 1)[1].strip().strip('"').strip("'")
                        if val := k:
                            _CACHED_API_KEY = val
                            return _CACHED_API_KEY
            except Exception:
                pass

        # 3. Standard user config fallback (~/.config/gemini/api_keys.json)
        user_config = Path.home() / ".config" / "gemini" / "api_keys.json"
        if user_config.exists():
            try:
                cfg_data = json.loads(user_config.read_text(encoding="utf-8"))
                k = (
                    cfg_data.get("gemini_main")
                    or cfg_data.get("GEMINI_API_KEY_MAIN")
                    or cfg_data.get("gemini")
                    or cfg_data.get("gemini_api_key")
                    or cfg_data.get("key")
                )
                if k:
                    _CACHED_API_KEY = str(k).strip()
                    return _CACHED_API_KEY
            except Exception:
                pass

        _CACHED_API_KEY = ""
        return _CACHED_API_KEY


def create_gemini_client(timeout_ms: int = DEFAULT_TIMEOUT_MS, key: str = ""):
    """Create a configured genai.Client instance with explicit deadline."""
    from google import genai
    from google.genai import types as gtypes

    effective_key = key or get_gemini_api_key()
    if not effective_key:
        raise RuntimeError("no Gemini API key is configured")

    enforced_timeout = max(MIN_TIMEOUT_MS, int(timeout_ms))
    return genai.Client(
        api_key=effective_key,
        http_options=gtypes.HttpOptions(timeout=enforced_timeout),
    )


class _Reply:
    """Standardized response container providing unified `.text` access."""
    __slots__ = ("text",)

    def __init__(self, text: str):
        self.text = text


def resolve_configured_live_model() -> str:
    live_mod = sys.modules.get("speech.live_session_main") or sys.modules.get("src.speech.live_session_main")
    if live_mod:
        model = getattr(live_mod, "LIVE_MODEL", None)
        if model:
            return model
    main_mod = sys.modules.get("main")
    return getattr(main_mod, "LIVE_MODEL", None) or _LIVE_FALLBACK


def transform_to_live_turn_parts(contents: Any) -> list:
    """Transform input objects into serialized Live API turn parts."""
    raw_items = contents if isinstance(contents, (list, tuple)) else [contents]
    processed_parts = []

    for item in raw_items:
        if isinstance(item, str):
            processed_parts.append({"text": item})
            continue

        inline_blob = getattr(item, "inline_data", None)
        if inline_blob is not None:
            raw_bytes = getattr(inline_blob, "data", None)
            mime = getattr(inline_blob, "mime_type", None) or "application/octet-stream"
            b64_payload = base64.b64encode(raw_bytes).decode("ascii") if isinstance(raw_bytes, bytes) else raw_bytes
            processed_parts.append({"inline_data": {"mime_type": mime, "data": b64_payload}})
            continue

        item_text = getattr(item, "text", None)
        if item_text:
            processed_parts.append({"text": item_text})
            continue

        if isinstance(item, dict):
            processed_parts.append(item)

    return processed_parts


def contains_raw_recording_payload(contents: Any) -> bool:
    """Check whether content contains raw media recordings (audio/video)."""
    if isinstance(contents, str):
        return False

    items = contents if isinstance(contents, (list, tuple)) else [contents]
    for item in items:
        if isinstance(item, str):
            continue
        mime_tag = None
        blob = getattr(item, "inline_data", None)
        if blob is not None:
            mime_tag = getattr(blob, "mime_type", None)
        elif isinstance(item, dict):
            inline = item.get("inline_data") or item.get("inlineData")
            if isinstance(inline, dict):
                mime_tag = inline.get("mime_type") or inline.get("mimeType")

        if isinstance(mime_tag, str) and mime_tag.startswith(("audio/", "video/")):
            return True
    return False


async def execute_transient_live_turn(parts: list, system: str, key: str, timeout_s: float) -> str:
    """Execute single transient turn over Live WebSocket session and gather transcription."""
    from google import genai
    from google.genai import types as gtypes

    live_client = genai.Client(api_key=key, http_options={"api_version": "v1beta"})
    instruction_prompt = _ONE_SHOT_SYSTEM + (f"\n\n{system}" if system else "")

    connect_config = gtypes.LiveConnectConfig(
        response_modalities=["AUDIO"],
        output_audio_transcription={},
        system_instruction=instruction_prompt,
    )

    context_manager = live_client.aio.live.connect(model=resolve_configured_live_model(), config=connect_config)
    session = await asyncio.wait_for(context_manager.__aenter__(), 30.0)

    try:
        await session.send_client_content(turns={"role": "user", "parts": parts}, turn_complete=True)
        transcript_accum: list[str] = []

        async def _collect():
            async for packet in session.receive():
                content = getattr(packet, "server_content", None)
                if content and content.output_transcription and content.output_transcription.text:
                    transcript_accum.append(content.output_transcription.text)

        await asyncio.wait_for(_collect(), timeout=timeout_s)
        try:
            await asyncio.wait_for(_collect(), timeout=1.5)
        except asyncio.TimeoutError:
            pass

        return "".join(transcript_accum).strip()
    finally:
        try:
            await context_manager.__aexit__(None, None, None)
        except Exception:
            pass


def execute_synchronous_live_call(contents: Any, config: Any, timeout_ms: int, key: str) -> Optional[_Reply]:
    """Execute one-shot synchronous call using an isolated Live session thread."""
    sys_instruction = ""
    if config is not None:
        sys_instruction = getattr(config, "system_instruction", None) or (
            config.get("system_instruction") if isinstance(config, dict) else ""
        ) or ""

    parts_list = transform_to_live_turn_parts(contents)
    if not parts_list:
        return None

    if not _LIVE_SLOTS.acquire(timeout=_LIVE_SLOT_WAIT):
        raise RuntimeError("no free Live slot — leaving them for the conversation")

    exec_container: dict = {}

    def _thread_worker():
        try:
            deadline = max(10.0, float(timeout_ms) / 1000.0)
            exec_container["text"] = asyncio.run(execute_transient_live_turn(parts_list, str(sys_instruction), key, deadline))
        except BaseException as exc:
            exec_container["error"] = exc

    try:
        worker_thread = threading.Thread(target=_thread_worker, daemon=True, name="live-turn-oneshot")
        worker_thread.start()
        worker_thread.join(timeout=max(15.0, (timeout_ms / 1000.0) + 20.0))
    finally:
        _LIVE_SLOTS.release()

    if "error" in exec_container:
        raise exec_container["error"]

    result_text = exec_container.get("text")
    return _Reply(result_text) if result_text else None


_SETTINGS_CACHE: Tuple[float, str, bool] = (-1.0, "", False)
_SETTINGS_LOCK = threading.Lock()


def load_provider_configuration_settings() -> Tuple[str, bool]:
    """Return configured sidecar provider ID and precedence flag."""
    return "", False


def resolve_provider_ladder_rungs(tier: str) -> Tuple[str, ...]:
    if tier == SEARCH:
        return ()
    provider_id, _ = load_provider_configuration_settings()
    return (PROVIDER_PREFIX + provider_id,) if provider_id else ()


def should_prioritize_provider() -> bool:
    return load_provider_configuration_settings()[1]


def _extract_text_content(contents: Any) -> str:
    """Extract string content from text, parts, or dictionary payloads."""
    if isinstance(contents, str):
        return contents
    items = contents if isinstance(contents, (list, tuple)) else [contents]
    pieces: List[str] = []
    for it in items:
        if isinstance(it, str):
            pieces.append(it)
        elif hasattr(it, "text") and it.text:
            pieces.append(str(it.text))
        elif isinstance(it, dict):
            if "text" in it and it["text"]:
                pieces.append(str(it["text"]))
            elif "content" in it and it["content"]:
                pieces.append(str(it["content"]))
    return "\n".join(pieces)


def convert_to_openai_chat_messages(contents: Any, config: Any = None) -> Tuple[List[dict], Optional[float]]:
    """Format contents and configuration for OpenAI-compatible provider endpoints."""
    sys_text = ""
    temperature_val = None
    if config is not None:
        si = getattr(config, "system_instruction", None) or (
            config.get("system_instruction") if isinstance(config, dict) else None
        )
        if si:
            sys_text = si if isinstance(si, str) else str(si)
        t = getattr(config, "temperature", None) if not isinstance(config, dict) else config.get("temperature")
        if t is not None:
            temperature_val = float(t)

    formatted_messages: List[dict] = []
    if sys_text:
        formatted_messages.append({"role": "system", "content": sys_text})

    user_text = _extract_text_content(contents)
    formatted_messages.append({"role": "user", "content": user_text})
    return formatted_messages, temperature_val


def dispatch_provider_completion_request(model: str, contents: Any, config: Any = None,
                                        timeout_ms: int = DEFAULT_TIMEOUT_MS) -> _Reply:
    """Dispatch request to native AYU provider catalog."""
    from providers.catalog import get_catalog_provider

    provider_id = model[len(PROVIDER_PREFIX):] if model.startswith(PROVIDER_PREFIX) else model
    instance = get_catalog_provider(provider_id)
    if instance is None or not instance.is_configured():
        raise RuntimeError(f"Provider '{provider_id}' is not configured or available")

    msgs, temp = convert_to_openai_chat_messages(contents, config)
    call_kwargs: Dict[str, Any] = {}
    if temp is not None:
        call_kwargs["temperature"] = temp

    async def _invoke():
        return await instance.complete(messages=msgs, **call_kwargs)

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    time_limit = max(MIN_TIMEOUT_MS, int(timeout_ms)) / 1000.0
    if loop and loop.is_running():
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            norm_resp = pool.submit(asyncio.run, _invoke()).result(timeout=time_limit)
    else:
        norm_resp = asyncio.run(_invoke())

    output_text = norm_resp.content if hasattr(norm_resp, "content") else str(norm_resp)
    if not (output_text or "").strip():
        raise RuntimeError(f"Provider '{provider_id}' returned empty output")
    return _Reply(output_text)


def generate_content_with_fallback(contents: Any, tier: str = FAST, config: Any = None,
                                   timeout_ms: int = DEFAULT_TIMEOUT_MS, key: str = "",
                                   provider: str = ""):
    """Execute generative call walking the configured model ladder until successful."""
    ladder = _LADDERS.get(tier)
    if ladder is None:
        ladder = (tier,) + tuple(m for m in _LADDERS[SMART] if m != tier)

    rungs = resolve_provider_ladder_rungs(tier)
    if rungs:
        ladder = (rungs + tuple(ladder)) if should_prioritize_provider() else (tuple(ladder) + rungs)

    if provider:
        target_rung = PROVIDER_PREFIX + provider
        rungs = (target_rung,) + tuple(r for r in rungs if r != target_rung)
        ladder = (target_rung,) + tuple(m for m in ladder if m != target_rung)

    resolved_api_key = key or get_gemini_api_key()
    if not resolved_api_key:
        if not rungs:
            print("[Gemini] no Gemini API key is configured")
            return None
        ladder = rungs

    if contains_raw_recording_payload(contents):
        ladder = tuple(m for m in ladder if m != LIVE and not m.startswith(PROVIDER_PREFIX))
        if not ladder:
            print("[Gemini] nothing on this ladder can read a recording")
            return None

    rest_client = None
    eligible_models = [m for m in ladder if not is_endpoint_cooling(m)] or list(ladder)

    for model_name in eligible_models:
        try:
            if model_name == LIVE:
                live_result = execute_synchronous_live_call(contents, config, timeout_ms, resolved_api_key)
                if live_result is not None:
                    return live_result
                raise RuntimeError("Live turn returned null")

            if model_name.startswith(PROVIDER_PREFIX):
                return dispatch_provider_completion_request(model_name, contents, config, timeout_ms)

            if rest_client is None:
                rest_client = create_gemini_client(timeout_ms=timeout_ms, key=resolved_api_key)

            gen_kwargs = {"model": model_name, "contents": contents}
            if config is not None:
                gen_kwargs["config"] = config
            return rest_client.models.generate_content(**gen_kwargs)

        except Exception as exc:
            err_str = str(exc)
            if is_quota_exhaustion_error(err_str):
                apply_endpoint_cooldown(model_name)
                print(f"[Gemini] {model_name}: rate limit reached — cooling {_COOLDOWN_SECONDS // 60}m")
            elif is_endpoint_unsupported_error(err_str):
                apply_endpoint_cooldown(model_name, _GONE_SECONDS)
                print(f"[Gemini] {model_name}: model unavailable — resting")
            elif is_service_unavailable_error(err_str):
                apply_endpoint_cooldown(model_name, _UNAVAILABLE_SECONDS)
                print(f"[Gemini] {model_name}: backend timed out — resting {_UNAVAILABLE_SECONDS // 60}m")
            else:
                print(f"[Gemini] {model_name}: {type(exc).__name__}: {err_str[:140]}")

    return None


def generate_text_response(contents: Any, tier: str = FAST, config: Any = None,
                           timeout_ms: int = DEFAULT_TIMEOUT_MS, key: str = "", default: str = "") -> str:
    """Execute generative call and return cleaned text output."""
    response = generate_content_with_fallback(contents, tier=tier, config=config, timeout_ms=timeout_ms, key=key)
    if response is None:
        return default
    text_content = getattr(response, "text", None) or ""
    cleaned = text_content.strip()
    return cleaned if cleaned else default


_THINK_TAG_REGEX = re.compile(r"(?is)<think(?:ing)?>.*?</think(?:ing)?>")
_MARKDOWN_CODE_BLOCK = re.compile(r"```(?:json|JSON)?\s*(.*?)```", re.S)


def parse_json_from_response(raw: str, default: Any = None) -> Any:
    """Parse JSON structure from arbitrary markdown text or raw string."""
    if not raw:
        return default

    clean_text = _THINK_TAG_REGEX.sub("", raw)
    extracted_blocks = [match.group(1) for match in _MARKDOWN_CODE_BLOCK.finditer(clean_text)] + [clean_text]
    json_decoder = json.JSONDecoder()

    for candidate_str in extracted_blocks:
        char_limit = len(candidate_str)
        attempts = 0
        for char_idx in range(char_limit):
            if candidate_str[char_idx] not in "[{":
                continue
            try:
                parsed_val, _ = json_decoder.raw_decode(candidate_str, char_idx)
                return parsed_val
            except ValueError:
                attempts += 1
                if attempts > 200:
                    break
                continue

    return default


_FALLBACK_SENTINEL = object()


def generate_structured_json(contents: Any, tier: str = FAST, config: Any = None,
                             timeout_ms: int = DEFAULT_TIMEOUT_MS, key: str = "", default: Any = None) -> Any:
    """Execute query and parse structured JSON response."""
    raw_response = generate_text_response(contents, tier=tier, config=config, timeout_ms=timeout_ms, key=key)
    if not raw_response:
        return default

    parsed = parse_json_from_response(raw_response, default=_FALLBACK_SENTINEL)
    if parsed is _FALLBACK_SENTINEL:
        print(f"[Gemini] Non-JSON payload received: {raw_response[:160]!r}")
        return default
    return parsed


__all__ = [
    # Production functions
    "apply_endpoint_cooldown",
    "is_quota_exhaustion_error",
    "is_service_unavailable_error",
    "is_endpoint_unsupported_error",
    "get_active_live_model",
    "get_live_model_ladder",
    "get_live_model_candidates",
    "handle_live_failure_cooldown",
    "is_endpoint_cooling",
    "get_gemini_api_key",
    "create_gemini_client",
    "resolve_configured_live_model",
    "transform_to_live_turn_parts",
    "contains_raw_recording_payload",
    "execute_transient_live_turn",
    "execute_synchronous_live_call",
    "load_provider_configuration_settings",
    "resolve_provider_ladder_rungs",
    "should_prioritize_provider",
    "convert_to_openai_chat_messages",
    "dispatch_provider_completion_request",
    "generate_content_with_fallback",
    "generate_text_response",
    "parse_json_from_response",
    "generate_structured_json",
    # Constants
    "FAST",
    "SMART",
    "SEARCH",
    "LIVE",
    "PROVIDER_PREFIX",
    "LIVE_MODELS",
    "DEFAULT_TIMEOUT_MS",
    "MIN_TIMEOUT_MS",
]
