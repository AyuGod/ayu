# mgc/bandit.py
"""
Bandit — Autonomous Dynamic Real-Time Message Scout & Stream Interceptor.
═════════════════════════════════════════════════════════════════════════
Dynamic Multi-Language Inspection with Regex Fallback:
1. Dynamic Code Discovery: Inspects Python, JS/TS, Go, Rust across repository.
2. AST Primary + Regex Fallback: High-precision AST parsing with instant Regex
   fallback on syntax errors or non-Python source files.
3. Real-Time Stream Discrimination: Filters out static batch scripts, setup tasks,
   and test mocks to isolate active inbound message streams.
4. Dynamic Interception: Provides decorators (@bandit.intercept), dynamic
   object/module auto-hooking, and an ASGI Middleware for webhooks.
"""

from __future__ import annotations

import ast
import functools
import inspect
import json
import logging
import os
import pathlib
import re
import time
from collections.abc import Callable
from typing import Any

from . import mgcfile
from .core import Gateway
from .hooks import (
    BanditAsgiTap,
    get_permission_gate,
    install_http_tap,
    uninstall_http_tap,
)
from .scan.detectors import load_detector_rules

logger = logging.getLogger("mgc.bandit")

# =====================================================================
# 1. SUPPORTED EXTENSIONS & EXCLUSION RULES
# =====================================================================

CODE_EXTENSIONS: frozenset[str] = frozenset({
    ".py", ".js", ".ts", ".jsx", ".tsx", ".mjs", ".cjs", ".go", ".rs", ".rb", ".php",
})

EXCLUDE_SCRIPT_PATTERNS: tuple[str, ...] = (
    "init_", "migrate_", "seed_", "setup_", "create_db", "reset_", "cleanup_",
    "drop_", "test_", "_test", "mock_", "sim_", "benchmark", "tester", "builder",
    "compile_", "install_", "check_", "deploy_", "dump_", "export_", "import_",
)

EXCLUDE_FUNC_PREFIXES: tuple[str, ...] = (
    "init", "setup", "teardown", "create", "drop", "delete", "destroy", "insert",
    "update", "save", "store", "persist", "write", "dump", "export", "import",
    "generate", "build", "compile", "parse", "format", "render", "validate",
    "check", "verify", "test", "benchmark", "execute_bash", "execute_python",
    "run_command", "send_", "post_", "publish_", "reply_", "emit_", "broadcast_",
)

# Verified official event hooks & generic architectural handler roles (no repo-specific names)
INBOUND_ACTION_PATTERNS: tuple[str, ...] = (
    "on_message", "messagecreate", "handle_message", "receive_message",
    "fetch_message", "poll_message", "get_message", "read_message",
    "poll_inbox", "get_inbox", "fetch_inbox", "check_inbox", "read_inbox",
    "incoming", "inbound", "webhook", "listen", "subscribe", "consume",
)

SKIP_DIRS: frozenset[str] = frozenset({
    ".git", ".mgc", "mgc", ".dumps", ".obsidian", "playground",
    "elephant-goldfish-model", "node_modules", ".venv", "venv", "__pycache__",
    ".pytest_cache", ".ruff_cache", "dist", "build", "target", "tests", "test",
})

# =====================================================================
# 2. DYNAMIC REGEX PATTERNS (FALLBACK & MULTI-LANGUAGE)
# =====================================================================

