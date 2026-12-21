"""
ReAct Dev-Agent File, Search, Web & Clarify Operations (workspace_ops.py).

Implements the workspace file and discovery tools exposed through ``tools.registry.dev_tools``:
- ``read_file`` / ``write_file`` / ``edit_file`` (wired to ``WorkspaceFileGuard``, ``fuzzy_editor``,
  and ``WorkspaceCheckpointStore`` via ``run_guarded_write``)
- ``search_files`` / ``search_web`` / ``clarify``
"""

from __future__ import annotations

import fnmatch
import os
import re
from pathlib import Path
from typing import Any

from tools.registry.runtime_utils import (
    IGNORED_BINARY_EXTS,
    IGNORED_WORKSPACE_DIRS,
    resolve_workspace_root,
)


def _detect_project_root(start_dir: Path | None = None) -> Path:
    """Resolve active workspace/project root cleanly via shared runtime helper."""
    return resolve_workspace_root(start_dir)


def _resolve_path(
    rel_or_abs: str,
    workspace_root: Path | None = None,
    *,
    allow_fuzzy_locate: bool = True,
    allow_outside_workspace: bool = False,
) -> Path:
    """Safely resolve path strictly within workspace root unless explicitly approved."""
    root = workspace_root or _detect_project_root()
    root_resolved = root.resolve()
    p = Path(rel_or_abs)
    resolved = p.resolve() if p.is_absolute() else (root / p).resolve()
    if not allow_outside_workspace and not resolved.is_relative_to(root_resolved):
        raise ValueError(
            f"Path escapes workspace root ('{resolved}' is outside '{root_resolved}'). "
            "Ask the user for explicit permission via `clarify(...)` before accessing files outside the workspace."
        )
    if resolved.is_file():
        return resolved

    # Never hijack explicit write targets or nested subdirectory paths into unrelated files;
    # still allow root-level guesses like `_PROJECT_ROOT / "echo.py"` for read/locate recovery.
    if not allow_fuzzy_locate:
        return resolved
    is_root_level_guess = (not p.is_absolute() and len(p.parts) == 1) or (resolved.parent == root_resolved)
    if not is_root_level_guess:
        return resolved

    if root_resolved.is_dir() and p.name:
        filename = p.name
        try:
            from helpers.ai.locator import locate_file_hierarchy
            loc = locate_file_hierarchy(query=filename, workspace_root=str(root_resolved))
            if loc.get("found") and loc.get("matches"):
                found_path = Path(loc["matches"][0]["path"]).resolve()
                if found_path.is_file() and found_path.is_relative_to(root_resolved):
                    return found_path
        except Exception:
            pass

        try:
            norm_target = str(rel_or_abs).replace("\\", "/").lower().lstrip("./")
            first_fallback: Path | None = None
            for match in root_resolved.rglob(filename):
                if match.is_file() and not any(part in IGNORED_WORKSPACE_DIRS for part in match.parts):
                    resolved_match = match.resolve()
                    if not resolved_match.is_relative_to(root_resolved):
                        continue
                    norm_match = str(resolved_match).replace("\\", "/").lower()
                    if norm_match.endswith(norm_target):
                        return resolved_match
                    if first_fallback is None:
                        first_fallback = resolved_match
            if first_fallback is not None:
                return first_fallback
        except Exception:
            pass

    return resolved


