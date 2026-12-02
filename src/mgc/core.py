# mgc/core.py
import asyncio
import collections
import datetime as dt
import hashlib
import inspect
import json
import pathlib
import re
import sqlite3
import sys
import threading
import time
import uuid
import logging
from typing import Any

import httpx

from . import mgcfile
from .sinks import build_sink

logger = logging.getLogger("mgc.gateway")


# =====================================================================
# 0. SHARED DISTRIBUTED STORE (Redis optional, in-memory fallback)
# =====================================================================
class _DedupeStore:
    """Cross-process dedupe store. Redis when MGC_REDIS_URL is set, else memory."""

    def __init__(self, capacity: int = 100_000):
        self._capacity = capacity
        self._mem: collections.OrderedDict[str, float] = collections.OrderedDict()
        self._mem_lock = threading.Lock()
        self._redis = None
        try:  # pragma: no cover - optional dependency
            import redis as _redis  # type: ignore

            url = __import__("os").environ.get("MGC_REDIS_URL")
            if url:
                self._redis = _redis.from_url(url, decode_responses=True)
                self._redis.ping()
        except Exception:  # pragma: no cover
            self._redis = None

    def seen(self, eid: str) -> bool:
        if self._redis is not None:  # pragma: no cover
            return bool(self._redis.exists(f"mgc:dedupe:{eid}"))
        with self._mem_lock:
            return eid in self._mem

    def mark(self, eid: str, ttl: float = 86400.0) -> None:
        if self._redis is not None:  # pragma: no cover
            self._redis.setex(f"mgc:dedupe:{eid}", int(ttl), "1")
            return
        with self._mem_lock:
            self._mem[eid] = time.time()
            if len(self._mem) > self._capacity:
                self._mem.popitem(last=False)


class _RateLimitStore:
    """Cross-process rate-limit store. Redis when MGC_REDIS_URL is set, else memory."""

    def __init__(self, limit: int = 120, window: float = 60.0):
        self._limit = limit
        self._window = window
        self._mem: dict[str, list[float]] = collections.defaultdict(list)
        self._mem_lock = threading.Lock()
        self._redis = None
        try:  # pragma: no cover - optional dependency
            import redis as _redis  # type: ignore

            url = __import__("os").environ.get("MGC_REDIS_URL")
            if url:
                self._redis = _redis.from_url(url, decode_responses=True)
                self._redis.ping()
        except Exception:  # pragma: no cover
            self._redis = None

    def hit(self, source: str) -> bool:
        """Returns True if the source is over its rate limit (message should be dropped)."""
        now = time.time()
        if self._redis is not None:  # pragma: no cover
            key = f"mgc:ratelimit:{source}"
            pipe = self._redis.pipeline()
            pipe.zremrangebyscore(key, 0, now - self._window)
            pipe.zcard(key)
            pipe.zadd(key, {str(now): now})
            pipe.expire(key, int(self._window * 2))
            _, count, _, _ = pipe.execute()
            return count >= self._limit
        with self._mem_lock:
            hits = self._mem[source]
            hits[:] = [t for t in hits if now - t < self._window]
            if len(hits) >= self._limit:
                return True
            hits.append(now)
            return False


_DEDUPE = _DedupeStore()
_RATELIMIT = _RateLimitStore()


# =====================================================================
# 1. REGISTRY (multi-tenant aware)
# =====================================================================
class Source:
    def __init__(self, name: str, path: pathlib.Path, tenant: str = "default"):
        self.name = name
        self.path = path
        self.tenant = tenant
        self.cp = mgcfile.load(path)
        self.problems = mgcfile.missing(self.cp)
        # Honor persisted status from the .mgc file; fall back to problem-based default
        _persisted = self.cp.get("source", "status", fallback="").strip()
        if _persisted in ("active", "verified", "degraded", "unconfigured", "configured"):
            self.status = _persisted
        else:
            self.status = "unconfigured" if self.problems else "configured"
        self.last_seen = None
        self.errors = 0
        self.mtime = path.stat().st_mtime if path.exists() else 0.0
        self.circuit_tripped = False
        self.circuit_failures = 0

    @property
    def type(self) -> str:
        return self.cp.get("source", "type", fallback="script").strip()

    @property
    def platform(self) -> str:
        return self.cp.get("source", "platform", fallback="generic").strip()

    @property
    def key(self) -> str:
        return f"{self.tenant}:{self.name}"


class Registry:
    def __init__(self, tenant: str = "default"):
        self.tenant = tenant
        self.sources: dict[str, Source] = {}

    def _key(self, name: str) -> str:
        return f"{self.tenant}:{name}"

    def reload_all(self):
        mgcfile.CONF.mkdir(parents=True, exist_ok=True)
        current_names = set()
        for p in mgcfile.CONF.glob("*.mgc"):
            src = self.reload(p)
            current_names.add(src.name)
        for gone in set(self.sources.keys()) - current_names:
            self.sources.pop(gone, None)

    def reload(self, path: pathlib.Path) -> Source:
        src = Source(path.stem, path, tenant=self.tenant)
        old = self.sources.get(src.name)
        if old and old.status in ("verified", "active") and not src.problems:
            src.status = old.status
            src.last_seen = old.last_seen
            src.circuit_tripped = old.circuit_tripped
            src.circuit_failures = old.circuit_failures
        self.sources[src.name] = src
        return src

    def get(self, name: str) -> Source | None:
        return self.sources.get(name)

    def set_status(self, name: str, status: str):
        if name in self.sources:
            src = self.sources[name]
            src.status = status
            # Persist status to the .mgc file so it survives registry reloads
            try:
                import re as _re

                text = src.path.read_text(encoding="utf-8")
                text = _re.sub(
                    r"^(?:\s*status\s*=\s*).*$",
                    f"status = {status}",
                    text,
                    flags=_re.M,
                )
                src.path.write_text(text, encoding="utf-8")
            except Exception:  # noqa: BLE001
                pass

    def trip_circuit(self, name: str):
        if name in self.sources:
            self.sources[name].circuit_tripped = True
            self.sources[name].circuit_failures += 1

    def reset_circuit(self, name: str):
        if name in self.sources:
            self.sources[name].circuit_tripped = False
            self.sources[name].circuit_failures = 0