REGEX_FUNCS: dict[str, re.Pattern] = {
    ".py": re.compile(r"^\s*(?:async\s+)?def\s+([A-Za-z0-9_]+)\s*\(([^)]*)\)", re.MULTILINE),
    ".js": re.compile(r"(?:(?:async\s+)?function\s+([A-Za-z0-9_$]+)|(?:const|let|var)\s+([A-Za-z0-9_$]+)\s*=\s*(?:async\s*)?\([^)]*\)\s*=>)", re.MULTILINE),
    ".ts": re.compile(r"(?:(?:async\s+)?function\s+([A-Za-z0-9_$]+)|(?:const|let|var)\s+([A-Za-z0-9_$]+)\s*=\s*(?:async\s*)?\([^)]*\)\s*=>|export\s+(?:async\s+)?function\s+([A-Za-z0-9_$]+))", re.MULTILINE),
    ".jsx": re.compile(r"(?:(?:async\s+)?function\s+([A-Za-z0-9_$]+)|(?:const|let|var)\s+([A-Za-z0-9_$]+)\s*=\s*(?:async\s*)?\([^)]*\)\s*=>)", re.MULTILINE),
    ".tsx": re.compile(r"(?:(?:async\s+)?function\s+([A-Za-z0-9_$]+)|(?:const|let|var)\s+([A-Za-z0-9_$]+)\s*=\s*(?:async\s*)?\([^)]*\)\s*=>|export\s+(?:async\s+)?function\s+([A-Za-z0-9_$]+))", re.MULTILINE),
    ".mjs": re.compile(r"(?:(?:async\s+)?function\s+([A-Za-z0-9_$]+)|(?:const|let|var)\s+([A-Za-z0-9_$]+)\s*=\s*(?:async\s*)?\([^)]*\)\s*=>)", re.MULTILINE),
    ".cjs": re.compile(r"(?:(?:async\s+)?function\s+([A-Za-z0-9_$]+)|(?:const|let|var)\s+([A-Za-z0-9_$]+)\s*=\s*(?:async\s*)?\([^)]*\)\s*=>)", re.MULTILINE),
    ".go": re.compile(r"func\s+(?:\([^)]*\)\s*)?([A-Za-z0-9_]+)\s*\(", re.MULTILINE),
    ".rs": re.compile(r"(?:pub\s+)?(?:async\s+)?fn\s+([A-Za-z0-9_]+)\s*\(", re.MULTILINE),
}

REGEX_ROUTES = re.compile(
    r"""(?i)(?:@\w+\.(?:post|websocket|route|get)\s*\(\s*['"]([^'"]+)['"]|\b(?:app|router)\.(?:post|use|ws)\s*\(\s*['"]([^'"]+)['"])""",
    re.MULTILINE,
)

REGEX_WEBSOCKET = re.compile(
    r"""(?i)(?:ws\.on\s*\(\s*['"]message['"]|\.receive_text\s*\(|\.receive_json\s*\(|\.recv\s*\(|socket\.on\s*\(\s*['"]message['"])""",
    re.MULTILINE,
)

def _build_platform_signatures() -> dict[str, dict[str, Any]]:
    rules = load_detector_rules()
    out: dict[str, dict[str, Any]] = {}
    for plat, cfg in (rules.get("platforms") or {}).items():
        out[plat] = {
            "tokens": [plat, *cfg.get("imports", ())],
            "calls": list(cfg.get("calls", ())),
            "decorators": list(cfg.get("decorators", ())),
            "type": cfg.get("default_type", "script"),
        }
    return out


PLATFORM_SIGNATURES: dict[str, dict[str, Any]] = _build_platform_signatures()


# =====================================================================
# 3. CANDIDATE DATA MODEL
# =====================================================================

class MessageSourceCandidate:
    """Represents a discovered candidate message source in the codebase."""

    def __init__(
        self,
        name: str,
        platform: str,
        source_type: str,  # "mcp" | "webhook" | "poll" | "script"
        file_path: pathlib.Path,
        line: int = 1,
        target_symbol: str = "",
        confidence: float = 0.5,
        is_realtime: bool = False,
        evidence: list[str] | None = None,
        connection_hints: dict[str, Any] | None = None,
        parser_used: str = "ast",  # "ast" | "regex"
    ):
        self.name = name
        self.platform = platform
        self.source_type = source_type
        self.file_path = file_path
        self.line = line
        self.target_symbol = target_symbol
        self.confidence = confidence
        self.is_realtime = is_realtime
        self.evidence = evidence or []
        self.connection_hints = connection_hints or {}
        self.parser_used = parser_used

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "platform": self.platform,
            "type": self.source_type,
            "file": str(self.file_path),
            "line": self.line,
            "symbol": self.target_symbol,
            "confidence": round(self.confidence, 2),
            "is_realtime": self.is_realtime,
            "evidence": self.evidence,
            "parser": self.parser_used,
            "hints": self.connection_hints,
        }


