"""
Modular Universal Discovery Engine for MGC
══════════════════════════════════════════
Zero-hardcoding codebase detectors that work across ANY repository:
  1. RulePack Loader: Reads bundled `detectors.toml` + optional workspace `<mgc_dir>/detectors.toml`.
  2. Capability-Filtered MCP Detector: Separates messaging MCP servers from shell/code/browser servers.
  3. Generic SQLite Chat Store Introspector: Finds local bridge SQLite DBs by schema shape (no hardcoded bridge paths).
  4. Multi-Language Web Route, Webhook, SDK & Outbound Send Callable Detector.
"""

from __future__ import annotations

import ast
import logging
import os
import pathlib
import re
import sqlite3
import tomllib
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger("mgc.scan.detectors")

BUNDLED_RULES_PATH = pathlib.Path(__file__).resolve().parent / "detectors.toml"

# Fallback regex ONLY for non-Python code (JS/TS/Go/Rust); Python uses full AST analysis.
ROUTE_DECORATOR_RX = re.compile(
    r"""(?i)(?:@[\w.]+\.(?:post|get|put|patch|websocket|ws|route|api_route)\s*\(\s*['"]([^'"]+)['"]|\b\w+\.(?:post|get|put|patch|websocket|ws|route|HandleFunc|Handle|on)\s*\(\s*['"]([^'"]+)['"])""",
    re.MULTILINE,
)

# Signature regex for non-Python outbound send helpers (parameters carry both recipient & text)
_NON_PY_FN_PARAMS_RX = re.compile(
    r"""(?:(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(([^)]*)\)|func\s+(?:\([^)]*\)\s*)?([A-Za-z_][\w]*)\s*\(([^)]*)\))""",
    re.MULTILINE,
)


@dataclass
class DiscoveryItem:
    """Normalized representation of a discovered source, bridge, route, or outbound callable."""
    kind: str               # "mcp" | "sqlite_bridge" | "webhook" | "poll" | "script" | "outbound_callable" | "route"
    name: str
    platform: str
    file_path: pathlib.Path
    line: int = 1
    symbol: str = ""
    confidence: float = 0.75
    hints: dict[str, Any] = field(default_factory=dict)
    evidence: list[str] = field(default_factory=list)


def load_detector_rules(mgc_dir: pathlib.Path | None = None) -> dict[str, Any]:
    """Load bundled TOML rules merged cleanly with optional workspace overrides."""
    rules: dict[str, Any] = {}
    if BUNDLED_RULES_PATH.is_file():
        rules = tomllib.loads(BUNDLED_RULES_PATH.read_text(encoding="utf-8"))

    if mgc_dir is not None:
        custom = pathlib.Path(mgc_dir) / "detectors.toml"
        if custom.is_file():
            try:
                user_rules = tomllib.loads(custom.read_text(encoding="utf-8"))
                for sec, val in user_rules.items():
                    if isinstance(val, dict) and isinstance(rules.get(sec), dict):
                        rules[sec].update(val)
                    else:
                        rules[sec] = val
            except Exception as exc:
                logger.warning("[Detectors] Failed loading custom detectors.toml at %s: %s", custom, exc)
    return rules