def execute_read_file(
    path: str,
    start_line: int = 1,
    end_line: int | None = None,
    max_lines: int = 300,
    workspace_root: Path | None = None,
    task_id: str = "default",
    allow_outside_workspace: bool = False,
) -> dict[str, Any]:
    """Read line-numbered ranges from a file and record read state for stale-write protection."""
    try:
        target_path = _resolve_path(path, workspace_root, allow_outside_workspace=allow_outside_workspace)
    except ValueError as exc:
        return {
            "success": False,
            "needs_clarification": True,
            "error": str(exc),
            "output": f"[CLARIFICATION REQUIRED] {exc}",
        }
    if not target_path.is_file():
        return {
            "success": False,
            "error": f"File not found: '{path}' (resolved: '{target_path}')",
            "output": f"Error: File '{path}' does not exist.",
        }

    try:
        content = target_path.read_text(encoding="utf-8", errors="replace")
        all_lines = content.splitlines()
        total_lines = len(all_lines)

        s_idx = max(1, int(start_line)) - 1
        if end_line is not None:
            e_idx = min(total_lines, int(end_line))
        else:
            e_idx = min(total_lines, s_idx + max(1, int(max_lines)))

        selected = all_lines[s_idx:e_idx]
        formatted_lines = [f"{s_idx + i + 1:4d}: {line}" for i, line in enumerate(selected)]
        output_str = "\n".join(formatted_lines) if formatted_lines else "[File is empty]"

        try:
            from helpers.agent.tools.editing.concurrent_file_lock import get_file_guard
            get_file_guard().record_file_read(
                task_id,
                str(target_path),
                is_partial=(s_idx > 0 or e_idx < total_lines),
            )
        except Exception:
            pass

        return {
            "success": True,
            "path": str(target_path),
            "total_lines": total_lines,
            "start_line": s_idx + 1,
            "end_line": e_idx,
            "lines_returned": len(selected),
            "output": f"=== {target_path.name} (Lines {s_idx + 1}-{e_idx} of {total_lines}) ===\n{output_str}",
        }
    except Exception as exc:
        return {
            "success": False,
            "error": str(exc),
            "output": f"Error reading file '{path}': {exc}",
        }


def execute_write_file(
    path: str,
    content: str,
    append: bool = False,
    workspace_root: Path | None = None,
    task_id: str = "default",
    checkpoint_dir: Path | None = None,
    allow_outside_workspace: bool = False,
) -> dict[str, Any]:
    """Write full content to a file with shared path locking, stale guard, and checkpoint tracking."""
    from helpers.agent.tools.editing.concurrent_file_lock import run_guarded_write

    try:
        target_path = _resolve_path(
            path,
            workspace_root,
            allow_fuzzy_locate=False,
            allow_outside_workspace=allow_outside_workspace,
        )
    except ValueError as exc:
        return {
            "success": False,
            "needs_clarification": True,
            "error": str(exc),
            "output": f"[CLARIFICATION REQUIRED] {exc}",
        }
    cp_root = str(checkpoint_dir or workspace_root or _detect_project_root())

    def _writer() -> dict[str, Any]:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        mode = "a" if append else "w"
        with open(target_path, mode, encoding="utf-8", newline="") as f:
            f.write(content)
        action = "Appended to" if append else "Wrote"
        line_count = len(content.splitlines())
        bytes_written = len(content.encode("utf-8"))
        return {
            "success": True,
            "path": str(target_path),
            "lines": line_count,
            "bytes": bytes_written,
            "output": f"Success: {action} '{path}' ({line_count} lines, {bytes_written} bytes).",
        }

    try:
        return run_guarded_write(
            target_path,
            _writer,
            task_id=task_id,
            checkpoint_root=cp_root,
            reason="pre-write_file",
            check_stale=(not append and target_path.is_file()),
        )
    except Exception as exc:
        return {
            "success": False,
            "error": str(exc),
            "output": f"Error writing to '{path}': {exc}",
        }


def execute_edit_file(
    path: str,
    target: str,
    replacement: str,
    replace_all: bool = False,
    workspace_root: Path | None = None,
    task_id: str = "default",
    checkpoint_dir: Path | None = None,
    allow_outside_workspace: bool = False,
) -> dict[str, Any]:
    """Surgically replace matching text via 9-strategy fuzzy matching + shared guard/checkpoints."""
    from helpers.agent.tools.editing.concurrent_file_lock import run_guarded_write
    from helpers.agent.tools.editing.smart_replacer import format_no_match_hint, surgical_replace

    try:
        target_path = _resolve_path(path, workspace_root, allow_outside_workspace=allow_outside_workspace)
    except ValueError as exc:
        return {
            "success": False,
            "needs_clarification": True,
            "error": str(exc),
            "output": f"[CLARIFICATION REQUIRED] {exc}",
        }
    if not target_path.is_file():
        return {
            "success": False,
            "error": f"File '{path}' does not exist.",
            "output": f"Error: Cannot edit '{path}' because it was not found.",
        }

    cp_root = str(checkpoint_dir or workspace_root or _detect_project_root())

    def _editor() -> dict[str, Any]:
        original = target_path.read_bytes().decode("utf-8", errors="replace")
        new_content, replacements_made, strategy, match_err = surgical_replace(
            original,
            target,
            replacement,
            replace_all=bool(replace_all),
        )
        if match_err or replacements_made == 0:
            hint = format_no_match_hint(match_err, replacements_made, target, original)
            detail = (match_err or "Target text not found in file.") + hint
            return {
                "success": False,
                "_skip_checkpoint_write": True,
                "error": match_err or "Target text not found in file.",
                "output": f"Error in '{path}': {detail}",
            }

        target_path.write_bytes(new_content.encode("utf-8"))
        return {
            "success": True,
            "path": str(target_path),
            "replacements": replacements_made,
            "match_strategy": strategy,
            "output": f"Success: Replaced {replacements_made} occurrence(s) in '{path}' (strategy={strategy}).",
        }

    try:
        return run_guarded_write(
            target_path,
            _editor,
            task_id=task_id,
            checkpoint_root=cp_root,
            reason="pre-edit_file",
            check_stale=True,
        )
    except Exception as exc:
        return {
            "success": False,
            "error": str(exc),
            "output": f"Error editing '{path}': {exc}",
        }