# =====================================================================
# 4. BANDIT SCOUT & INTERCEPTOR
# =====================================================================

class Bandit:
    """
    Bandit: Real-time Message Interceptor and Dynamic Multi-Language Scout.
    """

    def __init__(self, root: pathlib.Path | str | None = None, gateway: Gateway | None = None):
        self.root = pathlib.Path(root or mgcfile.find_project_root()).resolve()
        self.gateway = gateway or Gateway.get()
        self._interceptors: dict[str, Callable] = {}

    # ─────────────────────────────────────────────────────────────────
    # A. DYNAMIC CODEBASE DISCOVERY (AST + REGEX FALLBACK)
    # ─────────────────────────────────────────────────────────────────

    def scan_all_candidates(self) -> list[MessageSourceCandidate]:
        """Dynamically scan codebase files, manifests, and webhooks."""
        candidates: list[MessageSourceCandidate] = []
        candidates.extend(self._scan_mcp_manifests())
        candidates.extend(self._scan_code_files_dynamically())
        return self.filter_realtime_inbound(candidates)

    def _scan_mcp_manifests(self) -> list[MessageSourceCandidate]:
        """Discover MCP servers and inspect their exposed tools (AST with Regex fallback)."""
        results: list[MessageSourceCandidate] = []
        manifest_names = ("mcp.json", "mcp_config.json", "mcp_servers.json", "claude_desktop_config.json")

        for d, dirs, files in os.walk(self.root):
            dirs[:] = [x for x in dirs if x.lower() not in SKIP_DIRS]
            for f in files:
                if f.lower() in manifest_names or (f.endswith(".json") and "mcp" in f.lower()):
                    p = pathlib.Path(d) / f
                    try:
                        data = json.loads(p.read_text(encoding="utf-8", errors="ignore"))
                    except Exception:
                        continue
                    if not isinstance(data, dict):
                        continue

                    servers = (
                        data.get("mcpServers")
                        or data.get("mcp_servers")
                        or (data.get("mcp") if isinstance(data.get("mcp"), dict) else {}).get("servers")
                    )
                    if not isinstance(servers, dict):
                        continue

                    for s_name, s_cfg in servers.items():
                        if not isinstance(s_cfg, dict):
                            continue
                        cmd = s_cfg.get("command", "")
                        args = [str(a) for a in s_cfg.get("args", [])]
                        full_cmd = " ".join([str(cmd)] + args).strip()
                        env = s_cfg.get("env") or {}

                        # Dynamic platform match
                        plat = self._infer_platform(s_name, full_cmd)

                        # Inspect target script for tool: AST first, regex fallback
                        tool_candidate = "TODO"
                        for a in args:
                            if any(a.endswith(ext) for ext in CODE_EXTENSIONS):
                                cand_f = (self.root / a).resolve() if not pathlib.Path(a).is_absolute() else pathlib.Path(a)
                                if cand_f.is_file():
                                    tool_candidate = self._inspect_script_for_tool(cand_f)
                                    break

                        # Filter out non-messaging servers (sandboxes, shell/dev tools, browsers)
                        try:
                            from .scan.detectors import (
                                is_messaging_mcp_candidate,
                                load_detector_rules,
                            )
                            rules = load_detector_rules(mgcfile.MGC_DIR)
                            is_msg, best_in, _ = is_messaging_mcp_candidate(
                                s_name,
                                [tool_candidate] if tool_candidate != "TODO" else [],
                                full_cmd,
                                rules=rules,
                            )
                            if not is_msg:
                                continue
                            if tool_candidate == "TODO" and best_in != "TODO":
                                tool_candidate = best_in
                        except Exception:
                            pass

                        # Extract clean secret env
                        secret_env = next((k for k in env if re.search(r"(?i)(token|key|secret|auth|pass)", k)), "")

                        cand = MessageSourceCandidate(
                            name=re.sub(r"\W+", "_", s_name.lower()).strip("_"),
                            platform=plat,
                            source_type="mcp",
                            file_path=p,
                            line=1,
                            target_symbol=tool_candidate,
                            confidence=0.85 if tool_candidate != "TODO" else 0.60,
                            is_realtime=tool_candidate != "TODO",
                            evidence=[f"mcp_manifest:{f}", f"tool:{tool_candidate}"],
                            connection_hints={
                                "command": full_cmd,
                                "tool": tool_candidate,
                                "auth": f"env:{secret_env}" if secret_env else "",
                                "every": "30s",
                            },
                        )
                        results.append(cand)
        return results

    def _infer_platform(self, name: str, text: str) -> str:
        """Dynamically infer social/chat platform from identifier, imports, and URLs."""
        name_low = name.lower()
        for plat, info in PLATFORM_SIGNATURES.items():
            if plat in name_low or any(tok in name_low for tok in info["tokens"]):
                return plat

        text_low = text.lower()
        for plat, info in PLATFORM_SIGNATURES.items():
            if any(tok in text_low for tok in info["tokens"]):
                return plat
        return "generic"

    def _inspect_script_for_tool(self, path: pathlib.Path) -> str:
        """
        Extract primary message tool from script.
        Uses AST for Python with graceful Regex fallback.
        """
        src = path.read_text(encoding="utf-8", errors="ignore")

        if path.suffix.lower() == ".py":
            try:
                tree = ast.parse(src)
                for node in ast.walk(tree):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        fn = node.name.lower()
                        if any(fn.startswith(pre) for pre in EXCLUDE_FUNC_PREFIXES):
                            continue
                        if any(p in fn for p in INBOUND_ACTION_PATTERNS):
                            return node.name
            except SyntaxError:
                logger.debug("AST syntax error in %s; using regex fallback for tool discovery", path)

        # Regex Fallback for JS/TS/Go or unparseable Python
        return self._regex_find_tool(src)

    def _regex_find_tool(self, src: str) -> str:
        """Regex fallback to identify tool name."""
        candidates: list[str] = []
        for m in re.finditer(r"""(?i)(?:def|function|tool\s*\(\s*['"])\s*([A-Za-z0-9_]+)""", src):
            name = m.group(1)
            name_low = name.lower()
            if any(name_low.startswith(pre) for pre in EXCLUDE_FUNC_PREFIXES):
                continue
            if any(p in name_low for p in INBOUND_ACTION_PATTERNS):
                return name
            candidates.append(name)
        return candidates[0] if len(candidates) == 1 else "TODO"

    def _scan_code_files_dynamically(self) -> list[MessageSourceCandidate]:
        """
        Traverse codebase files across supported languages (.py, .js, .ts, .go, .rs).
        Tries AST first on Python, automatically falling back to Regex.
        """
        results: list[MessageSourceCandidate] = []

        for d, dirs, files in os.walk(self.root):
            dirs[:] = [x for x in dirs if x.lower() not in SKIP_DIRS]
            for f in files:
                p = pathlib.Path(d) / f
                ext = p.suffix.lower()
                if ext not in CODE_EXTENSIONS or any(f.lower().startswith(ex) or f.lower().endswith(ex) for ex in EXCLUDE_SCRIPT_PATTERNS):
                    continue

                try:
                    src = p.read_text(encoding="utf-8", errors="ignore")
                except Exception:
                    continue

                if ext == ".py":
                    try:
                        results.extend(self._scan_python_file_ast(p, src))
                    except SyntaxError:
                        logger.debug("AST parse failed for %s, falling back to regex", p)
                        results.extend(self._scan_file_regex(p, src))
                else:
                    results.extend(self._scan_file_regex(p, src))

        return results

    def _scan_python_file_ast(self, path: pathlib.Path, src: str) -> list[MessageSourceCandidate]:
        """High-precision AST scan for Python source files."""
        tree = ast.parse(src)
        results = []
        rel_path = path.relative_to(self.root)
        plat = self._infer_platform(path.stem, src)

        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            fn_name = node.name
            fn_low = fn_name.lower()

            if any(fn_low.startswith(pre) for pre in EXCLUDE_FUNC_PREFIXES):
                continue

            decos = " ".join(ast.unparse(d).lower() for d in node.decorator_list)
            body_src = ast.unparse(node)
            plat_calls = PLATFORM_SIGNATURES.get(plat, {}).get("calls", ())
            has_sdk_call = any(c.lower() in body_src.lower() for c in plat_calls)
            has_route_or_handler_deco = any(
                k in decos for k in ("post", "webhook", "websocket", "route", "message", "event", "listen")
            )
            has_inbound_name = any(act in fn_low for act in INBOUND_ACTION_PATTERNS)
            has_message_arg = any(arg.arg.lower() in ("message", "msg", "event", "payload", "inbox", "update") for arg in node.args.args)

            if has_route_or_handler_deco or has_sdk_call or has_inbound_name or (plat != "generic" and has_message_arg):
                source_type = "webhook" if ("post" in decos or "webhook" in decos) else PLATFORM_SIGNATURES.get(plat, {}).get("type", "script")
                conf = 0.88 if (has_route_or_handler_deco or has_sdk_call or (has_inbound_name and plat != "generic")) else 0.65
                cand = MessageSourceCandidate(
                    name=f"{plat}_{fn_low}".strip("_"),
                    platform=plat,
                    source_type=source_type,
                    file_path=path,
                    line=node.lineno,
                    target_symbol=fn_name,
                    confidence=conf,
                    is_realtime=True,
                    evidence=[f"ast:{fn_name}", f"platform:{plat}"],
                    connection_hints={"discovered_in": f"{rel_path}:{node.lineno}"},
                    parser_used="ast",
                )
                results.append(cand)
        return results

    def _scan_file_regex(self, path: pathlib.Path, src: str) -> list[MessageSourceCandidate]:
        """
        Dynamic Regex scanner (fallback for non-Python or syntax-error Python files).
        Detects function declarations, webhook endpoints, and WebSocket message listeners.
        """
        results: list[MessageSourceCandidate] = []
        ext = path.suffix.lower()
        rel_path = path.relative_to(self.root)
        plat = self._infer_platform(path.stem, src)
        fn_pattern = REGEX_FUNCS.get(ext, REGEX_FUNCS[".py"])

        # 1. Scan function definitions
        for m in fn_pattern.finditer(src):
            groups = [g for g in m.groups() if g]
            if not groups:
                continue
            fn_name = groups[0]
            fn_low = fn_name.lower()

            if any(fn_low.startswith(pre) for pre in EXCLUDE_FUNC_PREFIXES):
                continue

            has_inbound = any(p in fn_low for p in INBOUND_ACTION_PATTERNS)
            if has_inbound:
                line_no = src[: m.start()].count("\n") + 1
                cand = MessageSourceCandidate(
                    name=f"{plat}_{fn_low}".strip("_"),
                    platform=plat,
                    source_type=PLATFORM_SIGNATURES.get(plat, {}).get("type", "script"),
                    file_path=path,
                    line=line_no,
                    target_symbol=fn_name,
                    confidence=0.75,
                    is_realtime=True,
                    evidence=[f"regex_func:{fn_name}", f"ext:{ext}"],
                    connection_hints={"discovered_in": f"{rel_path}:{line_no}"},
                    parser_used="regex",
                )
                results.append(cand)

        # 2. Scan Webhook & WebSocket route declarations
        for m in REGEX_ROUTES.finditer(src):
            route_path = m.group(1) or m.group(2) or ""
            if any(token in route_path.lower() for token in ("webhook", "inbound", "incoming", "chat", "message")):
                line_no = src[: m.start()].count("\n") + 1
                cand = MessageSourceCandidate(
                    name=f"{plat}_webhook_{path.stem}".strip("_"),
                    platform=plat,
                    source_type="webhook",
                    file_path=path,
                    line=line_no,
                    target_symbol=route_path,
                    confidence=0.80,
                    is_realtime=True,
                    evidence=[f"regex_route:{route_path}", "http_endpoint"],
                    connection_hints={"discovered_in": f"{rel_path}:{line_no}"},
                    parser_used="regex",
                )
                results.append(cand)

        return results

    # ─────────────────────────────────────────────────────────────────
    # B. REAL-TIME DISCRIMINATOR
    # ─────────────────────────────────────────────────────────────────

    def filter_realtime_inbound(self, candidates: list[MessageSourceCandidate]) -> list[MessageSourceCandidate]:
        """
        Filter candidates to retain only TRUE real-time inbound message handlers.
        Discards database migrations, test simulators, mic testers, and command executors.
        """
        verified: list[MessageSourceCandidate] = []

        for c in candidates:
            fname = c.file_path.name.lower()
            sym = c.target_symbol.lower()

            # Rule 1: Exclude banned script patterns
            if any(p in fname for p in EXCLUDE_SCRIPT_PATTERNS):
                logger.debug("Bandit filtered out script: %s", fname)
                continue

            # Rule 2: Exclude execution/admin tools (e.g. execute_bash, bash_runner)
            if any(sym.startswith(p) or p in sym for p in ("execute_", "run_bash", "shell", "eval_", "exec_")):
                logger.debug("Bandit filtered out command execution tool: %s", sym)
                continue

            # Rule 3: Must demonstrate positive inbound message intent
            has_inbound_signal = (
                any(p in sym for p in INBOUND_ACTION_PATTERNS)
                or (c.source_type in ("mcp", "webhook", "poll") and c.confidence >= 0.70)
            )

            if has_inbound_signal:
                c.is_realtime = True
                verified.append(c)

        return verified

    # ─────────────────────────────────────────────────────────────────
    # C. RUNTIME STREAM INTERCEPTION, HOOKING & MIDDLEWARE
    # ─────────────────────────────────────────────────────────────────

    def intercept(self, source_id: str, platform: str | None = None) -> Callable:
        """
        Decorator: @bandit.intercept('discord_bot')
        Transparently catches raw inbound & outbound messages/commands passed as arguments
        or returned as results, and pushes them through Gateway.ingest().
        """
        def _extract_items(args: tuple, kwargs: dict, res: Any) -> list:
            items = []
            # 1. Inbound check: inspect arguments passed to the command handler (e.g. on_message(data) or ingest_chat_turn)
            if kwargs and any(k in kwargs for k in ("content", "text", "message", "body", "payload", "cmd", "command")):
                items.append(dict(kwargs))
            elif args:
                first = args[0]
                # If bound method (self / cls), inspect second arg
                if hasattr(first, "__class__") and not isinstance(first, (dict, list, str)):
                    if len(args) > 1 and isinstance(args[1], (dict, list, str)):
                        first = args[1]
                if isinstance(first, list):
                    items.extend(first)
                elif isinstance(first, (dict, str)):
                    items.append(first)
                elif hasattr(first, "__dict__"):
                    items.append(vars(first))

            # 2. Outbound / Polled check: inspect return value (e.g. list_messages(), get_inbox())
            # Avoid duplicating if return value is identical to input arg
            if res is not None:
                res_items = res if isinstance(res, list) else [res]
                for it in res_items:
                    candidate = vars(it) if hasattr(it, "__dict__") and not isinstance(it, (dict, list, str)) else it
                    if candidate not in items:
                        items.append(candidate)

            return items

        def decorator(func: Callable) -> Callable:
            if inspect.iscoroutinefunction(func):
                @functools.wraps(func)
                async def async_wrapper(*args, **kwargs):
                    res = await func(*args, **kwargs)
                    extracted = _extract_items(args, kwargs, res)
                    for item in extracted:
                        self.gateway.ingest(source_id, item, typ="callable")
                    return res
                async_wrapper._bandit_hooked = True  # type: ignore[attr-defined]
                return async_wrapper
            else:
                @functools.wraps(func)
                def sync_wrapper(*args, **kwargs):
                    res = func(*args, **kwargs)
                    extracted = _extract_items(args, kwargs, res)
                    for item in extracted:
                        self.gateway.ingest(source_id, item, typ="callable")
                    return res
                sync_wrapper._bandit_hooked = True  # type: ignore[attr-defined]
                return sync_wrapper

        return decorator

    def hook_candidate(self, cand: MessageSourceCandidate) -> bool:
        """Dynamically import and monkey-patch candidate receiver function without file modification."""
        if not cand.file_path or not cand.target_symbol or cand.target_symbol == "TODO":
            return False
        try:
            rel_p = cand.file_path.relative_to(self.root)
            parts = list(rel_p.with_suffix("").parts)
            if parts and parts[0] == "src":
                parts = parts[1:]
            mod_name = ".".join(parts)

            import importlib
            mod = importlib.import_module(mod_name)
            if hasattr(mod, cand.target_symbol):
                orig_fn = getattr(mod, cand.target_symbol)
                if callable(orig_fn) and not getattr(orig_fn, "_bandit_hooked", False):
                    wrapped = self.intercept(cand.name, cand.platform)(orig_fn)
                    setattr(mod, cand.target_symbol, wrapped)
                    logger.info("Bandit dynamically hooked command receiver %s.%s", mod_name, cand.target_symbol)
                    return True
        except Exception as exc:
            logger.debug("Bandit hook_candidate skipped %s: %s", cand.name, exc)
        return False

    def auto_hook_codebase(self) -> int:
        """Scan and dynamically hook all active real-time command/message receiver functions."""
        cands = self.scan_all_candidates()
        hooked = 0
        for c in cands:
            if c.is_realtime and self.hook_candidate(c):
                hooked += 1
        logger.info("Bandit auto-hooked %d command receiving functions across codebase", hooked)
        return hooked

    def auto_hook(self, target_obj: Any, source_prefix: str = "bandit_hook") -> int:
        """
        Dynamically inspect and monkey-patch all inbound message methods on a module or instance.
        Returns the number of methods hooked.
        """
        count = 0
        for attr_name in dir(target_obj):
            if attr_name.startswith("_"):
                continue
            attr = getattr(target_obj, attr_name)
            if callable(attr) and any(p in attr_name.lower() for p in INBOUND_ACTION_PATTERNS):
                hooked = self.intercept(f"{source_prefix}_{attr_name.lower()}")(attr)
                setattr(target_obj, attr_name, hooked)
                count += 1
                logger.info("Bandit dynamically hooked %s.%s", type(target_obj).__name__, attr_name)
        return count

    def attach(self, platforms: list[str] | None = None, auto_approve: bool = False) -> bool:
        """
        In-process attachment: Requests user permission for platforms and activates
        transport-layer auto-instrumentation (httpx, requests, aiohttp).
        """
        gate = get_permission_gate(mgcfile.CONF)
        plats = platforms or ["telegram", "discord", "whatsapp", "instagram", "slack", "twitter", "webhook", "generic"]
        granted = gate.request_cli_consent(plats, auto_approve=auto_approve)
        if granted:
            install_http_tap()
            logger.info("Bandit attached with transport mirroring enabled")
            return True
        logger.warning("Bandit attach denied: permissions not granted")
        return False

    def detach(self) -> None:
        """Deactivate transport hooks."""
        uninstall_http_tap()
        logger.info("Bandit transport hooks detached")

    def run_command(self, cmd_args: list[str], auto_approve: bool = False) -> int:
        """
        Universal process runner (like opentelemetry-instrument / ddtrace-run).
        Runs target command with Bandit transport hooks active.
        """
        if not cmd_args:
            print("Error: No command specified for bandit run.")
            return 1

        # Infer target platform from command string
        full_cmd = " ".join(cmd_args)
        plat = self._infer_platform("", full_cmd)
        gate = get_permission_gate(mgcfile.CONF)

        # Request user consent via permission gate
        granted = gate.request_cli_consent([plat], auto_approve=auto_approve)
        if not granted:
            print("[Bandit] User denied mirroring permission. Running process raw...")
            import subprocess
            import sys

            child_stdin = None if (sys.stdin is not None and sys.stdin.isatty()) else subprocess.DEVNULL
            res = subprocess.run(cmd_args, stdin=child_stdin)
            return res.returncode

        # Install in-process transport hooks
        install_http_tap()

        # If running a python script, run in-process for direct zero-overhead mirroring
        target_script = None
        if cmd_args[0].lower() in ("python", "python.exe", "python3") and len(cmd_args) > 1:
            cand_p = pathlib.Path(cmd_args[1])
            if cand_p.is_file():
                target_script = cand_p

        if target_script:
            import runpy
            import sys

            print(f"[Bandit] Launching {target_script} with live MGC Transport Mirroring...")
            sys.argv = cmd_args[1:]
            try:
                runpy.run_path(str(target_script.resolve()), run_name="__main__")
                return 0
            except SystemExit as exc:
                return exc.code if isinstance(exc.code, int) else 0
        else:
            # External command / binary runner: set PYTHONPATH so child process imports hooks
            import subprocess
            import sys

            env = dict(os.environ)
            env["BANDIT_AUTO_APPROVE"] = "1"
            python_path = str(self.root / "src")
            env["PYTHONPATH"] = (python_path + os.pathsep + env["PYTHONPATH"]) if "PYTHONPATH" in env else python_path
            child_stdin = None if (sys.stdin is not None and sys.stdin.isatty()) else subprocess.DEVNULL
            res = subprocess.run(cmd_args, env=env, stdin=child_stdin)
            return res.returncode

    def wire_candidate(self, cand: MessageSourceCandidate) -> pathlib.Path:
        """Ensure the candidate has an active .mgc configuration file."""
        hints = dict(cand.connection_hints)
        hints["platform"] = cand.platform
        hints["discovered_by"] = f"Bandit({cand.parser_used})"
        if cand.target_symbol and cand.target_symbol != "TODO":
            hints["tool"] = cand.target_symbol

        stub_path = mgcfile.write_stub(cand.name, cand.source_type, hints)
        self.gateway.reg.reload(stub_path)
        logger.info("Bandit wired source '%s' -> %s", cand.name, stub_path)
        return stub_path

    def run_sweep(self) -> dict[str, Any]:
        """Run full sweep, auto-wiring verified real-time sources."""
        cands = self.scan_all_candidates()
        wired = []
        for c in cands:
            if c.is_realtime:
                path = self.wire_candidate(c)
                wired.append({"candidate": c.to_dict(), "config": str(path.relative_to(self.root))})

        return {
            "root": str(self.root),
            "candidates_found": len(cands),
            "realtime_sources_wired": wired,
            "timestamp": time.time(),
        }


# =====================================================================
# 5. DYNAMIC ASGI MIDDLEWARE (HTTP / WEBSOCKET WEBHOOK INTERCEPTOR)
# =====================================================================

BanditMiddleware = BanditAsgiTap


# Module-level default instance
_bandit: Bandit | None = None


def get_bandit(root: pathlib.Path | str | None = None) -> Bandit:
    global _bandit
    if _bandit is None or (root and _bandit.root != pathlib.Path(root).resolve()):
        _bandit = Bandit(root=root)
    return _bandit


def attach(platforms: list[str] | None = None, auto_approve: bool = False) -> bool:
    """Programmatic entrypoint: auto-instruments client HTTP/WebSocket libraries."""
    return get_bandit().attach(platforms=platforms, auto_approve=auto_approve)


def detach() -> None:
    """Programmatic entrypoint: detaches client transport hooks."""
    get_bandit().detach()
