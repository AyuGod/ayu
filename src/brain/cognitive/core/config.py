"""
Dynamic Configuration Loader for Brain Cognitive Engine
═══════════════════════════════════════════════════════
100% portable and zero-hardcoding configuration resolver:
- Works standalone in any codebase, CLI, Docker container, or host framework.
- Resolves paths and policies dynamically from:
    1. Explicit constructor/runtime arguments
    2. Environment variables (COGNITIVE_*)
    3. Workspace/user config files (cognitive.json / config.json / pyproject)
    4. Host adapter hooks (only if already mounted by a host app)
    5. Clean XDG / platform local app data defaults
"""

from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


def _default_platform_data_dir(app_name: str = "cognitive") -> Path:
    """Resolve portable platform data directory without hardcoding host repo layout."""
    env_dir = os.environ.get("COGNITIVE_DATA_DIR") or os.environ.get("COGNITIVE_HOME")
    if env_dir:
        return Path(env_dir).expanduser().resolve()

    cwd_cog = Path.cwd() / ".cognitive"
    if cwd_cog.is_dir():
        return cwd_cog.resolve()

    # Non-invasive optional discovery of existing cognitive.db in cwd ancestors
    for parent in [Path.cwd(), *Path.cwd().parents]:
        if (parent / "cognitive.db").is_file() or (parent / "config.json").is_file():
            # Only adopt an ancestor directory if it looks like a cognitive data/pkg root
            if (parent / "cognitive.db").is_file():
                return parent.resolve()
        if any((parent / m).exists() for m in (".git", "pyproject.toml", "package.json")):
            break

    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
    return (base / app_name).resolve()


@dataclass
class EmbedderSpec:
    """Dynamic configuration for local ONNX / pluggable semantic embeddings."""
    provider: str = "auto"               # "auto" | "onnx" | "hash"
    model_id: str = ""                   # e.g. "intfloat/multilingual-e5-small"
    model_dir: str | None = None      # Directory containing model.onnx + tokenizer.json (+ optional embedder.json)
    model_file: str = "model.onnx"
    tokenizer_file: str = "tokenizer.json"
    dim: int = 384
    max_length: int = 512
    pooling: str = "mean"                # "mean" | "cls"
    l2_normalize: bool = True
    query_prefix: str = ""
    passage_prefix: str = ""
    intra_op_threads: int = 0            # 0 = ORT default
    fallback_to_hash: bool = True

    @classmethod
    def from_dir(cls, model_dir: Path, **overrides: Any) -> EmbedderSpec:
        """Load self-describing embedder metadata from a model directory."""
        meta_file = model_dir / "embedder.json"
        data: dict[str, Any] = {
            "provider": "onnx",
            "model_dir": str(model_dir),
        }
        if meta_file.is_file():
            try:
                loaded = json.loads(meta_file.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    if "embedder_id" in loaded and "model_id" not in loaded:
                        loaded["model_id"] = loaded["embedder_id"]
                    data.update(loaded)
            except Exception:
                pass
        else:
            # Inspect standard Transformers/SentenceTransformers config files dynamically
            cfg_file = model_dir / "config.json"
            if cfg_file.is_file():
                try:
                    cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
                    if "hidden_size" in cfg:
                        data["dim"] = int(cfg["hidden_size"])
                    if "max_position_embeddings" in cfg:
                        data["max_length"] = min(512, int(cfg["max_position_embeddings"]))
                except Exception:
                    pass
            pool_file = model_dir / "1_Pooling" / "config.json"
            if not pool_file.is_file():
                pool_file = model_dir / "pooling_config.json"
            if pool_file.is_file():
                try:
                    pcfg = json.loads(pool_file.read_text(encoding="utf-8"))
                    if pcfg.get("pooling_mode_cls_token"):
                        data["pooling"] = "cls"
                    elif pcfg.get("pooling_mode_mean_tokens"):
                        data["pooling"] = "mean"
                except Exception:
                    pass
            # Detect common onnx filenames automatically
            for cand in ("model.onnx", "model_quantized.onnx", "model_int8.onnx", "model_O4.onnx"):
                if (model_dir / cand).is_file():
                    data["model_file"] = cand
                    break
            data.setdefault("model_id", model_dir.name)

        data.update({k: v for k, v in overrides.items() if v is not None})
        valid_fields = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in data.items() if k in valid_fields})


