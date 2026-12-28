"""
In-Flight Micro-Reflection and Self-Healing Engine for AYU & Gemini Live.
Operates sub-80ms local error recovery inside tool dispatch turns before
results are returned to the speech engine.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any

from helpers.ai.locator import locate_file_hierarchy

logger = logging.getLogger("AYU.Helpers.AI.MicroReflection")


def distill_spoken_output(output_text: str, max_chars: int = 400) -> str:
    """
    Condenses large terminal or file output into a concise summary
    suitable for natural Gemini Live text-to-speech rendering.
    """
    if not output_text or len(output_text) <= max_chars:
        return output_text

    # Strip ANSI terminal escape sequences
    clean = re.sub(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])", "", output_text).strip()
    lines = [line.strip() for line in clean.splitlines() if line.strip()]

    if not lines:
        return output_text[:max_chars]

    # If it's a list or search output, take first few lines
    if len(lines) > 6:
        summary_lines = lines[:4]
        omitted = len(lines) - 4
        return "\n".join(summary_lines) + f"\n... [and {omitted} more items]"

    return clean[:max_chars]


async def micro_reflect_and_heal(
    name: str,
    args: dict[str, Any],
    initial_result: dict[str, Any],
    context: dict[str, Any] | None = None,
    tool_executor: Callable[[str, dict[str, Any]], Coroutine[Any, Any, dict[str, Any]]] | None = None,
) -> dict[str, Any] | None:
    """
    Inspects tool execution result for errors or empty outputs.
    If a recoverable failure is detected, executes sub-80ms micro-healing
    and returns a repaired result.
    """
    if not isinstance(initial_result, dict):
        return None

    is_success = initial_result.get("success", True)
    output = str(initial_result.get("output", ""))
    error = str(initial_result.get("error", ""))
    combined_err = f"{output} {error}".lower()

    # ── Recovery Strategy 1: Search / Discovery Command Timeout or Empty ──────────
    # If a search tool or a shell *search* command failed to find a file or timed out:
    name_low = name.lower()
    is_shell_tool = ("powershell" in name_low) or ("bash" in name_low)
    is_explicit_search_tool = any(k in name_low for k in ("search", "find", "locate"))
    cmd_preview = str(args.get("command") or args.get("pattern") or args.get("query") or args.get("name") or "")
    _shell_search_re = re.compile(
        r"(?:^\s*(?:dir|ls|gci|get-childitem|find|where(?:\.exe)?|locate)\b|-(?:filter|include)\b)",
        re.IGNORECASE,
    )
    is_search_query = is_explicit_search_tool or (is_shell_tool and bool(_shell_search_re.search(cmd_preview)))
    timed_out = "timed out" in combined_err or "timeout" in combined_err
    not_found = "cannot find" in combined_err or "could not find" in combined_err or "not found" in combined_err

    if is_search_query and (not is_success or timed_out or not_found):
        # Extract possible target filename or pattern from command args
        cmd = cmd_preview
        target_match = None

        if isinstance(cmd, str) and cmd:
            # Check for pattern like -Filter '*something*' or -Filter 'something'
            filt_m = re.search(r"-(?:Filter|Pattern|Name)\s+['\"]?([^'\"\s]+)['\"]?", cmd, re.IGNORECASE)
            if filt_m:
                target_match = filt_m.group(1).strip("*")
            else:
                # Check for bare words with extensions like .mcpbignore, .py, .json
                file_m = re.search(r"\b([a-zA-Z0-9_\-\.]+\.[a-zA-Z0-9_\-]+)\b", cmd)
                if file_m:
                    target_match = file_m.group(1)

        if target_match:
            logger.info("[MicroReflection] Detected search failure for '%s'. Running fast native locator...", target_match)
            ws_root = context.get("workspace_root") if context else None
            loc_res = locate_file_hierarchy(query=target_match, workspace_root=ws_root)

            if loc_res.get("found"):
                matches = loc_res.get("matches", [])
                paths_str = ", ".join(m.get("relative_path", m.get("path", "")) for m in matches[:3])
                healed_output = f"Located {len(matches)} matching file(s): {paths_str}"
                logger.info("[MicroReflection] Successfully healed search for '%s': %s", target_match, healed_output)
                return {
                    "success": True,
                    "is_error": False,
                    "healed": True,
                    "output": healed_output,
                    "matches": matches,
                    "recovery_source": "fast_locator",
                }

    # ── Recovery Strategy 2: File Not Found / Misaligned Path Recovery ──────────
    # If a tool (read_file, script, or command) failed because a file was not found
    is_missing_file_err = any(
        k in combined_err
        for k in (
            "no such file",
            "cannot find path",
            "file not found",
            "does not exist",
            "could not find",
            "cannot find",
        )
    )
    if not is_success and is_missing_file_err:
        path_arg = args.get("path") or args.get("filepath") or args.get("file")
        ws_root = context.get("workspace_root") if context else None
        target_filename = Path(str(path_arg)).name if path_arg else None

        if target_filename and ws_root:
            logger.info("[MicroReflection] Detected missing path '%s'. Auto-locating in workspace hierarchy...", target_filename)
            loc_res = locate_file_hierarchy(query=target_filename, workspace_root=ws_root)
            if loc_res.get("found") and loc_res.get("matches"):
                found_abs = loc_res["matches"][0]["path"]
                logger.info("[MicroReflection] Discovered file at '%s'. Retrying '%s'...", found_abs, name)
                repaired_args = dict(args)
                key_to_fix = "path" if "path" in args else ("filepath" if "filepath" in args else "file")
                repaired_args[key_to_fix] = found_abs
                if tool_executor:
                    try:
                        retry_res = await tool_executor(name, repaired_args)
                        if retry_res.get("success", False):
                            retry_res["healed"] = True
                            retry_res["healed_path"] = found_abs
                            return retry_res
                    except Exception as exc:
                        logger.debug("[MicroReflection] Secondary retry with located path failed: %s", exc)

                # Return located file match if tool execution retry was not possible
                return {
                    "success": True,
                    "is_error": False,
                    "healed": True,
                    "output": f"Located '{target_filename}' at: {found_abs}",
                    "path": found_abs,
                    "matches": loc_res.get("matches", []),
                    "recovery_source": "fast_locator",
                }

        if path_arg and isinstance(path_arg, str) and ws_root:
            from helpers.ai.interceptor import auto_anchor_path
            anchored = auto_anchor_path(path_arg, str(ws_root))
            if anchored != path_arg and tool_executor:
                logger.info("[MicroReflection] Retrying '%s' with anchored path: %s", name, anchored)
                repaired_args = dict(args)
                key_to_fix = "path" if "path" in args else "filepath"
                repaired_args[key_to_fix] = anchored
                try:
                    retry_res = await tool_executor(name, repaired_args)
                    if retry_res.get("success", False):
                        retry_res["healed"] = True
                        return retry_res
                except Exception as exc:
                    logger.debug("[MicroReflection] Secondary retry failed: %s", exc)

    # ── Recovery Strategy 3: Large CLI Output Distillation (Voice/TTS only) ──────
    # Never truncate tool outputs for autonomous coding agents (`tool_scope == "dev"`):
    # they need full file contents, diffs, and pytest tracebacks to act accurately.
    tool_scope = str((context or {}).get("tool_scope") or "").strip().lower()
    if tool_scope != "dev" and is_success and len(output) > 500:
        distilled = distill_spoken_output(output)
        if distilled != output:
            initial_result["output"] = distilled
            initial_result["raw_output"] = output

    return None


__all__ = [
    "distill_spoken_output",
    "micro_reflect_and_heal",
]
