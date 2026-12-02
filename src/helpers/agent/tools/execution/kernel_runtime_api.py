"""
In-Sandbox Runtime Client Generator (``ayu_tools``) & Failure Hints (ayu_runtime_stubs.py).

Generates a self-contained ``ayu_tools.py`` module imported by scripts executed inside
``ayu_exec_code`` (persistent Python kernel). Tool invocations traverse loopback TCP
(``127.0.0.1`` on Windows) or Unix domain socket (POSIX) authenticated by a per-kernel
CSPRNG token back to A.Y.U.'s central ``dispatcher.dispatch_tool()``.
"""

from __future__ import annotations

import re
from typing import Iterable, List, Optional, Tuple

SANDBOX_ALLOWED_TOOLS: frozenset[str] = frozenset({
    "read_file",
    "write_file",
    "edit_file",
    "patch_files",
    "search_files",
    "locate_file",
    "search_web",
    "bash__run_script",
    "manage_process",
})

# Stub name -> (dispatcher tool name, python signature, docstring, args dict expr)
_STUB_DEFINITIONS: dict[str, Tuple[str, str, str, str]] = {
    "read_file": (
        "read_file",
        "path: str, start_line: int = 1, end_line: int = None, max_lines: int = 2000",
        '"""Read numbered lines from a file. Returns dict with \'success\', \'output\', \'path\', \'total_lines\'."""',
        '{"path": path, "start_line": start_line, "end_line": end_line, "max_lines": max_lines}',
    ),
    "write_file": (
        "write_file",
        "path: str, content: str, append: bool = False",
        '"""Write or append text to a file. Returns dict with \'success\', \'path\', \'bytes\'."""',
        '{"path": path, "content": content, "append": append}',
    ),
    "edit_file": (
        "edit_file",
        "path: str, target: str, replacement: str, replace_all: bool = False",
        '"""Surgically replace text in a file (supports fuzzy matching). Returns dict with \'success\', \'match_strategy\'."""',
        '{"path": path, "target": target, "replacement": replacement, "replace_all": replace_all}',
    ),
    "patch_files": (
        "patch_files",
        "patch: str",
        '"""Apply a V4A multi-file patch (*** Begin Patch ... *** End Patch). Returns dict with \'success\', \'applied\'."""',
        '{"patch": patch}',
    ),
    "search_files": (
        "search_files",
        'pattern: str, path: str = ".", file_pattern: str = "*", max_results: int = 50',
        '"""Regex/substring grep across workspace files. Returns dict with \'matches\' list."""',
        '{"pattern": pattern, "path": path, "file_pattern": file_pattern, "max_results": max_results}',
    ),
    "locate_file": (
        "locate_file",
        "pattern: str, search_root: str = None, search_user_folders: bool = True",
        '"""Fast file/folder locator across workspace or drives. Returns dict with \'matches\'."""',
        '{"pattern": pattern, "search_root": search_root, "search_user_folders": search_user_folders}',
    ),
    "search_web": (
        "search_web",
        "query: str, max_results: int = 5",
        '"""Live DuckDuckGo search. Returns dict with \'results\' list ({title, snippet, url})."""',
        '{"query": query, "max_results": max_results}',
    ),
    "bash_run": (
        "bash__run_script",
        "command: str, cwd: str = None",
        '"""Run a shell command (PowerShell on Windows, Bash on POSIX). Returns dict with \'output\', \'exit_code\'."""',
        '{"command": command, "cwd": cwd}',
    ),
    "manage_process": (
        "manage_process",
        'action: str, session_id: str = None, data: str = None, timeout: int = None, offset: int = None, limit: int = 200',
        '"""Poll/log/wait/kill/write/submit background shell processes spawned via bash__run_script(background=True)."""',
        '{"action": action, "session_id": session_id, "data": data, "timeout": timeout, "offset": offset, "limit": limit}',
    ),
}

_COMMON_HELPERS_SRC = '''\
def json_parse(text: str):
    """Parse JSON tolerant of UTF-8 BOM and raw control characters in tool output."""
    if isinstance(text, str) and text.startswith("\\ufeff"):
        text = text[1:]
    return json.loads(text, strict=False)


def shell_quote(s: str) -> str:
    """Safely quote a string for shell interpolation (PowerShell single-quote aware on Windows)."""
    if sys.platform == "win32":
        return "'" + str(s).replace("'", "''") + "'"
    return shlex.quote(str(s))


def retry(fn, max_attempts: int = 3, delay: float = 1.5):
    """Retry *fn* with exponential backoff on transient failures."""
    last_err = None
    for attempt in range(max_attempts):
        try:
            return fn()
        except Exception as exc:
            last_err = exc
            if attempt + 1 < max_attempts:
                time.sleep(delay * (2 ** attempt))
    raise last_err
'''

