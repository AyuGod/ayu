"""
Schema Normalization & Pre-Dispatch Validation for Bridged Tools (arg_validator.py).

Handles A.Y.U.'s dual schema world:
- Cached MCP declarations (stored in Gemini uppercase types like ``"OBJECT"`` / ``"STRING"``)
- Canonical / OpenAI lowercase JSON Schema (validated via ``jsonschema`` before invocation)
"""

from __future__ import annotations

import copy
import json
import logging
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

from tools.registry.catalog_index import BRIDGE_TOOL_NAMES

logger = logging.getLogger("AYU.Tools.ArgValidator")

_SCHEMA_LITERAL_KEYS = frozenset({"const", "default", "enum", "example", "examples"})
_UPPER_TO_JSON_TYPE = {
    "OBJECT": "object",
    "STRING": "string",
    "INTEGER": "integer",
    "NUMBER": "number",
    "BOOLEAN": "boolean",
    "ARRAY": "array",
    "NULL": "null",
}


def normalize_json_schema(node: Any) -> Any:
    """Recursively convert Gemini uppercase schema types + OpenAPI ``nullable`` into valid JSON Schema."""
    if isinstance(node, list):
        return [normalize_json_schema(item) for item in node]
    if not isinstance(node, dict):
        return node

    out: Dict[str, Any] = {}
    for key, value in node.items():
        if key == "nullable":
            continue
        if key in _SCHEMA_LITERAL_KEYS:
            out[key] = copy.deepcopy(value)
        elif key == "type":
            if isinstance(value, str):
                out[key] = _UPPER_TO_JSON_TYPE.get(value.upper(), value.lower())
            elif isinstance(value, list):
                out[key] = [
                    _UPPER_TO_JSON_TYPE.get(str(t).upper(), str(t).lower())
                    for t in value
                ]
            else:
                out[key] = copy.deepcopy(value)
        else:
            out[key] = normalize_json_schema(value)

    if node.get("nullable") is True:
        stype = out.get("type")
        if isinstance(stype, str):
            stype = [stype]
        if isinstance(stype, list):
            if "null" not in stype:
                out["type"] = [*stype, "null"]
            return out
        return {"anyOf": [out, {"type": "null"}]}

    return out


def _has_external_ref(node: Any) -> bool:
    if isinstance(node, list):
        return any(_has_external_ref(item) for item in node)
    if not isinstance(node, dict):
        return False
    ref = node.get("$ref")
    if isinstance(ref, str) and not ref.startswith("#"):
        return True
    return any(
        _has_external_ref(v)
        for k, v in node.items()
        if k not in _SCHEMA_LITERAL_KEYS
    )


