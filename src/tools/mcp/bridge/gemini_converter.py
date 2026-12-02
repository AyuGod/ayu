"""
Converts Model Context Protocol (MCP) tool schemas into Gemini, OpenAI, and Anthropic
function/tool declarations compatible with Google GenAI / Gemini Live full-duplex session config,
OpenAI function calling, Anthropic tool use, and open-weights LLMs.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple


_TYPE_MAP = {
    "string": "STRING",
    "number": "NUMBER",
    "integer": "INTEGER",
    "boolean": "BOOLEAN",
    "array": "ARRAY",
    "object": "OBJECT",
}


def sanitize_identifier(name: str) -> str:
    """Ensures tool and parameter names comply with Gemini/LLM naming syntax [a-zA-Z_][a-zA-Z0-9_]*."""
    sanitized = re.sub(r"[^a-zA-Z0-9_]", "_", name)
    if sanitized and sanitized[0].isdigit():
        sanitized = "_" + sanitized
    return sanitized or "tool_fn"


def convert_mcp_schema_to_gemini(schema: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Recursively converts a standard JSON Schema (MCP inputSchema) to a Gemini-compliant parameter declaration."""
    if not schema or not isinstance(schema, dict):
        return {
            "type": "OBJECT",
            "properties": {},
        }

    # Handle anyOf / oneOf (common in Pydantic / FastMCP schemas for Optional[...] fields)
    if "anyOf" in schema or "oneOf" in schema:
        variants = schema.get("anyOf") or schema.get("oneOf") or []
        non_null = [v for v in variants if isinstance(v, dict) and v.get("type") != "null"]
        if non_null:
            chosen = dict(non_null[0])
            for key in ("description", "title", "default"):
                if key in schema and key not in chosen:
                    chosen[key] = schema[key]
            return convert_mcp_schema_to_gemini(chosen)
        elif variants and isinstance(variants[0], dict):
            return convert_mcp_schema_to_gemini(variants[0])

    # Handle allOf
    if "allOf" in schema:
        merged: Dict[str, Any] = {"type": "object", "properties": {}, "required": []}
        for item in schema.get("allOf", []):
            if isinstance(item, dict):
                merged["properties"].update(item.get("properties", {}))
                merged["required"].extend(item.get("required", []))
                if "type" in item:
                    merged["type"] = item["type"]
        for key in ("description", "title", "default"):
            if key in schema:
                merged[key] = schema[key]
        return convert_mcp_schema_to_gemini(merged)

    raw_type = schema.get("type")
    if raw_type is None:
        if "properties" in schema:
            raw_type = "object"
        elif "items" in schema:
            raw_type = "array"
        elif "enum" in schema:
            raw_type = "string"
        else:
            raw_type = "string"

    if isinstance(raw_type, list):
        # Pick first non-null type if union
        types = [t for t in raw_type if t != "null"]
        raw_type = types[0] if types else "string"

    gemini_type = _TYPE_MAP.get(str(raw_type).lower(), "OBJECT")
    out: Dict[str, Any] = {"type": gemini_type}

    if "description" in schema:
        out["description"] = str(schema["description"]).strip()

    # Enums
    if "enum" in schema and isinstance(schema["enum"], list):
        out["enum"] = [str(e) for e in schema["enum"]]

    # Objects / Properties
    if gemini_type == "OBJECT":
        props = schema.get("properties", {})
        gemini_props = {}
        for prop_name, prop_schema in props.items():
            clean_name = sanitize_identifier(prop_name)
            gemini_props[clean_name] = convert_mcp_schema_to_gemini(prop_schema)
        out["properties"] = gemini_props

        req = schema.get("required")
        if req and isinstance(req, list):
            out["required"] = [sanitize_identifier(r) for r in req if sanitize_identifier(r) in gemini_props]

    # Arrays
    elif gemini_type == "ARRAY":
        items_schema = schema.get("items")
        if items_schema and isinstance(items_schema, dict):
            out["items"] = convert_mcp_schema_to_gemini(items_schema)
        else:
            out["items"] = {"type": "STRING"}

    return out


def mcp_tool_to_gemini_declaration(
    mcp_tool: Dict[str, Any],
    prefix: str = "",
    use_prefixed_name: bool = False,
) -> Dict[str, Any]:
    """
    Transforms an individual MCP tool object into a Gemini Function Declaration.
    
    Args:
        mcp_tool: Dict containing 'name', 'description', and 'inputSchema'.
        prefix: Optional prefix string (e.g. 'github__' or 'windows_mcp__').
        use_prefixed_name: Whether to prepend prefix to the function name.
    """
    raw_name = mcp_tool.get("name", "unnamed_tool")
    fn_name = f"{prefix}{raw_name}" if use_prefixed_name and prefix else raw_name
    fn_name = sanitize_identifier(fn_name)

    raw_desc = mcp_tool.get("description", "").strip()
    if not raw_desc:
        raw_desc = f"Executes {raw_name} on MCP server."

    input_schema = mcp_tool.get("inputSchema") or mcp_tool.get("input_schema") or {}
    parameters = convert_mcp_schema_to_gemini(input_schema)

    return {
        "name": fn_name,
        "description": raw_desc,
        "parameters": parameters,
        "behavior": "NON_BLOCKING",
    }


def mcp_tool_to_openai_declaration(
    mcp_tool: Dict[str, Any],
    prefix: str = "",
    use_prefixed_name: bool = True,
) -> Dict[str, Any]:
    """Transforms an MCP tool into OpenAI function calling format."""
    raw_name = mcp_tool.get("name", "unnamed_tool")
    fn_name = f"{prefix}{raw_name}" if use_prefixed_name and prefix else raw_name
    fn_name = sanitize_identifier(fn_name)
    input_schema = mcp_tool.get("inputSchema") or mcp_tool.get("input_schema") or {"type": "object", "properties": {}}

    return {
        "type": "function",
        "function": {
            "name": fn_name,
            "description": mcp_tool.get("description", f"Executes {raw_name}"),
            "parameters": input_schema,
        },
    }


def mcp_tool_to_anthropic_declaration(
    mcp_tool: Dict[str, Any],
    prefix: str = "",
    use_prefixed_name: bool = True,
) -> Dict[str, Any]:
    """Transforms an MCP tool into Anthropic tool use format."""
    raw_name = mcp_tool.get("name", "unnamed_tool")
    fn_name = f"{prefix}{raw_name}" if use_prefixed_name and prefix else raw_name
    fn_name = sanitize_identifier(fn_name)
    input_schema = mcp_tool.get("inputSchema") or mcp_tool.get("input_schema") or {"type": "object", "properties": {}}

    return {
        "name": fn_name,
        "description": mcp_tool.get("description", f"Executes {raw_name}"),
        "input_schema": input_schema,
    }


def build_tool_manifest_line(declaration: Dict[str, Any]) -> str:
    """Renders a single line summary for prompt injection."""
    name = declaration.get("name", "")
    desc = declaration.get("description", "").strip().split("\n")[0]
    props = declaration.get("parameters", {}).get("properties", {})
    params = list(props.keys()) if isinstance(props, dict) else []
    sig = f"{name}({', '.join(params)})"
    return f"- `{sig}`: {desc}"


__all__ = [
    "sanitize_identifier",
    "convert_mcp_schema_to_gemini",
    "mcp_tool_to_gemini_declaration",
    "mcp_tool_to_openai_declaration",
    "mcp_tool_to_anthropic_declaration",
    "build_tool_manifest_line",
]
