"""
Ultra-Fast Native Filesystem Locator for AYU & Gemini Live.
Uses zero-overhead os.scandir traversal (<15ms) to locate files across
the active workspace and user directories without launching subprocesses.
"""

from __future__ import annotations

import fnmatch
import os
import re
from collections import deque
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Set

from helpers.ai.context import get_runtime_context

_DEFAULT_IGNORED_DIRS = {
    ".git",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "build",
    "dist",
    "$recycle.bin",
    "system volume information",
    "$windows.~bt",
}

_ROOT_HEAVY_DIRS = {
    "windows",
    "program files",
    "program files (x86)",
    "programdata",
    "system volume information",
    "$recycle.bin",
    "$windows.~bt",
    "winsxs",
    "recovery",
}


def scan_directory(
    root: Path,
    pattern: str,
    max_depth: int = 5,
    max_results: int = 25,
    include_venv: bool = False,
    only_dirs: bool = False,
    only_files: bool = False,
) -> Tuple[List[Dict[str, Any]], bool]:
    """
    Traverses a directory tree using Breadth-First Search (BFS) and os.scandir.
    Breadth-First ensures shallow, top-level directories and files are found first.
    Prioritizes exact name matches ahead of partial substring matches.
    Returns (results_list, was_truncated).
    """
    norm_pattern = pattern.strip().lower()

    # Strip natural language query fillers (e.g. 'the', 'folder', 'directory', 'dir', 'file')
    cleaned_query = re.sub(r"\b(the|folder|directory|dir|file|files)\b", "", norm_pattern, flags=re.IGNORECASE).strip()
    target_patterns = [norm_pattern]
    if cleaned_query and cleaned_query != norm_pattern:
        target_patterns.append(cleaned_query)

    is_glob = any(char in norm_pattern for char in ("*", "?", "[", "]"))

    # If the user specifically searches for something inside venv or git, don't ignore it
    skip_dirs = set(_DEFAULT_IGNORED_DIRS)
    if not include_venv and not any(".venv" in p or "venv" in p for p in target_patterns):
        skip_dirs.add(".venv")

    def _matches(name: str) -> bool:
        if is_glob:
            return fnmatch.fnmatch(name, norm_pattern) or (bool(cleaned_query) and fnmatch.fnmatch(name, cleaned_query))
        return any(p in name for p in target_patterns if p)

    exact_matches: List[Dict[str, Any]] = []
    partial_matches: List[Dict[str, Any]] = []
    queue = deque([(Path(root), 0)])
    truncated = False

    while queue:
        curr, depth = queue.popleft()
        if depth > max_depth:
            continue
        try:
            with os.scandir(curr) as it:
                for entry in it:
                    name_lower = entry.name.lower()

                    # Root-level heavy system directory pruning on drive roots (e.g. C:\ or Z:\)
                    if depth == 0 and name_lower in _ROOT_HEAVY_DIRS and not any(h in p for h in _ROOT_HEAVY_DIRS for p in target_patterns):
                        continue

                    try:
                        is_dir = entry.is_dir(follow_symlinks=False)
                        is_file = entry.is_file(follow_symlinks=False)
                    except OSError:
                        continue

                    # Standard noise pruning (skip noise dirs and hidden dot dirs)
                    if name_lower in skip_dirs or (is_dir and name_lower.startswith(".") and depth > 0 and name_lower not in target_patterns):
                        continue

                    # Filter based on requested type
                    if only_dirs and not is_dir:
                        pass
                    elif only_files and not is_file:
                        pass
                    elif _matches(name_lower):
                        p = Path(entry.path)
                        rel = str(p.relative_to(root)) if p.is_relative_to(root) else str(p)
                        size = 0
                        if is_file:
                            try:
                                size = entry.stat().st_size
                            except OSError:
                                pass
                        item = {
                            "name": entry.name,
                            "type": "directory" if is_dir else "file",
                            "path": str(p.resolve()),
                            "relative_path": rel,
                            "size_bytes": size,
                            "depth": depth,
                        }
                        if name_lower in target_patterns:
                            exact_matches.append(item)
                        else:
                            partial_matches.append(item)

                        if len(exact_matches) + len(partial_matches) >= max_results:
                            truncated = True
                            break

                    if is_dir and depth < max_depth:
                        queue.append((Path(entry.path), depth + 1))

            if truncated:
                break
        except (PermissionError, OSError):
            continue

    combined = (exact_matches + partial_matches)[:max_results]
    return combined, truncated


