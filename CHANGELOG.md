# Changelog

All notable changes to **A.Y.U.** pushed to GitHub (`AyuGod/ayu`, branch `master`) are documented in this file.

---

## [2026-12-03]

### Fixed — Windows COM / `comtypes` Startup Race Condition (`58285be`)
**Root Cause:** During dashboard startup (`run_dts.py` → `launch_dash` → `speech_worker`), the main thread imported `pycaw` inside `detect_headphone_in_use()` while the background `CallWatcher` thread simultaneously imported `pywinauto` inside a Win32 `EnumDesktopWindows` C callback (`enum_cb`) when scanning Discord windows. Concurrent first-time `comtypes` metaclass/vtable generation and COM initialization across threads caused a native Windows access violation (`0xC0000005`).

- **Added** [`src/core/com_guard.py`](src/core/com_guard.py):
  - Introduced process-wide reentrant `COM_INIT_LOCK` (`threading.RLock`) and `com_initialized()` context manager (`comtypes.CoInitialize()` / `CoUninitialize()` on Windows) to serialize COM/`comtypes`/`pycaw`/`pywinauto` initialization across threads.
- **Modified** [`src/actions/call_assistant.py`](src/actions/call_assistant.py):
  - Removed `pywinauto.Application` import and UIA inspection from inside the `EnumDesktopWindows` C callback (`enum_cb`).
  - `enum_cb` now collects lightweight `(hwnd, title, pname)` Discord candidates; UIA inspection runs **after** `EnumDesktopWindows` returns, guarded by `com_initialized()`.
  - Extracted `_make_detected()` helper inside `_poll_active_call_windows()`.
- **Modified** [`src/speech/audio_devices.py`](src/speech/audio_devices.py):
  - Wrapped `pycaw` `AudioUtilities.GetSpeakers()` and endpoint property inspection in `detect_headphone_in_use()` with `with com_initialized():`.
- **Added** [`tests/test_com_guard_concurrency.py`](tests/test_com_guard_concurrency.py):
  - Added 4-thread barrier stress test concurrently invoking `detect_headphone_in_use()` and `CallWatcher._poll_active_call_windows()`, plus reentrant lock verification.

---

### Changed — Self-Registering Tool Architecture & Cleanup (`8781b41`, `279043d`)
Refactored AYU's centralized tool registry (`voice_tools.py` + `dev_tools.py` + monolithic `dispatcher.py` `if/elif` chains) into a **Hermes-style self-registering architecture** while keeping `src/tools/mcp/` completely intact (`275` MCP tools + `38` built-in/private tools = `313` total tools).

#### 1. Cycle-Safe Core Registry
- **Added** [`src/tools/registry/registry.py`](src/tools/registry/registry.py):
  - Defined `ToolEntry` dataclass and thread-safe `ToolRegistry` singleton (`registry`), uniting canonical schema, execution handler, `scope` (`voice`, `dev`, `all`), `toolset`, `source`, `behavior`, and optional `check_fn` availability probes.
  - Enforced cycle-safe import graph: `registry.py` imports no tool modules, `tool.py`, or `dispatcher.py`.
  - Added `discover_builtin_tools()` to deterministically load `_BUILTIN_TOOL_MODULES` and private extensions.
- **Modified** [`src/tools/registry/__init__.py`](src/tools/registry/__init__.py):
  - Switched package exports to lazy `__getattr__` resolution with an explicit static `__all__` list so importing `tools.registry.registry` never eagerly pulls in `tool.py` or `dispatcher.py`.

#### 2. Modular Self-Registering Built-in Tools (`src/tools/builtins/`)
Moved schemas and execution handlers together into cohesive, self-registering modules:
- **Added** [`src/tools/builtins/__init__.py`](src/tools/builtins/__init__.py)
- **Added** [`src/tools/builtins/file_tools.py`](src/tools/builtins/file_tools.py) — `read_file`, `write_file`, `edit_file`, `search_files`, `locate_file`, `patch_files`, `workspace_checkpoint`
- **Added** [`src/tools/builtins/exec_tools.py`](src/tools/builtins/exec_tools.py) — `bash__run_script`, `python__run_script`, `manage_process`, `ayu_exec_code`
- **Added** [`src/tools/builtins/web_tools.py`](src/tools/builtins/web_tools.py) — `search_web`
- **Added** [`src/tools/builtins/clarify_tool.py`](src/tools/builtins/clarify_tool.py) — `clarify`
- **Added** [`src/tools/builtins/memory_tools.py`](src/tools/builtins/memory_tools.py) — `save_memory`, `recall_memory`, `manage_commitment`
- **Added** [`src/tools/builtins/system_tools.py`](src/tools/builtins/system_tools.py) — `set_focus_mode`, `system_status`, `screen_process`, `undo`, `spawn_dev_agent`, `open_app`, `device_location`, `call_assistant`, `study_guard`
- **Added** [`src/tools/builtins/globe_tools.py`](src/tools/builtins/globe_tools.py) — `map_imagery`, `open_globe`, `track_satellites`, `globe_control`, `focus_satellite`
- **Added** [`src/tools/builtins/social_tools.py`](src/tools/builtins/social_tools.py) — `instagram_mcp`
- **Moved** [`src/tools/builtins/env_config_tool.py`](src/tools/builtins/env_config_tool.py) (from `src/tools/registry/env_config_tool.py`) — self-registers `configure_env`