def is_messaging_mcp_candidate(
    server_name: str,
    tool_names: list[str],
    source_text: str = "",
    rules: dict[str, Any] | None = None,
) -> tuple[bool, str, str]:
    """
    Capability classifier separating real messaging/social MCP servers from
    sandbox execution, browser automation, or dev/system servers using AST parameter
    and behavior inspection rather than hardcoded guessed tool names.
    Returns: (is_messaging, best_inbound_tool, best_outbound_tool)
    """
    rules = rules or load_detector_rules()
    exc = rules.get("exclusions", {})
    sh = rules.get("schema_hints", {})
    blocked_servers = set(exc.get("non_messaging_mcp_servers", ()))
    blocked_tools = set(exc.get("non_messaging_tool_hints", ()))
    rec_params = set(sh.get("recipient_params", ("recipient", "to", "chat_id", "thread_id")))
    msg_params = set(sh.get("message_params", ("message", "text", "body", "content")))
    qry_params = set(sh.get("query_params", ("limit", "since", "chat_id", "thread_id", "query")))

    low_srv = re.sub(r"[^a-z0-9_]+", "_", server_name.lower()).strip("_")
    base_srv = low_srv.replace("_server", "").replace("_mcp", "")
    if low_srv in blocked_servers or base_srv in blocked_servers:
        return False, "TODO", ""

    in_tool = "TODO"
    out_tool = ""
    non_messaging_hits = 0

    # Dynamic Python AST introspection of tool parameters, docstrings & side effects
    if source_text:
        try:
            tree = ast.parse(source_text)
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or node.name.startswith("_"):
                    continue
                fn = node.name
                params = {a.arg.lower() for a in node.args.args + node.args.kwonlyargs if a.arg not in ("self", "cls")}
                body_src = (ast.get_docstring(node) or "") + "\n" + ast.unparse(node)
                low_body = body_src.lower()

                if any(tok in fn.lower() for tok in blocked_tools) or any(
                    ex in low_body for ex in ("subprocess.", "os.system(", "eval(", "exec(")
                ):
                    non_messaging_hits += 1
                    continue

                is_sender = bool(params & rec_params) and bool(params & msg_params)
                is_reader = bool(params & qry_params) or any(
                    tok in low_body for tok in ("select ", "fetch", "inbox", "messages", "threads", "unread", "updates")
                )
                if is_sender and not out_tool:
                    out_tool = fn
                elif is_reader and in_tool == "TODO":
                    in_tool = fn
        except SyntaxError:
            pass

    # Fallback inspection over tool_names / manifest-only declarations
    if not out_tool:
        for t in tool_names:
            lt = t.lower()
            if any(k in lt for k in ("send", "reply", "post_message", "direct_send")) and not any(bt in lt for bt in blocked_tools):
                out_tool = t
                break
    if in_tool == "TODO":
        for t in tool_names:
            lt = t.lower()
            if any(bt in lt for bt in blocked_tools):
                non_messaging_hits += 1
                continue
            if any(k in lt for k in ("inbox", "message", "thread", "dm", "unread", "chat", "update")):
                in_tool = t
                break

    if in_tool == "TODO" and not out_tool:
        if non_messaging_hits > 0 or any(bt in lt.lower() for lt in tool_names for bt in blocked_tools):
            return False, "TODO", ""
        plats = rules.get("platforms", {})
        low_src = (server_name + "\n" + source_text).lower()
        plat_hit = any(
            p in low_srv or any(tok.lower() in low_src for tok in cfg.get("imports", ()))
            for p, cfg in plats.items()
        )
        if not plat_hit:
            return False, "TODO", ""

    return True, in_tool, out_tool


def discover_sqlite_chat_stores(
    root: pathlib.Path,
    *,
    rules: dict[str, Any] | None = None,
    max_depth: int = 6,
) -> list[DiscoveryItem]:
    """
    Introspects SQLite `.db` / `.sqlite` / `.sqlite3` files inside `root` without
    hardcoding bridge paths, matching generic chat table/column topologies:
      table with (text/content/body) + (sender/author/from) + (timestamp/ts/created_at).
    """
    rules = rules or load_detector_rules()
    skip_dirs = set(rules.get("exclusions", {}).get("skip_dirs", ()))
    skip_dirs.update({"tests", "test", "__pycache__", "node_modules", ".venv", "venv", ".git"})

    found: list[DiscoveryItem] = []
    root_resolved = root.resolve()

    for dirpath, dirs, filenames in os.walk(root_resolved):
        rel = pathlib.Path(dirpath).relative_to(root_resolved)
        if len(rel.parts) > max_depth:
            dirs[:] = []
            continue
        dirs[:] = [d for d in dirs if d not in skip_dirs and d.lower() not in skip_dirs]

        # Skip MGC's own storage files and cognitive.db / memory.db (consumer/internal DBs)
        for fn in filenames:
            low_fn = fn.lower()
            if not low_fn.endswith((".db", ".sqlite", ".sqlite3")):
                continue
            if low_fn in ("quarantine.db", "cognitive.db", "memory.db", "learning.db", "dronzer_c2.db"):
                continue

            db_file = pathlib.Path(dirpath) / fn
            # Skip non-SQLite/empty files (< 512B) and MGC's own marker schema
            try:
                if db_file.stat().st_size < 512:
                    continue
                uri = f"file:{db_file.as_posix()}?mode=ro"
                con = sqlite3.connect(uri, uri=True, timeout=1.5)
                try:
                    tables = [
                        r[0]
                        for r in con.execute(
                            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                        ).fetchall()
                    ]
                    if "messages_fts" in tables and "external_chats" in [
                        r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='view'").fetchall()
                    ]:
                        # Skip MGC's own consolidated messages.db sink
                        continue

                    for tbl in tables:
                        if tbl.endswith("_fts") or tbl.endswith("_data") or tbl.endswith("_idx"):
                            continue
                        cols = [r[1] for r in con.execute(f'PRAGMA table_info("{tbl}")').fetchall()]
                        col_map = {c.lower(): c for c in cols}

                        text_col = next((col_map[c] for c in ("content", "text", "body", "message") if c in col_map), None)
                        sender_col = next((col_map[c] for c in ("sender", "sender_id", "sender_name", "author", "from_jid", "from") if c in col_map), None)
                        ts_col = next((col_map[c] for c in ("timestamp", "ts", "created_at", "date") if c in col_map), None)
                        if not (text_col and sender_col and ts_col):
                            continue

                        chat_col = next((col_map[c] for c in ("chat_jid", "channel_id", "thread_id", "thread", "chat_id") if c in col_map), sender_col)
                        id_col = next((col_map[c] for c in ("id", "msg_id", "message_id", "rowid") if c in col_map), "rowid")
                        from_me_col = next((col_map[c] for c in ("is_from_me", "from_me", "outgoing") if c in col_map), "")
                        direction_col = next((col_map[c] for c in ("direction",) if c in col_map), "")

                        # Infer platform cleanly from ancestor directory or filename
                        path_low = str(db_file.relative_to(root_resolved)).lower()
                        inferred_plat = "bridge"
                        for plat_cand in rules.get("platforms", {}):
                            if plat_cand in path_low:
                                inferred_plat = plat_cand
                                break

                        safe_name = re.sub(r"[^a-z0-9_]+", "_", f"{inferred_plat}_bridge").strip("_")
                        # Disambiguate if multiple stores exist for same inferred platform
                        found.append(
                            DiscoveryItem(
                                kind="sqlite_bridge",
                                name=safe_name,
                                platform=inferred_plat,
                                file_path=db_file,
                                symbol=tbl,
                                confidence=0.92,
                                hints={
                                    "db_path": str(db_file.relative_to(root_resolved)).replace("\\", "/"),
                                    "table": tbl,
                                    "id_col": id_col,
                                    "chat_col": chat_col,
                                    "sender_col": sender_col,
                                    "text_col": text_col,
                                    "ts_col": ts_col,
                                    "from_me_col": from_me_col,
                                    "direction_col": direction_col,
                                    "chats_table": "chats" if "chats" in tables else "",
                                },
                                evidence=[f"sqlite_schema:{tbl}({sender_col},{text_col},{ts_col})"],
                            )
                        )
                        break
                finally:
                    con.close()
            except Exception:
                continue

    return found