# =====================================================================
# 2. QUARANTINE & DEAD-LETTER STORE (SQLite, multi-tenant)
# =====================================================================
class Quarantine:
    _local = threading.local()

    @classmethod
    def _conn(cls):
        conn = getattr(cls._local, "conn", None)
        conn_path = getattr(cls._local, "path", None)
        if conn is not None and conn_path == mgcfile.DB_PATH:
            return conn
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass
        from core.sqlite_safe import open_resilient_sqlite

        c = open_resilient_sqlite(
            mgcfile.DB_PATH,
            check_same_thread=False,
            label="mgc_quarantine.db",
        )
        c.execute("PRAGMA busy_timeout=5000")
        c.execute(
            "CREATE TABLE IF NOT EXISTS q("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "tenant TEXT, source TEXT, ts REAL, payload TEXT, reason TEXT DEFAULT 'unconfigured')"
        )
        c.execute("CREATE INDEX IF NOT EXISTS idx_q_tenant_source ON q(tenant, source)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_q_tenant_reason ON q(tenant, reason)")
        cls._local.conn = c
        cls._local.path = mgcfile.DB_PATH
        return c

    @classmethod
    def put(cls, tenant: str, source: str, raw: dict | list | str, reason: str = "unconfigured"):
        """Append-only quarantine storage (zero data loss, no silent eviction)."""
        with cls._conn() as c:
            c.execute(
                "INSERT INTO q(tenant, source, ts, payload, reason) VALUES(?,?,?,?,?)",
                (tenant, source, time.time(), json.dumps(raw), reason),
            )

    @classmethod
    def drain(cls, tenant: str, source: str) -> list:
        with cls._conn() as c:
            rows = c.execute(
                "SELECT id, payload FROM q WHERE tenant=? AND source=? ORDER BY id ASC",
                (tenant, source),
            ).fetchall()
            if rows:
                row_ids = [r[0] for r in rows]
                placeholders = ",".join("?" for _ in row_ids)
                c.execute(f"DELETE FROM q WHERE id IN ({placeholders})", row_ids)
        return [json.loads(p) for _, p in rows]

    @classmethod
    def drain_retryable(cls, tenant: str = "default", limit: int = 50) -> list[tuple[int, str, Any]]:
        """Fetch pending messages that are eligible for retry (e.g. transient sink failure or ratelimit)."""
        with cls._conn() as c:
            rows = c.execute(
                "SELECT id, source, payload FROM q WHERE tenant=? AND reason IN ('sink_unreachable', 'ratelimited') ORDER BY id ASC LIMIT ?",
                (tenant, limit),
            ).fetchall()
        return [(r[0], r[1], json.loads(r[2])) for r in rows]

    @classmethod
    def delete_ids(cls, ids: list[int]):
        """Atomically delete specific quarantined records after successful replay."""
        if not ids:
            return
        with cls._conn() as c:
            placeholders = ",".join("?" for _ in ids)
            c.execute(f"DELETE FROM q WHERE id IN ({placeholders})", ids)

    @classmethod
    def counts(cls, tenant: str | None = None) -> dict[str, int]:
        with cls._conn() as c:
            if tenant:
                rows = c.execute(
                    "SELECT source, COUNT(*) FROM q WHERE tenant=? GROUP BY source",
                    (tenant,),
                ).fetchall()
            else:
                rows = c.execute("SELECT source, COUNT(*) FROM q GROUP BY source").fetchall()
        return {src: cnt for src, cnt in rows}


# =====================================================================
# 3. ALERT BUS (multi-tenant)
# =====================================================================
class Alerts:
    _sent: dict[tuple[str, str, str], str] = {}

    @classmethod
    def fire_once(cls, source: str, code: str, detail: str, gw_cp, tenant: str = "default"):
        key = (tenant, source, code)
        if cls._sent.get(key) == detail:
            return
        cls._sent[key] = detail
        text = f"[MGC {code}] {tenant}/{source}\n{detail}"
        via = [
            v.strip().lower()
            for v in gw_cp.get("alerts", "via", fallback="console").split(",")
            if v.strip()
        ]
        if "console" in via:
            try:
                from .ui import print_alert
                print_alert(code, f"{tenant}/{source}", detail)
            except Exception:
                print(f"[MGC {code}] {tenant}/{source}\n{detail}", flush=True)
        if "telegram" in via and gw_cp.has_option("alerts", "telegram"):
            parts = [mgcfile.resolve(x.strip()) for x in gw_cp.get("alerts", "telegram").split(",")]
            if len(parts) == 2 and all(parts):
                tok, chat = parts
                try:
                    httpx.post(
                        f"https://api.telegram.org/bot{tok}/sendMessage",
                        json={"chat_id": chat, "text": text},
                        timeout=5,
                    )
                except Exception as e:  # noqa: BLE001
                    print(f"[MGC Alert Error] Telegram delivery failed: {e}")

    @classmethod
    def clear(cls, source: str, code: str | None = None, tenant: str = "default"):
        if code:
            cls._sent.pop((tenant, source, code), None)
        else:
            for k in [k for k in cls._sent if k[0] == tenant and k[1] == source]:
                cls._sent.pop(k, None)


