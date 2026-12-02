"""
Persistent Stateful Python Kernel & Authenticated RPC Loop (python_kernel_manager.py).

Powers A.Y.U.'s ``ayu_exec_code`` (``scope="dev"``) programmatic tool-calling engine:
- Keeps Python variables/imports alive across turns in a child interpreter keyed by
  ``(session_key, interpreter, cwd, allowed_tools)``.
- Serves ``ayu_tools`` RPC calls back into ``dispatcher.dispatch_tool()`` over loopback
  TCP (Windows) or AF_UNIX (POSIX) using a per-kernel CSPRNG token.
- Caps per-cell RPC calls (``max_tool_calls=50``), wall timeout (``300s``), and inline stdout
  (``50 KB`` with atomic disk spill under ``.logs/.ayu/exec_spill/``).
- Enforces Windows parent-process SYNCHRONIZE watchdog + Win32 ``ProcessReaper`` so killed
  or crashed hosts never leave orphan Python kernels behind.
"""

from __future__ import annotations

import asyncio
import atexit
import hashlib
import hmac
import json
import logging
import os
import queue
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextlib import suppress
from pathlib import Path
from typing import Any, Dict, FrozenSet, Iterable, List, Optional, Tuple

from core.config import AYU_DIR, PROJECT_ROOT, VENV_PYTHON
from helpers.agent.tools.execution.kernel_runtime_api import (
    SANDBOX_ALLOWED_TOOLS,
    generate_ayu_tools_module,
    map_sandbox_failure_hint,
)
from tools.registry.runtime_utils import (
    build_scrubbed_env,
    load_tools_config_section,
    redact_secrets,
)

logger = logging.getLogger("AYU.Tools.PythonKernel")

_IS_WINDOWS = sys.platform == "win32"

DEFAULT_KERNEL_TIMEOUT = 300
DEFAULT_MAX_TOOL_CALLS = 50
DEFAULT_KERNEL_IDLE_TIMEOUT = 1800
MAX_KERNELS = 8
MAX_INLINE_STDOUT_CHARS = 51_200     # 50 KB inline cap
MAX_SPILLED_STDOUT_BYTES = 5_000_000 # 5 MB disk spill safety cap
_RUNNER_CAPTURE_BYTES = 1_000_000