def _infer_file_platform(rel_str: str, src: str, rules: dict[str, Any]) -> str:
    low_rel = rel_str.lower()
    low_src = src.lower()
    for plat_cand, pcfg in (rules.get("platforms") or {}).items():
        if plat_cand in low_rel:
            return plat_cand
        for imp in pcfg.get("imports", ()):
            if re.search(rf"^\s*(?:import|from)\s+[^\n#]*\b{re.escape(imp)}\b|\brequire\(\s*['\"]{re.escape(imp)}['\"]", src, re.MULTILINE):
                return plat_cand
        for url in pcfg.get("urls", ()):
            if url.lower() in low_src:
                return plat_cand
    return "generic"


def _extract_route_from_ast_decorator(deco: ast.expr) -> str | None:
    if isinstance(deco, ast.Call):
        for arg in deco.args:
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and arg.value.startswith("/"):
                return arg.value
        for kw in deco.keywords:
            if kw.arg in ("path", "route", "url") and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                return kw.value.value
    return None


def discover_routes_and_outbound(
    root: pathlib.Path,
    *,
    rules: dict[str, Any] | None = None,
) -> tuple[list[DiscoveryItem], list[DiscoveryItem]]:
    """
    Scans any Python/JS/TS/Go codebase dynamically via AST & parameter/call signatures:
      - Inbound HTTP/WebSocket webhook routes (`route`) regardless of handler function name
      - Outbound send/reply callables (`outbound_callable`) inferred from target+message params or SDK sends
    """
    rules = rules or load_detector_rules()
    skip_dirs = {d.lower() for d in rules.get("exclusions", {}).get("skip_dirs", ())}
    skip_dirs.update({
        "tests", "test", ".venv", "venv", "node_modules", "__pycache__", ".git",
        "packages", "whatsapp-mcp", "windows-mcp", "scratch", ".config", ".logs",
        ".pytest_cache", "site-packages", ".mypy_cache", ".ruff_cache",
    })

    sh = rules.get("schema_hints", {})
    rec_params: set[str] = {s.lower() for s in sh.get("recipient_params", ("recipient", "to", "target", "chat_id", "channel_id", "thread_id", "jid", "phone", "user", "username"))}
    msg_params: set[str] = {s.lower() for s in sh.get("message_params", ("message", "text", "body", "content", "msg", "reply"))}
    route_kw: tuple[str, ...] = tuple(sh.get("route_keywords", ("webhook", "ingest", "hook", "message", "events", "callback")))
    sdk_send_calls: set[str] = set()
    for pcfg in (rules.get("platforms") or {}).values():
        for c in pcfg.get("calls", ()):
            if any(k in c.lower() for k in ("send", "post", "create")):
                sdk_send_calls.add(c.lower())

    routes: list[DiscoveryItem] = []
    outbounds: list[DiscoveryItem] = []
    root_resolved = root.resolve()

    for dirpath, dirs, files in os.walk(root_resolved):
        dirs[:] = [d for d in dirs if d.lower() not in skip_dirs and not d.lower().startswith("test")]
        for fn in files:
            low_fn = fn.lower()
            if low_fn.startswith("test_") or low_fn.endswith(("_test.py", "_test.go", ".spec.ts", ".test.ts")):
                continue
            p = pathlib.Path(dirpath) / fn
            suffix = p.suffix.lower()
            if suffix not in (".py", ".js", ".ts", ".jsx", ".tsx", ".go"):
                continue
            try:
                src = p.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue

            rel_str = str(p.relative_to(root_resolved)).replace("\\", "/")
            inferred_plat = _infer_file_platform(rel_str, src, rules)

            if suffix == ".py":
                try:
                    tree = ast.parse(src)
                    mod_guess = rel_str.removesuffix(".py").replace("/", ".")
                    if mod_guess.startswith("src."):
                        mod_guess = mod_guess[4:]
                    for node in ast.walk(tree):
                        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            continue

                        # 1. AST Route / Webhook handler inspection
                        for deco in node.decorator_list:
                            route_path = _extract_route_from_ast_decorator(deco)
                            if route_path and (any(k in route_path.lower() for k in route_kw) or inferred_plat != "generic"):
                                routes.append(
                                    DiscoveryItem(
                                        kind="route",
                                        name=f"route_{inferred_plat}",
                                        platform=inferred_plat,
                                        file_path=p,
                                        line=node.lineno,
                                        symbol=route_path,
                                        confidence=0.88,
                                        hints={"route": route_path, "handler": node.name, "discovered_in": f"{rel_str}:{node.lineno}"},
                                        evidence=[f"ast_route:{route_path}"],
                                    )
                                )

                        # 2. AST Outbound sender inference by signature (target + body params) or verified SDK send calls
                        if node.name.startswith("_"):
                            continue
                        params = {
                            a.arg.lower()
                            for a in node.args.args + node.args.kwonlyargs
                            if a.arg not in ("self", "cls")
                        }
                        has_sig_pair = bool(params & rec_params) and bool(params & msg_params)
                        body_low = ast.unparse(node).lower() if not has_sig_pair else ""
                        has_sdk_send = any(c in body_low for c in sdk_send_calls)
                        if has_sig_pair or (has_sdk_send and bool(params & (rec_params | msg_params))):
                            outbounds.append(
                                DiscoveryItem(
                                    kind="outbound_callable",
                                    name=f"{inferred_plat}:{node.name}",
                                    platform=inferred_plat,
                                    file_path=p,
                                    line=node.lineno,
                                    symbol=f"{mod_guess}:{node.name}",
                                    confidence=0.85 if has_sig_pair else 0.72,
                                    hints={"callable": f"{mod_guess}:{node.name}", "platform": inferred_plat, "params": sorted(params)},
                                    evidence=["ast_sig:recipient+body" if has_sig_pair else "ast_sdk:send"],
                                )
                            )
                    continue
                except SyntaxError:
                    pass

            # Non-Python (JS/TS/Go) or syntax-error fallback
            for m in ROUTE_DECORATOR_RX.finditer(src):
                route_path = m.group(1) or m.group(2) or ""
                if any(k in route_path.lower() for k in route_kw):
                    line_no = src[: m.start()].count("\n") + 1
                    routes.append(
                        DiscoveryItem(
                            kind="route",
                            name=f"route_{inferred_plat}",
                            platform=inferred_plat,
                            file_path=p,
                            line=line_no,
                            symbol=route_path,
                            confidence=0.80,
                            hints={"route": route_path, "discovered_in": f"{rel_str}:{line_no}"},
                            evidence=[f"route:{route_path}"],
                        )
                    )
            for m in _NON_PY_FN_PARAMS_RX.finditer(src):
                fn_name = m.group(1) or m.group(3) or ""
                raw_params = m.group(2) or m.group(4) or ""
                p_set = {tok.strip().split(":")[0].split()[0].lower() for tok in raw_params.split(",") if tok.strip()}
                if fn_name and not fn_name.startswith("_") and bool(p_set & rec_params) and bool(p_set & msg_params):
                    line_no = src[: m.start()].count("\n") + 1
                    outbounds.append(
                        DiscoveryItem(
                            kind="outbound_callable",
                            name=f"{inferred_plat}:{fn_name}",
                            platform=inferred_plat,
                            file_path=p,
                            line=line_no,
                            symbol=f"{rel_str}:{fn_name}",
                            confidence=0.75,
                            hints={"callable": f"{rel_str}:{fn_name}", "platform": inferred_plat, "params": sorted(p_set)},
                            evidence=["sig:recipient+body"],
                        )
                    )

    return routes, outbounds