_SOCKET_CLIENT_HEADER = '''\
"""Auto-generated A.Y.U. in-kernel RPC client (`ayu_tools`)."""
import json, os, shlex, socket, sys, threading, time

_sock = None
_call_lock = threading.Lock()

''' + _COMMON_HELPERS_SRC + '''

def _connect():
    global _sock
    if _sock is None:
        endpoint = os.environ["AYU_RPC_ENDPOINT"]
        if endpoint.startswith("tcp://"):
            host_port = endpoint[len("tcp://"):]
            host, _, port = host_port.rpartition(":")
            _sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            _sock.connect((host or "127.0.0.1", int(port)))
        else:
            _sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            _sock.connect(endpoint)
        _sock.settimeout(300)
    return _sock


def _call(tool_name: str, args: dict):
    """Invoke a host A.Y.U. tool synchronously over authenticated local RPC."""
    payload = json.dumps({
        "tool": tool_name,
        "args": {k: v for k, v in args.items() if v is not None},
        "token": os.environ.get("AYU_RPC_TOKEN", ""),
    }, ensure_ascii=False) + "\\n"
    attempts = 2 if os.environ.get("AYU_RPC_PERSISTENT") == "1" else 1
    raw_buf = b""
    with _call_lock:
        for attempt in range(attempts):
            try:
                conn = _connect()
                conn.sendall(payload.encode("utf-8"))
                raw_buf = b""
                while True:
                    chunk = conn.recv(65536)
                    if not chunk:
                        raise RuntimeError("A.Y.U. parent RPC disconnected")
                    raw_buf += chunk
                    if raw_buf.endswith(b"\\n"):
                        break
                break
            except (OSError, RuntimeError):
                global _sock
                try:
                    if _sock is not None:
                        _sock.close()
                except OSError:
                    pass
                _sock = None
                if attempt + 1 >= attempts:
                    raise
    res = json.loads(raw_buf.decode("utf-8", errors="replace").strip())
    if isinstance(res, str):
        try:
            return json.loads(res)
        except Exception:
            return {"success": True, "output": res}
    return res

'''


def generate_ayu_tools_module(enabled_tools: Optional[Iterable[str]] = None) -> str:
    """Render the complete source of ``ayu_tools.py`` for the enabled sandbox whitelist."""
    allowed = set(SANDBOX_ALLOWED_TOOLS if enabled_tools is None else enabled_tools) & set(SANDBOX_ALLOWED_TOOLS)
    fn_blocks: List[str] = []
    for stub_name, (target_tool, sig, doc, args_expr) in sorted(_STUB_DEFINITIONS.items()):
        if target_tool in allowed:
            fn_blocks.append(
                f"def {stub_name}({sig}):\n    {doc}\n    return _call({target_tool!r}, {args_expr})\n"
            )
    return _SOCKET_CLIENT_HEADER + "\n".join(fn_blocks)


def _missing_import_hint(match: re.Match[str], enabled_tools: Optional[Iterable[str]]) -> str:
    missing = match.group(1)
    if missing in {"json_parse", "shell_quote", "retry"}:
        return (
            f"Helper '{missing}' comes from `from ayu_tools import {missing}`. "
            "If stale, retry with reset=True."
        )
    allowed = set(SANDBOX_ALLOWED_TOOLS if enabled_tools is None else enabled_tools) & set(SANDBOX_ALLOWED_TOOLS)
    stub_names = sorted(k for k, (tgt, _, _, _) in _STUB_DEFINITIONS.items() if tgt in allowed)
    return (
        f"'{missing}' is not available inside ayu_tools. "
        f"Importable helpers/tools: {', '.join(stub_names)}, json_parse, shell_quote, retry."
    )


_AYU_FAILURE_HINT_RULES: Tuple[Tuple[str, object], ...] = (
    (r"cannot import name '(\w+)' from 'ayu_tools'", _missing_import_hint),
    (
        r"NameError: name '(json_parse|shell_quote|retry)' is not defined",
        lambda m, _: f"Import helper first: `from ayu_tools import {m.group(1)}`.",
    ),
    (
        r"ModuleNotFoundError: No module named '([\w.]+)'",
        lambda m, _: (
            f"Module '{m.group(1)}' is not available in this script environment. "
            "Use Python stdlib + ayu_tools, or invoke project Python via bash__run_script."
        ),
    ),
    (
        r"TypeError: string indices must be integers|AttributeError: 'str' object has no attribute 'get'",
        lambda _m, _: (
            "ayu_tools functions return parsed Python DICTS (not JSON strings). "
            "Access keys directly, e.g. read_file(path)['output'] or bash_run(cmd)['exit_code']."
        ),
    ),
)


def map_sandbox_failure_hint(
    stderr_text: str,
    enabled_tools: Optional[Iterable[str]] = None,
) -> Optional[str]:
    """Return a concise recovery hint for well-known sandbox script mistakes."""
    if not stderr_text:
        return None
    window = stderr_text[:4000]
    try:
        for pattern, formatter in _AYU_FAILURE_HINT_RULES:
            m = re.search(pattern, window)
            if m:
                return formatter(m, enabled_tools)  # type: ignore[operator]
    except Exception:
        return None
    return None


__all__ = [
    "SANDBOX_ALLOWED_TOOLS",
    "generate_ayu_tools_module",
    "map_sandbox_failure_hint",
]
