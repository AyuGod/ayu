r"""
A.Y.U. Dashboard Overseer - Crash Analyzer & Native Fault Interceptor
z:\A.Y.U.bkp\src\dashboard.ts\.overseer\crash_analyzer.py

Capabilities:
1. Native Windows SEH Unhandled Exception Filter via ctypes (MiniDumpWriteDump).
2. QtWebEngine Render Process crash & termination diagnostic hooks.
3. Windows Application Event Log (EventID 1000 / 1001) scanner for Qt6WebEngineCore.dll faults.
4. GPU TDR (Timeout Detection and Recovery) and DirectX device loss detection.
5. Comprehensive Root Cause Analysis (RCA) Markdown & JSON report generator.
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any

logger = logging.getLogger("AYU.Overseer.CrashAnalyzer")

from core.config import (
    OVERSEER_DASH_DIR,
    OVERSEER_DASH_LAST_DIR,
    OVERSEER_DASH_LAST_JSON,
    OVERSEER_DASH_LAST_MD,
    OVERSEER_DUMPS_DIR,
)

DUMPS_DIR = OVERSEER_DUMPS_DIR

# Primary Overseer crash reports directory in .logs/.overseer/dash
REPORTS_DIR = OVERSEER_DASH_DIR
LAST_REPORTS_DIR = OVERSEER_DASH_LAST_DIR
LAST_REPORT_JSON = OVERSEER_DASH_LAST_JSON
LAST_REPORT_MD = OVERSEER_DASH_LAST_MD

# Map Windows NTSTATUS / HRESULT exception codes to human-readable explanations
EXCEPTION_CODES_MAP: dict[int, tuple[str, str, str]] = {
    0xC0000005: (
        "STATUS_ACCESS_VIOLATION",
        "The thread attempted to read or write to a virtual memory address for which it lacks authorization.",
        "Typically caused by null-pointer dereferences in QtWebEngineCore/Chromium GPU thread, incompatible GL flags, or race conditions during window teardown."
    ),
    0xC00000FD: (
        "STATUS_STACK_OVERFLOW",
        "A stack overflow occurred inside thread execution limits.",
        "Check recursive signal emissions or unbounded WebGL uniform/attribute updates."
    ),
    0xC0000374: (
        "STATUS_HEAP_CORRUPTION",
        "A heap corruption was detected by the Windows NT memory allocator.",
        "Typically triggered by double-free or buffer overrun in graphics driver or audio device buffers."
    ),
    0xC0000409: (
        "STATUS_STACK_BUFFER_OVERRUN",
        "The system detected an overrun of a stack-based buffer (Security Check / FastFail).",
        "Chromium CHECK / DCHECK assertion failed inside Qt6WebEngineCore.dll."
    ),
    0x80010108: (
        "RPC_E_DISCONNECTED",
        "The COM/RPC object invoked has disconnected from its clients.",
        "Typically caused by calling a COM interface (e.g. pycaw/CoreAudio or WebView2) on a thread without CoInitialize() or after CoUninitialize()/teardown."
    ),
    0x80000003: (
        "STATUS_BREAKPOINT",
        "A hardcoded breakpoint or exception trap was hit.",
        "Chromium fatal error handler or developer breakpoint triggered."
    ),
    0x887A0005: (
        "DXGI_ERROR_DEVICE_REMOVED",
        "The GPU device was removed or reset by the Windows Display Driver (TDR).",
        "The graphics driver hung or crashed executing complex WebGL 2 shaders. Windows TDR reset the GPU."
    ),
    0x887A0006: (
        "DXGI_ERROR_DEVICE_HUNG",
        "The GPU driver hung due to a malformed command queue or endless shader loop.",
        "Check for infinite loops in vertex/fragment shaders or huge workgroups."
    ),
    0x887A0007: (
        "DXGI_ERROR_DEVICE_RESET",
        "The GPU device was reset due to a malformed command.",
        "Driver-level command buffer corruption. Try switching ANGLE backend to D3D11 or OpenGL."
    ),
}


class WindowsCrashTrap:
    """Installs Windows native unhandled exception filter to write minidumps on Access Violations."""

    _installed = False

    @classmethod
    def install(cls) -> bool:
        if sys.platform != "win32" or cls._installed:
            return False

        try:
            import ctypes
            from ctypes import wintypes

            DUMPS_DIR.mkdir(parents=True, exist_ok=True)

            kernel32 = ctypes.windll.kernel32
            dbghelp = ctypes.windll.dbghelp

            # Configure ctypes 64-bit signatures
            kernel32.CreateFileW.restype = wintypes.HANDLE
            kernel32.CreateFileW.argtypes = [
                wintypes.LPCWSTR,
                wintypes.DWORD,
                wintypes.DWORD,
                wintypes.LPVOID,
                wintypes.DWORD,
                wintypes.DWORD,
                wintypes.HANDLE,
            ]
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL

            kernel32.GetModuleHandleExW.argtypes = [
                wintypes.DWORD,
                ctypes.c_void_p,
                ctypes.POINTER(wintypes.HMODULE),
            ]
            kernel32.GetModuleHandleExW.restype = wintypes.BOOL

            kernel32.GetModuleFileNameW.argtypes = [
                wintypes.HMODULE,
                wintypes.LPWSTR,
                wintypes.DWORD,
            ]
            kernel32.GetModuleFileNameW.restype = wintypes.DWORD

            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            kernel32.GetCurrentProcessId.restype = wintypes.DWORD
            kernel32.GetCurrentThreadId.restype = wintypes.DWORD

            dbghelp.MiniDumpWriteDump.restype = wintypes.BOOL
            dbghelp.MiniDumpWriteDump.argtypes = [
                wintypes.HANDLE,
                wintypes.DWORD,
                wintypes.HANDLE,
                wintypes.DWORD,
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_void_p,
            ]

            # Native structs for SEH inspection
            class EXCEPTION_RECORD(ctypes.Structure):
                pass

            EXCEPTION_RECORD._fields_ = [
                ("ExceptionCode", wintypes.DWORD),
                ("ExceptionFlags", wintypes.DWORD),
                ("ExceptionRecord", ctypes.POINTER(EXCEPTION_RECORD)),
                ("ExceptionAddress", ctypes.c_void_p),
                ("NumberParameters", wintypes.DWORD),
                ("ExceptionInformation", ctypes.c_uint64 * 15),
            ]

            class EXCEPTION_POINTERS(ctypes.Structure):
                _fields_ = [
                    ("ExceptionRecord", ctypes.POINTER(EXCEPTION_RECORD)),
                    ("ContextRecord", ctypes.c_void_p),
                ]

            class MiniDumpExceptionInformation(ctypes.Structure):
                _fields_ = [
                    ("ThreadId", wintypes.DWORD),
                    ("ExceptionPointers", ctypes.c_void_p),
                    ("ClientPointers", wintypes.BOOL),
                ]

            TOP_LEVEL_FILTER = ctypes.WINFUNCTYPE(wintypes.LONG, ctypes.c_void_p)
            _seh_lock = threading.Lock()
            _seh_captured = False

            def _unhandled_filter(exception_info_ptr):
                nonlocal _seh_captured
                with _seh_lock:
                    if _seh_captured:
                        return 0
                    _seh_captured = True

                timestamp = time.strftime("%Y%m%d_%H%M%S")
                dmp_path = DUMPS_DIR / f"crash_{timestamp}.dmp"

                exc_code_hex = "Unknown"
                fault_module = "Unknown"
                fault_offset = "Unknown"

                # 1. Directly extract native crash context from CPU / memory pointers
                if exception_info_ptr:
                    try:
                        p_exp = ctypes.cast(exception_info_ptr, ctypes.POINTER(EXCEPTION_POINTERS))
                        rec = p_exp.contents.ExceptionRecord.contents
                        exc_code_hex = f"0x{rec.ExceptionCode:08x}"
                        exc_addr = rec.ExceptionAddress

                        h_mod = wintypes.HMODULE()
                        # GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS = 0x00000004
                        if kernel32.GetModuleHandleExW(0x00000004, ctypes.c_void_p(exc_addr), ctypes.byref(h_mod)):
                            mod_buf = ctypes.create_unicode_buffer(512)
                            kernel32.GetModuleFileNameW(h_mod, mod_buf, 512)
                            fault_module = Path(mod_buf.value).name
                            if h_mod.value and exc_addr:
                                fault_offset = f"0x{(exc_addr - h_mod.value):016x}"
                    except Exception as e:
                        logger.debug(f"[Overseer] Native exception parsing notice: {e}")

                # 2. Open file and generate 64-bit Windows Minidump
                try:
                    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
                    h_file = kernel32.CreateFileW(
                        str(dmp_path),
                        0x80000000 | 0x40000000,  # GENERIC_READ | GENERIC_WRITE
                        1 | 2,                     # FILE_SHARE_READ | FILE_SHARE_WRITE
                        None,
                        2,                         # CREATE_ALWAYS
                        0x80,                      # FILE_ATTRIBUTE_NORMAL
                        None,
                    )

                    if h_file and h_file != INVALID_HANDLE_VALUE:
                        exp_info = MiniDumpExceptionInformation()
                        exp_info.ThreadId = kernel32.GetCurrentThreadId()
                        exp_info.ExceptionPointers = exception_info_ptr
                        exp_info.ClientPointers = False

                        success = dbghelp.MiniDumpWriteDump(
                            kernel32.GetCurrentProcess(),
                            kernel32.GetCurrentProcessId(),
                            h_file,
                            0x00000000,  # MiniDumpNormal
                            ctypes.byref(exp_info),
                            None,
                            None,
                        )
                        kernel32.CloseHandle(h_file)

                        if success and dmp_path.exists() and dmp_path.stat().st_size > 0:
                            logger.critical(f"[OVERSEER FATAL] Windows Minidump generated ({dmp_path.stat().st_size} bytes): {dmp_path}")
                        else:
                            logger.warning(f"[OVERSEER FATAL] MiniDumpWriteDump returned {success}")
                except Exception as e:
                    logger.critical(f"[OVERSEER FATAL] Failed generating minidump: {e}")

                # 3. Generate native RCA crash report directly from live memory data
                try:
                    fault_tid = int(kernel32.GetCurrentThreadId())
                    CrashAnalyzer.generate_native_crash_report(
                        exc_code_hex=exc_code_hex,
                        fault_module=fault_module,
                        fault_offset=fault_offset,
                        dmp_path=str(dmp_path) if dmp_path.exists() else "",
                        crashing_thread_id=fault_tid,
                    )
                except Exception as e:
                    logger.debug(f"[Overseer] RCA generation notice: {e}")

                # Return EXCEPTION_CONTINUE_SEARCH (0) to let OS error handling continue
                return 0

            cls._filter_fn = TOP_LEVEL_FILTER(_unhandled_filter)
            kernel32.SetUnhandledExceptionFilter(cls._filter_fn)
            cls._installed = True
            logger.info("[Overseer] Windows Native Crash Trap (MiniDumpWriteDump) active.")
            return True
        except Exception as e:
            logger.debug(f"[Overseer] Could not install Windows crash trap: {e}")
            return False


class CrashAnalyzer:
    """Coordinates WebGL2, QtWebEngine, and Windows crash diagnostics."""

    _last_telemetry: dict[str, Any] = {}
    _recent_gl_errors: list[dict[str, Any]] = []
    _backend_breadcrumbs: list[dict[str, Any]] = []
    _max_backend_breadcrumbs: int = 120

    @classmethod
    def record_telemetry(cls, telemetry: dict[str, Any]) -> None:
        """Stores rolling WebGL 2 telemetry from the browser sentinel."""
        cls._last_telemetry = telemetry

    @classmethod
    def record_gl_error(cls, error_data: dict[str, Any]) -> None:
        """Stores WebGL error or shader linking failure."""
        cls._recent_gl_errors.append(error_data)
        if len(cls._recent_gl_errors) > 20:
            cls._recent_gl_errors.pop(0)

    @classmethod
    def record_breadcrumb(
        cls,
        category: str,
        action: str,
        target: str = "",
        details: Any = None,
    ) -> None:
        """Records backend event into rolling flight recorder."""
        now = time.time()
        time_str = time.strftime("%H:%M:%S") + f".{int(now * 1000) % 1000:03d}"
        item = {
            "source": "backend",
            "time": time_str,
            "timestamp": now,
            "category": category,
            "action": action,
            "target": target,
            "details": details,
        }
        cls._backend_breadcrumbs.append(item)
        if len(cls._backend_breadcrumbs) > cls._max_backend_breadcrumbs:
            cls._backend_breadcrumbs.pop(0)

    @classmethod
    def get_combined_breadcrumbs(cls) -> list[dict[str, Any]]:
        """Merges frontend sentinel breadcrumbs and backend breadcrumbs into a unified chronological list."""
        frontend_bc = cls._last_telemetry.get("breadcrumbs", []) or []
        normalized_frontend = []
        for b in frontend_bc:
            ts = b.get("timestamp", 0)
            # Frontend timestamps from performance.now() or Date.now()
            if ts > 1_000_000_000_000:
                ts_sec = ts / 1000.0
            else:
                ts_sec = ts
            normalized_frontend.append({
                "source": "frontend",
                "time": b.get("time", ""),
                "timestamp": ts_sec,
                "category": b.get("category", "ui"),
                "action": b.get("action", ""),
                "target": b.get("target", ""),
                "value": b.get("value", ""),
                "durationMs": b.get("durationMs"),
                "status": b.get("status"),
            })

        combined = normalized_frontend + list(cls._backend_breadcrumbs)
        combined.sort(key=lambda x: x.get("timestamp", 0))
        return combined[-60:]

    @classmethod
    def dump_python_thread_stacks(cls, crashing_thread_id: int | None = None) -> list[dict[str, Any]]:
        """Walks all active Python threads via sys._current_frames() to capture exact execution stacks."""
        stacks = []
        try:
            threads_by_ident = {t.ident: t for t in threading.enumerate()}
            frames = sys._current_frames()
            current_ident = threading.get_ident()
            for tid, frame in frames.items():
                t_obj = threads_by_ident.get(tid)
                tname = t_obj.name if t_obj is not None else f"Thread-{tid}"
                native_tid = getattr(t_obj, "native_id", None) if t_obj is not None else None
                if crashing_thread_id is not None:
                    is_crashing = native_tid == crashing_thread_id
                else:
                    is_crashing = tid == current_ident and not tname.startswith("Dummy-")
                formatted_stack = traceback.format_stack(frame)
                short_stack = formatted_stack[-12:] if len(formatted_stack) > 12 else formatted_stack
                stacks.append({
                    "thread_id": tid,
                    "native_thread_id": native_tid,
                    "thread_name": tname,
                    "is_current": is_crashing,
                    "stack_depth": len(formatted_stack),
                    "frames": [f.strip() for f in short_stack],
                })
        except Exception as e:
            logger.debug(f"[Overseer] Thread stack dump notice: {e}")
        return stacks

    @classmethod
    def deduce_crash_origin(
        cls,
        exc_code_hex: str,
        fault_module: str,
        fault_offset: str,
        breadcrumbs: list[dict[str, Any]],
        telemetry: dict[str, Any],
        thread_stacks: list[dict[str, Any]],
        win_event_msg: str = "",
    ) -> dict[str, Any]:
        """
        Intelligently correlates the faulting DLL, offset, user breadcrumb trail,
        Python thread frames, and WebGL state to deduce the exact root cause.
        """
        now = time.time()
        last_ui_action: dict[str, Any] | None = None
        trigger_summary = "No user interaction recorded in buffer immediately before crash."

        # Scan breadcrumbs in reverse to locate user triggers within 10 seconds
        for b in reversed(breadcrumbs):
            ts = b.get("timestamp", 0)
            delta_s = round(now - ts, 2) if ts > 0 else 999.0
            if delta_s < 10.0 and b.get("category") == "ui" and not last_ui_action:
                last_ui_action = b
                val_str = f" (value: '{b.get('value')}')" if b.get('value') else ""
                trigger_summary = f"User {b.get('action')} on '{b.get('target', 'unknown')}'{val_str} {-delta_s:+.2f}s before crash"
                break

        exc_int = 0
        try:
            exc_int = int(exc_code_hex, 16)
        except Exception:
            pass

        # ── Heuristic 1: Audio Device / Hardware Switching Collision ───────
        has_audio_interaction = any(
            "audio" in str(b.get("target", "")).lower() or
            "sel-spk" in str(b.get("target", "")).lower() or
            "sel-mic" in str(b.get("target", "")).lower() or
            "audio" in str(b.get("action", "")).lower()
            for b in breadcrumbs[-15:]
        )
        audio_in_threads = any("sounddevice" in str(t.get("frames", "")) or "pyaudio" in str(t.get("frames", "")) for t in thread_stacks)

        if has_audio_interaction or audio_in_threads:
            if "Qt6WebEngineCore" in fault_module:
                return {
                    "origin_title": "Audio Hardware Switch IPC Collision with Chromium Media Service",
                    "confidence": "HIGH",
                    "triggering_event": trigger_summary if has_audio_interaction else "Hardware audio endpoint migration detected during active stream",
                    "failure_mechanism": (
                        f"While the audio hardware stream was being re-routed/switched, the dashboard sent rapid endpoint status updates. "
                        f"Simultaneously, Chromium's internal WASAPI / Windows CoreAudio device monitor in {fault_module} "
                        f"attempted to invalidate its active audio render client buffer at offset {fault_offset}, encountering an Access Violation ({exc_code_hex})."
                    ),
                    "targeted_remedy": (
                        "1. Ensure /api/audio_status responds from cached state without reopening audio hardware streams.\n"
                        "2. In speech_worker.py, decouple WASAPI device changes from the live microphone stream using a mutex lock.\n"
                        "3. Pass Chromium flag '--disable-features=AudioServiceOutOfProcess' or ensure ZeroCopy is disabled."
                    )
                }

        # ── Heuristic 2: ANGLE Direct3D 11 Input Layout Cache Overflow (0x0000000000d03880) ───
        if "0x0000000000d03880" in fault_offset.lower():
            return {
                "origin_title": "ANGLE Direct3D 11 Input Layout Cache Overflow (angle::TrimCache)",
                "confidence": "MAXIMUM",
                "triggering_event": trigger_summary,
                "failure_mechanism": (
                    f"ANGLE's Direct3D 11 backend at offset {fault_offset} in {fault_module} entered angle::TrimCache() "
                    f"(rx::InputLayoutCache::trimCache). Dynamic GPU buffer reallocations with gl.STATIC_DRAW forced ANGLE to create "
                    f"hundreds of unique D3D11 input layout entries until the cache limit overflowed. During LRU list unlinking "
                    f"(mov [rdx], r10), a corrupted/null node pointer was dereferenced, causing STATUS_ACCESS_VIOLATION."
                ),
                "targeted_remedy": (
                    "1. In orb.ts, pre-allocate GPU buffers with gl.DYNAMIC_DRAW and update via gl.bufferSubData() to keep D3D11 input layouts constant.\n"
                    "2. Bind the Vertex Array Object (VAO) whenever resizing or mutating vertex buffers.\n"
                    "3. In window.py, pass '--disable-gpu-memory-buffer-video-frames' and '--disable-accelerated-2d-canvas'."
                )
            }

        # ── Heuristic 3: Windows Store Python Sandbox DLL Conflict ───────────
        if "MoAppCrash" in win_event_msg or "WindowsApps" in sys.executable:
            return {
                "origin_title": "Windows Store AppContainer Execution Sandbox Conflict",
                "confidence": "HIGH",
                "triggering_event": "Application launched via WindowsApps Python sandbox rather than isolated virtual environment",
                "failure_mechanism": (
                    "Windows Store Python runs within a restricted AppContainer sandbox. When QtWebEngine or sounddevice "
                    "attempts to load non-sandboxed DLLs, write minidumps, or bind native audio COM interfaces, "
                    "Windows Error Reporting flags a MoAppCrash exception."
                ),
                "targeted_remedy": (
                    "1. Always run via .venv\\Scripts\\python.exe rather than python.exe from AppData\\Local\\Microsoft\\WindowsApps.\n"
                    "2. Use run_dts.py (or `ayu start`) which enforces virtual environment redirection."
                )
            }

        # ── Heuristic 4: GPU TDR / WebGL Context Loss (0x887A0005 / TDR) ─────
        if exc_int in (0x887A0005, 0x887A0006, 0x887A0007) or telemetry.get("context_state") == "lost":
            return {
                "origin_title": "DirectX GPU Device Removal / Windows TDR Reset",
                "confidence": "CONFIRMED",
                "triggering_event": trigger_summary if last_ui_action else f"Active WebGL 2 shader execution ({telemetry.get('preset', 'unknown')} preset)",
                "failure_mechanism": (
                    f"The Windows Display Driver (TDR) detected that the GPU was unresponsive for more than 2.0 seconds while processing "
                    f"WebGL 2 draw calls for preset '{telemetry.get('preset', 'unknown')}'. The OS reset the graphics pipeline, invalidating D3D11 device pointers."
                ),
                "targeted_remedy": (
                    "1. In window.py, enforce ANGLE Direct3D 11 backend: '--use-angle=d3d11'.\n"
                    "2. Remove experimental WebGL2 compute context flag '--enable-webgl2-compute-context'.\n"
                    "3. Reduce particle density and draw calls in orb.ts for complex presets."
                )
            }

        # ── Heuristic 5: Window Teardown / Thread Termination Race ───────────
        if any("close" in str(b.get("action", "")).lower() for b in breadcrumbs[-10:]):
            return {
                "origin_title": "Asynchronous Window Teardown & Worker Thread Race",
                "confidence": "MEDIUM",
                "triggering_event": "User triggered window close or application exit",
                "failure_mechanism": (
                    f"The Qt main window began destruction while background speech_worker or QWebEngineView render thread was still active. "
                    f"A worker thread attempted to invoke a method on an already deleted C++ QObject at offset {fault_offset}."
                ),
                "targeted_remedy": (
                    "1. In window.py closeEvent, explicitly stop speech_worker and wait for threads with join(timeout=1.0).\n"
                    "2. Disconnect QWebEngineView signals before calling QApplication.quit()."
                )
            }

        # ── Fallback Generic Heuristic ───────────────────────────────────────
        return {
            "origin_title": f"Native Unhandled Exception in {fault_module}",
            "confidence": "MEDIUM",
            "triggering_event": trigger_summary,
            "failure_mechanism": (
                f"Thread raised exception {exc_code_hex} at offset {fault_offset} in {fault_module}. "
                f"Trigger sequence prior to fault: {trigger_summary}."
            ),
            "targeted_remedy": (
                "1. Inspect minidump file with WinDbg or Visual Studio.\n"
                "2. Check recent user flight recorder table below to replicate the exact UI sequence."
            )
        }

    @classmethod
    def analyze_qt_render_process_termination(
        cls,
        status: int,
        exit_code: int,
        page_url: str = ""
    ) -> dict[str, Any]:
        """Analyzes QtWebEngine renderProcessTerminated event."""
        status_names = {
            0: "NormalTerminationStatus (Clean Shutdown)",
            1: "AbnormalTerminationStatus (GPU/Render Process Unexpected Exit)",
            2: "CrashedTerminationStatus (Native Unhandled Exception / Segfault)",
            3: "KilledTerminationStatus (OS OOM Killer / Terminated by Task Manager)"
        }
        status_desc = status_names.get(status, f"UnknownTerminationStatus ({status})")

        hex_code = f"0x{exit_code & 0xFFFFFFFF:08X}"
        code_name, explanation, remedy = EXCEPTION_CODES_MAP.get(
            exit_code & 0xFFFFFFFF,
            ("UNKNOWN_EXCEPTION", "An unknown termination code was returned by the GPU/Render process.", "Inspect Windows Event Viewer or GPU driver timeout.")
        )

        win_event = cls.query_recent_windows_event_log(within_seconds=120)
        fault_mod = "Qt6WebEngineCore.dll"
        fault_off = "Unknown"
        raw_msg = win_event.get("raw_message", "") if win_event else ""
        if win_event:
            for line in raw_msg.splitlines():
                if line.strip().startswith("Faulting module name:"):
                    fault_mod = line.split(":", 1)[1].strip()
                elif line.strip().startswith("Fault offset:"):
                    fault_off = line.split(":", 1)[1].strip()

        breadcrumbs = cls.get_combined_breadcrumbs()
        thread_stacks = cls.dump_python_thread_stacks()
        origin = cls.deduce_crash_origin(
            exc_code_hex=hex_code,
            fault_module=fault_mod,
            fault_offset=fault_off,
            breadcrumbs=breadcrumbs,
            telemetry=cls._last_telemetry,
            thread_stacks=thread_stacks,
            win_event_msg=raw_msg,
        )

        report = {
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            "event_type": "QT_RENDER_PROCESS_TERMINATION",
            "page_url": page_url,
            "termination_status": status,
            "termination_status_name": status_desc,
            "exit_code": exit_code,
            "exit_code_hex": hex_code,
            "exception_name": code_name,
            "explanation": explanation,
            "faulting_module": fault_mod,
            "fault_offset": fault_off,
            "deduced_origin": origin,
            "flight_recorder": breadcrumbs,
            "python_thread_stacks": thread_stacks,
            "last_webgl_telemetry": cls._last_telemetry,
            "recent_gl_errors": cls._recent_gl_errors,
            "windows_event_log": win_event,
        }

        cls.write_report(report)
        return report

    @classmethod
    def generate_native_crash_report(
        cls,
        exc_code_hex: str,
        fault_module: str,
        fault_offset: str,
        dmp_path: str = "",
        crashing_thread_id: int | None = None,
    ) -> dict[str, Any]:
        """Constructs an RCA report directly from live CPU SEH registers and memory pointers."""
        exc_int = 0
        try:
            exc_int = int(exc_code_hex, 16)
        except Exception:
            pass

        code_name, explanation, _ = EXCEPTION_CODES_MAP.get(
            exc_int,
            (
                "NATIVE_UNHANDLED_EXCEPTION",
                "A native unhandled exception was captured by the WindowsCrashTrap.",
                "Inspect the generated minidump file with WinDbg or Visual Studio."
            )
        )

        breadcrumbs = cls.get_combined_breadcrumbs()
        thread_stacks = cls.dump_python_thread_stacks(crashing_thread_id=crashing_thread_id)
        origin = cls.deduce_crash_origin(
            exc_code_hex=exc_code_hex,
            fault_module=fault_module,
            fault_offset=fault_offset,
            breadcrumbs=breadcrumbs,
            telemetry=cls._last_telemetry,
            thread_stacks=thread_stacks,
        )

        report = {
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            "event_type": "LIVE_WINDOWS_SEH_CRASH",
            "faulting_module": fault_module,
            "fault_offset": fault_offset,
            "exception_code_hex": exc_code_hex,
            "exception_name": code_name,
            "explanation": explanation,
            "minidump_file": dmp_path,
            "deduced_origin": origin,
            "flight_recorder": breadcrumbs,
            "python_thread_stacks": thread_stacks,
            "last_webgl_telemetry": cls._last_telemetry,
            "recent_gl_errors": cls._recent_gl_errors,
        }

        cls.write_report(report)
        return report

    @classmethod
    def query_recent_windows_event_log(cls, within_seconds: int = 180) -> dict[str, str] | None:
        """Scans Windows Application Log for recent EventID 1000 (Application Error) within the last N seconds."""
        if sys.platform != "win32":
            return None

        cmd = (
            f"try {{ Get-WinEvent -FilterHashtable @{{LogName='Application'; ProviderName='Application Error'; "
            f"StartTime=((Get-Date).AddSeconds(-{within_seconds}))}} -MaxEvents 5 -ErrorAction Stop | "
            f"Where-Object {{ $_.Message -match 'python|Qt6WebEngineCore|QtWebEngine' }} | "
            f"Select-Object -First 1 | Format-List TimeCreated, Message }} catch {{ Write-Host 'NO_RECENT_EVENT' }}"
        )

        try:
            res = subprocess.run(
                ["powershell", "-NoProfile", "-Command", cmd],
                capture_output=True,
                text=True,
                timeout=6
            )
            raw = res.stdout.strip()
            if not raw or "NO_RECENT_EVENT" in raw:
                return None

            parsed: dict[str, str] = {}
            for line in raw.splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    parsed[k.strip()] = v.strip()

            parsed["raw_message"] = raw
            return parsed
        except Exception as e:
            logger.debug(f"[Overseer] Windows event log query notice: {e}")
            return None

    @classmethod
    def generate_report_from_windows_event_log(cls, within_seconds: int = 180) -> dict[str, Any] | None:
        """Constructs an RCA report directly from a recent Windows Application Error."""
        win_event = cls.query_recent_windows_event_log(within_seconds=within_seconds)
        if not win_event:
            return None

        raw_msg = win_event.get("raw_message", "")
        fault_module = "Unknown"
        fault_offset = "Unknown"
        exc_code_hex = "Unknown"

        for line in raw_msg.splitlines():
            line_str = line.strip()
            if line_str.startswith("Faulting module name:"):
                fault_module = line_str.split(":", 1)[1].strip()
            elif line_str.startswith("Exception code:"):
                exc_code_hex = line_str.split(":", 1)[1].strip()
            elif line_str.startswith("Fault offset:"):
                fault_offset = line_str.split(":", 1)[1].strip()

        exc_int = 0
        try:
            exc_int = int(exc_code_hex, 16)
        except Exception:
            pass

        code_name, explanation, _ = EXCEPTION_CODES_MAP.get(
            exc_int,
            ("UNKNOWN_EXCEPTION", "Native process crash reported by Windows Error Reporting.", "Inspect DLL stack traces and graphics drivers.")
        )

        breadcrumbs = cls.get_combined_breadcrumbs()
        thread_stacks = cls.dump_python_thread_stacks()
        origin = cls.deduce_crash_origin(
            exc_code_hex=exc_code_hex,
            fault_module=fault_module,
            fault_offset=fault_offset,
            breadcrumbs=breadcrumbs,
            telemetry=cls._last_telemetry,
            thread_stacks=thread_stacks,
            win_event_msg=raw_msg,
        )

        report = {
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            "event_type": "WINDOWS_NATIVE_APPLICATION_CRASH",
            "faulting_module": fault_module,
            "fault_offset": fault_offset,
            "exception_code_hex": exc_code_hex,
            "exception_name": code_name,
            "explanation": explanation,
            "deduced_origin": origin,
            "flight_recorder": breadcrumbs,
            "python_thread_stacks": thread_stacks,
            "windows_event_log": win_event,
            "last_webgl_telemetry": cls._last_telemetry,
            "recent_gl_errors": cls._recent_gl_errors,
        }

        cls.write_report(report)
        return report

    @classmethod
    def write_report(cls, report: dict[str, Any]) -> None:
        """
        Writes last crash reports and history archives exclusively to .logs/.overseer/dash:
          - Latest: .logs/.overseer/dash/last/last_crash_report.{json,md}
          - History: .logs/.overseer/dash/crash_report_YYYYMMDD_HHMMSS.{json,md}
        """
        REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        LAST_REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        DUMPS_DIR.mkdir(parents=True, exist_ok=True)

        timestamp = time.strftime("%Y%m%d_%H%M%S")
        json_text = json.dumps(report, indent=2, default=str)
        md = cls._format_markdown_report(report)

        try:
            with open(LAST_REPORT_JSON, "w", encoding="utf-8") as f:
                f.write(json_text)
            with open(LAST_REPORT_MD, "w", encoding="utf-8") as f:
                f.write(md)

            archive_json = REPORTS_DIR / f"crash_report_{timestamp}.json"
            archive_md = REPORTS_DIR / f"crash_report_{timestamp}.md"
            with open(archive_json, "w", encoding="utf-8") as f:
                f.write(json_text)
            with open(archive_md, "w", encoding="utf-8") as f:
                f.write(md)
        except Exception as e:
            logger.warning(f"[Overseer] Could not write reports to {REPORTS_DIR}: {e}")

        logger.critical(f"\n{'='*70}\n[OVERSEER ROOT CAUSE ANALYSIS GENERATED]\n{LAST_REPORT_MD}\n{'='*70}\n")

    @staticmethod
    def _format_markdown_report(report: dict[str, Any]) -> str:
        exc_name = report.get("exception_name", "N/A")
        exc_hex = report.get("exit_code_hex") or report.get("exception_code_hex", "N/A")
        fault_mod = report.get("faulting_module") or report.get("windows_event_log", {}).get("Faulting module name", "Unknown")
        fault_off = report.get("fault_offset") or report.get("windows_event_log", {}).get("Fault offset", "Unknown")

        origin = report.get("deduced_origin", {})
        origin_title = origin.get("origin_title", "Unclassified Native Exception")
        origin_confidence = origin.get("confidence", "MEDIUM")
        origin_trigger = origin.get("triggering_event", "N/A")
        origin_mechanism = origin.get("failure_mechanism", report.get("explanation", "N/A"))
        origin_remedy = origin.get("targeted_remedy", "")

        telemetry = report.get("last_webgl_telemetry", {})
        gpu_info = telemetry.get("gpu", {})
        breadcrumbs = report.get("flight_recorder", [])
        thread_stacks = report.get("python_thread_stacks", [])

        # Build Flight Recorder Markdown Table
        now = time.time()
        table_rows = []
        for b in breadcrumbs[-15:]:
            ts = b.get("timestamp", 0)
            rel_sec = f"{ts - now:+.2f}s" if ts > 0 else "N/A"
            src = b.get("source", "app")
            cat = b.get("category", "event")
            action = b.get("action", "")
            target = b.get("target") or b.get("value") or ""
            if b.get("target") and b.get("value"):
                target = f"{b.get('target')} ({b.get('value')})"
            if b.get("durationMs"):
                target += f" [{b.get('durationMs')}ms]"
            table_rows.append(f"| `{rel_sec}` | `{src}` | `{cat}` | {action} | {target} |")

        flight_table = "\n".join(table_rows) if table_rows else "| No recent flight events recorded | - | - | - | - |"

        # Build Thread Stacks Section
        stack_lines = []
        for t in thread_stacks:
            cur_marker = " ◀ CURRENT / CRASHING THREAD" if t.get("is_current") else ""
            stack_lines.append(f"### Thread `{t.get('thread_name')}` (ID: `{t.get('thread_id')}`){cur_marker}")
            frames = t.get("frames", [])
            if frames:
                stack_lines.append("```python")
                stack_lines.append("\n".join(frames))
                stack_lines.append("```")
            else:
                stack_lines.append("_No Python frame available (native/idle worker)_")
            stack_lines.append("")
        thread_content = "\n".join(stack_lines) if stack_lines else "_No active Python threads dumped._"

        md_lines = [
            "# 🚨 A.Y.U. Overseer - Crash Root Cause Analysis (RCA)",
            "",
            f"**Timestamp**: `{report.get('timestamp')}`  ",
            f"**Event Type**: `{report.get('event_type')}`  ",
            f"**Exception Code**: `{exc_hex}` ({exc_name})  ",
            f"**Faulting Module**: `{fault_mod}` at offset `{fault_off}`  ",
            "",
            "---",
            "",
            "## 🎯 1. Crash Origin & Root Cause Diagnosis",
            f"- **Deduced Origin**: **{origin_title}**",
            f"- **Confidence Level**: `{origin_confidence}`",
            f"- **Triggering Action**: `{origin_trigger}`",
            "",
            "### Failure Mechanism",
            f"{origin_mechanism}",
            "",
            "---",
            "",
            "## ⏱️ 2. Flight Recorder: Last User Interactions & Timeline",
            "| Time (rel) | Source | Category | Action / Event | Target / Detail |",
            "| :--- | :--- | :--- | :--- | :--- |",
            flight_table,
            "",
            "---",
            "",
            "## 🧵 3. Active Python Thread Call Stacks",
            thread_content,
            "",
            "---",
            "",
            "## 🖥️ 4. Last Known WebGL 2 GPU State (Telemetry)",
            f"- **GPU Vendor**: `{gpu_info.get('unmasked_vendor', 'Unknown')}`",
            f"- **GPU Renderer**: `{gpu_info.get('unmasked_renderer', 'Unknown')}`",
            f"- **Context State**: `{telemetry.get('context_state', 'Unknown')}`",
            f"- **Active Preset**: `{telemetry.get('preset', 'Unknown')}`",
            f"- **FPS / Frame Count**: `{telemetry.get('fps', 0)} FPS` / `Frame #{telemetry.get('frameCount', 0)}`",
            f"- **Draw Calls per Frame**: `{telemetry.get('drawCalls', 0)}`",
            "",
            "---",
            "",
            "## 📋 5. Windows Event Log Details",
            "```text",
            report.get("windows_event_log", {}).get("raw_message", "No recent Windows Application Error recorded."),
            "```",
            "",
            "---",
            "",
            "## 🛠️ 6. Targeted Remediation Plan",
            origin_remedy or (
                "1. Check the flight recorder timeline above to identify the triggering UI action.\n"
                "2. Ensure all background audio worker threads are decoupled before stream re-routing.\n"
                "3. Enforce `--disable-zero-copy` and `--use-angle=d3d11` in `window.py`."
            ),
            "",
            "---",
            "*Generated automatically by A.Y.U. Overseer Diagnostic Engine.*"
        ]
        return "\n".join(md_lines)
