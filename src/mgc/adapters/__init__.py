# mgc/adapters.py
from __future__ import annotations

import asyncio
import hashlib
import importlib
import inspect
import json
import os
import pathlib
import re
import shlex
import sys
from typing import Any

import httpx

from .. import mgcfile
from ..core import Alerts


def _unwrap_exc(exc: BaseException) -> str:
    """Unwrap Python 3.11+ ExceptionGroup / TaskGroup exceptions to expose the real root cause."""
    if hasattr(exc, "exceptions") and exc.exceptions:
        return " | ".join(_unwrap_exc(sub) for sub in exc.exceptions)
    return f"{type(exc).__name__}: {exc}"


def _split_cmd(cmd_str: str) -> list[str]:
    """Split a command string while preserving Windows backslashes and expanding variables."""
    root_dir = str(mgcfile.find_project_root())
    expanded = (cmd_str or "").replace("${PROJECT_ROOT}", root_dir).replace("$PROJECT_ROOT", root_dir)
    expanded = os.path.expandvars(expanded)
    parts = shlex.split(expanded, posix=(os.name != "nt"))
    return [p.strip("\"'") for p in parts if p.strip("\"'")]


def parse_every(s: str, default: int = 30) -> int:
    s = (s or "").strip().lower()
    if not s:
        return default
    if s[-1] in ("s", "m", "h") and s[:-1].isdigit():
        return int(s[:-1]) * {"s": 1, "m": 60, "h": 3600}[s[-1]]
    return int(s) if s.isdigit() else default


