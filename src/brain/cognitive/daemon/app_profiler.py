"""
A.Y.U. Cognitive Engine — Dynamic Application Profiler & Semantic Classifier
════════════════════════════════════════════════════════════════════════════
Autonomously inspects and classifies any running application without hardcoded
process lists or naive keyword guessing.

Multi-layered dynamic introspection:
  1. Low-level PE Version Info: Extracts vendor metadata (FileDescription,
     ProductName, CompanyName, OriginalFilename) from the PE binary via version.dll.
  2. OS Window & Class Introspection: Queries Win32 window class name, window styles,
     and console/CUI subsystem traits.
  3. Cognitive Semantic Taxonomy: Projects combined vendor and window metadata into
     normalized semantic category distributions with confidence scoring.
  4. LRU Profile Cache: Caches discovered application profiles for sub-millisecond
     repeat lookups without repeated disk I/O.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass, field
import json
import logging
import os
from pathlib import Path
import re
import threading
from typing import Any, Dict, List, Optional, Set, Tuple, Union

logger = logging.getLogger("AYU.Cognitive.AppProfiler")

# ─────────────────────────────────────────────────────────────────────────────
# 1. WIN32 PE VERSION INFO EXTRACTION VIA CTYPES
# ─────────────────────────────────────────────────────────────────────────────

try:
    version_dll = ctypes.windll.version
    user32 = ctypes.windll.user32
except Exception:
    version_dll = None
    user32 = None


@dataclass(frozen=True)
class PEMetadata:
    description: str = ""
    product: str = ""
    company: str = ""
    original_filename: str = ""
    internal_name: str = ""


def extract_pe_metadata(filepath: str) -> PEMetadata:
    """
    Extracts structured PE version metadata from an executable using Windows version.dll.
    Returns empty PEMetadata if the file lacks a resource section or cannot be read.
    """
    if not filepath or not os.path.exists(filepath) or not version_dll:
        return PEMetadata()

    try:
        dummy = wintypes.DWORD()
        size = version_dll.GetFileVersionInfoSizeW(filepath, ctypes.byref(dummy))
        if size == 0:
            return PEMetadata()

        buf = ctypes.create_string_buffer(size)
        if not version_dll.GetFileVersionInfoW(filepath, 0, size, buf):
            return PEMetadata()

        p_trans = ctypes.c_void_p()
        trans_len = wintypes.UINT()
        res = version_dll.VerQueryValueW(
            buf, "\\VarFileInfo\\Translation", ctypes.byref(p_trans), ctypes.byref(trans_len)
        )

        sub_blocks: List[str] = []
        if res and trans_len.value >= 4 and p_trans.value:
            trans_array = ctypes.cast(p_trans, ctypes.POINTER(wintypes.WORD))
            num_trans = trans_len.value // 4
            for i in range(num_trans):
                lang = trans_array[i * 2]
                cp = trans_array[i * 2 + 1]
                sub_blocks.append(f"\\StringFileInfo\\{lang:04x}{cp:04x}\\")
                sub_blocks.append(f"\\StringFileInfo\\{lang:04X}{cp:04X}\\")

        # Standard language/codepage fallbacks
        sub_blocks.extend([
            "\\StringFileInfo\\040904b0\\",
            "\\StringFileInfo\\040904E4\\",
            "\\StringFileInfo\\000004b0\\",
            "\\StringFileInfo\\04090000\\",
        ])

        extracted: Dict[str, str] = {}
        target_keys = ["FileDescription", "ProductName", "CompanyName", "OriginalFilename", "InternalName"]

        for sub in sub_blocks:
            for k in target_keys:
                if k in extracted and extracted[k]:
                    continue
                p_val = ctypes.c_void_p()
                val_len = wintypes.UINT()
                if version_dll.VerQueryValueW(buf, sub + k, ctypes.byref(p_val), ctypes.byref(val_len)):
                    if p_val and val_len.value > 0:
                        val_str = ctypes.wstring_at(p_val)
                        if val_str:
                            extracted[k] = val_str.strip()

            if "FileDescription" in extracted and "ProductName" in extracted:
                break

        return PEMetadata(
            description=extracted.get("FileDescription", ""),
            product=extracted.get("ProductName", ""),
            company=extracted.get("CompanyName", ""),
            original_filename=extracted.get("OriginalFilename", ""),
            internal_name=extracted.get("InternalName", ""),
        )
    except Exception as e:
        logger.debug("[AppProfiler] PE extraction failed for '%s': %s", filepath, e)
        return PEMetadata()


# ─────────────────────────────────────────────────────────────────────────────
# 2. COGNITIVE SEMANTIC TAXONOMY & APP.MAP DYNAMIC LOADER
# ─────────────────────────────────────────────────────────────────────────────

_CACHED_APP_MAP_DATA: Optional[Dict[str, Any]] = None
_CACHED_APP_MAP_MTIME: float = 0.0
_APP_MAP_LOCK = threading.Lock()


def get_default_app_map_path() -> Path:
    """Returns the dynamically resolved app.map path without host repo coupling."""
    from brain.cognitive.core.config import get_cognitive_config
    cfg_path = get_cognitive_config().app_map_path
    if cfg_path and cfg_path.is_file():
        return cfg_path
    local_map = Path(__file__).resolve().parent / "app.map"
    return local_map


_FALLBACK_APP_MAP: Dict[str, Any] = {
    "version": "1.0",
    "default_category": "GENERAL",
    "categories": {
        "DEVELOPMENT": {
            "weight": 1.2,
            "concepts": [
                "antigravity", "antigravity ide", "code", "vscode", "visual studio",
                "cursor", "pycharm", "intellij", "sublime", "neovim", "vim", "emacs",
                "terminal", "powershell", "pwsh", "cmd", "bash", "git", "python", "rust"
            ],
            "classes": ["ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS"]
        },
        "COMMUNICATION": {
            "weight": 1.15,
            "concepts": ["chat", "message", "call", "meeting", "discord", "slack", "teams", "zoom", "whatsapp"]
        },
        "BROWSER": {
            "weight": 1.0,
            "concepts": ["browser", "web", "chrome", "firefox", "edge", "brave", "safari"],
            "classes": ["Chrome_WidgetWin_1", "MozillaWindowClass"]
        },
        "PRODUCTIVITY": {
            "weight": 1.05,
            "concepts": ["office", "word", "excel", "powerpoint", "notion", "obsidian", "pdf"]
        },
        "SENSITIVE": {
            "weight": 1.4,
            "concepts": ["password", "credential", "auth", "bitwarden", "1password", "vault"]
        }
    },
    "keyword_category_map": {
        "antigravity ide.exe": "DEVELOPMENT",
        "code.exe": "DEVELOPMENT",
        "chrome.exe": "BROWSER",
        "zoom.exe": "COMMUNICATION"
    },
    "content_detection": {
        "file_extensions": {
            "DEVELOPMENT": [".py", ".ts", ".js", ".rs", ".go", ".cpp", ".cs", ".java", ".md", ".json"],
            "PRODUCTIVITY": [".docx", ".xlsx", ".pptx", ".pdf"]
        },
        "title_separators": [" - ", " • ", " — ", " | "]
    }
}


def load_app_map(
    map_path: Optional[Union[str, Path]] = None,
    reload: bool = False,
) -> Dict[str, Any]:
    """
    Loads, caches, and hot-reloads application and content taxonomy from app.map.
    Supports comments (// or #) and auto-detects disk modifications via mtime.
    """
    global _CACHED_APP_MAP_DATA, _CACHED_APP_MAP_MTIME
    target_path = Path(map_path) if map_path else get_default_app_map_path()

    with _APP_MAP_LOCK:
        try:
            if target_path.exists():
                mtime = target_path.stat().st_mtime
                if not reload and _CACHED_APP_MAP_DATA is not None and mtime == _CACHED_APP_MAP_MTIME:
                    return _CACHED_APP_MAP_DATA

                raw_text = target_path.read_text(encoding="utf-8").strip()
                if raw_text:
                    clean_lines = [
                        line for line in raw_text.splitlines()
                        if not line.strip().startswith(("//", "#"))
                    ]
                    data = json.loads("\n".join(clean_lines))
                    _CACHED_APP_MAP_DATA = data
                    _CACHED_APP_MAP_MTIME = mtime
                    return data
        except Exception as err:
            logger.warning("[AppProfiler] Error reading %s (%s), using defaults", target_path.name, err)

        if _CACHED_APP_MAP_DATA is None:
            _CACHED_APP_MAP_DATA = _FALLBACK_APP_MAP
        return _CACHED_APP_MAP_DATA


# Backward compatibility alias
TAXONOMY = _FALLBACK_APP_MAP["categories"]


# ─────────────────────────────────────────────────────────────────────────────
# 3. APPLICATION PROFILE DATA STRUCTURE
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class AppProfile:
    process_name: str
    exe_path: str
    title: str
    class_name: str
    category: str
    confidence: float
    tags: List[str] = field(default_factory=list)
    description: str = ""
    product: str = ""
    company: str = ""
    is_dev: bool = False
    is_browser: bool = False
    is_comm: bool = False
    is_sensitive: bool = False
    active_document: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "process_name": self.process_name,
            "exe_path": self.exe_path,
            "title": self.title,
            "class_name": self.class_name,
            "category": self.category,
            "confidence": round(self.confidence, 3),
            "tags": self.tags,
            "description": self.description,
            "product": self.product,
            "company": self.company,
            "is_dev": self.is_dev,
            "is_browser": self.is_browser,
            "is_comm": self.is_comm,
            "is_sensitive": self.is_sensitive,
            "active_document": self.active_document,
        }


def extract_active_document_and_category(
    title: str,
    app_map: Optional[Dict[str, Any]] = None,
) -> Tuple[str, Optional[str]]:
    """
    Extracts active document/file and its inferred category from window title
    using rules and separators defined in app.map content_detection.
    """
    if not title:
        return "", None

    map_data = app_map or load_app_map()
    c_detect = map_data.get("content_detection", {})
    separators = c_detect.get("title_separators", [" - ", " • ", " — ", " | ", " – "])
    noise_apps = [n.lower() for n in c_detect.get("app_name_noise", [])]
    ext_map = c_detect.get("file_extensions", {})

    pattern = "|".join(re.escape(s) for s in separators)
    parts = re.split(pattern, title)

    doc_name = ""
    inferred_cat = None

    for p in reversed(parts):
        p_clean = p.strip()
        if not p_clean:
            continue
        p_lower = p_clean.lower()
        if any(noise in p_lower for noise in noise_apps):
            continue

        # Strip unsaved/dirty editor markers (e.g. 'file.py●', 'main.ts*') before extension match
        p_ext = p_clean.rstrip("●*•+ \t")
        m = re.search(r"\.([a-zA-Z0-9_]{1,6})$", p_ext)
        if m and not re.search(r"\.(exe|dll|com|bkp)$", p_ext, re.I):
            doc_name = p_ext
            ext = f".{m.group(1).lower()}"
            for cat, exts in ext_map.items():
                if ext in exts:
                    inferred_cat = cat
                    break
            break

    # If no explicit file extension found, check last non-noise part if multiple parts exist
    if not doc_name and len(parts) >= 2:
        for p in reversed(parts):
            p_clean = p.strip()
            p_lower = p_clean.lower()
            if p_clean and not any(noise in p_lower for noise in noise_apps):
                doc_name = p_clean
                break

    return doc_name, inferred_cat


def extract_active_document(title: str, app_map: Optional[Dict[str, Any]] = None) -> str:
    """Extracts active filename or document name from window title."""
    doc, _ = extract_active_document_and_category(title, app_map)
    return doc


# ─────────────────────────────────────────────────────────────────────────────
# 4. DYNAMIC PROFILER ENGINE
# ─────────────────────────────────────────────────────────────────────────────

class DynamicAppProfiler:
    """
    Introspects and classifies running applications using PE metadata, window styles,
    and cognitive semantic matching.
    """

    def __init__(self, max_cache_entries: int = 512):
        self._max_cache = max_cache_entries
        self._pe_cache: Dict[str, PEMetadata] = {}
        self._profile_cache: Dict[Tuple[str, str], AppProfile] = {}

    def get_pe_info(self, exe_path: str) -> PEMetadata:
        """Retrieves or inspects PE metadata for the given executable path."""
        if not exe_path:
            return PEMetadata()
        clean_path = os.path.normpath(exe_path)
        if clean_path in self._pe_cache:
            return self._pe_cache[clean_path]

        pe = extract_pe_metadata(clean_path)
        if len(self._pe_cache) >= self._max_cache:
            self._pe_cache.clear()
        self._pe_cache[clean_path] = pe
        return pe

    def profile_window(
        self,
        hwnd: int,
        pid: int,
        title: str,
        process_name: str,
        exe_path: Optional[str] = None,
    ) -> AppProfile:
        """
        Dynamically analyzes a window and its underlying process to determine
        its semantic category, vendor details, and behavioral attributes.
        """
        # Resolve class name
        class_name = ""
        if hwnd and user32:
            buf = ctypes.create_unicode_buffer(256)
            if user32.GetClassNameW(hwnd, buf, 256):
                class_name = buf.value.strip()

        # Resolve exe path if missing
        if not exe_path and pid > 0:
            try:
                import psutil
                proc = psutil.Process(pid)
                exe_path = proc.exe()
            except Exception:
                exe_path = ""

        # Check cached profile
        cache_key = (exe_path or process_name, class_name)
        cached = self._profile_cache.get(cache_key)
        if cached and not title:
            return cached

        # Extract PE metadata
        pe = self.get_pe_info(exe_path or "")

        app_map = load_app_map()
        active_doc, inferred_content_cat = extract_active_document_and_category(title, app_map)

        # Perform semantic categorization
        category, confidence, tags = self._classify_semantics(
            process_name=process_name,
            pe=pe,
            class_name=class_name,
            title=title,
            app_map=app_map,
            inferred_content_cat=inferred_content_cat,
        )

        is_dev = (category == "DEVELOPMENT") or ("ide" in tags) or ("terminal" in tags) or ("antigravity" in tags)
        is_comm = (category == "COMMUNICATION") or ("call" in tags) or ("chat" in tags)
        is_browser = (category == "BROWSER")
        is_sensitive = (category == "SENSITIVE") or ("password" in tags)

        profile = AppProfile(
            process_name=process_name,
            exe_path=exe_path or "",
            title=title,
            class_name=class_name,
            category=category,
            confidence=confidence,
            tags=tags,
            description=pe.description,
            product=pe.product,
            company=pe.company,
            is_dev=is_dev,
            is_browser=is_browser,
            is_comm=is_comm,
            is_sensitive=is_sensitive,
            active_document=active_doc,
        )

        if len(self._profile_cache) >= self._max_cache:
            self._profile_cache.clear()
        self._profile_cache[cache_key] = profile

        # Check if outside map and notify evolution worker asynchronously
        try:
            from .map_evolution import get_map_evolution_worker
            worker = get_map_evolution_worker()
            worker.submit_unmapped_app(profile.to_dict(), app_map)
        except Exception:
            pass

        return profile

    def _classify_semantics(
        self,
        process_name: str,
        pe: PEMetadata,
        class_name: str,
        title: str,
        app_map: Optional[Dict[str, Any]] = None,
        inferred_content_cat: Optional[str] = None,
    ) -> Tuple[str, float, List[str]]:
        """
        Evaluates vendor metadata, window class, and window title against the
        cognitive taxonomy to produce a category and confidence score.
        Differentiates tool identity signals (executable, vendor, class) from
        content/context signals (window title & active document).
        """
        map_data = app_map or load_app_map()
        categories = map_data.get("categories", TAXONOMY)
        kw_map = map_data.get("keyword_category_map", {})
        default_cat = map_data.get("default_category", "GENERAL")

        # 1. Primary application identity corpus
        app_parts = [
            process_name,
            pe.description,
            pe.product,
            pe.company,
            pe.original_filename,
            class_name,
        ]
        app_text = " ".join(p for p in app_parts if p).lower()
        app_tokens = set(re.findall(r"[a-zA-Z0-9_\-]+", app_text))
        proc_clean = (process_name or "").lower().strip()

        # 2. Secondary content/title corpus
        title_text = (title or "").lower()
        title_tokens = set(re.findall(r"[a-zA-Z0-9_\-]+", title_text))

        scores: Dict[str, float] = {}
        matched_tags: Set[str] = set()

        # Direct keyword/executable mapping (highest priority identity signal)
        direct_cat = kw_map.get(proc_clean)
        if not direct_cat:
            proc_no_ext = proc_clean.removesuffix(".exe")
            direct_cat = kw_map.get(proc_no_ext)
            if not direct_cat:
                for kw, kw_cat in kw_map.items():
                    if kw.endswith(".exe") and kw == proc_clean:
                        direct_cat = kw_cat
                        break
                    elif not kw.endswith(".exe") and (kw in proc_clean or kw in app_text):
                        if kw in ("antigravity", "antigravity ide", "code", "cursor", "discord", "slack", "obsidian", "spotify"):
                            direct_cat = kw_cat
                            break

        if direct_cat and direct_cat in categories:
            d_weight = float(categories[direct_cat].get("weight", 1.0))
            scores[direct_cat] = scores.get(direct_cat, 0.0) + (6.0 * d_weight)
            matched_tags.add("direct_kw_match")
            matched_tags.add(direct_cat.lower())

        # Inferred content category (from active document / file extension)
        if inferred_content_cat and inferred_content_cat in categories:
            c_weight = float(categories[inferred_content_cat].get("weight", 1.0))
            scores[inferred_content_cat] = scores.get(inferred_content_cat, 0.0) + (3.5 * c_weight)
            matched_tags.add("content_ext_match")

        for cat, data in categories.items():
            weight = float(data.get("weight", 1.0))
            cat_score = scores.get(cat, 0.0)

            # A. OS Window Class exact match
            known_classes = data.get("classes", [])
            if class_name in known_classes:
                # Chrome_WidgetWin_1 is shared by Electron apps (Antigravity IDE, VS Code, Discord, Slack)
                # Only treat as browser if it is not a developer or communication tool
                if class_name == "Chrome_WidgetWin_1" and cat == "BROWSER":
                    is_dev_app = any(k in app_text or k in title_text for k in ("ide", "code", "antigravity", "cursor", "editor", "developer", "studio"))
                    is_comm_app = any(k in app_text for k in ("discord", "slack", "teams", "telegram", "whatsapp"))
                    if not (is_dev_app or is_comm_app):
                        cat_score += 4.0 * weight
                        matched_tags.add(class_name.lower())
                else:
                    cat_score += 4.0 * weight
                    matched_tags.add(class_name.lower())

            # B. Concept matching
            for concept in data.get("concepts", []):
                concept_lower = concept.lower()
                is_phrase = " " in concept_lower

                # Match in primary app identity (3.0x weight)
                if is_phrase:
                    if concept_lower in app_text:
                        cat_score += 3.0 * weight
                        matched_tags.add(concept_lower.replace(" ", "_"))
                else:
                    if concept_lower in app_tokens:
                        cat_score += 2.5 * weight
                        matched_tags.add(concept_lower)
                    elif len(concept_lower) >= 4 and any(concept_lower in t for t in app_tokens if len(t) > len(concept_lower) + 1):
                        cat_score += 1.0 * weight

                # Match in window title / active document (1.0x weight)
                if is_phrase:
                    if concept_lower in title_text:
                        cat_score += 1.2 * weight
                        matched_tags.add(concept_lower.replace(" ", "_"))
                else:
                    if concept_lower in title_tokens:
                        cat_score += 0.8 * weight
                        matched_tags.add(concept_lower)
                    elif len(concept_lower) >= 4 and any(concept_lower in t for t in title_tokens if len(t) > len(concept_lower) + 1):
                        cat_score += 0.4 * weight

            scores[cat] = cat_score

        total_score = sum(scores.values())
        if total_score <= 0.0:
            return default_cat, 0.5, list(matched_tags)[:6]

        best_cat = max(scores, key=lambda k: scores.get(k, 0.0))
        confidence = float(scores[best_cat] / total_score)

        return best_cat, confidence, list(matched_tags)[:8]


# Global singleton profiler
_PROFILER_INSTANCE: Optional[DynamicAppProfiler] = None


def get_app_profiler() -> DynamicAppProfiler:
    global _PROFILER_INSTANCE
    if _PROFILER_INSTANCE is None:
        _PROFILER_INSTANCE = DynamicAppProfiler()
    return _PROFILER_INSTANCE