LAST_LOCATED_TARGET: str = ""

# Dynamic conversational stopwords across English and Hinglish (used ONLY for lexical candidate scoring)
_CONVERSATIONAL_STOPWORDS: Set[str] = {
    "check", "find", "search", "locate", "look", "for", "the", "a", "an", "this",
    "that", "in", "on", "at", "within", "from", "into", "to", "my", "me", "is",
    "are", "where", "what", "which", "can", "you", "please", "drive", "disk",
    "folder", "directory", "dir", "file", "files", "item", "all", "only", "single",
    "workspace", "path", "it", "there", "not", "no", "yes", "do", "does", "did",
    "dhundo", "dhoondho", "dekho", "dekh", "karo", "hai", "hain", "kahan", "kidhar",
    "kya", "mere", "meri", "mera", "pe", "par", "me", "mein", "se", "wo", "woh",
    "ye", "yeh", "wahan", "yahan", "wala", "wali", "wale",
}


def get_available_system_drives() -> List[str]:
    """Dynamically probes all mounted physical and logical drives on the host OS."""
    drives = []
    for d in range(65, 91):
        letter = chr(d)
        p = f"{letter}:\\"
        if os.path.exists(p):
            drives.append(p)
    return drives


def _dynamic_extract_drive_and_scope(
    text: str,
    workspace_root: Optional[str] = None,
    available_drives: Optional[List[str]] = None,
) -> Tuple[Optional[str], str]:
    """
    Dynamically identifies if any mounted OS drive or workspace root is referenced.
    Returns (detected_drive_root, cleaned_text_without_drive).
    """
    drives = available_drives or get_available_system_drives()
    ws_drive = Path(workspace_root).anchor if workspace_root and Path(workspace_root).anchor else "Z:\\"
    text_lower = text.lower()

    # 1. Dynamic drive check against active partitions
    for d in drives:
        letter = d[0].lower()
        patterns = [
            rf"\b{letter}:\\?",
            rf"\b(?:find\s+in\s+|in\s+|on\s+|pe\s+|par\s+)?{letter}(?:\s+drive|\s+disk)\b",
            rf"\b(?:find\s+in\s+|in\s+|on\s+|pe\s+|par\s+)?(?:drive|disk)\s+{letter}\b",
            rf"\b{letter}\s+(?:drive|disk|me|mein|pe|par)\b",
        ]
        for pat in patterns:
            if re.search(pat, text_lower):
                cleaned = re.sub(pat, "", text, flags=re.I).strip()
                return d, cleaned

    # 2. Dynamic contextual reference ('the drive', 'my drive', 'is drive me')
    if re.search(r"\b(?:the\s+drive|my\s+drive|this\s+drive|drive\s+par|drive\s+me)\b", text_lower):
        cleaned = re.sub(r"\b(?:the\s+drive|my\s+drive|this\s+drive|drive\s+par|drive\s+me)\b", "", text, flags=re.I).strip()
        return ws_drive, cleaned

    return None, text