def execute_search_web(query: str, max_results: int = 5) -> dict[str, Any]:
    """Perform live web search with DuckDuckGo and graceful error handling."""
    limit = max(1, min(int(max_results or 5), 10))
    cleaned_query = query.strip()

    results_list: list[dict[str, str]] = []
    error_msg: str | None = None

    try:
        from ddgs import DDGS
        with DDGS(timeout=10) as ddgs:
            raw_res = list(ddgs.text(cleaned_query, max_results=limit))
            for item in raw_res:
                results_list.append({
                    "title": item.get("title", ""),
                    "snippet": item.get("body", "") or item.get("snippet", ""),
                    "url": item.get("href", "") or item.get("url", ""),
                })
    except Exception as e1:
        error_msg = str(e1)
        try:
            from duckduckgo_search import DDGS as OldDDGS
            with OldDDGS(timeout=10) as ddgs_old:
                raw_res = list(ddgs_old.text(cleaned_query, max_results=limit))
                for item in raw_res:
                    results_list.append({
                        "title": item.get("title", ""),
                        "snippet": item.get("body", "") or item.get("snippet", ""),
                        "url": item.get("href", "") or item.get("url", ""),
                    })
        except Exception as e2:
            error_msg = f"{e1}; {e2}"

    if results_list:
        formatted = [
            f"[{i}] {r['title']}\n    URL: {r['url']}\n    Snippet: {r['snippet']}"
            for i, r in enumerate(results_list, 1)
        ]
        return {
            "success": True,
            "query": cleaned_query,
            "count": len(results_list),
            "results": results_list,
            "output": f"=== Web Search Results for '{cleaned_query}' ===\n" + "\n\n".join(formatted),
        }

    return {
        "success": False,
        "query": cleaned_query,
        "results": [],
        "error": error_msg or "No results returned or network timeout.",
        "output": f"[Web Search Notice] No results returned for '{cleaned_query}'. Notice: {error_msg or 'Empty response'}",
    }