# =====================================================================
# 4. NORMALIZER (Universal Envelope + Auto-Guessing)
# =====================================================================
DEFAULT_GUESS = {
    "text": ["text", "body", "message", "content", "msg", "caption", "summary", "title", "last_message", "snippet"],
    "sender": ["from", "sender", "author", "user", "username", "actor", "contact", "display_name", "handle"],
    "time": ["ts", "time", "date", "created_at", "timestamp", "published", "datetime", "updated_at"],
    "id": ["id", "message_id", "uuid", "msg_id", "event_id", "stanza_id", "mid"],
    "thread": ["thread", "chat_id", "conversation_id", "channel", "channel_id", "room", "thread_id", "chat_jid"],
}
GUESS = DEFAULT_GUESS


def _dig(obj, path: str):
    for part in path.split("."):
        if isinstance(obj, dict) and part in obj:
            obj = obj[part]
        elif isinstance(obj, list) and part.isdigit() and int(part) < len(obj):
            obj = obj[int(part)]
        else:
            return None
    return obj


def _find_bfs(obj, names: list[str], depth: int = 4):
    level = [obj]
    for _ in range(depth):
        nxt = []
        for o in level:
            if isinstance(o, dict):
                for n in names:
                    if n in o and o[n] not in (None, "", {}, []):
                        return o[n]
                nxt.extend(v for v in o.values() if isinstance(v, (dict, list)))
            elif isinstance(o, list):
                nxt.extend(v for v in o if isinstance(v, (dict, list)))
        level = nxt
    return None


def _get_guess_list(cp, field: str) -> list[str]:
    defaults = DEFAULT_GUESS.get(field, [])
    if cp is not None and cp.has_section("guess") and cp.has_option("guess", field):
        custom = [k.strip() for k in cp.get("guess", field).split(",") if k.strip()]
        seen = set(custom)
        return custom + [d for d in defaults if d not in seen]
    return defaults


def _pick(raw, cp, field: str):
    path = cp.get("map", field, fallback="").strip() if cp is not None and cp.has_section("map") else ""
    return _dig(raw, path) if path else _find_bfs(raw, _get_guess_list(cp, field))


def to_envelope(raw, src: Source) -> dict:
    if not isinstance(raw, dict):
        raw = {"text": str(raw)}
    cp, name = src.cp, src.name
    sender = _pick(raw, cp, "sender")
    if isinstance(sender, dict):
        sender_norm = {
            "id": str(sender.get("id") or sender.get("user_id") or sender.get("username") or ""),
            "name": str(sender.get("username") or sender.get("name") or sender.get("id") or ""),
        }
    else:
        s_str = str(sender) if sender is not None else None
        sender_norm = {"id": s_str, "name": s_str}

    text_val = _pick(raw, cp, "text")
    if isinstance(text_val, dict):
        text_val = text_val.get("body") or text_val.get("text") or json.dumps(text_val)

    time_val = _pick(raw, cp, "time")
    thread_val = _pick(raw, cp, "thread")

    picked_id = _pick(raw, cp, "id")
    if picked_id:
        mid = str(picked_id)
    else:
        # Deterministic message fingerprint based on content, sender, thread and timestamp
        t_str = str(text_val or "")
        s_str = sender_norm.get("id") or ""
        th_str = str(thread_val or "")
        tm_str = str(time_val or "")
        if t_str or th_str:
            content_sig = f"{s_str}:{th_str}:{t_str}:{tm_str}"
        else:
            content_sig = json.dumps(raw, sort_keys=True, default=str)
        mid = hashlib.sha1(content_sig.encode()).hexdigest()[:16]

    # Extra platform-specific passthrough fields declared in [envelope] section
    extra = {}
    if cp is not None and cp.has_section("envelope"):
        for key in ("media_id", "media_url", "reply_to", "quote_id", "sticker_id"):
            val = cp.get("envelope", key, fallback="").strip()
            if val:
                extra[key] = _dig(raw, val) if "." in val else raw.get(val)

    raw_dir = str(raw.get("direction") or extra.get("direction") or "incoming").lower().strip()
    direction = "outgoing" if raw_dir == "outgoing" else "incoming"
    raw_rec = raw.get("recipient") or "owner"
    raw_prov = raw.get("provenance", 0)
    try:
        prov_int = int(raw_prov)
    except (TypeError, ValueError):
        prov_int = 0

    return {
        "id": f"{src.tenant}:{name}:{mid}",
        "source": name,
        "tenant": src.tenant,
        "platform": cp.get("source", "platform", fallback=name).strip() if cp is not None else name,
        "sender": sender_norm,
        "recipient": str(raw_rec),
        "direction": direction,
        "channel_id": str(thread_val or sender_norm.get("id") or "general"),
        "text": str(text_val or ""),
        "ts": str(time_val or dt.datetime.now(dt.UTC).isoformat()),
        "thread": thread_val,
        "attachments": raw.get("attachments", []) if isinstance(raw.get("attachments"), list) else [],
        "provenance": prov_int,
        "untrusted": raw.get("untrusted", prov_int < 2),
        "raw": raw,
        "meta": {"config": f"{name}.mgc", "trace": uuid.uuid4().hex, "extra": extra},
    }