@dataclass
class CognitiveConfig:
    """Master zero-hardcoding configuration for CognitiveAdapter & daemons."""
    data_dir: Path = field(default_factory=_default_platform_data_dir)
    db_path: Path | None = None
    journal_path: Path | None = None
    log_path: Path | None = None
    config_file: Path | None = None
    app_map_path: Path | None = None
    state_sync_file: Path | None = None
    pids_sync_file: Path | None = None
    shm_name: str = "cognitive_hw_state"
    timezone: str = "UTC"

    # Identity & platform policies (completely host-configurable, zero hardcoded owner strings)
    owner_aliases: tuple[str, ...] = ("owner", "self", "me", "user")
    platform_trust_defaults: dict[str, float] = field(default_factory=dict)
    default_platform_trust: float = 0.65

    # Lexicons & keywords loaded dynamically or merged with user config
    critical_keywords: tuple[str, ...] = (
        "emergency", "hospital", "ambulance", "icu", "surgery", "accident", "sos", "fire",
        "server down", "p1 outage", "power failure", "production incident", "security breach",
    )
    urgent_keywords: tuple[str, ...] = (
        "urgent", "blocker", "critical", "immediately", "asap", "deadline", "due", "tomorrow", "tonight",
    )

    # Knobs
    focus_strictness: float = 0.60
    hourly_budget_max: int = 3
    privacy_mode: str = "STRICT_LOCAL"
    shadow_mode_active: bool = False

    # Semantic Embedder spec
    embedder: EmbedderSpec = field(default_factory=EmbedderSpec)

    # Shared memory & monitor intervals
    poll_interval_sec: float = 1.0
    screen_diff_interval_sec: float = 2.5

    # Inbound chat burst coalescing & multilingual informative detector
    burst_debounce_sec: float = 15.0
    burst_max_wait_sec: float = 60.0
    burst_max_messages: int = 6
    informative_llm_enabled: bool = True
    informative_llm_rpm_limit: float = 20.0
    informative_group_rpm_limit: float = 6.0
    informative_report_language: str = "en"

    def __post_init__(self) -> None:
        self.data_dir = Path(self.data_dir).expanduser().resolve()
        if self.db_path is None:
            env_db = os.environ.get("COGNITIVE_DB_PATH")
            self.db_path = Path(env_db).expanduser().resolve() if env_db else (self.data_dir / "cognitive.db")
        else:
            p_str = str(self.db_path)
            self.db_path = self.db_path if p_str == ":memory:" else Path(self.db_path).expanduser().resolve()

        if self.journal_path is None:
            self.journal_path = self.data_dir / "commitment_journal.jsonl"
        else:
            self.journal_path = Path(self.journal_path).expanduser().resolve()

        if self.log_path is None:
            env_log = os.environ.get("COGNITIVE_LOG_FILE")
            self.log_path = Path(env_log).expanduser().resolve() if env_log else (self.data_dir / "logs" / "cognitive.jsonl")
        else:
            self.log_path = Path(self.log_path).expanduser().resolve()

        if self.config_file is None:
            env_cfg = os.environ.get("COGNITIVE_CONFIG_FILE")
            self.config_file = Path(env_cfg).expanduser().resolve() if env_cfg else (self.data_dir / "config.json")
        else:
            self.config_file = Path(self.config_file).expanduser().resolve()

        if self.app_map_path is None:
            env_map = os.environ.get("COGNITIVE_APP_MAP")
            if env_map:
                self.app_map_path = Path(env_map).expanduser().resolve()
            else:
                pkg_map = Path(__file__).resolve().parents[1] / "daemon" / "app.map"
                self.app_map_path = (self.data_dir / "app.map") if (self.data_dir / "app.map").is_file() else pkg_map
        else:
            self.app_map_path = Path(self.app_map_path).expanduser().resolve()

        if os.environ.get("COGNITIVE_SHM_NAME"):
            self.shm_name = os.environ["COGNITIVE_SHM_NAME"]
        if os.environ.get("COGNITIVE_TZ"):
            self.timezone = os.environ["COGNITIVE_TZ"]

        # Resolve embedder from env / directory if not explicitly provided
        env_model_dir = os.environ.get("COGNITIVE_EMBED_MODEL_DIR")
        if env_model_dir and not self.embedder.model_dir:
            mdir = Path(env_model_dir).expanduser().resolve()
            if mdir.is_dir():
                self.embedder = EmbedderSpec.from_dir(mdir)
        elif self.embedder.model_dir:
            mdir = Path(self.embedder.model_dir).expanduser().resolve()
            if mdir.is_dir() and (mdir / "embedder.json").is_file():
                self.embedder = EmbedderSpec.from_dir(
                    mdir,
                    provider=self.embedder.provider if self.embedder.provider != "auto" else "onnx",
                )

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        if str(self.db_path) != ":memory:" and self.db_path is not None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        if self.journal_path is not None:
            self.journal_path.parent.mkdir(parents=True, exist_ok=True)
        if self.log_path is not None:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)

    @classmethod
    def from_file(cls, path: Path | str, **overrides: Any) -> CognitiveConfig:
        p = Path(path).expanduser().resolve()
        raw: dict[str, Any] = {}
        if p.is_file():
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                raw = {}
        raw.update({k: v for k, v in overrides.items() if v is not None})
        emb_raw = raw.pop("embedder", None)
        emb = EmbedderSpec(**emb_raw) if isinstance(emb_raw, dict) else (emb_raw if isinstance(emb_raw, EmbedderSpec) else EmbedderSpec())
        if "owner_aliases" in raw and isinstance(raw["owner_aliases"], list):
            raw["owner_aliases"] = tuple(raw["owner_aliases"])
        if "critical_keywords" in raw and isinstance(raw["critical_keywords"], list):
            raw["critical_keywords"] = tuple(raw["critical_keywords"])
        if "urgent_keywords" in raw and isinstance(raw["urgent_keywords"], list):
            raw["urgent_keywords"] = tuple(raw["urgent_keywords"])
        valid = {f for f in cls.__dataclass_fields__ if f != "embedder"}
        filtered = {k: v for k, v in raw.items() if k in valid}
        return cls(embedder=emb, **filtered)

    @classmethod
    def from_env(cls, **overrides: Any) -> CognitiveConfig:
        cfg_file = overrides.pop("config_file", None) or os.environ.get("COGNITIVE_CONFIG_FILE")
        if cfg_file and Path(cfg_file).is_file():
            return cls.from_file(cfg_file, **overrides)
        return cls(**overrides)


_GLOBAL_CFG_LOCK = threading.RLock()
_GLOBAL_CFG: CognitiveConfig | None = None


def get_cognitive_config() -> CognitiveConfig:
    global _GLOBAL_CFG
    with _GLOBAL_CFG_LOCK:
        if _GLOBAL_CFG is None:
            _GLOBAL_CFG = CognitiveConfig.from_env()
        return _GLOBAL_CFG


def set_cognitive_config(config: CognitiveConfig) -> CognitiveConfig:
    global _GLOBAL_CFG
    with _GLOBAL_CFG_LOCK:
        _GLOBAL_CFG = config
        return _GLOBAL_CFG

