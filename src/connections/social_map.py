"""
src/connections/social_map.py
═══════════════════════════════════════════════════════════════════════════════
Unified, mtime-cached loader & query helpers for `src/connections/socialmedia.map`.
Single source of truth for social/messaging platform aliases, Android packages,
domains, PC processes, browser packages, and persistent non-chat noise patterns.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any

_DEFAULT_MAP_PATH = Path(__file__).resolve().parent / "socialmedia.map"
_LOCK = threading.RLock()
_CACHED_MTIME: float = -1.0
_CACHED_PATH: Path | None = None
_COMPILED: dict[str, Any] = {}


def _resolve_map_path(map_path: Path | None = None) -> Path:
    if map_path is not None:
        return Path(map_path)
    try:
        from core.config import SOCIAL_MEDIA_MAP_FILE

        return Path(SOCIAL_MEDIA_MAP_FILE)
    except Exception:
        return _DEFAULT_MAP_PATH


def _compile_map(raw: dict[str, Any]) -> dict[str, Any]:
    browsers = raw.get("browsers") or {}
    browser_pkgs = frozenset(
        str(p).strip() for p in (browsers.get("android_packages") or []) if str(p).strip()
    )
    strip_tokens = [str(t).strip() for t in (browsers.get("strip_tokens") or []) if str(t).strip()]

    platforms_raw: dict[str, dict[str, Any]] = raw.get("platforms") or {}
    pkg_to_channel: dict[str, str] = {}
    pkg_to_family: dict[str, str] = {}
    alias_pairs: list[tuple[str, str]] = []
    domain_and_alias_tokens: list[str] = []

    for family, cfg in platforms_raw.items():
        fam = str(family).lower().strip()
        if not fam or not isinstance(cfg, dict):
            continue
        chan = str(cfg.get("mobile_channel_id") or f"{fam}_mobile").strip()
        for pkg in cfg.get("android_packages") or []:
            p_str = str(pkg).strip()
            if p_str:
                pkg_to_channel[p_str] = chan
                pkg_to_family[p_str.lower()] = fam

        alias_pairs.append((fam, fam))
        for tok in (cfg.get("aliases") or []) + (cfg.get("domains") or []) + (cfg.get("pc_processes") or []):
            t_low = str(tok).strip().lower()
            if t_low:
                alias_pairs.append((t_low, fam))
                domain_and_alias_tokens.append(t_low)

    # Match longer aliases first (e.g. "web.whatsapp.com" before "wa")
    alias_pairs.sort(key=lambda pair: len(pair[0]), reverse=True)

    all_strip = sorted({t.lower() for t in (strip_tokens + list(platforms_raw.keys()) + domain_and_alias_tokens) if t}, key=len, reverse=True)
    strip_rx = re.compile(
        r"\b(?:" + "|".join(re.escape(t) for t in all_strip) + r")\b",
        re.IGNORECASE,
    ) if all_strip else re.compile(r"$^")

    phone_plat_tokens = sorted(
        {t for t in domain_and_alias_tokens if len(t) >= 3},
        key=len,
        reverse=True,
    )
    phone_plat_rx = re.compile(
        r"\b(" + "|".join(re.escape(t) for t in phone_plat_tokens) + r")\b",
        re.IGNORECASE,
    ) if phone_plat_tokens else re.compile(r"$^")

    noise_pats = [str(p).strip() for p in (raw.get("non_chat_noise_patterns") or []) if str(p).strip()]
    noise_rx = re.compile(r"(?:" + "|".join(noise_pats) + r")", re.IGNORECASE) if noise_pats else re.compile(r"$^")

    return {
        "raw": raw,
        "browser_packages": browser_pkgs,
        "pkg_to_channel": pkg_to_channel,
        "pkg_to_family": pkg_to_family,
        "alias_pairs": alias_pairs,
        "strip_rx": strip_rx,
        "phone_plat_rx": phone_plat_rx,
        "noise_rx": noise_rx,
    }


def _get_compiled(map_path: Path | None = None) -> dict[str, Any]:
    global _CACHED_MTIME, _CACHED_PATH, _COMPILED
    target = _resolve_map_path(map_path)
    with _LOCK:
        try:
            mtime = target.stat().st_mtime if target.is_file() else -1.0
        except OSError:
            mtime = -1.0

        if _COMPILED and _CACHED_PATH == target and mtime == _CACHED_MTIME:
            return _COMPILED

        raw: dict[str, Any] = {}
        if target.is_file():
            try:
                loaded = json.loads(target.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    raw = loaded
            except Exception:
                raw = {}
        _COMPILED = _compile_map(raw)
        _CACHED_PATH = target
        _CACHED_MTIME = mtime
        return _COMPILED


def load_social_map(map_path: Path | None = None) -> dict[str, Any]:
    return dict(_get_compiled(map_path).get("raw") or {})


def normalize_platform_family(raw: str, *, map_path: Path | None = None) -> str:
    p = (raw or "").lower().strip()
    if not p:
        return ""
    comp = _get_compiled(map_path)
    if p in comp["pkg_to_family"]:
        return comp["pkg_to_family"][p]
    for alias, fam in comp["alias_pairs"]:
        if len(alias) <= 2:
            if p == alias:
                return fam
        elif alias in p:
            return fam
    return p


def resolve_android_channel(app_pkg: str, *, map_path: Path | None = None) -> str:
    pkg = (app_pkg or "").strip()
    comp = _get_compiled(map_path)
    if pkg in comp["pkg_to_channel"]:
        return comp["pkg_to_channel"][pkg]
    return f"mobile_{pkg.split('.')[-1]}" if pkg else "mobile_unknown"


def get_browser_packages(*, map_path: Path | None = None) -> frozenset[str]:
    return _get_compiled(map_path)["browser_packages"]


def get_strip_tokens_regex(*, map_path: Path | None = None) -> re.Pattern[str]:
    return _get_compiled(map_path)["strip_rx"]


def get_phone_platform_regex(*, map_path: Path | None = None) -> re.Pattern[str]:
    return _get_compiled(map_path)["phone_plat_rx"]


def get_non_chat_noise_regex(*, map_path: Path | None = None) -> re.Pattern[str]:
    return _get_compiled(map_path)["noise_rx"]


def get_messaging_packages(*, map_path: Path | None = None) -> frozenset[str]:
    return frozenset(_get_compiled(map_path)["pkg_to_channel"].keys())

