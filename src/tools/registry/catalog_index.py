"""
Stateless BM25 Tool Catalog Index & Deterministic Manifest Builder (catalog_index.py).

Indexes deferred A.Y.U. tool declarations (cached MCP tools from windows-mcp,
whatsapp-mcp, nasa, rea, plus any explicitly deferred tools) and renders a
cache-stable, budget-bounded catalog manifest embedded in ``tool_search``.
"""

from __future__ import annotations

import contextlib
import functools
import math
import re
import threading
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple

try:
    import snowballstemmer as _snowballstemmer  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - optional pure-Python fallback below
    _snowballstemmer = None

TOOL_SEARCH_NAME = "tool_search"
TOOL_DESCRIBE_NAME = "tool_describe"
TOOL_CALL_NAME = "tool_call"
BRIDGE_TOOL_NAMES = frozenset({TOOL_SEARCH_NAME, TOOL_DESCRIBE_NAME, TOOL_CALL_NAME})

CHARS_PER_TOKEN = 4.0

_TOKEN_SPLIT_RE = re.compile(r"[A-Za-z0-9]+")
_CAMEL_BOUNDARY_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_SENTENCE_END_RE = re.compile(r"(?<!\be\.g)(?<!\bi\.e)(?<!\betc)[.!?](?=\s|$)")
_PREFIX_NOISE = ("windows_mcp__", "whatsapp__", "nasa__", "rea__", "mcp__")

_thread_local = threading.local()


def _fallback_stem(word: str) -> str:
    """Zero-dependency lightweight English suffix normalizer for BM25 recall."""
    if len(word) <= 3:
        return word
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith("sses") and len(word) > 5:
        return word[:-2]
    if word.endswith("ing") and len(word) > 5:
        base = word[:-3]
        if len(base) >= 3 and base[-1] == base[-2] and base[-1] not in "lsz":
            base = base[:-1]
        return base
    if word.endswith("ied") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith("ed") and len(word) > 4:
        base = word[:-2]
        if len(base) >= 3 and base[-1] == base[-2] and base[-1] not in "lsz":
            base = base[:-1]
        return base
    if word.endswith("es") and len(word) > 4 and word[:-2].endswith(("sh", "ch", "x", "z", "s")):
        return word[:-2]
    if word.endswith("s") and not word.endswith(("ss", "us", "is")) and len(word) > 3:
        return word[:-1]
    return word


@functools.lru_cache(maxsize=16384)
def _stem(token: str) -> str:
    """Stem a single lowercase token safely per thread."""
    if _snowballstemmer is not None:
        if getattr(_thread_local, "stemmer", None) is None:
            _thread_local.stemmer = _snowballstemmer.stemmer("english")
        return _thread_local.stemmer.stemWord(token)
    return _fallback_stem(token)


def tokenize_search_text(text: str) -> List[str]:
    """Split identifiers (camelCase, snake_case, ``__``, hyphens) into stemmed lowercase tokens."""
    if not text:
        return []
    expanded = _CAMEL_BOUNDARY_RE.sub(" ", text)
    return [_stem(tok.lower()) for tok in _TOKEN_SPLIT_RE.findall(expanded)]


@dataclass
class RegistryCatalogEntry:
    """One deferred tool indexed for BM25 retrieval and ``tool_describe``."""

    name: str
    description: str
    schema: Dict[str, Any]
    source: str       # "mcp" | "private" | "voice" | "dev" | "native"
    source_name: str  # server / group label e.g. "windows_mcp", "whatsapp", "nasa", "rea"
    scope: str = "all"
    tokens: List[str] = field(default_factory=list)


def _canonical_fields(td: Dict[str, Any]) -> Dict[str, Any]:
    """Extract name/description/parameters regardless of canonical vs OpenAI shape."""
    if td.get("type") == "function" and isinstance(td.get("function"), dict):
        return td["function"]
    return td