def _format_validation_path(error: Any) -> str:
    path = "arguments"
    for part in getattr(error, "absolute_path", ()):
        if isinstance(part, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", part):
            path += f".{part}"
        else:
            rendered = part if isinstance(part, int) else json.dumps(part, ensure_ascii=False)
            path += f"[{rendered}]"
    return path


def _json_error(message: str, **fields: Any) -> str:
    payload: Dict[str, Any] = {"success": False, "error": message}
    payload.update(fields)
    return json.dumps(payload, ensure_ascii=False)


def parse_bridge_calls(args: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """Normalize ``tool_call`` arguments into ``[{name, arguments}, ...]`` entries.

    Tolerates batch ``{"calls": [...]}``, legacy single ``{"name": ..., "arguments": ...}``,
    dict ``calls``, and JSON-stringified ``arguments``. Rejects invoking bridge tools itself.
    """
    if not isinstance(args, dict):
        return [], "tool_call arguments must be an object containing 'calls'"

    raw_calls = args.get("calls")
    if raw_calls is None:
        if not str(args.get("name") or "").strip():
            return [], "tool_call requires 'calls' (an array of {name, arguments})."
        raw_calls = [{"name": args.get("name"), "arguments": args.get("arguments")}]

    if isinstance(raw_calls, str):
        try:
            raw_calls = json.loads(raw_calls)
        except json.JSONDecodeError as exc:
            return [], f"tool_call 'calls' is not valid JSON: {exc}"

    if isinstance(raw_calls, dict):
        raw_calls = [raw_calls]
    if not isinstance(raw_calls, list) or not raw_calls:
        return [], "tool_call 'calls' must be a non-empty array of {name, arguments}."

    entries: List[Dict[str, Any]] = []
    for idx, raw in enumerate(raw_calls):
        if not isinstance(raw, dict):
            return [], f"tool_call calls[{idx}] must be an object with 'name' and 'arguments'."
        name = str(raw.get("name") or "").strip()
        if not name:
            return [], f"tool_call calls[{idx}] is missing a non-empty 'name'."
        if name in BRIDGE_TOOL_NAMES:
            return [], f"tool_call cannot recursively invoke bridge tool '{name}'."

        raw_args = raw.get("arguments")
        if raw_args is None:
            raw_args = {}
        elif isinstance(raw_args, str):
            stripped = raw_args.strip()
            if not stripped:
                raw_args = {}
            else:
                try:
                    raw_args = json.loads(stripped)
                except json.JSONDecodeError as exc:
                    return [], f"tool_call calls[{idx}].arguments is not valid JSON: {exc}"
        if not isinstance(raw_args, dict):
            return [], f"tool_call calls[{idx}].arguments must be a JSON object."

        entries.append({"name": name, "arguments": raw_args})

    return entries, None


def validate_bridge_call_args(
    tool_name: str,
    args: Dict[str, Any],
    schema_lookup: Callable[[str], Optional[Dict[str, Any]]],
) -> Optional[str]:
    """Validate deferred arguments against the target tool's normalized schema.

    Returns ``None`` when valid (or fail-open on missing schema / external ``$ref``),
    or a structured JSON error string when invalid.
    """
    try:
        schema = schema_lookup(tool_name)
        if not isinstance(schema, dict):
            return None

        fn = schema.get("function") if schema.get("type") == "function" else schema
        params = fn.get("parameters") if isinstance(fn, dict) else None
        if not isinstance(params, dict):
            return None

        normalized_params = normalize_json_schema(params)
        required = normalized_params.get("required")
        missing = (
            [r for r in required if isinstance(r, str) and r not in args]
            if isinstance(required, list)
            else []
        )
        if missing:
            return _json_error(
                f"tool_call to '{tool_name}' is missing required argument(s): {', '.join(missing)}. "
                "The tool was NOT invoked.",
                path="arguments",
                constraint="required",
                parameters=normalized_params,
                hint="Inspect parameters with tool_describe and retry tool_call with required fields.",
            )

        if _has_external_ref(normalized_params):
            return None

        try:
            from jsonschema.exceptions import best_match  # pyrefly: ignore[untyped-import]
            from jsonschema.validators import validator_for  # pyrefly: ignore[untyped-import]
        except ImportError:
            return None

        validator_cls = validator_for(normalized_params)
        validator_cls.check_schema(normalized_params)
        err = best_match(validator_cls(normalized_params).iter_errors(dict(args)))
        if err is None:
            return None

        path = _format_validation_path(err)
        constraint = str(getattr(err, "validator", None) or "schema")
        detail = re.sub(r"\s+", " ", str(err.message)).strip()
        if len(detail) > 600:
            detail = detail[:597] + "..."

        return _json_error(
            f"tool_call to '{tool_name}' failed validation at {path} ({constraint}): {detail}. "
            "The tool was NOT invoked.",
            path=path,
            constraint=constraint,
            parameters=normalized_params,
            hint="Retry tool_call with 'arguments' matching the parameters schema above.",
        )
    except Exception as exc:  # pragma: no cover - fail open on buggy schemas
        logger.debug("[ArgValidator] Validation skipped for '%s': %s", tool_name, exc)
        return None


__all__ = [
    "normalize_json_schema",
    "parse_bridge_calls",
    "validate_bridge_call_args",
]

