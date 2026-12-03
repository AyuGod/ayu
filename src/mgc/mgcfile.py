# mgc/mgcfile.py
import configparser
import os
import pathlib
import secrets

from .sinks import register_sink as register_sink_type  # noqa: F401  (backwards-compat alias)

ROOT_MARKERS = (".git", "pyproject.toml", "package.json", "go.mod", "Cargo.toml", "requirements.txt")

REQUIRED = {
    "mcp": ["command", "tool"],
    "script": ["run"],
    "webhook": [],
    "poll": ["url"],
    "file": ["path"],
    "callable": ["call"],
    "function": ["call"],
    "sqlite_bridge": ["db_path"],
}


def find_project_root(start_path=None) -> pathlib.Path:
    """Walk up from start_path (or cwd) to find the codebase root."""
    cur = pathlib.Path(start_path or os.getcwd()).resolve()
    if cur.is_file():
        cur = cur.parent
    if cur.name == ".mgc":
        cur = cur.parent
    elif ".mgc" in cur.parts:
        while cur.name != ".mgc" and cur.parent != cur:
            cur = cur.parent
        if cur.name == ".mgc":
            cur = cur.parent

    for parent in [cur, *cur.parents]:
        if any((parent / m).exists() for m in ROOT_MARKERS):
            return parent
    return cur


def _default_host_mgc_dir() -> pathlib.Path | None:
    """Optional host override via env var or host `core.config` if present."""
    env_dir = os.environ.get("MGC_HOME") or os.environ.get("MGC_CONFIG_DIR")
    if env_dir:
        return pathlib.Path(env_dir).expanduser().resolve()
    try:
        from core.config import MGC_DIR as _host_dir  # type: ignore
        if _host_dir:
            return pathlib.Path(_host_dir)
    except ImportError:
        pass
    return None


def get_mgc_dir(root_path=None) -> pathlib.Path:
    """
    Deterministic single-path MGC directory resolution (eliminating .config/mgc vs .mgc splits):
      1. Explicit `root_path` -> honors existing `<root>/.config/mgc` or `<root>/.mgc`, else `<root>/.mgc`
      2. Env var (`MGC_HOME` / `MGC_CONFIG_DIR`) or host `core.config.MGC_DIR`
      3. Nearest `.config/mgc` or `.mgc` from cwd ancestors
    """
    if root_path is None:
        env_dir = os.environ.get("MGC_HOME") or os.environ.get("MGC_CONFIG_DIR")
        if env_dir:
            return pathlib.Path(env_dir).expanduser().resolve()
        host_dir = _default_host_mgc_dir()
        if host_dir is not None:
            return host_dir
        proj = find_project_root(None)
        if (proj / ".config" / "mgc").is_dir():
            return proj / ".config" / "mgc"
        return proj / ".mgc"

    root = find_project_root(root_path)
    if root.name == ".mgc":
        root = root.parent
    # If caller passed an isolated/temp folder, only keep `.config/mgc` when that folder already uses it
    resolved_explicit = pathlib.Path(root_path).resolve()
    if resolved_explicit != root and resolved_explicit.is_dir() and any((resolved_explicit / m).exists() for m in (".git", "pyproject.toml", "package.json", "go.mod", "Cargo.toml", ".config")):
        root = resolved_explicit
    if (root / ".config" / "mgc").is_dir() and ((root / ".config" / "mgc" / "gateway.mgc").is_file() or (root / ".config" / "mgc" / "configs").is_dir()):
        return root / ".config" / "mgc"
    return root / ".mgc"