# =====================================================================
# 5. PIPELINE & BUILT-IN / PLUGIN STEPS
# =====================================================================
_REDACT_PATTERNS = [
    # Formatted payment card sequences (4-4-4-4 / 13-19 spaced/dashed digits, avoiding raw Unix ms timestamps)
    (re.compile(r"(?<!\d)(?:\d{4}[ -]){3}\d{1,7}(?!\d)"), "[redacted-number]"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[redacted-email]"),
    (
        re.compile(
            r"(?i)\b(?:(?:sk|pk|rk)-[a-z0-9_\-]{16,}|gh[pousr]_[a-z0-9]{20,}|github_pat_[a-z0-9_]{20,}|AKIA[0-9A-Z]{16}|xox[baprs]-[a-z0-9\-]{10,})\b"
        ),
        "[redacted-token]",
    ),
]

_INVISIBLE_CHARS_RX = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]+")
_NOISE_DOM_RX = re.compile(
    r"^(?:\d+[smhdwy](?:\s+ago)?|(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\s+\d{1,2}:\d{2}(?:\s*[AP]M)?|\d{1,2}:\d{2}(?:\s*[AP]M)?|Seen|Delivered|Read|Typing\.{0,3}|•\s*AI-generated profile)$",
    re.IGNORECASE,
)


def _step_noise_filter(env: dict, ctx: dict) -> dict | None:
    txt = _INVISIBLE_CHARS_RX.sub("", str(env.get("text") or "")).strip()
    attachments = env.get("attachments") or []
    raw = env.get("raw")
    src = ctx.get("src")
    is_webhook_ctrl = (
        getattr(src, "type", "").lower() == "webhook"
        and isinstance(raw, dict)
        and any(k in raw for k in ("object", "event", "type", "entry", "challenge"))
    )
    if not txt and not attachments and not is_webhook_ctrl:
        return None
    if txt and _NOISE_DOM_RX.match(txt) and not attachments:
        return None
    env["text"] = txt
    return env


def _step_tag_provenance(env: dict, ctx: dict) -> dict | None:
    """Dynamically compute Provenance (0..3) when unset instead of hardcoding 0."""
    cur_prov = int(env.get("provenance") or 0)
    if cur_prov > 0:
        env["untrusted"] = cur_prov < 2
        return env

    direction = str(env.get("direction") or "incoming").lower()
    if direction == "outgoing":
        env["provenance"] = 3
        env["untrusted"] = False
        return env

    meta = env.get("meta") or {}
    if meta.get("auth_verified") or meta.get("trusted_sender"):
        env["provenance"] = 2
        env["untrusted"] = False
        return env

    # Local/authenticated bridge pollers (e.g. sqlite_bridge) carry structured channel provenance = 1
    src = ctx.get("src")
    src_type = getattr(src, "type", str(meta.get("bridge_type") or "")).lower()
    if src_type in ("sqlite_bridge", "mcp"):
        env["provenance"] = 1
    else:
        env["provenance"] = 0
    env["untrusted"] = env["provenance"] < 2
    return env


def _step_dedupe(env: dict, ctx: dict) -> dict | None:
    if ctx.get("is_replay"):
        return env
    if ctx.get("skip_dedupe"):
        return env
    meta = env.get("meta") or {}
    # Deduplicate overlapping sources (e.g. Go bridge + MCP) using external ID or envelope ID
    ext_id = meta.get("external_msg_id") or meta.get("whatsapp_msg_id")
    eid = f"{env.get('platform', env.get('source'))}:ext:{ext_id}" if ext_id else str(env["id"])
    if _DEDUPE.seen(eid):
        return None
    _DEDUPE.mark(eid)
    return env


def _step_redact(env: dict, ctx: dict) -> dict | None:
    txt = env.get("text", "")
    for rx, repl in _REDACT_PATTERNS:
        txt = rx.sub(repl, txt)
    env["text"] = txt
    return env


def _step_ratelimit(env: dict, ctx: dict) -> dict | None:
    if ctx.get("is_replay"):
        return env
    if _RATELIMIT.hit(env["source"]):
        # Zero-loss rate limiting: preserve in quarantine for downstream retry instead of dropping
        Quarantine.put(env["tenant"], env["source"], env["raw"], reason="ratelimited")
        logger.warning("[MGC] ⏱️ Source '%s' exceeded rate limit -> quarantined for replay", env["source"])
        return None
    return env


def _step_enrich(env: dict, ctx: dict) -> dict | None:
    txt = env.get("text", "")
    env.setdefault("meta", {})["char_len"] = len(txt)
    env["meta"]["has_url"] = "http://" in txt or "https://" in txt
    return env


def _step_media(env: dict, ctx: dict) -> dict | None:
    """Optional media download + stable reference step. Disabled by default."""
    gw = ctx.get("gw")
    if not gw or not gw.media_enabled:
        return env
    # Placeholder: platform adapters may attach media refs to meta.extra.
    return env


BUILTIN_STEPS = {
    "noise_filter": _step_noise_filter,
    "tag_provenance": _step_tag_provenance,
    "dedupe": _step_dedupe,
    "redact": _step_redact,
    "ratelimit": _step_ratelimit,
    "enrich": _step_enrich,
    "media": _step_media,
}

_STEP_MTIMES: dict[str, float] = {}


