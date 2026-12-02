"""
Multi-Strategy Surgical Find-and-Replace Engine (fuzzy_editor.py).

Upgrades exact-only string replacement with a 9-strategy progressive fallback chain
plus CRLF line-ending preservation, escape-drift detection, Unicode preservation,
auto-reindentation, and "Did you mean?" whitespace diagnostics.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Callable, Dict, List, Optional, Tuple

Span = Tuple[int, int]

IDENTICAL_EDIT_ERROR = (
    "No edit applied because 'target' and 'replacement' are identical. "
    "Provide the existing text in 'target' and the updated code in 'replacement'."
)

UNICODE_ASCII_MAP: Dict[str, str] = {
    "\u201c": '"', "\u201d": '"',
    "\u2018": "'", "\u2019": "'",
    "\u2014": "--", "\u2013": "-",
    "\u2026": "...", "\u00a0": " ",
    "\u2212": "-",
    "\u2000": " ", "\u2001": " ", "\u2002": " ", "\u2003": " ",
    "\u2004": " ", "\u2005": " ", "\u2006": " ", "\u2007": " ",
    "\u2008": " ", "\u2009": " ", "\u200a": " ", "\u202f": " ",
    "\u205f": " ", "\u3000": " ",
}


def _unicode_normalize(text: str) -> str:
    for ch, repl in UNICODE_ASCII_MAP.items():
        text = text.replace(ch, repl)
    return text


def _line_span(lines: List[str], start_line: int, end_line: int, total_len: int) -> Span:
    start_pos = sum(len(ln) + 1 for ln in lines[:start_line])
    end_pos = sum(len(ln) + 1 for ln in lines[:end_line]) - 1
    return start_pos, min(total_len, end_pos)


def _window_spans(content: str, lines: List[str], window: int, accept: Callable[[int], bool]) -> List[Span]:
    return [
        _line_span(lines, i, i + window, len(content))
        for i in range(len(lines) - window + 1)
        if accept(i)
    ]


def _match_transformed_lines(content: str, pattern: str, transform: Callable[[List[str]], List[str]]) -> List[Span]:
    content_lines = content.split("\n")
    pattern_norm = transform(pattern.split("\n"))
    n = len(pattern_norm)
    if n == 0 or n > len(content_lines):
        return []
    return _window_spans(content, content_lines, n, lambda i: transform(content_lines[i : i + n]) == pattern_norm)


def _strip_boundary_lines(lines: List[str]) -> List[str]:
    out = list(lines)
    if out:
        out[0] = out[0].strip()
    if len(out) > 1:
        out[-1] = out[-1].strip()
    return out


def _orig_to_norm_offsets(original: str) -> List[int]:
    offsets: List[int] = []
    pos = 0
    for ch in original:
        offsets.append(pos)
        repl = UNICODE_ASCII_MAP.get(ch)
        pos += len(repl) if repl is not None else 1
    offsets.append(pos)
    return offsets


def _invert_norm_offsets(orig_to_norm: List[int]) -> Dict[int, int]:
    inv: Dict[int, int] = {}
    for orig_idx, norm_idx in enumerate(orig_to_norm[:-1]):
        inv.setdefault(norm_idx, orig_idx)
    return inv


def _norm_end_to_orig(orig_to_norm: List[int], orig_start: int, norm_end: int) -> int:
    limit = len(orig_to_norm) - 1
    idx = orig_start
    while idx < limit and orig_to_norm[idx] < norm_end:
        idx += 1
    return idx


def _map_norm_spans(orig_to_norm: List[int], norm_matches: List[Span]) -> List[Span]:
    inv = _invert_norm_offsets(orig_to_norm)
    spans: List[Span] = []
    for n_start, n_end in norm_matches:
        if n_start in inv:
            o_start = inv[n_start]
            spans.append((o_start, _norm_end_to_orig(orig_to_norm, o_start, n_end)))
    return spans


def _map_ws_collapsed_spans(original: str, normalized: str, norm_matches: List[Span]) -> List[Span]:
    orig_to_norm: List[int] = []
    o_i = n_i = 0
    while o_i < len(original) and n_i < len(normalized):
        if original[o_i] == normalized[n_i]:
            orig_to_norm.append(n_i)
            o_i += 1
            n_i += 1
        elif original[o_i] in " \t" and normalized[n_i] == " ":
            orig_to_norm.append(n_i)
            o_i += 1
            if o_i < len(original) and original[o_i] not in " \t":
                n_i += 1
        else:
            orig_to_norm.append(n_i)
            o_i += 1
    orig_to_norm.extend([len(normalized)] * (len(original) - o_i))

    start_map: Dict[int, int] = {}
    end_map: Dict[int, int] = {}
    for op, np in enumerate(orig_to_norm):
        start_map.setdefault(np, op)
        end_map[np] = op

    spans: List[Span] = []
    for ns, ne in norm_matches:
        os_idx = start_map.get(ns)
        if os_idx is None:
            os_idx = next((i for i, n in enumerate(orig_to_norm) if n >= ns), 0)
        oe_idx = (end_map[ne - 1] + 1) if (ne - 1) in end_map else (os_idx + (ne - ns))
        if ne < len(normalized) and normalized[ne - 1] == " ":
            while oe_idx < len(original) and original[oe_idx] in " \t":
                oe_idx += 1
        spans.append((os_idx, min(oe_idx, len(original))))
    return spans


# ── Matching Strategies ──────────────────────────────────────────────────────

def _strat_exact(content: str, pattern: str) -> List[Span]:
    return [m.span() for m in re.finditer(re.escape(pattern), content)]


def _strat_line_trimmed(content: str, pattern: str) -> List[Span]:
    return _match_transformed_lines(content, pattern, lambda ls: [ln.strip() for ln in ls])


def _strat_whitespace_normalized(content: str, pattern: str) -> List[Span]:
    def collapse(s: str) -> str:
        return re.sub(r"[ \t]+", " ", s)

    c_norm = collapse(content)
    p_norm = collapse(pattern)
    hits = _strat_exact(c_norm, p_norm)
    return _map_ws_collapsed_spans(content, c_norm, hits) if hits else []


def _strat_indentation_flexible(content: str, pattern: str) -> List[Span]:
    return _match_transformed_lines(content, pattern, lambda ls: [ln.lstrip() for ln in ls])


def _strat_escape_normalized(content: str, pattern: str) -> List[Span]:
    unescaped = pattern.replace("\\n", "\n").replace("\\t", "\t").replace("\\r", "\r")
    return [] if unescaped == pattern else _strat_exact(content, unescaped)


def _strat_trimmed_boundary(content: str, pattern: str) -> List[Span]:
    return _match_transformed_lines(content, pattern, _strip_boundary_lines)


def _strat_unicode_normalized(content: str, pattern: str) -> List[Span]:
    n_pat = _unicode_normalize(pattern)
    n_con = _unicode_normalize(content)
    if n_pat == pattern and n_con == content:
        return []
    hits = _strat_exact(n_con, n_pat) or _strat_line_trimmed(n_con, n_pat)
    return _map_norm_spans(_orig_to_norm_offsets(content), hits) if hits else []


def _strat_block_anchor(content: str, pattern: str) -> List[Span]:
    p_lines = _unicode_normalize(pattern).split("\n")
    if len(p_lines) < 2:
        return []
    first_ln, last_ln, n = p_lines[0].strip(), p_lines[-1].strip(), len(p_lines)
    c_lines = _unicode_normalize(content).split("\n")
    candidates = {
        i for i in range(len(c_lines) - n + 1)
        if c_lines[i].strip() == first_ln and c_lines[i + n - 1].strip() == last_ln
    }
    threshold = 0.50 if len(candidates) == 1 else 0.70
    pat_mid = "\n".join(p_lines[1:-1])

    def _ok(i: int) -> bool:
        if i not in candidates:
            return False
        if n <= 2:
            return True
        con_mid = "\n".join(c_lines[i + 1 : i + n - 1])
        return SequenceMatcher(None, con_mid, pat_mid).ratio() >= threshold

    return _window_spans(content, content.split("\n"), n, _ok)


def _strat_context_aware(content: str, pattern: str) -> List[Span]:
    p_lines = pattern.split("\n")
    c_lines = content.split("\n")
    n = len(p_lines)
    if n == 0 or n > len(c_lines):
        return []
    first_pat, last_pat = p_lines[0].strip(), p_lines[-1].strip()

    def _sim(a: str, b: str) -> float:
        return 1.0 if a == b else SequenceMatcher(None, a, b).ratio()

    def _accept(i: int) -> bool:
        blk = c_lines[i : i + n]
        if _sim(first_pat, blk[0].strip()) < 0.80 or _sim(last_pat, blk[-1].strip()) < 0.80:
            return False
        return all(
            not pl.strip() or _sim(pl.strip(), cl.strip()) >= 0.80
            for pl, cl in zip(p_lines, blk)
        )

    return _window_spans(content, c_lines, n, _accept)


MATCH_STRATEGIES: List[Tuple[str, Callable[[str, str], List[Span]]]] = [
    ("exact", _strat_exact),
    ("line_trimmed", _strat_line_trimmed),
    ("whitespace_normalized", _strat_whitespace_normalized),
    ("indentation_flexible", _strat_indentation_flexible),
    ("escape_normalized", _strat_escape_normalized),
    ("trimmed_boundary", _strat_trimmed_boundary),
    ("unicode_normalized", _strat_unicode_normalized),
    ("block_anchor", _strat_block_anchor),
    ("context_aware", _strat_context_aware),
]

APPROXIMATE_STRATEGIES = frozenset({"block_anchor", "context_aware"})


# ── Safety & Replacement Helpers ─────────────────────────────────────────────

def _matched_slices(content: str, spans: List[Span]) -> str:
    return "".join(content[s:e] for s, e in spans)


def _backslash_runs(text: str) -> List[int]:
    return [len(m) for m in re.findall(r"\\+", text)]


def _detect_escape_drift(content: str, spans: List[Span], old_text: str, new_text: str) -> Optional[str]:
    has_q = "\\'" in new_text or '\\"' in new_text
    if not has_q and "\\" not in old_text:
        return None
    region = _matched_slices(content, spans)
    if has_q:
        for seq in ("\\'", '\\"'):
            if seq in new_text and seq in old_text and seq not in region:
                return (
                    f"Escape-drift detected: arguments contain {seq!r} absent from matched file text. "
                    "Re-read the file and resend without spurious backslash escaping."
                )
    old_runs = _backslash_runs(old_text)
    file_runs = _backslash_runs(region)
    if (
        old_runs and file_runs
        and len(old_runs) == len(file_runs)
        and old_runs != file_runs
        and all(o == f * 2 for o, f in zip(old_runs, file_runs))
        and (any(f >= 2 for f in file_runs) or len(file_runs) >= 2)
        and _backslash_runs(new_text) != file_runs
    ):
        return (
            "Escape-drift detected: every backslash run in 'target' is 2x the file's backslash count "
            "(double JSON escaping). Resend with exact backslash counts from read_file."
        )
    return None


def _maybe_unescape_controls(new_text: str, content: str, spans: List[Span]) -> str:
    if "\\t" not in new_text and "\\r" not in new_text:
        return new_text
    region = _matched_slices(content, spans)
    for lit, ctrl in (("\\t", "\t"), ("\\r", "\r")):
        if lit in new_text and ctrl in region:
            new_text = new_text.replace(lit, ctrl)
    return new_text


def _preserve_unicode_chars(content: str, spans: List[Span], old_text: str, new_text: str) -> str:
    region = _matched_slices(content, spans)
    norm_old = _unicode_normalize(old_text)
    if norm_old != _unicode_normalize(region):
        return new_text
    o2n = _orig_to_norm_offsets(region)
    n2o = _invert_norm_offsets(o2n)
    parts: List[str] = []
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, norm_old, new_text).get_opcodes():
        if tag == "equal":
            s = n2o.get(i1, 0)
            e = _norm_end_to_orig(o2n, s, i2)
            parts.append(region[s:e])
        elif tag != "delete":
            parts.append(new_text[j1:j2])
    return "".join(parts)


def _leading_ws(line: str) -> str:
    return line[: len(line) - len(line.lstrip(" \t"))]


def _reindent_replacement(file_region: str, old_text: str, new_text: str) -> str:
    if not new_text:
        return new_text
    old_first = next((ln for ln in old_text.split("\n") if ln.strip()), None)
    file_first = next((ln for ln in file_region.split("\n") if ln.strip()), None)
    if old_first is None or file_first is None:
        return new_text
    old_ind, file_ind = _leading_ws(old_first), _leading_ws(file_first)
    if old_ind == file_ind:
        return new_text
    out: List[str] = []
    for ln in new_text.split("\n"):
        if not ln.strip():
            out.append(ln)
        elif _leading_ws(ln).startswith(old_ind):
            out.append(file_ind + ln[len(old_ind) :])
        else:
            out.append(file_ind + ln.lstrip(" \t"))
    return "\n".join(out)


def _apply_spans(content: str, spans: List[Span], new_text: str, *, old_text: Optional[str] = None) -> str:
    result = content
    for start, end in sorted(spans, key=lambda x: x[0], reverse=True):
        rep = _reindent_replacement(content[start:end], old_text, new_text) if old_text is not None else new_text
        result = result[:start] + rep + result[end:]
    return result


def _format_locations(content: str, spans: List[Span], cap: int = 5) -> str:
    rows: List[str] = []
    for start, _ in spans[:cap]:
        ln_no = content.count("\n", 0, start) + 1
        ls = content.rfind("\n", 0, start) + 1
        le = content.find("\n", ls)
        snippet = content[ls : (len(content) if le == -1 else le)].strip()
        if len(snippet) > 80:
            snippet = snippet[:77] + "..."
        rows.append(f"  L{ln_no}: {snippet}")
    if len(spans) > cap:
        rows.append(f"  ... and {len(spans) - cap} more")
    return "\n".join(rows)


def is_edit_already_applied(content: str, old_text: str, new_text: str) -> bool:
    if not new_text or len(new_text.strip()) < 8 or new_text not in content:
        return False
    return old_text == new_text or old_text not in content


def find_closest_sections(old_text: str, content: str, context_lines: int = 2, max_results: int = 3) -> str:
    if not old_text or not content:
        return ""
    old_lines = old_text.splitlines()
    con_lines = content.splitlines()
    anchor = next((ln.strip() for ln in old_lines if ln.strip()), "")
    if not anchor or not con_lines:
        return ""
    scored = sorted(
        ((SequenceMatcher(None, anchor, ln.strip()).ratio(), idx) for idx, ln in enumerate(con_lines) if ln.strip()),
        key=lambda x: -x[0],
    )
    top = [s for s in scored if s[0] > 0.30][:max_results]
    if not top:
        return ""
    blocks: List[str] = []
    seen = set()
    for _, idx in top:
        s = max(0, idx - context_lines)
        e = min(len(con_lines), idx + len(old_lines) + context_lines)
        if (s, e) in seen:
            continue
        seen.add((s, e))
        blocks.append("\n".join(f"{s + j + 1:4d}| {con_lines[s + j]}" for j in range(e - s)))
    hint = "\n---\n".join(blocks)
    best_line = con_lines[top[0][1]]
    if best_line.strip() == anchor and best_line != old_lines[0]:
        def _vis(ln: str) -> str:
            st = ln.lstrip(" \t")
            ws = ln[: len(ln) - len(st)]
            return ws.replace("\t", "→").replace(" ", "·") + st
        hint += (
            "\n\nWhitespace mismatch (→ = tab, · = space):\n"
            f"  file has: {_vis(best_line)}\n"
            f"  you sent: {_vis(old_lines[0])}"
        )
    return hint


def format_no_match_hint(error: Optional[str], match_count: int, old_text: str, content: str) -> str:
    if match_count != 0 or not error or not error.startswith("Target text not found"):
        return ""
    closest = find_closest_sections(old_text, content)
    return f"\n\nDid you mean one of these sections?\n{closest}" if closest else ""


def surgical_replace(
    content: str,
    old_text: str,
    new_text: str,
    *,
    replace_all: bool = False,
) -> Tuple[str, int, Optional[str], Optional[str]]:
    """Run progressive fuzzy replacement preserving Windows CRLF line endings cleanly.

    Returns ``(updated_content, match_count, strategy_name, error_message)``.
    """
    if not old_text:
        return content, 0, None, "Target text cannot be empty."
    if not old_text.strip():
        return content, 0, None, "Target text cannot be whitespace-only."
    if old_text == new_text:
        return content, 0, None, IDENTICAL_EDIT_ERROR

    had_crlf = "\r\n" in content
    norm_content = content.replace("\r\n", "\n") if had_crlf else content
    norm_old = old_text.replace("\r\n", "\n")
    norm_new = new_text.replace("\r\n", "\n")

    for strat_name, strat_fn in MATCH_STRATEGIES:
        spans = strat_fn(norm_content, norm_old)
        if not spans:
            continue
        if len(spans) > 1 and not replace_all:
            locs = _format_locations(norm_content, spans)
            return content, 0, None, (
                f"Target text occurs {len(spans)} times ({strat_name}). "
                f"Provide more surrounding context to disambiguate or set replace_all=True.\nMatches:\n{locs}"
            )
        if replace_all and len(spans) > 1 and strat_name in APPROXIMATE_STRATEGIES:
            return content, 0, None, (
                f"Found {len(spans)} approximate matches via '{strat_name}'; "
                "replace_all refuses approximate similarity matches. Provide exact lines."
            )
        if strat_name != "exact":
            drift_err = _detect_escape_drift(norm_content, spans, norm_old, norm_new)
            if drift_err:
                return content, 0, None, drift_err
        effective_new = _maybe_unescape_controls(norm_new, norm_content, spans)
        if strat_name == "unicode_normalized":
            effective_new = _preserve_unicode_chars(norm_content, spans, norm_old, effective_new)

        updated = _apply_spans(
            norm_content,
            spans,
            effective_new,
            old_text=norm_old if strat_name != "exact" else None,
        )
        if had_crlf:
            updated = updated.replace("\n", "\r\n")
        return updated, len(spans), strat_name, None

    return content, 0, None, "Target text not found in file."


__all__ = [
    "Span",
    "IDENTICAL_EDIT_ERROR",
    "MATCH_STRATEGIES",
    "surgical_replace",
    "is_edit_already_applied",
    "find_closest_sections",
    "format_no_match_hint",
]