def init_mgc_dir(root_path=None) -> pathlib.Path:
    """Ensure the .mgc/ directory structure exists in the target codebase."""
    mgc_dir = get_mgc_dir(root_path)
    (mgc_dir / "configs").mkdir(parents=True, exist_ok=True)
    (mgc_dir / "cache").mkdir(exist_ok=True)
    (mgc_dir / "reports").mkdir(exist_ok=True)

    gw_file = mgc_dir / "gateway.mgc"
    if not gw_file.exists():
        gw_file.write_text(
            "[gateway]\n"
            "host = 127.0.0.1\n"
            "port = 7070\n"
            "secret = env:MGC_SECRET\n"
            "strict = true\n"
            "auto_stub_on_reject = true\n\n"
            "[discovery]\n"
            "mcp_configs = ~/.config/Claude/claude_desktop_config.json, ~/.cursor/mcp.json, .vscode/mcp.json, mcp.json\n"
            "scripts_dir = sources, bots, workers\n\n"
            "[alerts]\n"
            "via = console\n"
            "telegram = env:ALERT_BOT_TOKEN, env:ALERT_CHAT_ID\n\n"
            "[identity]\n"
            "owner_aliases = owner, me, user, self\n\n"
            "[pipeline]\n"
            "steps = noise_filter, tag_provenance, dedupe, redact, ratelimit, enrich\n\n"
            "[sinks]\n"
            "core = sqlite://messages.db\n\n"
            "[scanner]\n"
            "root = .\n"
            "exclude = node_modules, .venv, venv, dist, build, .git, .mgc\n"
            "feeds =\n"
            "feed_sha256 =\n"
            "cache_ttl = 7d\n"
            "min_score = 2\n"
            "ai = on\n"
            "annotate = off\n"
            "auto_patch = false\n",
            encoding="utf-8",
        )

    gitignore = mgc_dir / ".gitignore"
    if not gitignore.exists():
        gitignore.write_text("quarantine.db\ncache/\nreports/\n*.bak\n", encoding="utf-8")

    return mgc_dir


# Lazy path definition: does not create directories on module import
MGC_DIR = get_mgc_dir()
CONF = MGC_DIR / "configs"
GW_CONFIG = MGC_DIR / "gateway.mgc"
DB_PATH = MGC_DIR / "quarantine.db"
CACHE_DIR = MGC_DIR / "cache"
REPORTS_DIR = MGC_DIR / "reports"


def set_workspace(root_path, ensure: bool = True):
    """Dynamically rebind MGC paths to another target codebase (and sync src.mgc/mgc aliases)."""
    global MGC_DIR, CONF, GW_CONFIG, DB_PATH, CACHE_DIR, REPORTS_DIR
    import sys

    target_dir = init_mgc_dir(root_path) if (ensure and root_path is not None) else get_mgc_dir(root_path)
    for mod_name in ("mgc.mgcfile", "src.mgc.mgcfile"):
        mod = sys.modules.get(mod_name)
        if mod is not None:
            mod.MGC_DIR = target_dir
            mod.CONF = target_dir / "configs"
            mod.GW_CONFIG = target_dir / "gateway.mgc"
            mod.DB_PATH = target_dir / "quarantine.db"
            mod.CACHE_DIR = target_dir / "cache"
            mod.REPORTS_DIR = target_dir / "reports"
    MGC_DIR = target_dir
    CONF = MGC_DIR / "configs"
    GW_CONFIG = MGC_DIR / "gateway.mgc"
    DB_PATH = MGC_DIR / "quarantine.db"
    CACHE_DIR = MGC_DIR / "cache"
    REPORTS_DIR = MGC_DIR / "reports"
    return MGC_DIR


def _cp():
    return configparser.ConfigParser(inline_comment_prefixes=("#",), interpolation=None)


def load(path):
    cp = _cp()
    cp.read(path, encoding="utf-8")
    return cp


def resolve(value: str) -> str:
    """env:NAME -> environment value. MGC_SECRET is persisted to gateway.mgc
    so the CLI and server share the same secret across processes."""
    import re as _re

    if not value:
        return ""
    val = value.strip()
    if val.startswith("env:"):
        env_key = val[4:].strip()
        if env_key == "MGC_SECRET":
            # 1) environment variable takes precedence
            if os.environ.get("MGC_SECRET"):
                return os.environ["MGC_SECRET"]
            # 2) persisted literal secret in gateway.mgc
            try:
                if GW_CONFIG.is_file():
                    text = GW_CONFIG.read_text(encoding="utf-8")
                    m = _re.search(r"^\s*secret\s*=\s*([^\s#]+)", text, flags=_re.M)
                    if m:
                        secret = m.group(1)
                        os.environ["MGC_SECRET"] = secret
                        return secret
            except Exception:  # noqa: BLE001
                pass
            # 3) generate, persist, and return
            secret = secrets.token_hex(32)
            os.environ["MGC_SECRET"] = secret
            try:
                if GW_CONFIG.is_file():
                    text = GW_CONFIG.read_text(encoding="utf-8")
                    text = _re.sub(
                        r"^(?:\s*secret\s*=\s*).*$",
                        f"secret = {secret}",
                        text,
                        flags=_re.M,
                    )
                    if not _re.search(r"^\s*secret\s*=", text, flags=_re.M):
                        text = text.replace("[gateway]", "[gateway]\nsecret = " + secret, 1)
                    GW_CONFIG.write_text(text, encoding="utf-8")
                    try:
                        os.chmod(GW_CONFIG, 0o600)
                    except OSError:
                        pass
            except Exception:  # noqa: BLE001
                pass
            return secret
        return os.environ.get(env_key, "")
    return val