#### 3. Registry, Dispatcher, Router & Private Bridge Updates
- **Modified** [`src/tools/registry/private/__init__.py`](src/tools/registry/private/__init__.py):
  - Automatically bridges discovered `src/tools/registry/private/*.py` tools (`dronzer_*`) into `registry` (`source="private"`).
- **Modified** [`src/tools/registry/tool.py`](src/tools/registry/tool.py):
  - Queries `registry.list_entries()` instead of static definition lists; preserves Gemini/OpenAI schema formatting, `deferred_router`, `toolroute` mirror annotations, and MCP tool injection.
- **Modified** [`src/tools/registry/dispatcher.py`](src/tools/registry/dispatcher.py):
  - Slimmed from ~1,506 lines to ~370 lines by removing inline voice handlers and `DEV_TOOL_NAMES`/`VOICE_TOOL_NAMES` routing branches; dispatches all built-in and private tools uniformly via `registry.get_handler(...)` while preserving `BRIDGE_TOOL_NAMES`, `pre_flight_intercept`, `LearningEngine`, `CognitiveBridge`, `toolroute` MCP fallback, and `micro_reflect_and_heal`.
- **Modified** [`src/tools/registry/toolroute.py`](src/tools/registry/toolroute.py):
  - Updated `auto_discover_mirror_routes()` to scan `registry.list_entries()` directly.
- **Deleted** (`279043d`):
  - Removed legacy `src/tools/registry/voice_tools.py`, `src/tools/registry/dev_tools.py`, and duplicate `src/tools/registry/env_config_tool.py` (all backward-compatibility shims removed).

#### 4. Type-Check Cleanup, Guard Script & Tests
- **Added** [`scripts/check_tool_discovery.py`](scripts/check_tool_discovery.py) — verifies cycle safety and that all `src/tools/builtins/*.py` modules calling `registry.register` are listed in `_BUILTIN_TOOL_MODULES`.
- **Modified** [`src/tools/registry/arg_validator.py`](src/tools/registry/arg_validator.py), [`src/tools/registry/bg_process_registry.py`](src/tools/registry/bg_process_registry.py), [`src/tools/registry/deferred_router.py`](src/tools/registry/deferred_router.py), [`src/tools/registry/runtime_utils.py`](src/tools/registry/runtime_utils.py) — resolved `pyrefly` warnings (`0` errors / `0` un-suppressed warnings in `src/tools/registry`).
- **Modified** [`tests/test_tool_registry.py`](tests/test_tool_registry.py), [`tests/test_tool_search_deferral.py`](tests/test_tool_search_deferral.py), [`tests/test_live_tool_grounding.py`](tests/test_live_tool_grounding.py) — updated imports for the new structure and added `TestSelfRegisteringRegistry` tests.

---

## [2026-12-02]

### Changed — Toolchain, Launcher Consolidation & Documentation
- **`725dff1`**: Pin Python version (`.python-version`) and update `pyproject.toml` / `uv.lock`.
- **`7c88562`**: Consolidate launcher into `src/.launcher` and update dependencies (`README.md`, `pyproject.toml`, `requirements.txt`, `run_dts.py`, `uv.lock`, launcher tests).
- **`23a4aee`**: Update dashboard, speech, bootstrap voice enrollment (`tests/test_bootstrap_voice_enroll.py`), and GitHub configuration.
- **`3b180ea`**: Add GitHub issue forms, PR template, `CODEOWNERS`, and CI workflow (`.github/`).
- **`ed392b2`**: Fix GitHub MathJax rendering and expand `docs/AYU_COGNITIVE_PAPER.md` with the 7-layer cascade.