_KERNEL_RUNNER_SOURCE = '''\
"""A.Y.U. persistent session Python kernel runner."""
import contextlib
import io
import json
import os
import sys
import threading
import traceback

_SENTINEL = os.environ["AYU_KERNEL_SENTINEL"]
_CAPTURE_LIMIT = {capture_limit}
_SPILL_DIR = os.environ.get("AYU_KERNEL_SPILL_DIR", "")
_SPILL_CAP = {spill_cap}
_PARENT_HANDLE = os.environ.pop("AYU_KERNEL_PARENT_HANDLE", "")
_PARENT_DEATH_FD = os.environ.pop("AYU_KERNEL_PARENT_DEATH_FD", "")

GLOBALS = {{"__name__": "__main__", "__builtins__": __builtins__}}


def _start_parent_watchdogs():
    if sys.platform == "win32" and _PARENT_HANDLE:
        try:
            import ctypes
            from ctypes import wintypes

            handle = int(_PARENT_HANDLE)
            if handle > 0:
                kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
                kernel32.WaitForSingleObject.restype = wintypes.DWORD
                kernel32.SetHandleInformation.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD]
                kernel32.SetHandleInformation.restype = wintypes.BOOL
                kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
                kernel32.CloseHandle.restype = wintypes.BOOL
                if not kernel32.SetHandleInformation(handle, 0x00000001, 0):
                    kernel32.CloseHandle(handle)
                    return

                def _win_wait():
                    try:
                        res = kernel32.WaitForSingleObject(handle, 0xFFFFFFFF)
                    finally:
                        kernel32.CloseHandle(handle)
                    if res == 0:
                        os._exit(0)

                threading.Thread(target=_win_wait, name="ayu-kernel-parent-wd", daemon=True).start()
        except Exception:
            pass
    elif sys.platform != "win32" and _PARENT_DEATH_FD:
        try:
            fd = int(_PARENT_DEATH_FD)
            os.set_inheritable(fd, False)

            def _posix_wait():
                try:
                    while os.read(fd, 1):
                        pass
                except OSError:
                    pass
                os._exit(0)

            threading.Thread(target=_posix_wait, name="ayu-kernel-parent-wd", daemon=True).start()
        except Exception:
            pass


_start_parent_watchdogs()
_real_stdout = sys.stdout


def _clip(text: str):
    return (text, False) if len(text) <= _CAPTURE_LIMIT else (text[:_CAPTURE_LIMIT], True)


def _spill(text: str, filename: str) -> str:
    if not _SPILL_DIR:
        return ""
    try:
        os.makedirs(_SPILL_DIR, exist_ok=True)
        path = os.path.join(_SPILL_DIR, filename)
        with open(path, "w", encoding="utf-8", errors="replace") as f:
            f.write(text[:_SPILL_CAP])
            if len(text) > _SPILL_CAP:
                f.write("\\n\\n[... spill capped ...]")
        return path
    except Exception:
        return ""


def _run_cell(req: dict, count: int):
    out, err = io.StringIO(), io.StringIO()
    status, trace = "ok", ""
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            exec(compile(req["code"], "<ayu_cell>", "exec"), GLOBALS)
    except SystemExit as exc:
        status, trace = "exit", f"SystemExit: {{exc.code!r}}"
    except BaseException:
        status, trace = "error", traceback.format_exc()

    stdout_raw = out.getvalue()
    stdout_clipped_text, stdout_clipped = _clip(stdout_raw)
    stderr_clipped_text, stderr_clipped = _clip(err.getvalue())
    return {{
        "id": req.get("id", ""),
        "status": status,
        "stdout": stdout_clipped_text,
        "stderr": stderr_clipped_text,
        "stdout_clipped": stdout_clipped,
        "stderr_clipped": stderr_clipped,
        "traceback": trace,
        "execution_count": count,
    }}, stdout_raw


def _write_reply(payload: dict):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    header = ("\\n" + _SENTINEL + " " + str(len(body)) + "\\n").encode("utf-8")
    _real_stdout.buffer.write(header)
    _real_stdout.buffer.write(body)
    _real_stdout.buffer.flush()


def main():
    count = 0
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except ValueError:
            continue
        count += 1
        payload, full_stdout = _run_cell(req, count)
        payload["stdout_spill_path"] = (
            _spill(full_stdout, f"cell_{{count:06d}}_stdout.txt")
            if payload["stdout_clipped"]
            else ""
        )
        _write_reply(payload)
        if payload["status"] == "exit":
            break


if __name__ == "__main__":
    main()
'''


def _spill_dir() -> Path:
    d = AYU_DIR / "exec_spill"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _spill_large_stdout(stdout_text: str) -> Optional[str]:
    try:
        capped = stdout_text[:MAX_SPILLED_STDOUT_BYTES]
        if len(stdout_text) > MAX_SPILLED_STDOUT_BYTES:
            capped += f"\n\n[... spill capped at {MAX_SPILLED_STDOUT_BYTES:,} chars ...]"
        digest = hashlib.sha256(capped.encode("utf-8", errors="replace")).hexdigest()[:12]
        path = _spill_dir() / f"stdout-{digest}.txt"
        path.write_text(capped, encoding="utf-8", errors="replace")
        return str(path)
    except Exception as exc:
        logger.debug("[PythonKernel] Spill failed: %s", exc)
        return None


def _truncate_and_spill_stdout(stdout_text: str) -> Tuple[str, Dict[str, Any]]:
    if len(stdout_text) <= MAX_INLINE_STDOUT_CHARS:
        return stdout_text, {}
    spill_path = _spill_large_stdout(stdout_text)
    head = stdout_text[:MAX_INLINE_STDOUT_CHARS]
    if spill_path:
        note = (
            f"\n\n[stdout truncated at {MAX_INLINE_STDOUT_CHARS:,} chars; "
            f"full {len(stdout_text):,} chars saved to {spill_path} — inspect with "
            f'read_file(path="{spill_path}", start_line=...)]'
        )
        return head + note, {"truncated": True, "stdout_spill_path": spill_path, "total_stdout_chars": len(stdout_text)}
    return head + "\n\n[stdout truncated]", {"truncated": True, "total_stdout_chars": len(stdout_text)}