def classify_tool_source(td: Dict[str, Any]) -> Tuple[str, str]:
    """Return ``(source_kind, group_label)`` for a canonical or MCP tool dict."""
    fn = _canonical_fields(td)
    name = str(fn.get("name") or td.get("name") or "").strip()
    explicit_src = str(td.get("source") or "").strip().lower()
    server_name = str(td.get("server_name") or "").strip()

    if server_name:
        return (explicit_src or "mcp", server_name.replace("-mcp", "").replace("-", "_"))
    if name.startswith("windows_mcp__") or name.startswith("windows_"):
        return ("mcp", "windows_mcp")
    if name.startswith("whatsapp__"):
        return ("mcp", "whatsapp")
    if name.startswith("nasa__"):
        return ("mcp", "nasa")
    if name.startswith("rea__"):
        return ("mcp", "rea")
    if "__" in name and explicit_src == "mcp":
        return ("mcp", name.split("__", 1)[0])
    if explicit_src == "mcp":
        return ("mcp", "mcp")
    if explicit_src == "private" or name.startswith("dronzer_"):
        return ("private", "dronzer")
    scope = str(td.get("scope") or "all").lower().strip()
    if scope == "voice":
        return ("voice", "voice")
    if scope == "dev":
        return ("dev", "dev")
    return (explicit_src or "native", "core")


def _entry_search_text(td: Dict[str, Any], source_label: str = "") -> str:
    """Build searchable text: unprefixed name + service label + description + param keys."""
    fn = _canonical_fields(td)
    name = str(fn.get("name") or "")
    stripped = name
    for prefix in _PREFIX_NOISE:
        if stripped.startswith(prefix):
            stripped = stripped[len(prefix):]
            break
    name_words = re.sub(r"[_.:-]", " ", stripped)
    params = fn.get("parameters") or {}
    props = params.get("properties") if isinstance(params, dict) else {}
    param_names = " ".join(props.keys()) if isinstance(props, dict) else ""
    extra_label = source_label.replace("_", " ") if source_label else ""
    desc = str(fn.get("description") or "")
    return f"{name_words} {extra_label} {desc} {param_names}"


def build_tool_catalog(tool_defs: Iterable[Dict[str, Any]]) -> List[RegistryCatalogEntry]:
    """Compile a stateless BM25 catalog from a list of canonical/OpenAI tool definitions."""
    catalog: List[RegistryCatalogEntry] = []
    for td in tool_defs:
        if not isinstance(td, dict):
            continue
        fn = _canonical_fields(td)
        name = str(fn.get("name") or "").strip()
        if not name or name in BRIDGE_TOOL_NAMES:
            continue
        source, group = classify_tool_source(td)
        catalog.append(
            RegistryCatalogEntry(
                name=name,
                description=str(fn.get("description") or ""),
                schema=td,
                source=source,
                source_name=group,
                scope=str(td.get("scope") or "all").lower().strip() or "all",
                tokens=tokenize_search_text(_entry_search_text(td, group)),
            )
        )
    return catalog


_CorpusStats = Tuple[List[int], float, Dict[str, int], int]


def _corpus_stats(catalog: List[RegistryCatalogEntry]) -> _CorpusStats:
    doc_lengths = [len(entry.tokens) for entry in catalog]
    avg_dl = sum(doc_lengths) / max(len(doc_lengths), 1)
    doc_freq = Counter(tok for entry in catalog for tok in set(entry.tokens))
    return doc_lengths, avg_dl, dict(doc_freq), len(catalog)


def _bm25_score(
    query_tokens: List[str],
    doc_tokens: List[str],
    doc_lengths: List[int],
    avg_dl: float,
    doc_freq: Dict[str, int],
    n_docs: int,
    k1: float = 1.5,
    b: float = 0.75,
) -> float:
    score = 0.0
    dl = len(doc_tokens)
    doc_tf = Counter(doc_tokens)
    for q in query_tokens:
        df = doc_freq.get(q, 0)
        tf = doc_tf.get(q, 0)
        if df and tf:
            idf = math.log(1.0 + (n_docs - df + 0.5) / (df + 0.5))
            score += idf * tf * (k1 + 1.0) / (tf + k1 * (1.0 - b + b * dl / max(avg_dl, 1.0)))
    return score


def _rarest_gate_token(query_tokens: List[str], doc_freq: Dict[str, int], n_docs: int) -> str:
    """Select the highest-IDF query token so generic verbs don't drown service intent."""
    def _idf(tok: str) -> float:
        df = doc_freq.get(tok, 0)
        return math.log(1.0 + (n_docs - df + 0.5) / (df + 0.5))
    return max(query_tokens, key=_idf)