def run_chain(env: dict, step_names: list[str], ctx: dict) -> dict | None:
    """Execute pipeline steps sequentially.
    Search order:
      1. Workspace custom steps: <workspace>/.mgc/steps/<name>.py
      2. Package steps: mgc/steps/<name>.py
      3. Built-in steps: dedupe, redact, ratelimit, enrich, media
    """
    import importlib.util

    user_steps_dir = mgcfile.MGC_DIR / "steps"
    pkg_steps_dir = pathlib.Path(__file__).parent / "steps"

    for name in step_names:
        plugin_file = None
        if user_steps_dir.is_dir() and (user_steps_dir / f"{name}.py").is_file():
            plugin_file = user_steps_dir / f"{name}.py"
        elif pkg_steps_dir.is_dir() and (pkg_steps_dir / f"{name}.py").is_file():
            plugin_file = pkg_steps_dir / f"{name}.py"

        if plugin_file is not None:
            mtime = plugin_file.stat().st_mtime
            mod_key = f"mgc_step_{name}"
            if mod_key in sys.modules and _STEP_MTIMES.get(name) == mtime:
                mod = sys.modules[mod_key]
            else:
                spec = importlib.util.spec_from_file_location(mod_key, plugin_file)
                if spec and spec.loader:
                    mod = importlib.util.module_from_spec(spec)
                    sys.modules[mod_key] = mod
                    spec.loader.exec_module(mod)
                    _STEP_MTIMES[name] = mtime
                else:
                    mod = None
            if mod and hasattr(mod, "run"):
                env = mod.run(env, ctx)
        elif name in BUILTIN_STEPS:
            env = BUILTIN_STEPS[name](env, ctx)  # type: ignore[bad-assignment]
        if env is None:
            return None
    return env


# =====================================================================
# 6. THE SINGLE DOOR: GATEWAY (singleton, multi-tenant)
# =====================================================================
def invoke_outbound_callable(
    transport: Any,
    *,
    target: str,
    text: str,
    thread_id: str = "",
    metadata: dict[str, Any] | None = None,
) -> Any:
    """Dynamically bind (target, text, thread_id, metadata) to ANY outbound function signature."""
    meta = dict(metadata or {})
    chan = thread_id or target
    call_args: list[Any] = []
    call_kwargs: dict[str, Any] = {}
    try:
        from .scan.detectors import load_detector_rules
        hints = load_detector_rules().get("schema_hints", {})
    except Exception:
        hints = {}

    rec_candidates = ["target", "recipient", "to", "chat_id", "user_id", "username", "destination"]
    for p_name in hints.get("recipient_params", ()):
        if p_name not in rec_candidates:
            rec_candidates.append(p_name)
    msg_candidates = ["text", "message", "body", "content", "reply", "msg"]
    for m_name in hints.get("message_params", ()):
        if m_name not in msg_candidates:
            msg_candidates.append(m_name)

    try:
        sig = inspect.signature(transport)
        params = sig.parameters
        has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        explicit_names = {
            name
            for name, p in params.items()
            if p.kind not in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
        }
        has_rec = any(k in explicit_names for k in rec_candidates)
        matched_explicit = False
        for name, p in params.items():
            if p.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
                continue
            low_n = name.lower()
            val: Any = inspect._empty
            if low_n in rec_candidates:
                val = target
            elif low_n in ("thread_id", "channel_id", "chat_jid", "conversation_id"):
                val = chan if has_rec else target
            elif low_n in msg_candidates:
                val = text
            elif low_n in ("metadata", "meta", "extra"):
                val = meta

            if val is not inspect._empty:
                matched_explicit = True
                if p.kind == inspect.Parameter.POSITIONAL_ONLY:
                    call_args.append(val)
                else:
                    call_kwargs[name] = val

        if has_var_kw:
            if not matched_explicit:
                call_kwargs.update({"target": target, "text": text, "thread_id": chan, "metadata": meta})
            else:
                call_kwargs.setdefault("thread_id", chan)
                call_kwargs.setdefault("metadata", meta)
    except (ValueError, TypeError):
        call_kwargs = {"target": target, "text": text, "thread_id": chan, "metadata": meta}

    return transport(*call_args, **call_kwargs)