def _load_kernel_config() -> Dict[str, Any]:
    defaults = {
        "timeout": DEFAULT_KERNEL_TIMEOUT,
        "max_tool_calls": DEFAULT_MAX_TOOL_CALLS,
        "idle_timeout": DEFAULT_KERNEL_IDLE_TIMEOUT,
        "max_kernels": MAX_KERNELS,
    }
    kc = load_tools_config_section("code_kernel")
    if isinstance(kc, dict):
        try:
            defaults["timeout"] = max(5, min(900, int(kc.get("timeout", DEFAULT_KERNEL_TIMEOUT))))
            defaults["max_tool_calls"] = max(1, min(200, int(kc.get("max_tool_calls", DEFAULT_MAX_TOOL_CALLS))))
            defaults["idle_timeout"] = max(60, int(kc.get("idle_timeout", DEFAULT_KERNEL_IDLE_TIMEOUT)))
            defaults["max_kernels"] = max(1, min(32, int(kc.get("max_kernels", MAX_KERNELS))))
        except Exception:
            pass
    return defaults


class _DrainBuffer:
    def __init__(self) -> None:
        self._buf: List[str] = []
        self._lock = threading.Lock()

    def append(self, text: str) -> None:
        with self._lock:
            self._buf.append(text)
            if sum(len(x) for x in self._buf) > _RUNNER_CAPTURE_BYTES:
                joined = "".join(self._buf)[-_RUNNER_CAPTURE_BYTES:]
                self._buf = [joined]

    def drain(self) -> str:
        with self._lock:
            out = "".join(self._buf)
            self._buf.clear()
            return out


class SessionPythonKernel:
    """One persistent stateful Python child process with authenticated RPC server."""

    def __init__(self, key: Tuple[Any, ...]) -> None:
        self.key = key
        self.tmpdir = tempfile.mkdtemp(prefix="ayu_kernel_")
        self.sentinel = f"__AYU_FRAME_{secrets.token_hex(8)}__"
        self.rpc_token = secrets.token_urlsafe(32)
        self.proc: Optional[subprocess.Popen[bytes]] = None
        self.server_sock: Optional[socket.socket] = None
        self.rpc_endpoint: str = ""
        self.death_pipe_w: Optional[int] = None
        self.response_q: queue.Queue[Dict[str, Any]] = queue.Queue()
        self.raw_stdout = _DrainBuffer()
        self.stderr_buf = _DrainBuffer()
        self.execution_count = 0
        self.attached = 0
        self.last_used = time.monotonic()
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.tool_call_counter = [0]
        self.active_context: Dict[str, Any] = {}
        self.rpc_loop: Optional[asyncio.AbstractEventLoop] = None

    def dead(self) -> bool:
        return self.proc is not None and self.proc.poll() is not None

    def teardown(self) -> None:
        self.stop_event.set()
        if self.server_sock is not None:
            with suppress(OSError):
                self.server_sock.close()
            self.server_sock = None
        if self.death_pipe_w is not None:
            with suppress(OSError):
                os.close(self.death_pipe_w)
            self.death_pipe_w = None

        proc = self.proc
        self.proc = None
        if proc is not None:
            pid = proc.pid
            with suppress(Exception):
                from tools.mcp.bridge.process_reaper import get_process_reaper
                get_process_reaper().terminate_tree(pid)
            if proc.poll() is None:
                with suppress(OSError):
                    proc.terminate()
                    proc.wait(timeout=2)
                if proc.poll() is None:
                    with suppress(OSError):
                        proc.kill()
            with suppress(Exception):
                from tools.mcp.bridge.process_reaper import get_process_reaper
                get_process_reaper().unregister(pid)

        if self.rpc_loop is not None:
            with suppress(Exception):
                self.rpc_loop.call_soon_threadsafe(self.rpc_loop.stop)
            self.rpc_loop = None

        shutil.rmtree(self.tmpdir, ignore_errors=True)