def execute_search_files(
    pattern: str,
    path: str = ".",
    file_pattern: str = "*",
    max_results: int = 50,
    workspace_root: Path | None = None,
    allow_outside_workspace: bool = False,
) -> dict[str, Any]:
    """Recursively grep files for a regex or text substring."""
    try:
        root_dir = _resolve_path(path, workspace_root, allow_outside_workspace=allow_outside_workspace)
    except ValueError as exc:
        return {
            "success": False,
            "needs_clarification": True,
            "error": str(exc),
            "output": f"[CLARIFICATION REQUIRED] {exc}",
        }
    if not root_dir.exists():
        return {
            "success": False,
            "error": f"Search path '{path}' does not exist.",
            "output": f"Error: Search directory '{path}' not found.",
        }

    limit = max(1, int(max_results or 50))
    matches: list[dict[str, Any]] = []

    try:
        regex = re.compile(pattern, re.IGNORECASE)
    except re.error:
        regex = re.compile(re.escape(pattern), re.IGNORECASE)

    try:
        for dirpath, dirnames, filenames in os.walk(root_dir):
            dirnames[:] = [d for d in dirnames if d not in IGNORED_WORKSPACE_DIRS and not d.startswith(".")]

            for fname in filenames:
                ext = Path(fname).suffix.lower()
                if ext in IGNORED_BINARY_EXTS or fname.startswith("."):
                    continue
                if file_pattern and file_pattern != "*" and not fnmatch.fnmatch(fname, file_pattern):
                    continue

                full_path = Path(dirpath) / fname
                try:
                    rel = full_path.relative_to(workspace_root or Path.cwd())
                except ValueError:
                    rel = full_path

                if regex.search(fname):
                    matches.append({
                        "file": str(rel),
                        "line": 0,
                        "text": f"[Filename matches search pattern: '{fname}']",
                    })
                    if len(matches) >= limit:
                        break

                try:
                    text = full_path.read_text(encoding="utf-8", errors="ignore")
                    for line_num, line in enumerate(text.splitlines(), 1):
                        if regex.search(line):
                            matches.append({
                                "file": str(rel),
                                "line": line_num,
                                "text": line.strip()[:160],
                            })
                            if len(matches) >= limit:
                                break
                except Exception:
                    continue

                if len(matches) >= limit:
                    break
            if len(matches) >= limit:
                break

        if matches:
            formatted = [f"{m['file']}:{m['line']}: {m['text']}" for m in matches]
            return {
                "success": True,
                "pattern": pattern,
                "count": len(matches),
                "matches": matches,
                "output": f"=== Search Results for '{pattern}' ({len(matches)} matches) ===\n" + "\n".join(formatted),
            }

        return {
            "success": True,
            "pattern": pattern,
            "count": 0,
            "matches": [],
            "output": f"No matches found for '{pattern}' in '{path}'.",
        }
    except Exception as exc:
        return {
            "success": False,
            "error": str(exc),
            "output": f"Error searching files: {exc}",
        }


def execute_clarify(
    args: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Ask the operator a structured clarifying question backed by DoubtClarifier / UI / callback."""
    ctx = context or {}
    question = str(args.get("question") or "").strip()
    options = [str(o) for o in (args.get("options") or []) if str(o).strip()]
    target = str(args.get("target") or "").strip()
    confirmed_target = str(args.get("confirmed_target") or "").strip()
    entity_type = str(args.get("entity_type") or "GENERAL").upper().strip()

    if target and confirmed_target:
        try:
            from brain.cognitive.doubts import DoubtEngine

            eng = DoubtEngine.get_instance()
            eng.resolve_doubt(target, confirmed_target, entity_type=entity_type)
            return {
                "success": True,
                "resolved": True,
                "target": target,
                "confirmed_target": confirmed_target,
                "entity_type": entity_type,
                "output": f"Learned clarification: '{target}' -> '{confirmed_target}'.",
            }
        except Exception:
            pass

    if not question and not target:
        return {
            "success": False,
            "error": "'question' is required for clarify.",
            "output": "Error: 'question' parameter is required.",
        }

    if target and not question:
        try:
            from brain.cognitive.doubts import DoubtEngine, GroundingDecision

            eng = DoubtEngine.get_instance()
            res = eng.ground_target(target, entity_type=entity_type)
            if res.decision == GroundingDecision.DOUBT:
                prompt = eng.clarify_doubt(res)
            else:
                prompt = eng.clarify_any(
                    target,
                    entity_type=entity_type,
                    candidates=options,
                )
            question = prompt.spoken_text
            if not options:
                options = [
                    str(c[0] if isinstance(c, tuple) else c)
                    for c in (prompt.candidates or [])
                ]
        except Exception:
            question = f"Please confirm what you mean by '{target}'."

    ui = ctx.get("ui")
    if ui and hasattr(ui, "doubt_clarify"):
        try:
            ui.doubt_clarify(
                question=question,
                original_target=target or question,
                suggested_target=options[0] if options else "",
                candidates=options,
                entity_type=entity_type,
            )
        except Exception:
            pass

    formatted = question + (f"\nOptions: {', '.join(options)}" if options else "")
    return {
        "success": True,
        "requires_user_reply": True,
        "question": question,
        "options": options,
        "target": target or None,
        "output": formatted,
    }


__all__ = [
    "_detect_project_root",
    "_resolve_path",
    "execute_clarify",
    "execute_edit_file",
    "execute_read_file",
    "execute_search_files",
    "execute_search_web",
    "execute_write_file",
]