def _dynamic_extract_candidates(text: str) -> List[Dict[str, Any]]:
    """
    Extracts potential entity candidates from natural language text using lexical features:
    - Quoted names ('a.bat', "ayu")
    - Dotfiles and files with extensions (.mcpbignore, a.bat, config.py)
    - Spaced acronyms ('a y u' -> 'ayu')
    - Non-stopword tokens
    """
    candidates = []
    clean_text = text.strip()

    # 1. Quoted targets (highest confidence)
    quoted = re.findall(r"['\"]([^'\"]+)['\"]", clean_text)
    for q in quoted:
        candidates.append({"candidate": q.strip(), "confidence": 0.95, "source": "QUOTED"})

    # 2. File with extensions / dotfiles
    file_matches = re.findall(r"\b([a-zA-Z0-9_\-\*]+\.[a-zA-Z0-9_\-]+)\b|\B(\.[a-zA-Z0-9_\-]+)\b", clean_text)
    for fm in file_matches:
        f_name = fm[0] or fm[1]
        if f_name:
            candidates.append({"candidate": f_name.strip(), "confidence": 0.90, "source": "FILE_EXT", "has_ext": True})

    # 3. Spaced single letters (e.g. 'a y u')
    spaced_match = re.search(r"\b([a-zA-Z]\s+[a-zA-Z](?:\s+[a-zA-Z])*)\b", clean_text)
    if spaced_match:
        collapsed = spaced_match.group(1).replace(" ", "")
        if len(collapsed) >= 2:
            candidates.append({"candidate": collapsed, "confidence": 0.85, "source": "SPACED_ACRONYM"})

    # 4. Tokenize remaining words, removing conversational stopwords
    tokens = re.findall(r"[a-zA-Z0-9_\-\.]+", clean_text)
    meaningful = [t.strip(".,?!") for t in tokens if t.strip(".,?!").lower() not in _CONVERSATIONAL_STOPWORDS and len(t.strip(".,?!")) >= 2]

    for m in meaningful:
        if not any(c["candidate"].lower() == m.lower() for c in candidates):
            candidates.append({"candidate": m, "confidence": 0.70, "source": "TOKEN"})

    return candidates


