# mgc/runtime.py
import asyncio
import json
import os
import pathlib
import re

from . import mgcfile
from .adapters import McpAdapter
from .core import Alerts
from .scan.mgc_scanner import load_signatures, smart_check_configs

HINTS = ("message", "inbox", "dm", "chat", "mention", "feed", "timeline", "notification", "telegram", "discord", "slack", "whatsapp", "instagram", "mail")


async def scan_mcp_configs(gw):
    """Scan MCP config files, match server names or tool names via list_tools(), and write stubs."""
    raw_paths = gw.cp.get("discovery", "mcp_configs", fallback="")
    for f in raw_paths.split(","):
        if not f.strip():
            continue
        p = pathlib.Path(os.path.expanduser(f.strip()))
        if not p.is_file():
            continue
        try:
            servers = json.loads(p.read_text(encoding="utf-8")).get("mcpServers", {})
        except Exception:
            continue

        for name, d in servers.items():
            safe_name = re.sub(r"\W+", "_", name.lower())
            if gw.reg.get(safe_name):
                continue
            cmd = " ".join([str(d.get("command", ""))] + [str(x) for x in d.get("args", [])]).strip()
            if not cmd:
                continue

            try:
                from .scan.detectors import is_messaging_mcp_candidate, load_detector_rules
                rules = load_detector_rules(mgcfile.MGC_DIR)
                if not is_messaging_mcp_candidate(name, [], cmd, rules=rules)[0]:
                    continue
            except Exception:
                pass

            # Auto-probe MCP server tools via list_tools() or match name hints
            matched_tool = await McpAdapter.auto_discover_tool(cmd, HINTS)
            if not matched_tool and not any(h in name.lower() for h in HINTS):
                continue

            env_keys = list((d.get("env") or {}).keys())
            hints = {
                "command": cmd,
                "tool": matched_tool or "TODO",
                "auth": f"env:{env_keys[0]}" if env_keys else "",
                "discovered_in": str(p),
            }
            path = mgcfile.write_stub(safe_name, "mcp", hints)
            gw.reg.reload(path)
            Alerts.fire_once(safe_name, "NOT_CONFIGURED", f"MCP server discovered in {p}. Stub: {path}", gw.cp)


def scan_scripts(gw):
    """Scan script directories (sources/, bots/, workers/) and write stubs."""
    raw_dirs = gw.cp.get("discovery", "scripts_dir", fallback="sources, bots, workers")
    root = mgcfile.find_project_root()
    ignore_prefixes = (
        "init_", "test_", "_test", "mock_", "sim_", "setup_", "create_",
        "live_", "tester", "builder", "migrate_", "reset_", "clean",
    )
    for d_name in raw_dirs.split(","):
        d = root / d_name.strip()
        if not d.is_dir():
            continue
        for f in d.glob("*"):
            if f.suffix not in (".py", ".js", ".sh") or gw.reg.get(f.stem):
                continue
            if any(ign in f.stem.lower() for ign in ignore_prefixes):
                continue
            runner = {".py": "python", ".js": "node", ".sh": "bash"}[f.suffix]
            path = mgcfile.write_stub(
                f.stem,
                "script",
                {"run": f"{runner} {f.relative_to(root)}", "discovered_in": str(f.relative_to(root))},
            )
            gw.reg.reload(path)
            Alerts.fire_once(f.stem, "NOT_CONFIGURED", f"Script discovered: {f}. Stub: {path}", gw.cp)


async def watch_reloader(gw, sup, interval: float = 2.0):
    """Hot-reload gateway.mgc and all .mgc/configs/*.mgc files every 2 seconds."""
    seen: dict[pathlib.Path, float] = {}
    while True:
        try:
            gw.reload_gateway_config()
            mgcfile.CONF.mkdir(parents=True, exist_ok=True)
            current_files = set(mgcfile.CONF.glob("*.mgc"))

            # Stop adapters for deleted .mgc files
            for old_path in set(seen.keys()) - current_files:
                seen.pop(old_path, None)
                sup.stop(old_path.stem)
                gw.reg.sources.pop(old_path.stem, None)

            for p in current_files:
                m = p.stat().st_mtime
                if seen.get(p) == m:
                    continue
                seen[p] = m
                src = gw.reg.reload(p)
                sup.stop(src.name)

                if src.problems:
                    Alerts.fire_once(src.name, "INCOMPLETE", "missing: " + ", ".join(src.problems), gw.cp)
                    continue

                if src.status != "active":
                    continue

                if src.type == "webhook":
                    gw.activate(src.name)
                    seen[p] = p.stat().st_mtime  # Record mtime AFTER activate() writes status = active
                    continue

                sup.start(src)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            print(f"[MGC Reloader Warning] {e}")
        await asyncio.sleep(interval)


async def watch_discovery(gw, every: float = 10.0):
    """Continuously scan MCP configs, script folders, and codebase config/.env directories."""
    sigs = load_signatures(gw.cp, offline=True)
    while True:
        try:
            await scan_mcp_configs(gw)
            await asyncio.to_thread(scan_scripts, gw)
            await asyncio.to_thread(smart_check_configs, gw, None, sigs)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            print(f"[MGC Discovery Warning] {e}")
        await asyncio.sleep(every)