class Gateway:
    _instance: "Gateway | None" = None
    _lock = threading.Lock()

    def __new__(cls, *args, **kwargs):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._initialized = False
        return cls._instance

    def __init__(self, registry: Registry | None = None, tenant: str = "default"):
        self.reg = registry or Registry(tenant=tenant)
        self.tenant = self.reg.tenant

        if getattr(self, "_initialized", False):
            # Re-bind registry without re-loading gateway config
            self.reg.reload_all()
            return

        # First-time initialization
        self.reg.reload_all()
        self.gw_mtime = (
            mgcfile.GW_CONFIG.stat().st_mtime if mgcfile.GW_CONFIG.exists() else 0.0
        )
        self.cp = mgcfile.load(mgcfile.GW_CONFIG)
        self.media_enabled = self.cp.get("pipeline", "media", fallback="off").lower() in (
            "on",
            "true",
            "1",
        )
        self._sink_cache: dict[str, Any] = {}
        self._outbound_transports: dict[str, Any] = {}
        self._initialized = True

        # Dynamic Adapter Auto-Wiring (e.g. cognitive_adapter, entry points)
        try:
            from .adapters import auto_wire_adapters
            auto_wire_adapters(self)
        except Exception as _e:
            logger.debug("[Gateway] Auto-wire notice: %s", _e)

    @classmethod
    def auto(cls, project_root: str | pathlib.Path = ".", **kwargs: Any):
        """Zero-config plug-and-use factory delegating to MgcAdapter.auto(...)."""
        from .adapter import MgcAdapter
        return MgcAdapter.auto(project_root=project_root, **kwargs)

    def owner_aliases(self) -> tuple[str, ...]:
        raw = self.cp.get("identity", "owner_aliases", fallback="owner, me, user, self")
        return tuple(x.strip() for x in raw.split(",") if x.strip()) or ("owner",)

    def register_outbound(self, name: str, handler: Any) -> None:
        """Register an in-process outbound callable/transport for Gateway.reply()."""
        self._outbound_transports[name.lower().strip()] = handler

    def default_steps(self) -> list[str]:
        raw = self.cp.get(
            "pipeline",
            "steps",
            fallback="noise_filter, tag_provenance, dedupe, redact, ratelimit, enrich",
        )
        return [s.strip() for s in raw.split(",") if s.strip()]

    def ingest_envelope(
        self,
        envelope: dict[str, Any],
        *,
        db: Any = None,
        is_replay: bool = False,
        skip_dedupe: bool = False,
    ) -> dict[str, Any]:
        """
        Unified MGC ingress path for ChatGateway, SQLite bridges, HTTP taps, and external callers.
        Guarantees every message runs through `run_chain()`, persists safely, invokes hooks,
        and falls back to SQLite Quarantine on transient failures.
        """
        plat = str(envelope.get("platform") or envelope.get("source") or "chat").lower().strip()
        src_id = str(envelope.get("source") or plat).lower().strip()
        sender_raw = envelope.get("sender") or "unknown"
        if isinstance(sender_raw, dict):
            sender_norm = {
                "id": str(sender_raw.get("id") or sender_raw.get("name") or "unknown"),
                "name": str(sender_raw.get("name") or sender_raw.get("id") or "unknown"),
            }
        else:
            s_str = str(sender_raw)
            sender_norm = {"id": s_str, "name": s_str}

        ts_val = envelope.get("ts") or envelope.get("timestamp") or time.time()
        chan = str(envelope.get("channel_id") or envelope.get("thread") or sender_norm["name"] or "general")
        text = str(envelope.get("text") if "text" in envelope else envelope.get("content", ""))
        direction = "outgoing" if str(envelope.get("direction", "incoming")).lower().strip() == "outgoing" else "incoming"
        recipient = str(envelope.get("recipient") or self.owner_aliases()[0])
        meta = dict(envelope.get("meta") or envelope.get("metadata") or {})

        norm_env: dict[str, Any] = {
            "id": str(envelope.get("id") or f"msg_{uuid.uuid4().hex[:12]}"),
            "source": src_id,
            "tenant": str(envelope.get("tenant") or self.tenant),
            "platform": plat,
            "sender": sender_norm,
            "recipient": recipient,
            "direction": direction,
            "channel_id": chan,
            "thread": str(envelope.get("thread") or chan),
            "text": text,
            "ts": ts_val,
            "attachments": list(envelope.get("attachments") or []),
            "provenance": int(envelope.get("provenance") or 0),
            "untrusted": direction != "outgoing",
            "raw": dict(envelope),
            "meta": meta,
        }

        src_obj = self.reg.get(src_id) or self.reg.get(plat)
        steps = self.steps_for(src_obj) if src_obj else self.default_steps()
        if "noise_filter" not in steps:
            steps = ["noise_filter", *steps]
        if "tag_provenance" not in steps:
            steps = ["tag_provenance", *steps]

        chained = run_chain(
            norm_env,
            steps,
            {"src": src_obj, "gw": self, "is_replay": is_replay, "skip_dedupe": skip_dedupe},
        )
        if chained is None:
            return {
                "success": False,
                "dropped": True,
                "reason": "dropped_by_pipeline",
                "platform": plat,
                "channel_id": chan,
                "sender": sender_norm["name"],
            }

        from .sinks import SqliteSink, get_on_message_hooks
        persisted_ok = False
        try:
            target_db = db
            if target_db is not None:
                try:
                    ts_float = float(chained["ts"])
                except (TypeError, ValueError):
                    ts_float = time.time()
                target_db.insert_message(
                    msg_id=chained["id"],
                    source=chained["source"],
                    platform=chained["platform"],
                    channel_id=chained["channel_id"],
                    sender_id=sender_norm["id"],
                    sender_name=sender_norm["name"],
                    recipient=chained["recipient"],
                    direction=chained["direction"],
                    content=chained["text"],
                    timestamp=ts_float,
                    thread=chained["thread"],
                    attachments=chained["attachments"],
                    metadata=chained["meta"],
                    provenance=int(chained.get("provenance") or 0),
                )
                for hook in get_on_message_hooks():
                    try:
                        hook(chained)
                    except Exception:
                        pass
                persisted_ok = True
            else:
                sink = self._sink_for(src_obj) if src_obj else SqliteSink("messages.db")
                persisted_ok = sink.write(chained) if sink is not None else True
        except Exception as exc:
            logger.error("[Gateway] ingest_envelope persist error for '%s': %s", src_id, exc)
            persisted_ok = False

        if not persisted_ok:
            Quarantine.put(self.tenant, src_id, norm_env["raw"], reason="sink_unreachable")
            return {
                "success": False,
                "quarantined": True,
                "error": "sink_unreachable",
                "platform": plat,
                "channel_id": chan,
                "sender": sender_norm["name"],
            }

        return {
            "success": True,
            "id": chained["id"],
            "row_id": 1,
            "platform": chained["platform"],
            "channel_id": chained["channel_id"],
            "sender": sender_norm["name"],
            "recipient": chained["recipient"],
            "direction": chained["direction"],
            "provenance": chained.get("provenance", 0),
            "timestamp": chained["ts"],
        }

    def reply(
        self,
        source_or_platform: str,
        target: str,
        text: str,
        *,
        thread_id: str | None = None,
        metadata: dict[str, Any] | None = None,
        attachments: list[Any] | None = None,
    ) -> dict[str, Any]:
        """
        Unified outbound send + automatic outgoing cognitive/DB recording.
        Dispatches via registered transport callable OR active MGC source adapter.
        """
        key = source_or_platform.lower().strip()
        meta = dict(metadata or {})
        meta.setdefault("target", target)
        chan = thread_id or target
        sender_alias = self.owner_aliases()[0]

        dispatched = False
        transport_result: Any = None
        transport = self._outbound_transports.get(key)
        if transport is None:
            # Match by platform fallback
            for t_name, fn in self._outbound_transports.items():
                if key in t_name or t_name in key:
                    transport = fn
                    break

        if callable(transport):
            res = invoke_outbound_callable(transport, target=target, text=text, thread_id=chan, metadata=meta)
            if asyncio.iscoroutine(res):
                try:
                    loop = asyncio.get_running_loop()
                except RuntimeError:
                    loop = None
                if loop and loop.is_running():
                    import concurrent.futures
                    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                        transport_result = pool.submit(asyncio.run, res).result(timeout=60)
                else:
                    transport_result = asyncio.run(res)
            else:
                transport_result = res
            dispatched = bool(transport_result.get("success", True)) if isinstance(transport_result, dict) else bool(transport_result is not False)
        else:
            status = self.send(key, {"text": text, "recipient": target, "thread": chan, "meta": meta})
            dispatched = status == "ok"
            transport_result = {"status": status}

        # Always record outgoing reply through MGC pipeline when dispatched
        ing_res = None
        if dispatched:
            ing_res = self.ingest_envelope(
                {
                    "platform": key,
                    "source": key,
                    "sender": sender_alias,
                    "recipient": target,
                    "channel_id": chan,
                    "thread": chan,
                    "direction": "outgoing",
                    "text": text,
                    "attachments": attachments or [],
                    "provenance": 3,
                    "metadata": meta,
                },
                skip_dedupe=True,
            )

        return {
            "success": dispatched,
            "platform": key,
            "target": target,
            "channel_id": chan,
            "transport_result": transport_result,
            "ingest_result": ing_res,
        }

    @classmethod
    def get(cls, registry: Registry | None = None, tenant: str = "default") -> "Gateway":
        if cls._instance is None:
            cls._instance = Gateway(registry=registry, tenant=tenant)
        elif registry is not None or tenant != "default":
            # Allow explicit override by constructing fresh (not cached)
            return Gateway(registry=registry, tenant=tenant)
        return cls._instance

    def reload_gateway_config(self) -> bool:
        if mgcfile.GW_CONFIG.exists():
            m = mgcfile.GW_CONFIG.stat().st_mtime
            if m != self.gw_mtime:
                self.cp = mgcfile.load(mgcfile.GW_CONFIG)
                self.gw_mtime = m
                self.media_enabled = self.cp.get("pipeline", "media", fallback="off").lower() in (
                    "on",
                    "true",
                    "1",
                )
                return True
        return False

    def steps_for(self, src: Source) -> list[str]:
        raw = src.cp.get(
            "pipeline",
            "steps",
            fallback=self.cp.get("pipeline", "steps", fallback="dedupe, redact, ratelimit, enrich"),
        )
        return [s.strip() for s in raw.split(",") if s.strip()]

    def _sink_for(self, src: Source) -> Any:
        sink = src.cp.get("route", "to", fallback="core").strip()
        target = self.cp.get("sinks", sink, fallback="").strip()
        if not target:
            return None
        if target in self._sink_cache:
            return self._sink_cache[target]
        built = build_sink(target)
        if built is not None:
            self._sink_cache[target] = built
        return built

    def ingest(self, source_id: str, raw: dict | list | str, typ: str = "script", is_replay: bool = False, tenant: str | None = None) -> str:
        tenant = tenant or self.tenant
        src = self.reg.get(source_id)

        plat = src.platform if src else "unknown"
        preview = str(raw).replace("\n", " ")[:120]
        logger.debug("Received raw item from '%s' [platform=%s, type=%s]: %s", source_id, plat, typ, preview)

        # Case 1: Unknown source -> auto-detect, stub, quarantine, alert
        if src is None:
            path = mgcfile.write_stub(source_id, typ, {"discovered_in": f"ingest({typ})", "tenant": tenant})
            self.reg.reload(path)
            Quarantine.put(tenant, source_id, raw, reason="unconfigured")
            Alerts.fire_once(
                source_id,
                "NOT_CONFIGURED",
                f"New source detected. Fill in {path} (look for TODO) then run: python -m mgc.cli test {source_id}",
                self.cp,
                tenant=tenant,
            )
            logger.warning("Source '%s' unknown -> quarantined & stub generated at %s", source_id, path)
            return "quarantined"

        # Case 2: Known but incomplete or unverified -> quarantine, alert
        if src.status != "active" or src.circuit_tripped:
            Quarantine.put(tenant, source_id, raw, reason=src.status or "circuit_tripped")
            detail = (
                "missing: " + ", ".join(src.problems)
                if src.problems
                else f"status is '{src.status}', run: python -m mgc.cli test {source_id}"
            )
            Alerts.fire_once(source_id, "INCOMPLETE", detail, self.cp, tenant=tenant)
            logger.warning("Source '%s' inactive (%s) -> quarantined: %s", source_id, src.status, detail)
            return "quarantined"

        # Case 3: Active -> normalize, run pipeline, route to sink
        src.last_seen = time.time()
        env = to_envelope(raw, src)
        env = run_chain(env, self.steps_for(src), {"src": src, "gw": self, "is_replay": is_replay})
        if env is None:
            logger.debug("Message from '%s' dropped by pipeline (e.g. dedupe/ratelimit)", source_id)
            return "dropped"

        if not self.route(env, src):
            Quarantine.put(tenant, source_id, raw, reason="sink_unreachable")
            logger.error("Sink unreachable for '%s' -> quarantined for zero data loss", source_id)
            return "sink_error_quarantined"

        sender_id = (env.get("sender") or {}).get("name") or (env.get("sender") or {}).get("id") or "unknown"
        txt_preview = str(env.get("text", "")).replace("\n", " ")[:100]
        logger.info("📥 Ingested & routed message from '%s' [%s: '%s'] [id=%s]", source_id, sender_id, txt_preview, env.get("id"))
        return "ok"

    def route(self, env: dict, src: Source) -> bool:
        sink = self._sink_for(src)
        if sink is None:
            return True
        try:
            return sink.write(env)
        except Exception as e:  # noqa: BLE001
            import logging

            logging.getLogger("mgc.gateway").warning(
                "Sink for '%s' failed: %s", src.name, e
            )
            Alerts.fire_once(src.name, "SINK_ERROR", f"Sink unreachable: {e}", self.cp, tenant=src.tenant)
            return False

    async def send_async(self, source_id: str, envelope: dict, tenant: str | None = None) -> str:
        """Asynchronous outbound primitive: sends a message through the active adapter."""
        tenant = tenant or self.tenant
        src = self.reg.get(source_id)
        if src is None:
            return "unknown_source"
        if src.status != "active":
            return "source_inactive"
        adapter = None
        try:
            import inspect
            from .adapters import adapter_class

            cls = adapter_class(src.type)
            adapter = cls(self, src)
            res = adapter.send(envelope)
            ok = await res if inspect.isawaitable(res) else res
            if ok:
                src.last_seen = time.time()
                return "ok"
            return "send_failed"
        except Exception as e:  # noqa: BLE001
            Alerts.fire_once(source_id, "SEND_ERROR", str(e), self.cp, tenant=tenant)
            return f"send_error:{e}"
        finally:
            if adapter is not None and hasattr(adapter, "close") and callable(adapter.close):
                await adapter.close()

    def send(self, source_id: str, envelope: dict, tenant: str | None = None) -> str:
        """Synchronous outbound primitive: safely runs send_async."""
        import asyncio

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        if loop and loop.is_running():
            import concurrent.futures

            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                fut = pool.submit(asyncio.run, self.send_async(source_id, envelope, tenant=tenant))
                return fut.result(timeout=120)
        else:
            return asyncio.run(self.send_async(source_id, envelope, tenant=tenant))

    def activate(self, source_id: str, tenant: str | None = None) -> int:
        """Mark source ACTIVE, clear alerts, and replay quarantined messages safely."""
        tenant = tenant or self.tenant
        self.reg.set_status(source_id, "active")
        self.reg.reset_circuit(source_id)
        Alerts.clear(source_id, tenant=tenant)
        replayed = 0
        for raw in Quarantine.drain(tenant, source_id):
            self.ingest(source_id, raw, is_replay=True, tenant=tenant)
            replayed += 1
        return replayed

    def retry_pending(self, limit: int = 50, tenant: str | None = None) -> int:
        """Drain and replay retryable messages (sink_unreachable, ratelimited) for active sources."""
        tenant = tenant or self.tenant
        items = Quarantine.drain_retryable(tenant, limit=limit)
        if not items:
            return 0
        success_ids = []
        failed_sources: set[str] = set()
        for row_id, source_id, raw in items:
            if source_id in failed_sources:
                continue  # Skip broken source to avoid head-of-line blocking, but continue other sources
            src = self.reg.get(source_id)
            if src is None or src.status != "active" or src.circuit_tripped:
                continue
            env = to_envelope(raw, src)
            env = run_chain(env, self.steps_for(src), {"src": src, "gw": self, "is_replay": True})
            if env is None:
                # Dedupe or ratelimit dropped it during replay
                success_ids.append(row_id)
                continue
            if self.route(env, src):
                success_ids.append(row_id)
                logger.info("[MGC] 🔄 Replayed quarantined message [id=%s] for '%s'", env.get("id"), source_id)
            else:
                # Sink remains unreachable for this source
                failed_sources.add(source_id)
        if success_ids:
            Quarantine.delete_ids(success_ids)
        return len(success_ids)

    async def retry_pending_worker(self, interval: float = 10.0):
        """Continuous background coroutine draining retryable quarantine entries."""
        logger.info("[MGC] 🔄 Started background quarantine retry worker (interval=%.1fs)", interval)
        while True:
            try:
                await asyncio.sleep(interval)
                await asyncio.to_thread(self.retry_pending)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.warning("[MGC Retry Worker] Error in retry loop: %s", e)


# Module-level convenience accessor (backwards compatible)
_gateway: Gateway | None = None


def get_gateway(registry: Registry | None = None, tenant: str = "default") -> Gateway:
    global _gateway
    if _gateway is None:
        _gateway = Gateway.get(registry=registry, tenant=tenant)
    return _gateway
