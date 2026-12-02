"""
Dynamic Configuration and Discovery System for MCP Servers.
100% configuration-driven from mcp_config.json, with automatic discovery
of local MCP servers and zero hardcoded server dependencies.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.config import (
    MCP_CONFIG_FILE as DEFAULT_CONFIG_PATH,
    PROJECT_ROOT,
    TOOLS_MCP_DIR,
)

logger = logging.getLogger("AYU.MCPBridge.Config")


def find_project_root() -> Path:
    """Finds the root directory of the AYU project."""
    return PROJECT_ROOT


def resolve_executable(name: str) -> str:
    """Resolves an executable in system PATH or common user program paths."""
    found = shutil.which(name)
    if found:
        return found

    # Windows user path checks for uv, npx, python, node
    user_profile = os.environ.get("USERPROFILE", "")
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    app_data = os.environ.get("APPDATA", "")

    candidates = [
        Path(user_profile) / ".local" / "bin" / f"{name}.exe",
        Path(local_app_data) / "Programs" / name / f"{name}.exe",
        Path(app_data) / "npm" / f"{name}.cmd",
        Path(app_data) / "npm" / name,
    ]
    for p in candidates:
        if p.is_file():
            return str(p)

    return name


@dataclass
class MCPServerConfig:
    """Generic configuration for any Model Context Protocol (MCP) server."""
    name: str
    command: str
    args: List[str] = field(default_factory=list)
    cwd: Optional[Path] = None
    env: Dict[str, str] = field(default_factory=dict)
    enabled: bool = True
    auto_restart: bool = True
    timeout_seconds: float = 60.0
    prefix: str = ""
    description: str = ""
    pre_warm: bool = False
    scope: str = "all"
    voice_tools: Optional[List[str]] = None

    def __post_init__(self):
        # Resolve command executable if necessary
        if self.command:
            resolved = resolve_executable(self.command)
            if resolved:
                self.command = resolved

        # Ensure cwd is a Path if provided
        if self.cwd is not None and not isinstance(self.cwd, Path):
            self.cwd = Path(self.cwd)

        # Default prefix to <server_name>__
        if not self.prefix:
            clean_name = self.name.replace("-", "_").replace(".", "_")
            self.prefix = f"{clean_name}__"

    def to_dict(self) -> Dict[str, Any]:
        """Serializes server config to a standard dictionary."""
        return {
            "name": self.name,
            "command": self.command,
            "args": self.args,
            "cwd": str(self.cwd) if self.cwd else None,
            "env": self.env,
            "enabled": self.enabled,
            "auto_restart": self.auto_restart,
            "timeout_seconds": self.timeout_seconds,
            "prefix": self.prefix,
            "description": self.description,
            "pre_warm": self.pre_warm,
            "scope": self.scope,
            "voice_tools": self.voice_tools,
        }

    @classmethod
    def from_dict(cls, name: str, data: Dict[str, Any]) -> MCPServerConfig:
        """Constructs an MCPServerConfig from dictionary representation."""
        cwd_val = data.get("cwd")
        if cwd_val:
            cwd_str = (
                str(cwd_val)
                .replace("${PROJECT_ROOT}/tools/mcp", str(TOOLS_MCP_DIR))
                .replace("${PROJECT_ROOT}", str(PROJECT_ROOT))
                .replace("${TOOLS_DIR}", str(TOOLS_MCP_DIR))
            )
            cwd_path = Path(cwd_str)
        else:
            cwd_path = None

        raw_args = list(data.get("args", []))
        args = [
            str(a)
            .replace("${PROJECT_ROOT}/tools/mcp", str(TOOLS_MCP_DIR))
            .replace("${PROJECT_ROOT}", str(PROJECT_ROOT))
            .replace("${TOOLS_DIR}", str(TOOLS_MCP_DIR))
            for a in raw_args
        ]
        raw_env = dict(data.get("env", {}))
        env = {}
        for k, v in raw_env.items():
            val = str(v)
            if val.startswith("${") and val.endswith("}"):
                env[k] = os.environ.get(val[2:-1], "")
            else:
                env[k] = val
        cmd_raw = data.get("command", "uv")
        cmd_str = (
            str(cmd_raw)
            .replace("${PROJECT_ROOT}/tools/mcp", str(TOOLS_MCP_DIR))
            .replace("${PROJECT_ROOT}", str(PROJECT_ROOT))
            .replace("${TOOLS_DIR}", str(TOOLS_MCP_DIR))
        )
        resolved_cmd = resolve_executable(cmd_str)
        try:
            p_obj = Path(resolved_cmd)
            if p_obj.is_file():
                resolved_cmd = str(p_obj.resolve())
        except Exception:
            pass

        return cls(
            name=name,
            command=resolved_cmd,
            args=args,
            cwd=cwd_path,
            env=env,
            enabled=data.get("enabled", True),
            auto_restart=data.get("auto_restart", True),
            timeout_seconds=float(data.get("timeout_seconds", 60.0)),
            prefix=data.get("prefix") or f"{name.replace('-', '_')}__",
            description=data.get("description", f"MCP server '{name}'"),
            pre_warm=bool(data.get("pre_warm", False)),
            scope=str(data.get("scope", "all")).lower().strip(),
            voice_tools=data.get("voice_tools"),
        )


class MCPConfigRegistry:
    """Registry maintaining active MCP server configurations loaded from JSON and auto-discovery."""

    def __init__(self, config_file: Optional[Path] = None):
        self.config_file = config_file or DEFAULT_CONFIG_PATH
        self.servers: Dict[str, MCPServerConfig] = {}
        self.load()

    def load(self) -> None:
        """Loads configuration from JSON file and runs dynamic local auto-discovery."""
        self.servers.clear()

        if self.config_file.is_file():
            self._load_from_json(self.config_file)

        # Dynamically auto-discover any local server folders in tools/mcp
        self._auto_discover_local_servers()

    def _load_from_json(self, path: Path) -> None:
        """Parses standard mcpServers JSON configuration."""
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)

            # Support standard "mcpServers" format (Claude / Antigravity / Cursor)
            if "mcpServers" in data and isinstance(data["mcpServers"], dict):
                for s_name, s_data in data["mcpServers"].items():
                    if isinstance(s_data, dict):
                        cfg = MCPServerConfig.from_dict(s_name, s_data)
                        self.servers[s_name] = cfg

            # Also support generic "servers" list/dict format
            elif "servers" in data:
                if isinstance(data["servers"], list):
                    for item in data["servers"]:
                        if isinstance(item, dict) and "name" in item:
                            cfg = MCPServerConfig.from_dict(item["name"], item)
                            self.servers[cfg.name] = cfg
                elif isinstance(data["servers"], dict):
                    for s_name, s_data in data["servers"].items():
                        if isinstance(s_data, dict):
                            cfg = MCPServerConfig.from_dict(s_name, s_data)
                            self.servers[s_name] = cfg

        except Exception as err:
            logger.error("Failed to load MCP configuration from %s: %s", path, err)

    def _auto_discover_local_servers(self) -> None:
        """
        Dynamically detects any unconfigured subdirectories in tools/mcp
        containing a manifest.json, pyproject.toml, or package.json.
        """
        if not TOOLS_MCP_DIR.is_dir():
            return

        uv_bin = resolve_executable("uv")
        npx_bin = resolve_executable("npx")

        for item in TOOLS_MCP_DIR.iterdir():
            if not item.is_dir():
                continue

            folder_name = item.name.lower()
            if folder_name in ("bridge", "mcp-bridge", "__pycache__", ".venv", "store", "node_modules"):
                continue

            # Skip if already explicitly configured
            if item.name in self.servers or folder_name in self.servers:
                continue

            # 1. Check for Antigravity / MCP manifest.json
            manifest_file = item / "manifest.json"
            if manifest_file.is_file():
                try:
                    with open(manifest_file, "r", encoding="utf-8") as mf:
                        m_data = json.load(mf)
                    m_server = m_data.get("server", {})
                    m_cfg = m_server.get("mcp_config", {})
                    if m_cfg and "command" in m_cfg:
                        cmd = m_cfg.get("command", "uv")
                        raw_args = m_cfg.get("args", [])
                        args = [str(a).replace("${__dirname}", str(item)) for a in raw_args]
                        clean_name = item.name.replace("-mcp", "").replace("_mcp", "")
                        self.servers[item.name] = MCPServerConfig(
                            name=item.name,
                            command=cmd,
                            args=args,
                            cwd=item,
                            enabled=True,
                            prefix=f"{clean_name}__",
                            description=m_data.get("description", f"Auto-discovered MCP tool {item.name}"),
                        )
                        continue
                except Exception as e:
                    logger.debug("Could not parse manifest in %s: %s", item, e)

            # 2. Check for Python pyproject.toml
            if (item / "pyproject.toml").is_file():
                clean_name = item.name.replace("-mcp", "").replace("_mcp", "")
                self.servers[item.name] = MCPServerConfig(
                    name=item.name,
                    command=uv_bin,
                    args=["--directory", str(item), "run", "python", "-m", clean_name],
                    cwd=item,
                    enabled=True,
                    prefix=f"{clean_name}__",
                    description=f"Auto-discovered Python MCP tool {item.name}",
                )
                continue

            # 3. Check for Node package.json
            if (item / "package.json").is_file():
                clean_name = item.name.replace("-mcp", "").replace("_mcp", "")
                self.servers[item.name] = MCPServerConfig(
                    name=item.name,
                    command=npx_bin,
                    args=["--prefix", str(item), "start"],
                    cwd=item,
                    enabled=True,
                    prefix=f"{clean_name}__",
                    description=f"Auto-discovered Node MCP tool {item.name}",
                )

    def get_server(self, name: str) -> Optional[MCPServerConfig]:
        """Retrieves server configuration by name or normalized key."""
        if name in self.servers:
            return self.servers[name]
        norm = name.lower().replace("_", "-")
        for s_name, cfg in self.servers.items():
            if s_name.lower().replace("_", "-") == norm:
                return cfg
        return None

    def list_servers(self) -> List[MCPServerConfig]:
        """Lists all registered server configurations."""
        return list(self.servers.values())

    def register_server(self, config: MCPServerConfig) -> None:
        """Registers a server config dynamically in memory."""
        self.servers[config.name] = config

    def save_to_file(self, path: Optional[Path] = None) -> None:
        """Saves current server configurations to a standard JSON file."""
        target = path or self.config_file
        data: Dict[str, Any] = {
            "mcpServers": {
                name: {
                    "command": cfg.command,
                    "args": cfg.args,
                    "env": cfg.env,
                    **({"cwd": str(cfg.cwd)} if cfg.cwd else {}),
                    **({"prefix": cfg.prefix} if cfg.prefix else {}),
                    **({"description": cfg.description} if cfg.description else {}),
                }
                for name, cfg in self.servers.items()
            }
        }
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)


__all__ = [
    "MCPServerConfig",
    "MCPConfigRegistry",
    "resolve_executable",
    "find_project_root",
    "PROJECT_ROOT",
    "TOOLS_MCP_DIR",
    "DEFAULT_CONFIG_PATH",
]