def register_source_type(type_name: str, required_keys: list[str]):
    """Allow custom adapter plugins to dynamically register required [connect] keys."""
    REQUIRED[type_name] = required_keys


def missing(cp) -> list[str]:
    """Return list of configuration problems; empty list means config is complete."""
    if not cp.has_section("source"):
        return ["[source] section"]
    typ = cp.get("source", "type", fallback="").strip()
    if typ not in REQUIRED:
        return [f"source.type must be one of {list(REQUIRED)}"]
    out = []
    for key in REQUIRED[typ]:
        v = cp.get("connect", key, fallback="").strip()
        if not v or v.upper() == "TODO":
            out.append(f"connect.{key}")
    auth = cp.get("connect", "auth", fallback="").strip()
    if auth.upper() == "TODO":
        out.append("connect.auth (set env:VAR or delete line if none)")
    elif auth.startswith("env:") and not resolve(auth):
        out.append(f"environment variable {auth[4:].strip()} is not set")
    return out


def write_stub(name: str, typ: str = "script", hints: dict | None = None, conf_dir: pathlib.Path | None = None) -> pathlib.Path:
    """Create .mgc/configs/<name>.mgc with detected values prefilled and TODO for unknowns."""
    hints = hints or {}
    safe_name = "".join(c if c.isalnum() or c in "_-" else "_" for c in name.lower()).strip("_") or "unknown_source"
    target_dir = conf_dir or CONF
    target_dir.mkdir(parents=True, exist_ok=True)
    path = target_dir / f"{safe_name}.mgc"
    if path.exists():
        return path

    if typ not in REQUIRED:
        typ = "script"

    auth_val = hints.get("auth", "")
    lines = [
        f"# {safe_name}.mgc auto-generated, status: UNCONFIGURED",
        f"# Discovered in: {hints.get('discovered_in', 'runtime-detection')}",
        f"# Tenant: {hints.get('tenant', 'default')}",
        "[source]",
        f"name = {safe_name}",
        f"type = {typ}",
        f"platform = {hints.get('platform', safe_name)}",
        f"tenant = {hints.get('tenant', 'default')}",
        "status = unconfigured",
        "",
        "[connect]",
    ]
    for key in REQUIRED.get(typ, []):
        lines.append(f"{key} = {hints.get(key, 'TODO')}")
    if auth_val:
        lines.append(f"auth = {auth_val}")
    else:
        lines.append("# auth = env:MY_TOKEN  # uncomment if required")
    if typ in ("mcp", "script", "poll", "file", "sqlite_bridge"):
        lines.append(f"every = {hints.get('every', '30s')}")
    if typ == "sqlite_bridge":
        lines += [
            "",
            "[bridge]",
            f"table = {hints.get('table', 'messages')}",
            f"id_col = {hints.get('id_col', 'id')}",
            f"chat_col = {hints.get('chat_col', 'chat_jid')}",
            f"sender_col = {hints.get('sender_col', 'sender')}",
            f"text_col = {hints.get('text_col', 'content')}",
            f"ts_col = {hints.get('ts_col', 'timestamp')}",
            f"from_me_col = {hints.get('from_me_col', '')}",
            f"direction_col = {hints.get('direction_col', '')}",
            f"chats_table = {hints.get('chats_table', '')}",
        ]
    lines += [
        "",
        "[map] # blank = gateway auto-guesses",
        f"text = {hints.get('map_text', '')}",
        f"sender = {hints.get('map_sender', '')}",
        f"time = {hints.get('map_time', '')}",
        f"id = {hints.get('map_id', '')}",
        "",
        "[route]",
        f"to = {hints.get('route_to', 'core')}",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")
    return path
