# mgc/cli.py
import argparse
import asyncio

from . import mgcfile
from .adapters import McpAdapter, adapter_class
from .core import Gateway, Quarantine, Registry
from .providers import resolve_ai_mode
from .scan import mgc_scanner
from .server import token_for
from .ui import (
    Icons,
    Spinner,
    badge,
    bold,
    cyan,
    gray,
    green,
    print_banner,
    print_table,
    red,
    setup_cli_logging,
    yellow,
)


def main():
    ap = argparse.ArgumentParser(prog="mgc", description="MGC Dynamic Message Gateway CLI")
    ap.add_argument("--root", default=".", help="Target codebase root path")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="Show all sources, states, and quarantine counts")
    sub.add_parser("doctor", help="List incomplete .mgc configs and missing keys/env vars")

    sp_new = sub.add_parser("new", help="Create a new .mgc source stub")
    sp_new.add_argument("name")
    sp_new.add_argument("--type", default="script", choices=list(mgcfile.REQUIRED.keys()))

    sp_tok = sub.add_parser("token", help="Generate HMAC x-mgc-token for a source")
    sp_tok.add_argument("name")

    sp_test = sub.add_parser("test", help="Test a source adapter and activate if passing")
    sp_test.add_argument("name")

    sp_send = sub.add_parser("send", help="Send an outbound message through an active source")
    sp_send.add_argument("name")
    sp_send.add_argument("text", nargs="?", default="")

    sub.add_parser("sinks", help="List configured sinks and their targets")

    sp_verify = sub.add_parser("verify", help="Verify a stub actually fetches/sends message-shaped data")
    sp_verify.add_argument("name")

    sp_cfg = sub.add_parser("check-config", help="Smart-scan codebase config folders & .env to populate .mgc/configs/")
    sp_cfg.add_argument("path", nargs="?", default=".")

    sp_scan = sub.add_parser("scan", help="Full static AST + AI codebase + config folder scan")
    sp_scan.add_argument("path", nargs="?", default=".")
    sp_scan.add_argument("--ai", action="store_true", help="Force AI LLM classification mode")
    sp_scan.add_argument("--offline", action="store_true", help="Skip remote feeds and LLM API (pure AST heuristics)")
    sp_scan.add_argument("--provider", default=None, choices=["anthropic", "openai", "gemini", "openrouter"], help="Specific AI provider to use")
    sp_scan.add_argument("--full", action="store_true", help="Ignore file-hash cache and rescan all files")
    sp_scan.add_argument("--annotate", action="store_true", help="Insert # MGC-FLAG comments above handlers")
    sp_scan.add_argument("--refresh", action="store_true", help="Force refresh remote signature feeds")

    sp_start = sub.add_parser("start", help="All-in-one: scan, configure, test, and start MGC server")
    sp_start.add_argument("path", nargs="?", default=".")
    sp_start.add_argument("--host", default=None, help="Host to bind (default from gateway.mgc)")
    sp_start.add_argument("--port", type=int, default=None, help="Port to bind (default from gateway.mgc)")
    sp_start.add_argument("--ai", action="store_true", help="Force AI LLM classification mode during startup scan")
    sp_start.add_argument("--offline", action="store_true", help="Force offline mode during startup")
    sp_start.add_argument("--provider", default=None, choices=["anthropic", "openai", "gemini", "openrouter"], help="Specific AI provider")

    sp_bandit = sub.add_parser("bandit", help="Run Bandit real-time message stream scout & interceptor")
    sp_bandit.add_argument("path", nargs="?", default=".")
    sp_bandit.add_argument("--wire", action="store_true", help="Auto-wire all detected real-time streams into .mgc/configs")

    sp_run = sub.add_parser("run", help="Run any script/command with Bandit transport mirroring active")
    sp_run.add_argument("--yes", "-y", action="store_true", help="Auto-approve permission gate")
    sp_run.add_argument("cmd_args", nargs=argparse.REMAINDER, help="Command and arguments to execute")

    sp_gate = sub.add_parser("gate", help="Inspect or manage Bandit stream permissions")
    sp_gate.add_argument("--list", action="store_true", help="List authorized platforms")
    sp_gate.add_argument("--grant", nargs="+", help="Grant permission to platform(s)")
    sp_gate.add_argument("--revoke", nargs="?", const="all", help="Revoke permission for platform (or all)")

    sp_serve = sub.add_parser("serve", help="Run the MGC Gateway HTTP/webhook server")
    sp_serve.add_argument("--host", default=None, help="Host to bind (default from gateway.mgc)")
    sp_serve.add_argument("--port", type=int, default=None, help="Port to bind (default from gateway.mgc)")

    a = ap.parse_args()
    setup_cli_logging()
    mgcfile.set_workspace(getattr(a, "path", a.root))
    reg = Registry()
    gw = Gateway(reg)

    if a.cmd == "bandit":
        from .bandit import get_bandit

        b = get_bandit(getattr(a, "path", "."))
        if getattr(a, "wire", False):
            res = b.run_sweep()
            print(f"[Bandit] Sweep complete. Real-time streams wired: {len(res['realtime_sources_wired'])}")
            for w in res["realtime_sources_wired"]:
                cand = w["candidate"]
                print(f"  + Wired {cand['name']:20} ({cand['platform']}) -> {w['config']}")
        else:
            cands = b.scan_all_candidates()
            print(f"[Bandit] Discovered {len(cands)} real-time message stream(s):")
            print(f"  {'NAME':22} {'PLATFORM':12} {'TYPE':8} {'CONF':6} {'SYMBOL/FILE'}")
            print("  " + "-" * 72)
            for c in cands:
                print(f"  {c.name:22} {c.platform:12} {c.source_type:8} {c.confidence:<6.2f} {c.target_symbol or c.file_path.name}")

    elif a.cmd == "run":
        import sys

        from .bandit import get_bandit

        b = get_bandit()
        exit_code = b.run_command(a.cmd_args, auto_approve=getattr(a, "yes", False))
        sys.exit(exit_code)

    elif a.cmd == "gate":
        from .hooks.permission_gate import get_permission_gate

        gate = get_permission_gate()
        if getattr(a, "grant", None):
            gate.grant(a.grant)
            print(f"[Bandit] Granted permission for: {', '.join(a.grant)}")
        elif getattr(a, "revoke", None):
            if a.revoke == "all":
                gate.revoke()
                print("[Bandit] Revoked all permissions.")
            else:
                gate.revoke(a.revoke)
                print(f"[Bandit] Revoked permission for: {a.revoke}")
        else:
            granted = gate.get_granted_platforms()
            print(f"[Bandit] Currently authorized platforms: {', '.join(granted) if granted else 'None (all pending consent)'}")

    elif a.cmd == "serve":
        import uvicorn

        from .server import app
        setup_cli_logging()
        h = a.host or gw.cp.get("gateway", "host", fallback="127.0.0.1").strip()
        p = a.port or int(gw.cp.get("gateway", "port", fallback="7070").strip())
        print_banner(f"HTTP Server listening on {bold(f'http://{h}:{p}')}")
        uvicorn.run(app, host=h, port=p, log_level="info")

    elif a.cmd == "start":
        import uvicorn

        from .server import app
        setup_cli_logging()

        ai_req = "online" if getattr(a, "ai", False) else ("offline" if getattr(a, "offline", False) else None)
        ai_res = resolve_ai_mode(requested_mode=ai_req, explicit_provider=getattr(a, "provider", None))
        mode_pill = f"MODE: {bold(ai_res.effective_mode.upper())} ({ai_res.reason})"
        print_banner(mode_pill)

        # 1. Automatic Discovery & AST Scan
        with Spinner("Scanning repository, MCP servers & config files...") as spin:
            report = mgc_scanner.run_full_scan(
                gw,
                root_path=a.path,
                offline=(ai_res.effective_mode == "offline"),
                ai_mode=ai_res.effective_mode,
                ai_provider=ai_res.provider_name,
            )
            cfg = report["config_scan"]
            mcp_count = len(cfg.get("mcp_servers_detected", []))
            spin.succeed(f"Scan complete: {len(cfg['config_files_scanned'])} config files, {mcp_count} MCP servers detected")

        # 2. Auto-test and activate complete sources
        reg.reload_all()
        for s in reg.sources.values():
            if s.status != "active" and not s.problems:
                try:
                    if s.type == "webhook":
                        gw.activate(s.name)
                    else:
                        ok, _ = asyncio.run(adapter_class(s.type)(gw, s).test())
                        if ok:
                            gw.activate(s.name)
                except Exception:
                    pass

        # 3. Print Sources Status Dashboard
        q_counts = Quarantine.counts()
        rows = []
        for s in reg.sources.values():
            status_badge = (
                badge("ACTIVE", "green") if s.status == "active"
                else badge("INCOMPLETE", "red") if s.problems
                else badge(s.status.upper(), "yellow")
            )
            type_badge = badge(s.type.upper(), "cyan")
            q_num = q_counts.get(s.name, 0)
            rows.append([s.name, type_badge, status_badge, q_num if q_num else "-", s.path.name])

        if rows:
            print_table(["SOURCE", "TYPE", "STATUS", "QUARANTINE", "CONFIG"], rows)
        else:
            print(f" {yellow(Icons.WARN)} No sources configured yet in {mgcfile.CONF}")

        # 4. Print Sinks
        if gw.cp.has_section("sinks") and list(gw.cp.items("sinks")):
            sink_rows = [[name, badge("SINK", "blue"), target] for name, target in gw.cp.items("sinks")]
            print_table(["SINK NAME", "TYPE", "TARGET ENDPOINT / FILE"], sink_rows)

        # 5. Boot Gateway HTTP & Webhook Server
        h = a.host or gw.cp.get("gateway", "host", fallback="127.0.0.1").strip()
        p = a.port or int(gw.cp.get("gateway", "port", fallback="7070").strip())
        print(f" {green(Icons.CHECK)} {bold('MGC Gateway ready')} — starting server on {bold(f'http://{h}:{p}')} ...\n")
        uvicorn.run(app, host=h, port=p, log_level="info")

    elif a.cmd == "status":
        q_counts = Quarantine.counts()
        print(f"\n{bold('Workspace')} : {cyan(str(mgcfile.MGC_DIR))}")
        if not reg.sources:
            print(f" {yellow(Icons.WARN)} No sources registered yet. Run: {cyan('python -m mgc scan')}")
            return
        rows = []
        for s in reg.sources.values():
            status_badge = (
                badge("ACTIVE", "green") if s.status == "active"
                else badge("INCOMPLETE", "red") if s.problems
                else badge(s.status.upper(), "yellow")
            )
            type_badge = badge(s.type.upper(), "cyan")
            q_num = q_counts.get(s.name, 0)
            rows.append([s.name, type_badge, status_badge, q_num if q_num else "-", s.path.name])
        print_table(["SOURCE", "TYPE", "STATUS", "QUARANTINE", "CONFIG"], rows)

    elif a.cmd == "doctor":
        bad = [s for s in reg.sources.values() if s.problems]
        if bad:
            print(f"\n{yellow(Icons.WARN)} {bold(str(len(bad)))} source(s) require attention:\n")
            for s in bad:
                print(f"  {red(Icons.WARN)} {bold(s.name):20} missing: {yellow(', '.join(s.problems))} -> {gray(str(s.path))}")
            print()
        else:
            print(f"\n {green(Icons.CHECK)} {bold('All sources configured and healthy!')}\n")

    elif a.cmd == "new":
        path = mgcfile.write_stub(a.name, a.type, {"discovered_in": "cli-manual"})
        print(f"{green(Icons.CHECK)} Created stub: {cyan(str(path))}")

    elif a.cmd == "token":
        print(token_for(a.name))

    elif a.cmd == "test":
        s = reg.get(a.name)
        if not s:
            print(f"{red(Icons.CROSS)} Source '{a.name}' not found in {mgcfile.CONF}")
            return
        if s.problems:
            print(f"{red(Icons.CROSS)} Config incomplete: {', '.join(s.problems)}")
            return
        if s.type == "webhook":
            replayed = gw.activate(s.name)
            print(f"{green(Icons.CHECK)} PASS (webhook activated, replayed {replayed} quarantined messages)")
            return
        ok, why = asyncio.run(adapter_class(s.type)(gw, s).test())  # type: ignore[unbound-name]  # noqa: F823
        if ok:
            replayed = gw.activate(s.name)
            print(f"{green(Icons.CHECK)} PASS (activated, replayed {replayed} quarantined messages)")
        else:
            print(f"{red(Icons.CROSS)} FAIL: {why}")

    elif a.cmd == "send":
        result = gw.send(a.name, {"text": a.text, "source": a.name})
        print(f"send {a.name} -> {result}")

    elif a.cmd == "sinks":
        for name, target in gw.cp.items("sinks") if gw.cp.has_section("sinks") else []:
            print(f"  {name} -> {target}")
        if not gw.cp.has_section("sinks"):
            print("  no sinks configured")

    elif a.cmd == "verify":
        s = reg.get(a.name)
        if not s:
            print(f"{red(Icons.CROSS)} Source '{a.name}' not found in {mgcfile.CONF}")
            return
        if s.type != "mcp":
            print(f"verify is only meaningful for mcp sources (got {s.type})")
            return

        cmd = s.cp.get("connect", "command", fallback="")
        tool = s.cp.get("connect", "tool", fallback="")
        ok = asyncio.run(McpAdapter.probe_message_tool(cmd, tool))
        status_msg = green("message-shaped") if ok else yellow("not-message-shaped")
        print(f"probe {bold(a.name)} tool={cyan(tool)} -> {status_msg}")
        if ok:
            print(f"  {green(Icons.CHECK)} you can safely activate this source")
        else:
            print(f"  {yellow(Icons.WARN)} set connect.tool = TODO and review the MCP server")

    elif a.cmd == "check-config":
        sigs = mgc_scanner.load_signatures(gw.cp, offline=True)
        res = mgc_scanner.smart_check_configs(gw, a.path, sigs)
        print(f"[MGC] Workspace initialized : {res['mgc_dir']}")
        print(f"[MGC] Config folders found  : {res['config_dirs_found'] or 'Root config files only'}")
        print(f"[MGC] Config files scanned  : {len(res['config_files_scanned'])}")
        for _name, typ, src_file, stub in res["stubs_created"]:
            print(f"  + Auto-created {stub} (type={typ}) from {src_file}")

    elif a.cmd == "scan":
        ai_req = "online" if getattr(a, "ai", False) else ("offline" if getattr(a, "offline", False) else None)
        ai_res = resolve_ai_mode(requested_mode=ai_req, explicit_provider=getattr(a, "provider", None))
        mode_pill = f"MODE: {bold(ai_res.effective_mode.upper())} ({ai_res.reason})"
        print_banner(mode_pill)

        with Spinner("Scanning codebase AST, MCP servers & config files...") as spin:
            report = mgc_scanner.run_full_scan(
                gw,
                root_path=a.path,
                offline=(ai_res.effective_mode == "offline"),
                full=a.full,
                annotate=a.annotate,
                force_refresh=a.refresh,
                ai_mode=ai_res.effective_mode,
                ai_provider=ai_res.provider_name,
            )
            cfg = report["config_scan"]
            spin.succeed(f"Scan complete: {len(cfg['config_files_scanned'])} config files checked, {len(cfg['stubs_created'])} stubs created")

        print(f"\n{bold('Workspace')} : {cyan(report['mgc_dir'])}")
        print(f"{bold('AI Mode')}   : {badge(ai_res.effective_mode.upper(), 'green' if ai_res.effective_mode == 'online' else 'yellow')} {gray(ai_res.reason)}")

        mcp_list = cfg.get("mcp_servers_detected", [])
        if mcp_list:
            mcp_rows = []
            for m in mcp_list:
                disc = m["hints"].get("discovered_in", "")
                if len(disc) > 31:
                    disc = "..." + disc[-28:]
                mcp_rows.append([
                    m["name"],
                    m["hints"].get("tool", "TODO"),
                    disc,
                    m.get("mgc_config", "")
                ])
            print_table(["MCP SERVER", "TOOL PREFILL", "DISCOVERED IN", "MGC CONFIG"], mcp_rows)

        findings = report["findings"]
        if not findings:
            print(f"\n {green(Icons.CHECK)} {bold('Codebase scan clean: 0 unrouted message handlers found.')}\n")
        else:
            findings_rows = []
            for f in findings:
                loc = f"{f['file']}:{f['line']}"
                if len(loc) > 35:
                    loc = "..." + loc[-32:]
                flags_styled = ", ".join(badge(fl, "red" if "BYPASS" in fl else "yellow") for fl in f["flags"])
                findings_rows.append([loc, f["name"], f["platform"], flags_styled])
            print_table(["FILE:LINE", "FUNCTION", "PLATFORM", "FLAGS"], findings_rows)


if __name__ == "__main__":
    main()