def _dynamic_ground_candidate_on_filesystem(
    candidate: str,
    search_root: Optional[str] = None,
    workspace_root: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """
    Tests candidate against the live filesystem (search root and workspace root)
    using fast shallow inspection (<5ms). Returns match metadata if physically verified on disk.
    """
    roots_to_check = []
    if search_root and os.path.isdir(search_root):
        roots_to_check.append(Path(search_root))
    if workspace_root and os.path.isdir(workspace_root) and Path(workspace_root) not in roots_to_check:
        roots_to_check.append(Path(workspace_root))

    c_lower = candidate.lower()

    for r in roots_to_check:
        try:
            with os.scandir(r) as it:
                for entry in it:
                    e_name = entry.name.lower()
                    if e_name == c_lower:
                        return {
                            "candidate": entry.name,
                            "type": "directory" if entry.is_dir() else "file",
                            "path": entry.path,
                            "confidence": 1.0,
                            "grounded": True,
                        }
                    # Depth 1 subfolder scan
                    if entry.is_dir() and not e_name.startswith((".", "$", "__")):
                        try:
                            with os.scandir(entry.path) as sub_it:
                                for sub_entry in sub_it:
                                    if sub_entry.name.lower() == c_lower:
                                        return {
                                            "candidate": sub_entry.name,
                                            "type": "directory" if sub_entry.is_dir() else "file",
                                            "path": sub_entry.path,
                                            "confidence": 0.95,
                                            "grounded": True,
                                        }
                        except OSError:
                            pass
        except OSError:
            pass

    return None


def parse_locator_query(
    query: str,
    workspace_root: Optional[str] = None,
    search_root: Optional[str] = None,
    context: Optional[Dict[str, Any]] = None,
    last_target: Optional[str] = None,
) -> Dict[str, Any]:
    """
    100% Dynamic File Locator Query Parser:
    - Tier 1: Dynamic Drive & Live Partition Scope Detection (<1ms)
    - Tier 2: Lexical Candidate Extraction & Filesystem Grounding (<5ms)
    - Tier 3: Contextual Memory Inheritance (for anaphora like 'that file', 'woh file')
    - Tier 4: Fallback Deterministic Regex Cleaner (Fail-safe last resort only)
    """
    raw_query = (query or "").strip()
    ctx = context or {}

    # 1. Dynamic Drive & Scope Detection
    detected_drive, text_without_drive = _dynamic_extract_drive_and_scope(raw_query, workspace_root=workspace_root)
    active_root = search_root or detected_drive

    # 2. Type intent detection (Dynamic lexical check)
    q_words = set(re.findall(r"\b\w+\b", raw_query.lower()))
    is_folder_intent = bool(q_words & {"folder", "directory", "dir", "folders", "directories"})
    is_file_intent = bool(q_words & {"file", "files", "script", "scripts", "document", "documents"})

    # 3. Dynamic Candidate Extraction & Filesystem Grounding
    candidates = _dynamic_extract_candidates(text_without_drive)
    target = None
    target_type = None
    grounded_info = None

    for cand in candidates:
        grounded = _dynamic_ground_candidate_on_filesystem(cand["candidate"], search_root=active_root, workspace_root=workspace_root)
        if grounded:
            target = grounded["candidate"]
            target_type = grounded["type"]
            grounded_info = grounded
            break

    # If not on top-level disk, choose best candidate (e.g. has file ext)
    if not target and candidates:
        best_cand = max(candidates, key=lambda c: c["confidence"])
        target = best_cand["candidate"]
        if best_cand.get("has_ext"):
            target_type = "file"

    # 4. Contextual Memory Inheritance (Anaphora resolution)
    fallback_target = last_target or ctx.get("last_target") or ctx.get("last_located_target") or LAST_LOCATED_TARGET
    is_anaphoric = bool(re.search(r"\b(?:that|the|this|wo|woh|ye)\s+(?:file|folder|dir|item|one)\b", raw_query, re.I))
    if not target or is_anaphoric or target.lower() in ("file", "folder", "item", "that", "woh", "ye"):
        if fallback_target:
            target = fallback_target

    # 5. Deterministic Regex Fallback (Tier 5 - Last Resort)
    method = "DYNAMIC_GROUNDING" if grounded_info else ("DYNAMIC_LEXICAL" if candidates and target else ("CONTEXT_INHERITED" if target == fallback_target else "REGEX_FALLBACK"))
    if not target:
        q_clean = re.sub(r"\b(?:find|finding|search|searching|locate|scan|check|get|where|in|on|at|for|the|drive|folder|file|is|kahan|dhundo)\b", "", raw_query, flags=re.I).strip(".,?! ")
        target = q_clean if q_clean else raw_query
        method = "REGEX_FALLBACK"

    # Type filters
    has_file_ext = bool(re.search(r"\.[a-zA-Z0-9]{1,5}$", target))
    only_dirs = (is_folder_intent or target_type == "directory") and not has_file_ext and not is_file_intent
    only_files = (is_file_intent or target_type == "file") and not is_folder_intent

    return {
        "target": target,
        "search_root": active_root,
        "only_dirs": only_dirs,
        "only_files": only_files,
        "is_folder_query": is_folder_intent,
        "is_file_query": is_file_intent,
        "grounded": bool(grounded_info),
        "grounded_info": grounded_info,
        "method": method,
    }


def locate_file_hierarchy(
    query: str,
    workspace_root: Optional[str] = None,
    search_user_folders: bool = True,
    search_root: Optional[str] = None,
    search_drive_fallback: bool = True,
    max_results: int = 10,
) -> Dict[str, Any]:
    r"""
    Hierarchical ultra-fast native file and directory locator:
    Stage 0: Explicit Search Root or Detected Drive (<25ms)
    Stage 1: Active Workspace (<15ms)
    Stage 2: User Folders (Desktop, Downloads, Documents) (<30ms)
    Stage 3: Drive Root Fallback (e.g. Z:\ or C:\) (<50ms)
    """
    global LAST_LOCATED_TARGET

    rt = get_runtime_context(Path(workspace_root) if workspace_root else None)
    ws_path = Path(rt["workspace_root"])

    # Parse and normalize query
    parsed = parse_locator_query(query, workspace_root=str(ws_path), search_root=search_root)
    norm_query = parsed["target"]
    active_search_root = parsed["search_root"]
    only_dirs = parsed["only_dirs"]
    only_files = parsed["only_files"]

    if norm_query:
        LAST_LOCATED_TARGET = norm_query
    elif LAST_LOCATED_TARGET:
        norm_query = LAST_LOCATED_TARGET
    else:
        norm_query = query.strip()

    # Stage 0: Explicit Search Root or Drive
    if active_search_root:
        root_path = Path(active_search_root)
        if root_path.is_dir():
            root_matches, is_trunc = scan_directory(
                root=root_path,
                pattern=norm_query,
                max_depth=5,
                max_results=max_results,
                only_dirs=only_dirs,
                only_files=only_files,
            )
            # Fallback: if user asked for a folder but it's actually a file (or vice versa), check other type
            if not root_matches and only_dirs:
                root_matches, is_trunc = scan_directory(
                    root=root_path,
                    pattern=norm_query,
                    max_depth=5,
                    max_results=max_results,
                    only_dirs=False,
                    only_files=True,
                )
            elif not root_matches and only_files:
                root_matches, is_trunc = scan_directory(
                    root=root_path,
                    pattern=norm_query,
                    max_depth=5,
                    max_results=max_results,
                    only_dirs=True,
                    only_files=False,
                )

            if root_matches:
                summary_paths = [m["path"] for m in root_matches]
                out_msg = f"Found {len(root_matches)} matching item(s) in '{root_path}': " + ", ".join(summary_paths)
                if is_trunc:
                    out_msg += f"\n[NOTE: Maximum limit of {max_results} results reached; more matching items may exist on this drive. Do not claim this list is exhaustive.]"
                return {
                    "success": True,
                    "found": True,
                    "stage": "search_root",
                    "root": str(root_path),
                    "count": len(root_matches),
                    "matches": root_matches,
                    "truncated": is_trunc,
                    "output": out_msg,
                }

    # Stage 1: Active Workspace
    ws_matches, ws_trunc = scan_directory(
        root=ws_path,
        pattern=norm_query,
        max_depth=7,
        max_results=max_results,
        only_dirs=only_dirs,
        only_files=only_files,
    )

    if ws_matches:
        summary_paths = [m["relative_path"] for m in ws_matches]
        out_msg = f"Found {len(ws_matches)} matching file(s) in workspace: " + ", ".join(summary_paths)
        if ws_trunc:
            out_msg += f"\n[NOTE: Maximum limit of {max_results} results reached in workspace.]"
        return {
            "success": True,
            "found": True,
            "stage": "workspace",
            "count": len(ws_matches),
            "matches": ws_matches,
            "truncated": ws_trunc,
            "output": out_msg,
        }

    # Stage 2: User Directories (Desktop, Downloads, Documents)
    user_matches: List[Dict[str, Any]] = []
    user_trunc = False
    if search_user_folders:
        for folder_key in ("desktop", "downloads", "documents"):
            folder_str = rt.get(folder_key)
            if folder_str and Path(folder_str).is_dir():
                found, f_trunc = scan_directory(
                    root=Path(folder_str),
                    pattern=norm_query,
                    max_depth=3,
                    max_results=max_results - len(user_matches),
                    only_dirs=only_dirs,
                    only_files=only_files,
                )
                user_matches.extend(found)
                if f_trunc or len(user_matches) >= max_results:
                    user_trunc = True
                    break

    if user_matches:
        summary_paths = [m["path"] for m in user_matches]
        out_msg = f"Found {len(user_matches)} matching file(s) in user folders: " + ", ".join(summary_paths)
        if user_trunc:
            out_msg += f"\n[NOTE: Maximum limit of {max_results} results reached in user folders.]"
        return {
            "success": True,
            "found": True,
            "stage": "user_directories",
            "count": len(user_matches),
            "matches": user_matches,
            "truncated": user_trunc,
            "output": out_msg,
        }

    # Stage 3: Drive Root Fallback (e.g. Z:\)
    if search_drive_fallback and ws_path.anchor:
        drive_root = Path(ws_path.anchor)
        if drive_root.is_dir() and drive_root != ws_path:
            drive_matches, dr_trunc = scan_directory(
                root=drive_root,
                pattern=norm_query,
                max_depth=4,
                max_results=max_results,
                only_dirs=only_dirs,
                only_files=only_files,
            )
            if drive_matches:
                summary_paths = [m["path"] for m in drive_matches]
                out_msg = f"Found {len(drive_matches)} matching item(s) on drive '{drive_root}': " + ", ".join(summary_paths)
                if dr_trunc:
                    out_msg += f"\n[NOTE: Maximum limit of {max_results} results reached on drive; more items may exist.]"
                return {
                    "success": True,
                    "found": True,
                    "stage": "drive_root",
                    "root": str(drive_root),
                    "count": len(drive_matches),
                    "matches": drive_matches,
                    "truncated": dr_trunc,
                    "output": out_msg,
                }

    return {
        "success": True,
        "found": False,
        "count": 0,
        "matches": [],
        "output": f"No files matching '{query}' found in workspace '{ws_path.name}', drive, or user folders.",
    }


__all__ = [
    "scan_directory",
    "locate_file_hierarchy",
    "parse_locator_query",
    "LAST_LOCATED_TARGET",
]