class PythonKernelPool:
    """Process-wide LRU pool of persistent session kernels."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._kernels: Dict[Tuple[Any, ...], SessionPythonKernel] = {}

    def acquire(self, key: Tuple[Any, ...], reset: bool, idle_timeout: int, max_cap: int) -> Tuple[SessionPythonKernel, bool]:
        now = time.monotonic()
        expired: List[SessionPythonKernel] = []
        with self._lock:
            for k in list(self._kernels):
                kern = self._kernels[k]
                if kern.attached == 0 and (now - kern.last_used) > idle_timeout:
                    expired.append(self._kernels.pop(k))

            kernel = self._kernels.get(key)
            state_reset = kernel is not None and (reset or kernel.dead())
            if state_reset:
                dropped = self._kernels.pop(key)
                if dropped.attached == 0:
                    expired.append(dropped)
                kernel = None

            if kernel is None:
                kernel = SessionPythonKernel(key)
                self._kernels[key] = kernel

            kernel.last_used = now
            kernel.attached += 1

            evictable = sorted(
                (k for k in self._kernels if k != key and self._kernels[k].attached == 0),
                key=lambda k: self._kernels[k].last_used,
            )
            for k in evictable[: max(0, len(self._kernels) - max_cap)]:
                expired.append(self._kernels.pop(k))

        for doomed in expired:
            doomed.teardown()
        return kernel, state_reset

    def release(self, key: Tuple[Any, ...], kernel: SessionPythonKernel) -> None:
        orphaned = False
        with self._lock:
            kernel.attached = max(0, kernel.attached - 1)
            kernel.last_used = time.monotonic()
            orphaned = kernel.attached == 0 and self._kernels.get(key) is not kernel
        if orphaned:
            kernel.teardown()

    def discard(self, key: Tuple[Any, ...], kernel: SessionPythonKernel) -> None:
        should_teardown = False
        with self._lock:
            if self._kernels.get(key) is kernel:
                self._kernels.pop(key, None)
            should_teardown = kernel.attached <= 1
        if should_teardown:
            kernel.teardown()

    def shutdown_all(self) -> None:
        with self._lock:
            all_k = list(self._kernels.values())
            self._kernels.clear()
        for k in all_k:
            k.teardown()


_KERNEL_POOL = PythonKernelPool()
atexit.register(_KERNEL_POOL.shutdown_all)


def get_kernel_pool() -> PythonKernelPool:
    return _KERNEL_POOL


def _create_rpc_socket(kernel: SessionPythonKernel) -> None:
    if _IS_WINDOWS or not hasattr(socket, "AF_UNIX"):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(4)
        srv.settimeout(0.5)
        port = srv.getsockname()[1]
        kernel.server_sock = srv
        kernel.rpc_endpoint = f"tcp://127.0.0.1:{port}"
    else:
        sock_path = os.path.join(kernel.tmpdir, "rpc.sock")
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(sock_path)
        os.chmod(sock_path, 0o600)
        srv.listen(4)
        srv.settimeout(0.5)
        kernel.server_sock = srv
        kernel.rpc_endpoint = sock_path


def _rpc_dispatch_loop(
    kernel: SessionPythonKernel,
    max_tool_calls: int,
    allowed_tools: FrozenSet[str],
) -> None:
    loop = asyncio.new_event_loop()
    kernel.rpc_loop = loop

    def _run_loop() -> None:
        asyncio.set_event_loop(loop)
        loop.run_forever()

    loop_thread = threading.Thread(target=_run_loop, name="ayu-kernel-rpc-async", daemon=True)
    loop_thread.start()

    from tools.registry.dispatcher import dispatch_tool

    try:
        while not kernel.stop_event.is_set() and kernel.server_sock is not None:
            try:
                conn, _ = kernel.server_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break

            with conn:
                conn.settimeout(5.0)
                buf = b""
                while not kernel.stop_event.is_set():
                    try:
                        chunk = conn.recv(65536)
                    except socket.timeout:
                        continue
                    except OSError:
                        chunk = b""
                    if not chunk:
                        break
                    buf += chunk
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        raw_str = line.decode("utf-8", errors="replace").strip()
                        if not raw_str:
                            continue
                        response_payload: Dict[str, Any]
                        try:
                            req = json.loads(raw_str)
                            token = str(req.get("token") or "")
                            if not hmac.compare_digest(token, kernel.rpc_token):
                                response_payload = {"success": False, "error": "Unauthorized RPC token."}
                            else:
                                tool_name = str(req.get("tool") or "").strip()
                                tool_args = req.get("args") if isinstance(req.get("args"), dict) else {}
                                if tool_name not in allowed_tools:
                                    response_payload = {
                                        "success": False,
                                        "error": f"Tool '{tool_name}' is not permitted inside ayu_exec_code.",
                                    }
                                elif kernel.tool_call_counter[0] >= max_tool_calls:
                                    response_payload = {
                                        "success": False,
                                        "error": f"RPC tool call budget exhausted ({max_tool_calls} calls max per cell).",
                                    }
                                else:
                                    kernel.tool_call_counter[0] += 1
                                    ctx = dict(kernel.active_context)
                                    ctx["_via_kernel_rpc"] = True
                                    fut = asyncio.run_coroutine_threadsafe(
                                        dispatch_tool(name=tool_name, args=tool_args, context=ctx),
                                        loop,
                                    )
                                    response_payload = fut.result(timeout=290)
                        except Exception as exc:
                            response_payload = {"success": False, "error": f"RPC dispatch failed: {exc}"}

                        wire = (json.dumps(response_payload, ensure_ascii=False, default=str) + "\n").encode("utf-8")
                        with suppress(OSError):
                            conn.sendall(wire)
    finally:
        with suppress(Exception):
            loop.call_soon_threadsafe(loop.stop)
        loop_thread.join(timeout=1.0)
        with suppress(Exception):
            loop.close()


def _stdout_reader_loop(kernel: SessionPythonKernel) -> None:
    sentinel_bytes = (kernel.sentinel + " ").encode("utf-8")
    proc = kernel.proc
    if proc is None or proc.stdout is None:
        return

    try:
        while not kernel.stop_event.is_set():
            line = proc.stdout.readline()
            if not line:
                kernel.response_q.put({"status": "kernel-eof"})
                break
            if line.startswith(sentinel_bytes):
                size_str = line[len(sentinel_bytes) :].decode("utf-8", errors="replace").strip()
                if size_str.isdigit():
                    byte_len = int(size_str)
                    body = b""
                    while len(body) < byte_len:
                        chunk = proc.stdout.read(byte_len - len(body))
                        if not chunk:
                            break
                        body += chunk
                    try:
                        payload = json.loads(body.decode("utf-8", errors="replace"))
                        kernel.response_q.put(payload)
                    except ValueError:
                        kernel.response_q.put({"status": "protocol-error"})
                    continue
            kernel.raw_stdout.append(line.decode("utf-8", errors="replace"))
    except Exception:
        kernel.response_q.put({"status": "kernel-eof"})


def _stderr_reader_loop(kernel: SessionPythonKernel) -> None:
    proc = kernel.proc
    if proc is None or proc.stderr is None:
        return
    try:
        for chunk in iter(lambda: proc.stderr.readline(), b""):
            if not chunk or kernel.stop_event.is_set():
                break
            kernel.stderr_buf.append(chunk.decode("utf-8", errors="replace"))
    except Exception:
        pass


def _win32_parent_handle() -> Tuple[Optional[int], Any, Any]:
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        handle = kernel32.OpenProcess(0x00100000, True, os.getpid())
        if not handle:
            return None, None, None
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        return int(handle), kernel32.CloseHandle, si
    except Exception:
        return None, None, None


def _spawn_kernel(
    kernel: SessionPythonKernel,
    *,
    child_python: str,
    child_cwd: str,
    allowed_tools: FrozenSet[str],
    max_tool_calls: int,
) -> None:
    _create_rpc_socket(kernel)

    stubs_path = os.path.join(kernel.tmpdir, "ayu_tools.py")
    with open(stubs_path, "w", encoding="utf-8") as fh:
        fh.write(generate_ayu_tools_module(allowed_tools))

    runner_path = os.path.join(kernel.tmpdir, "ayu_kernel_runner.py")
    with open(runner_path, "w", encoding="utf-8") as fh:
        fh.write(
            _KERNEL_RUNNER_SOURCE.format(
                capture_limit=_RUNNER_CAPTURE_BYTES,
                spill_cap=MAX_SPILLED_STDOUT_BYTES,
            )
        )

    extra_env = {
        "AYU_RPC_ENDPOINT": kernel.rpc_endpoint,
        "AYU_RPC_TOKEN": kernel.rpc_token,
        "AYU_RPC_PERSISTENT": "1",
        "AYU_KERNEL_SENTINEL": kernel.sentinel,
        "AYU_KERNEL_SPILL_DIR": str(_spill_dir()),
    }
    child_env = build_scrubbed_env(extra_env, pythonpath_entries=(kernel.tmpdir, str(PROJECT_ROOT / "src")))

    parent_handle, close_handle, startupinfo = _win32_parent_handle() if _IS_WINDOWS else (None, None, None)
    death_r: Optional[int] = None
    pass_fds: Tuple[int, ...] = ()

    if _IS_WINDOWS and parent_handle:
        child_env["AYU_KERNEL_PARENT_HANDLE"] = str(parent_handle)
    elif not _IS_WINDOWS:
        death_r, kernel.death_pipe_w = os.pipe()
        child_env["AYU_KERNEL_PARENT_DEATH_FD"] = str(death_r)
        pass_fds = (death_r,)

    try:
        kernel.proc = subprocess.Popen(
            [child_python, runner_path],
            cwd=child_cwd or kernel.tmpdir,
            env=child_env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW if _IS_WINDOWS else 0,
            start_new_session=not _IS_WINDOWS,
            close_fds=True if not (_IS_WINDOWS and parent_handle) else False,
            pass_fds=pass_fds,
            startupinfo=startupinfo,
        )
    finally:
        if parent_handle and close_handle is not None:
            with suppress(Exception):
                close_handle(parent_handle)
        if death_r is not None:
            with suppress(OSError):
                os.close(death_r)

    with suppress(Exception):
        from tools.mcp.bridge.process_reaper import get_process_reaper
        get_process_reaper().register(kernel.proc.pid, "ayu_python_kernel")

    for target, targs in (
        (_rpc_dispatch_loop, (kernel, max_tool_calls, allowed_tools)),
        (_stdout_reader_loop, (kernel,)),
        (_stderr_reader_loop, (kernel,)),
    ):
        threading.Thread(target=target, args=targs, daemon=True).start()


def execute_in_ayu_kernel(
    code: str,
    *,
    session_id: str = "default",
    workspace_root: Optional[Path] = None,
    enabled_tools: Optional[Iterable[str]] = None,
    timeout: Optional[int] = None,
    max_tool_calls: Optional[int] = None,
    reset: bool = False,
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Execute *code* inside A.Y.U.'s persistent Python kernel with authenticated ``ayu_tools`` RPC."""
    if not code or not code.strip():
        return {
            "success": False,
            "error": "No Python code provided.",
            "output": "Error: 'code' parameter must be non-empty Python source.",
        }

    cfg = _load_kernel_config()
    eff_timeout = int(timeout if timeout is not None else cfg["timeout"])
    eff_budget = int(max_tool_calls if max_tool_calls is not None else cfg["max_tool_calls"])
    ws = (workspace_root or PROJECT_ROOT).resolve()
    child_python = str(VENV_PYTHON if VENV_PYTHON.is_file() else Path(sys.executable))
    allowed = (
        frozenset(SANDBOX_ALLOWED_TOOLS & set(enabled_tools))
        if enabled_tools is not None
        else SANDBOX_ALLOWED_TOOLS
    ) or SANDBOX_ALLOWED_TOOLS

    key = (session_id or "default", child_python, str(ws), tuple(sorted(allowed)))
    exec_start = time.monotonic()
    kernel, state_reset = _KERNEL_POOL.acquire(
        key, reset=reset, idle_timeout=cfg["idle_timeout"], max_cap=cfg["max_kernels"]
    )

    try:
        with kernel.lock:
            reused = kernel.proc is not None
            if kernel.proc is None or kernel.dead():
                _spawn_kernel(
                    kernel,
                    child_python=child_python,
                    child_cwd=str(ws),
                    allowed_tools=allowed,
                    max_tool_calls=eff_budget,
                )
            assert kernel.proc is not None and kernel.proc.stdin is not None
            kernel.tool_call_counter[0] = 0
            kernel.raw_stdout.drain()
            kernel.stderr_buf.drain()
            while not kernel.response_q.empty():
                with suppress(queue.Empty):
                    kernel.response_q.get_nowait()

            rpc_ctx = dict(context or {})
            rpc_ctx["workspace_root"] = ws
            kernel.active_context = rpc_ctx

            req = json.dumps({"id": uuid.uuid4().hex, "code": code}, ensure_ascii=False) + "\n"
            kernel.proc.stdin.write(req.encode("utf-8"))
            kernel.proc.stdin.flush()

            deadline = time.monotonic() + eff_timeout
            host_status = "success"
            payload: Dict[str, Any] = {}
            while True:
                if time.monotonic() > deadline:
                    host_status = "timeout"
                    break
                try:
                    payload = kernel.response_q.get(timeout=0.05)
                    if payload.get("status") in ("kernel-eof", "protocol-error"):
                        host_status = "error"
                    break
                except queue.Empty:
                    continue

            kernel.active_context = {}
            duration = round(time.monotonic() - exec_start, 2)
            kernel.execution_count = int(payload.get("execution_count", kernel.execution_count + 1))

            if host_status == "timeout":
                _KERNEL_POOL.discard(key, kernel)
                msg = (
                    f"Kernel cell timed out after {eff_timeout}s; the session kernel was terminated "
                    "and its variables were reset for safety. Next call starts a fresh kernel."
                )
                return {
                    "success": False,
                    "status": "timeout",
                    "exit_code": -1,
                    "tool_calls_made": kernel.tool_call_counter[0],
                    "duration_seconds": duration,
                    "error": msg,
                    "output": msg,
                    "kernel": {"reused": reused, "state_reset": True, "execution_count": kernel.execution_count},
                }

            raw_extra = kernel.raw_stdout.drain()
            stderr_extra = kernel.stderr_buf.drain()
            stdout_clean = redact_secrets(str(payload.get("stdout", "")) + raw_extra, strip_ansi=True)
            stderr_clean = redact_secrets(str(payload.get("stderr", "")) + stderr_extra, strip_ansi=True)
            trace_clean = redact_secrets(str(payload.get("traceback", "")), strip_ansi=True)

            stdout_final, meta = _truncate_and_spill_stdout(stdout_clean)
            cell_spill = str(payload.get("stdout_spill_path") or "")
            if cell_spill and payload.get("stdout_clipped") and "stdout_spill_path" not in meta:
                meta["stdout_spill_path"] = cell_spill
                meta["truncated"] = True

            cell_status = payload.get("status", "ok")
            if cell_status == "exit":
                _KERNEL_POOL.discard(key, kernel)

            is_ok = host_status == "success" and cell_status in ("ok", "exit")
            combined_parts = [p for p in (stdout_final, f"--- stderr ---\n{stderr_clean}" if stderr_clean else "", trace_clean) if p]
            combined_out = "\n".join(combined_parts) if combined_parts else "[Script completed with no stdout]"

            res: Dict[str, Any] = {
                "success": is_ok,
                "status": "success" if is_ok else "error",
                "exit_code": 0 if is_ok else 1,
                "stdout": stdout_final,
                "stderr": stderr_clean,
                "output": combined_out,
                "tool_calls_made": kernel.tool_call_counter[0],
                "duration_seconds": duration,
                "kernel": {
                    "reused": reused,
                    "state_reset": state_reset,
                    "execution_count": kernel.execution_count,
                },
                **meta,
            }
            if not is_ok:
                err_txt = trace_clean or stderr_clean or "Python kernel execution failed."
                res["error"] = err_txt
                hint = map_sandbox_failure_hint(err_txt, allowed)
                if hint:
                    res["hint"] = hint
                    res["output"] += f"\n\n[Hint] {hint}"
            return res
    except Exception as exc:
        logger.error("[PythonKernel] Execution failed: %s", exc, exc_info=True)
        _KERNEL_POOL.discard(key, kernel)
        return {
            "success": False,
            "status": "error",
            "exit_code": 1,
            "tool_calls_made": kernel.tool_call_counter[0],
            "duration_seconds": round(time.monotonic() - exec_start, 2),
            "error": str(exc),
            "output": f"[Kernel Execution Error] {exc}",
        }
    finally:
        _KERNEL_POOL.release(key, kernel)


__all__ = [
    "DEFAULT_KERNEL_TIMEOUT",
    "DEFAULT_MAX_TOOL_CALLS",
    "MAX_INLINE_STDOUT_CHARS",
    "SessionPythonKernel",
    "PythonKernelPool",
    "get_kernel_pool",
    "execute_in_ayu_kernel",
]