def _resolve_auth(auth: str, env: dict[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    """Resolve connect.auth into (headers, env_overrides).

    Supported forms:
      - env:VAR                 -> Bearer <value>
      - oauth2:VAR              -> Bearer <value> (caller handles refresh)
      - session:PATH            -> Cookie header from JSON/Netscape session file
      - raw token               -> Bearer <token>
      - (empty)                 -> no auth
    """
    headers: dict[str, str] = {}
    env_overrides: dict[str, str] = {}
    auth = (auth or "").strip()
    if not auth or auth.upper() == "TODO":
        return headers, env_overrides
    if auth.startswith("env:"):
        key = auth[4:].strip()
        val = mgcfile.resolve(auth)
        if val:
            headers["Authorization"] = f"Bearer {val}"
        return headers, env_overrides
    if auth.startswith("oauth2:"):
        key = auth[7:].strip()
        val = os.environ.get(key, "")
        if val:
            headers["Authorization"] = f"Bearer {val}"
        env_overrides[key] = val
        return headers, env_overrides
    if auth.startswith("session:"):
        path = pathlib.Path(auth[7:].strip()).expanduser()
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                cookies = data.get("cookies", {}) if isinstance(data, dict) else {}
                if cookies:
                    headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
            except Exception:  # noqa: BLE001
                try:
                    text = path.read_text(encoding="utf-8", errors="ignore")
                    headers["Cookie"] = text.strip()
                except Exception:  # noqa: BLE001
                    pass
        return headers, env_overrides
    # Raw token
    headers["Authorization"] = f"Bearer {auth}"
    return headers, env_overrides


class Adapter:
    def __init__(self, gw, src):
        self.gw = gw
        self.src = src
        self._polled_signatures: dict[str, str] = {}

    def _item_signature(self, item: Any) -> tuple[str, str]:
        """Compute an identifying key and content signature for polling deduplication."""
        if not isinstance(item, dict):
            raw_s = str(item)
            return raw_s[:32], hashlib.sha1(raw_s.encode()).hexdigest()[:16]

        # Discrete messages with explicit ID (WhatsApp, Discord, Telegram, etc.)
        msg_id = item.get("id") or item.get("message_id") or item.get("mid")
        if msg_id:
            return f"msg:{msg_id}", str(msg_id)

        # Conversation threads / inbox snapshots (Instagram, Slack, etc.)
        thread_id = item.get("thread_id") or item.get("thread") or item.get("chat_id")
        if thread_id:
            last_msg = item.get("last_message") or item.get("snippet") or item.get("text") or ""
            sender = item.get("sender") or item.get("user") or ""
            ts = item.get("time") or item.get("ts") or ""
            sig = hashlib.sha1(f"{sender}:{last_msg}:{ts}".encode()).hexdigest()[:16]
            return f"thread:{thread_id}", sig

        # Fallback content hash
        raw_s = json.dumps(item, sort_keys=True, default=str)
        return raw_s[:32], hashlib.sha1(raw_s.encode()).hexdigest()[:16]

    async def fetch_once(self) -> list[dict]:
        raise NotImplementedError

    async def send(self, envelope: dict) -> bool:
        """Outbound primitive. Default: not supported."""
        return False

    async def close(self):
        """Optional cleanup hook for stateful adapters (e.g. McpAdapter)."""
        pass

    async def test(self) -> tuple[bool, str]:
        try:
            await self.fetch_once()
            return True, "ok"
        except BaseException as e:
            if isinstance(e, (KeyboardInterrupt, SystemExit)):
                raise
            return False, _unwrap_exc(e)
        finally:
            # Clean up persistent connections in the same task before test() exits
            await self.close()

    async def loop(self):
        every = parse_every(self.src.cp.get("connect", "every", fallback="30s"))
        backoff = every
        max_backoff = max(every * 16, 600)
        try:
            while True:
                try:
                    # Circuit breaker: if tripped, sleep backoff before attempting a half-open probe
                    if self.src.circuit_tripped:
                        backoff = min(backoff * 2, max_backoff)
                        await asyncio.sleep(backoff)
                        # Proceed to fetch_once() as half-open probe! (No continue)

                    items = await self.fetch_once()
                    for raw in items:
                        key, sig = self._item_signature(raw)
                        if self._polled_signatures.get(key) == sig:
                            continue
                        self._polled_signatures[key] = sig
                        await asyncio.to_thread(self.gw.ingest, self.src.name, raw, self.src.type)

                    if len(self._polled_signatures) > 5000:
                        self._polled_signatures = dict(list(self._polled_signatures.items())[-2500:])

                    # Successful probe or normal cycle -> heal circuit breaker
                    if self.src.circuit_tripped or self.src.errors > 0:
                        self.src.status = "active"
                        self.src.circuit_tripped = False
                        self.src.circuit_failures = 0
                        self.src.errors = 0
                        self.gw.reg.set_status(self.src.name, "active")
                        Alerts.clear(self.src.name, "DEGRADED", tenant=self.src.tenant)

                    backoff = every  # reset on success
                except asyncio.CancelledError:
                    raise
                except BaseException as e:
                    self.src.errors += 1
                    if self.src.errors >= 3:
                        self.src.status = "degraded"
                        self.src.circuit_tripped = True
                        Alerts.fire_once(
                            self.src.name,
                            "DEGRADED",
                            f"Consecutive failures ({self.src.errors}): {_unwrap_exc(e)}",
                            self.gw.cp,
                            tenant=self.src.tenant,
                        )
                    backoff = min(backoff * 2, max_backoff)
                await asyncio.sleep(backoff)
        finally:
            # Exit stdio_client context manager in the exact same task that entered it
            await self.close()


class ScriptAdapter(Adapter):
    async def fetch_once(self) -> list[dict]:
        cmd = _split_cmd(self.src.cp.get("connect", "run"))
        root_cwd = str(mgcfile.MGC_DIR.parent)
        p = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=root_cwd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out, err = await asyncio.wait_for(p.communicate(), timeout=120)
        if p.returncode != 0:
            raise RuntimeError(err.decode(errors="ignore").strip()[:300] or f"exit code {p.returncode}")
        results = []
        for line in out.decode(errors="ignore").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                parsed = json.loads(line)
                results.extend(parsed if isinstance(parsed, list) else [parsed])
            except ValueError:
                results.append({"text": line})
        return results

    async def send(self, envelope: dict) -> bool:
        cmd = _split_cmd(self.src.cp.get("connect", "send", fallback=self.src.cp.get("connect", "run")))
        if not cmd:
            return False
        root_cwd = str(mgcfile.MGC_DIR.parent)
        payload = json.dumps(envelope, ensure_ascii=False)
        p = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=root_cwd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out, err = await asyncio.wait_for(p.communicate(input=payload.encode()), timeout=120)
        return p.returncode == 0


class PollAdapter(Adapter):
    async def fetch_once(self) -> list[dict]:
        c = self.src.cp
        headers: dict[str, str] = {}
        auth = mgcfile.resolve(c.get("connect", "auth", fallback=""))
        if auth and auth.upper() != "TODO":
            h, _ = _resolve_auth(auth, {})
            headers.update(h)
        url = c.get("connect", "url")
        if not url:
            raise ValueError("connect.url is empty")
        cursor = self.src.cp.get("connect", "cursor", fallback="").strip()
        if cursor:
            separator = "&" if "?" in url else "?"
            url = f"{url}{separator}{cursor}"
        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.get(url, headers=headers)
            r.raise_for_status()
            d = r.json()
            return d if isinstance(d, list) else [d]

    async def send(self, envelope: dict) -> bool:
        c = self.src.cp
        url = c.get("connect", "send_url", fallback=c.get("connect", "url"))
        if not url:
            return False
        headers: dict[str, str] = {"Content-Type": "application/json"}
        auth = mgcfile.resolve(c.get("connect", "auth", fallback=""))
        if auth and auth.upper() != "TODO":
            h, _ = _resolve_auth(auth, {})
            headers.update(h)
        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.post(url, json=envelope, headers=headers)
            return r.status_code < 300


class FileAdapter(Adapter):
    def __init__(self, gw, src):
        super().__init__(gw, src)
        self._offset = 0

    async def fetch_once(self) -> list[dict]:
        raw_p = pathlib.Path(self.src.cp.get("connect", "path")).expanduser()
        p = raw_p if raw_p.is_absolute() else (mgcfile.MGC_DIR.parent / raw_p)
        if not p.exists():
            raise FileNotFoundError(f"File source not found: {p}")
        text = p.read_text(encoding="utf-8", errors="ignore")
        lines = text.splitlines()[self._offset :]
        self._offset += len(lines)
        out = []
        for ln in lines:
            if not ln.strip():
                continue
            try:
                out.append(json.loads(ln))
            except ValueError:
                out.append({"text": ln})
        return out

    async def send(self, envelope: dict) -> bool:
        raw_p = pathlib.Path(self.src.cp.get("connect", "path")).expanduser()
        p = raw_p if raw_p.is_absolute() else (mgcfile.MGC_DIR.parent / raw_p)
        try:
            with p.open("a", encoding="utf-8") as f:
                f.write(json.dumps(envelope, ensure_ascii=False) + "\n")
            return True
        except Exception:  # noqa: BLE001
            return False


_CHAT_LINE_RE = re.compile(
    r"^\[(?P<time>\d{4}-\d{2}-\d{2}[^\]]*)\]\s+"
    r"(?:Chat:\s*(?P<chat>[^\s]+)\s+)?"
    r"From:\s*(?P<sender>[^:]+):\s*"
    r"(?P<text>.*)$"
)


def _parse_tool_response(raw_text: str) -> list[dict]:
    txt = (raw_text or "").strip()
    if not txt:
        return []

    # 1. Standard JSON parsing
    try:
        data = json.loads(txt)
        if isinstance(data, list):
            return [d for d in data if isinstance(d, dict)]
        if isinstance(data, dict):
            for key in ("messages", "items", "data", "results", "chats"):
                val = data.get(key)
                if isinstance(val, list):
                    return [d for d in val if isinstance(d, dict)]
            return [data]
    except (ValueError, TypeError):
        pass

    # 2. Formatted chat log parsing (e.g. WhatsApp, IRC, Slack exports)
    lines = [line.strip() for line in txt.splitlines() if line.strip()]
    parsed_lines = []
    for line in lines:
        m = _CHAT_LINE_RE.match(line)
        if m:
            gd = m.groupdict()
            time_str = gd.get("time") or ""
            chat = gd.get("chat") or ""
            sender = (gd.get("sender") or "").strip()
            content = (gd.get("text") or "").strip()

            # Optional media prefix: [media_type - Message ID: xxx - Chat JID: yyy] text
            media_m = re.match(
                r"^\[(?P<media_type>[a-zA-Z0-9_-]+)\s*-\s*Message ID:\s*(?P<msg_id>[^\s]+)\s*-\s*Chat JID:\s*(?P<chat_jid>[^\]]+)\]\s*(?P<rest>.*)$",
                content,
            )
            msg_id = ""
            media_type = None
            if media_m:
                media_type = media_m.group("media_type")
                msg_id = media_m.group("msg_id")
                chat = media_m.group("chat_jid")
                content = media_m.group("rest").strip()

            if not msg_id:
                c_hash = hashlib.sha1(content.encode("utf-8")).hexdigest()[:8]
                msg_id = f"{time_str}_{sender}_{c_hash}"

            item = {
                "id": msg_id,
                "text": content,
                "sender": sender,
                "time": time_str,
                "thread": chat,
                "chat_id": chat,
            }
            if media_type:
                item["media_type"] = media_type
            parsed_lines.append(item)

    if parsed_lines:
        return parsed_lines

    # 3. Fallback: single raw text blob
    return [{"text": txt}]


def _resolve_mcp_root_cwd() -> pathlib.Path:
    """Resolve project root directory for MCP stdio servers even when MGC_DIR is `.config/mgc`."""
    mgc_dir = mgcfile.MGC_DIR
    if mgc_dir.name == "mgc" and mgc_dir.parent.name == ".config":
        return mgc_dir.parent.parent
    return mgcfile.find_project_root(mgc_dir.parent)


def _resolve_mcp_command_and_env(
    cmd: list[str],
    root_cwd: pathlib.Path,
    base_env: dict[str, str] | None = None,
) -> tuple[list[str], dict[str, str]]:
    """Bind bare python invocations to sys.executable (.venv) and ensure root/src on PYTHONPATH."""
    resolved = list(cmd)
    if resolved and pathlib.Path(resolved[0]).name.lower() in ("python", "python.exe", "python3", "python3.exe"):
        resolved[0] = sys.executable

    env = dict(base_env if base_env is not None else os.environ)
    env["PYTHONUNBUFFERED"] = "1"
    if resolved and pathlib.Path(resolved[0]).name.lower() in ("uv", "uv.exe") and (
        "--directory" in resolved or "--project" in resolved
    ):
        # Prevent parent repo's VIRTUAL_ENV from triggering uv env mismatch warnings in child MCP servers
        env.pop("VIRTUAL_ENV", None)
    extra_paths = [str(root_cwd), str(root_cwd / "src")]
    existing_pp = env.get("PYTHONPATH", "")
    pp_parts = [p for p in existing_pp.split(os.pathsep) if p]
    for p in reversed(extra_paths):
        if p not in pp_parts and pathlib.Path(p).is_dir():
            pp_parts.insert(0, p)
    if pp_parts:
        env["PYTHONPATH"] = os.pathsep.join(pp_parts)
    return resolved, env


class McpAdapter(Adapter):
    def __init__(self, gw, src):
        super().__init__(gw, src)
        self._session = None
        self._exposed_tools: dict[str, Any] = {}

    def _build_params(self):
        from mcp import StdioServerParameters

        c = self.src.cp
        cmd = _split_cmd(c.get("connect", "command"))
        if not cmd:
            raise ValueError("connect.command is empty")

        root_cwd = _resolve_mcp_root_cwd()
        cmd, env = _resolve_mcp_command_and_env(cmd, root_cwd)
        if len(cmd) >= 2 and cmd[-1].endswith("_mcp.py") and "--mcp" not in cmd:
            script_file = root_cwd / cmd[-1]
            if script_file.is_file():
                txt = script_file.read_text(encoding="utf-8", errors="ignore")
                if '"--mcp"' in txt or "'--mcp'" in txt:
                    cmd.append("--mcp")

        auth = c.get("connect", "auth", fallback="").strip()
        if auth.startswith("env:"):
            env_key = auth[4:].strip()
            env[env_key] = mgcfile.resolve(auth)
        elif auth.startswith("session:"):
            try:
                p = pathlib.Path(auth[7:].strip()).expanduser()
                if p.is_file():
                    env["MCP_AUTH_SESSION"] = p.read_text(encoding="utf-8", errors="ignore")
            except Exception:  # noqa: BLE001
                pass

        return StdioServerParameters(command=cmd[0], args=cmd[1:], env=env, cwd=str(root_cwd))

    async def _call_inbox_tool(self, session: Any) -> list[dict]:
        c = self.src.cp
        raw_args = c.get("connect", "args", fallback="").strip()
        tool_args_str = c.get("connect", "tool_args", fallback="").strip()

        call_args: dict[str, Any] = {}
        if raw_args:
            try:
                call_args.update(json.loads(raw_args))
            except Exception:
                pass

        if tool_args_str:
            if tool_args_str.startswith("{"):
                try:
                    call_args.update(json.loads(tool_args_str))
                except Exception:
                    pass
            else:
                for pair in tool_args_str.split(","):
                    delim = ":" if ":" in pair else ("=" if "=" in pair else None)
                    if not delim:
                        continue
                    k, _, v = pair.partition(delim)
                    k = k.strip()
                    v = v.strip()
                    if v.lower() == "true":
                        val: Any = True
                    elif v.lower() == "false":
                        val = False
                    elif v.isdigit():
                        val = int(v)
                    else:
                        val = v
                    call_args[k] = val

        target_tool = c.get("connect", "tool", fallback="").strip()

        if not self._exposed_tools:
            tools_res = await session.list_tools()
            self._exposed_tools = {getattr(t, "name", ""): t for t in getattr(tools_res, "tools", [])}

        exposed = self._exposed_tools
        if exposed and target_tool not in exposed:
            action_tool = next((name for name in exposed if name.endswith("_action")), None)
            inbox_tool = next(
                (name for name in exposed if any(k in name.lower() for k in ("inbox", "message", "chat"))),
                None,
            )
            if action_tool:
                if not call_args:
                    call_args = {"action": "get_inbox"}
                target_tool = action_tool
            elif inbox_tool:
                target_tool = inbox_tool
            else:
                raise RuntimeError(
                    f"Tool '{target_tool}' not in server tools: {list(exposed.keys())}"
                )
        elif target_tool.endswith("_action") and not call_args:
            call_args = {"action": "get_inbox"}

        # For WhatsApp list_messages, default include_context=False to avoid massive duplicate inflation
        if target_tool == "list_messages" and "include_context" not in call_args:
            call_args["include_context"] = False

        res = await session.call_tool(target_tool, call_args)
        out = []
        for part in getattr(res, "content", []):
            txt = getattr(part, "text", None)
            if txt:
                out.extend(_parse_tool_response(txt))
        return out

    async def fetch_once(self) -> list[dict]:
        """Fetch messages once. When no persistent session is active, runs cleanly in a scoped context."""
        if self._session is not None:
            return await self._call_inbox_tool(self._session)

        from mcp import ClientSession
        from mcp.client.stdio import stdio_client

        params = self._build_params()
        async with asyncio.timeout(30):
            async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
                await s.initialize()
                return await self._call_inbox_tool(s)

    async def loop(self):
        """Long-lived supervisor loop: opens a persistent stdio connection scoped to this task."""
        from mcp import ClientSession
        from mcp.client.stdio import stdio_client

        every = parse_every(self.src.cp.get("connect", "every", fallback="30s"))
        backoff = every
        max_backoff = max(every * 16, 600)

        while True:
            try:
                params = self._build_params()
                async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
                    await s.initialize()
                    self._session = s
                    self._exposed_tools = {}

                    while True:
                        if self.src.circuit_tripped:
                            backoff = min(backoff * 2, max_backoff)
                            await asyncio.sleep(backoff)

                        items = await self._call_inbox_tool(s)
                        for raw in items:
                            key, sig = self._item_signature(raw)
                            if self._polled_signatures.get(key) == sig:
                                continue
                            self._polled_signatures[key] = sig
                            await asyncio.to_thread(self.gw.ingest, self.src.name, raw, self.src.type)

                        if len(self._polled_signatures) > 5000:
                            self._polled_signatures = dict(list(self._polled_signatures.items())[-2500:])

                        if self.src.circuit_tripped or self.src.errors > 0:
                            self.src.status = "active"
                            self.src.circuit_tripped = False
                            self.src.circuit_failures = 0
                            self.src.errors = 0
                            self.gw.reg.set_status(self.src.name, "active")
                            Alerts.clear(self.src.name, "DEGRADED", tenant=self.src.tenant)

                        backoff = every
                        await asyncio.sleep(backoff)
            except asyncio.CancelledError:
                self._session = None
                raise
            except BaseException as e:
                self._session = None
                self.src.errors += 1
                if self.src.errors >= 3:
                    self.src.status = "degraded"
                    self.src.circuit_tripped = True
                    Alerts.fire_once(
                        self.src.name,
                        "DEGRADED",
                        f"Consecutive failures ({self.src.errors}): {_unwrap_exc(e)}",
                        self.gw.cp,
                        tenant=self.src.tenant,
                    )
                backoff = min(backoff * 2, max_backoff)
                await asyncio.sleep(backoff)

    async def send(self, envelope: dict) -> bool:
        c = self.src.cp
        send_tool = c.get("connect", "send_tool", fallback="").strip()
        if not send_tool:
            return False

        if self._session is not None:
            try:
                async with asyncio.timeout(30):
                    await self._session.call_tool(send_tool, {"message": envelope})
                    return True
            except Exception:  # noqa: BLE001
                return False

        # Standalone / outside supervisor
        from mcp import ClientSession
        from mcp.client.stdio import stdio_client

        try:
            params = self._build_params()
            async with asyncio.timeout(30):
                async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
                    await s.initialize()
                    await s.call_tool(send_tool, {"message": envelope})
                    return True
        except Exception:  # noqa: BLE001
            return False

    async def close(self):
        self._session = None
        self._exposed_tools = {}

    @staticmethod
    async def auto_discover_tool(command_str: str, hints: tuple[str, ...]) -> str | None:
        try:
            from mcp import ClientSession, StdioServerParameters
            from mcp.client.stdio import stdio_client

            cmd = _split_cmd(command_str)
            root_cwd = _resolve_mcp_root_cwd()
            cmd, env = _resolve_mcp_command_and_env(cmd, root_cwd)
            params = StdioServerParameters(
                command=cmd[0],
                args=cmd[1:],
                env=env,
                cwd=str(root_cwd),
            )
            async with asyncio.timeout(8):
                async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
                    await s.initialize()
                    tools_res = await s.list_tools()
                    for t in getattr(tools_res, "tools", []):
                        t_name = getattr(t, "name", "")
                        t_desc = getattr(t, "description", "")
                        if any(h in (t_name + " " + t_desc).lower() for h in hints):
                            return t_name
        except BaseException:
            return None
        return None

    @staticmethod
    async def probe_message_tool(command_str: str, tool: str) -> bool:
        """Dry-run: call tool with an empty/read-only probe and check if the response
        looks message-shaped (contains text/sender/ts-like fields)."""
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        cmd = _split_cmd(command_str)
        if not cmd or not tool:
            return False
        root_cwd = _resolve_mcp_root_cwd()
        cmd, env = _resolve_mcp_command_and_env(cmd, root_cwd)
        params = StdioServerParameters(command=cmd[0], args=cmd[1:], env=env, cwd=str(root_cwd))
        try:
            async with asyncio.timeout(10):
                async with stdio_client(params) as (r, w):
                    async with ClientSession(r, w) as s:
                        await s.initialize()
                        res = await s.call_tool(tool, {})
                        blob = ""
                        for part in getattr(res, "content", []):
                            txt = getattr(part, "text", None)
                            if txt:
                                blob += txt + "\n"
                        blob_l = blob.lower()
                        return any(k in blob_l for k in ("text", "message", "sender", "from", "ts", "timestamp"))
        except BaseException:  # noqa: BLE001
            return False
        return False


class CallableAdapter(Adapter):
    """
    Universal in-process callable adapter.
    Executes any Python command/message receiving function directly without subprocesses.
    Format: connect.call = module.submodule:function_name
    """
    async def fetch_once(self) -> list[dict]:
        target = self.src.cp.get("connect", "call", fallback="").strip()
        if not target:
            target = self.src.cp.get("connect", "tool", fallback="").strip()
        if not target:
            raise ValueError("connect.call is empty (expected 'module.submodule:function')")

        mod_name, _, func_name = target.partition(":")
        if not func_name:
            mod_name, _, func_name = target.rpartition(".")

        mod = importlib.import_module(mod_name)
        func = getattr(mod, func_name)

        if inspect.iscoroutinefunction(func):
            res = await func()
        else:
            res = await asyncio.to_thread(func)

        if isinstance(res, list):
            return res
        return [res] if res is not None else []

    async def send(self, envelope: dict) -> bool:
        target = self.src.cp.get("connect", "send_call", fallback="").strip()
        if not target:
            return False
        mod_name, _, func_name = target.partition(":")
        if not func_name:
            mod_name, _, func_name = target.rpartition(".")

        mod = importlib.import_module(mod_name)
        func = getattr(mod, func_name)

        if inspect.iscoroutinefunction(func):
            res = await func(envelope)
        else:
            res = await asyncio.to_thread(func, envelope)
        return bool(res)

    async def test(self) -> tuple[bool, str]:
        target = self.src.cp.get("connect", "call", fallback="").strip()
        if not target:
            target = self.src.cp.get("connect", "tool", fallback="").strip()
        if not target:
            return False, "connect.call is missing (expected 'module.submodule:function')"
        try:
            mod_name, _, func_name = target.partition(":")
            if not func_name:
                mod_name, _, func_name = target.rpartition(".")
            mod = importlib.import_module(mod_name)
            if not hasattr(mod, func_name):
                return False, f"Function '{func_name}' not found in module '{mod_name}'"
            fn = getattr(mod, func_name)
            if not callable(fn):
                return False, f"'{target}' is not callable"
            return True, "callable verified"
        except Exception as exc:
            return False, str(exc)


BUILTIN_ADAPTERS = {
    "script": ScriptAdapter,
    "poll": PollAdapter,
    "mcp": McpAdapter,
    "file": FileAdapter,
    "callable": CallableAdapter,
    "function": CallableAdapter,
}


def adapter_class(type_name: str):
    # 1. Check user workspace adapters: <workspace>/.mgc/adapters/<name>.py
    try:
        user_plugin = mgcfile.MGC_DIR / "adapters" / f"{type_name}.py"
        if user_plugin.is_file():
            import importlib.util
            spec = importlib.util.spec_from_file_location(f"mgc_user_adapter_{type_name}", user_plugin)
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                for k, v in vars(mod).items():
                    if k.endswith("Adapter") and k != "Adapter":
                        return v
    except Exception:
        pass

    # 2. Check built-in package adapters: mgc/adapters/<name>.py
    pkg_plugin = pathlib.Path(__file__).parent / f"{type_name}.py"
    if pkg_plugin.is_file():
        mod = importlib.import_module(f"mgc.adapters.{type_name}")
        for k, v in vars(mod).items():
            if k.endswith("Adapter") and k != "Adapter":
                return v

    # 3. Built-in registry
    if type_name in BUILTIN_ADAPTERS:
        return BUILTIN_ADAPTERS[type_name]
    raise ValueError(f"Unknown adapter type: {type_name}")


def auto_wire_adapters(gw: Any = None) -> list[str]:
    """
    Discovers and executes auto_wire() in all adapters found in:
      1. Built-in: src/mgc/adapters/*.py
      2. User workspace: <workspace>/.mgc/adapters/*.py
    Returns list of successfully wired adapter names.
    """
    import importlib.util
    import sys

    wired: list[str] = []
    adapters_dir = pathlib.Path(__file__).parent

    pkg = __package__ or "mgc.adapters"
    # 1. Discover built-in adapters (e.g. cognitive_adapter.py)
    for f in adapters_dir.glob("*.py"):
        if f.name.startswith("_"):
            continue
        mod_name = f"{pkg}.{f.stem}"
        try:
            mod = sys.modules.get(mod_name) or importlib.import_module(mod_name)
            if hasattr(mod, "auto_wire") and callable(mod.auto_wire):
                if mod.auto_wire():
                    wired.append(f.stem)
        except Exception:
            pass

    # 2. Discover user workspace adapters
    try:
        user_adapters_dir = mgcfile.MGC_DIR / "adapters"
        if user_adapters_dir.is_dir():
            for f in user_adapters_dir.glob("*.py"):
                if f.name.startswith("_"):
                    continue
                try:
                    spec = importlib.util.spec_from_file_location(f"mgc_user_adapter_{f.stem}", f)
                    if spec and spec.loader:
                        mod = importlib.util.module_from_spec(spec)
                        spec.loader.exec_module(mod)
                        if hasattr(mod, "auto_wire") and callable(mod.auto_wire):
                            if mod.auto_wire():
                                wired.append(f"user:{f.stem}")
                except Exception:
                    pass
    except Exception:
        pass

    return wired


class Supervisor:
    def __init__(self, gw):
        self.gw = gw
        self.tasks: dict[str, asyncio.Task] = {}
        self.adapters: dict[str, Adapter] = {}

    def start(self, src):
        if src.type == "webhook" or src.name in self.tasks:
            return
        cls = adapter_class(src.type)
        adapter = cls(self.gw, src)
        self.adapters[src.name] = adapter
        self.tasks[src.name] = asyncio.create_task(adapter.loop())

    def stop(self, name: str):
        t = self.tasks.pop(name, None)
        self.adapters.pop(name, None)
        if t:
            t.cancel()

    def trip(self, name: str):
        self.stop(name)