def search_tool_catalog(
    catalog: List[RegistryCatalogEntry],
    query: str,
    limit: int = 5,
    *,
    corpus_stats: Optional[_CorpusStats] = None,
) -> List[RegistryCatalogEntry]:
    """Top-``limit`` deferred tool matches using rarest-token IDF gate + BM25."""
    if not catalog or limit <= 0 or not query or not query.strip():
        return []
    query_tokens = tokenize_search_text(query)
    if not query_tokens:
        return []

    stats = corpus_stats or _corpus_stats(catalog)
    gate = _rarest_gate_token(query_tokens, stats[2], stats[3])
    exact_lower = query.strip().lower()

    scored: List[Tuple[float, str, RegistryCatalogEntry]] = []
    for entry in catalog:
        name_low = entry.name.lower()
        if name_low == exact_lower:
            scored.append((float("inf"), entry.name, entry))
        elif gate in entry.tokens or exact_lower in name_low:
            score = _bm25_score(query_tokens, entry.tokens, *stats)
            if exact_lower in name_low:
                score += 2.5
            if score > 0.0:
                scored.append((score, entry.name, entry))

    scored.sort(key=lambda item: (-item[0], item[1]))
    return [entry for _, _, entry in scored[:limit]]


def _short_desc(description: str, max_chars: int = 60) -> str:
    text = " ".join((description or "").split())
    m = _SENTENCE_END_RE.search(text)
    text = text[: m.end()] if m else text
    if len(text) <= max_chars:
        return text
    clipped = text[:max_chars]
    if " " in clipped:
        clipped = clipped.rsplit(" ", 1)[0]
    return clipped.rstrip(",;: ") + "…"


def _hybrid_route_tag(tool_name: str) -> str:
    """Return a tiny inline note when an MCP tool mirrors an always-loaded native primary."""
    with contextlib.suppress(Exception):
        from tools.registry.toolroute import get_primary_native_for_mcp

        primary = get_primary_native_for_mcp(tool_name)
        if primary:
            return f" [native primary: {primary}]"
    return ""


def render_deferred_manifest(
    deferrable: List[Dict[str, Any]],
    *,
    max_tokens: int = 4000,
) -> Tuple[Optional[str], str]:
    """Render deterministic grouped catalog listing with budget-aware degradation.

    Forms (best -> compact): ``"full"`` -> ``"names"`` -> ``"mixed"`` -> ``"groups"`` -> ``"none"``.
    Sorting is strictly deterministic so prompt caches stay stable across turns.
    """
    groups: Dict[str, List[Tuple[str, str]]] = {}
    for td in deferrable:
        fn = _canonical_fields(td)
        name = str(fn.get("name") or "").strip()
        if not name or name in BRIDGE_TOOL_NAMES:
            continue
        _, label = classify_tool_source(td)
        short = _short_desc(str(fn.get("description") or "")) + _hybrid_route_tag(name)
        groups.setdefault(label, []).append((name, short))

    if not groups:
        return None, "none"

    def render_group(label: str, mode: str) -> str:
        items = sorted(groups[label])
        if mode == "summary":
            return f"{label} ({len(items)} tools — discover via `{TOOL_SEARCH_NAME}`)"
        lines = [f"{label} tools ({len(items)}):"]
        if mode == "full":
            lines.extend(f"- {n}: {d}" if d else f"- {n}" for n, d in items)
        else:
            lines.append(", ".join(n for n, _ in items))
        return "\n".join(lines)

    header = (
        f"Deferred tool catalog (inspect via `{TOOL_DESCRIBE_NAME}`, "
        f"invoke via `{TOOL_CALL_NAME}`):"
    )

    def fits(modes: Dict[str, str]) -> Optional[str]:
        rendered = "\n".join([header] + [render_group(lbl, modes[lbl]) for lbl in sorted(groups)])
        return rendered if math.ceil(len(rendered) / CHARS_PER_TOKEN) <= max_tokens else None

    for mode in ("full", "names"):
        modes = {lbl: mode for lbl in groups}
        text = fits(modes)
        if text is not None:
            return text, mode

    modes = {lbl: "names" for lbl in groups}
    for lbl in sorted(groups, key=lambda k: (-len(render_group(k, "names")), k)):
        modes[lbl] = "summary"
        text = fits(modes)
        if text is not None:
            form = "groups" if all(v == "summary" for v in modes.values()) else "mixed"
            return text, form

    return None, "none"


__all__ = [
    "TOOL_SEARCH_NAME",
    "TOOL_DESCRIBE_NAME",
    "TOOL_CALL_NAME",
    "BRIDGE_TOOL_NAMES",
    "CHARS_PER_TOKEN",
    "RegistryCatalogEntry",
    "tokenize_search_text",
    "classify_tool_source",
    "build_tool_catalog",
    "search_tool_catalog",
    "render_deferred_manifest",
]

