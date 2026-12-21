"""
AYU Multi-Stage Context Compaction Engine (context_engine.py).

Full-featured context window manager for `DevAgent`:
1. Stale multimodal eviction (`evict_stale_media`: images/audio/video outside tail).
2. Stale tail tool demotion (`demote_stale_tail_tools`: keeps newest N tool rounds,
   archives older bulky tool outputs to disk and replaces them with `session_search` stubs).
3. Dynamic lean tail budget (`compute_tail_budget`: prevents head+summary+tail loops).
4. Middle-elision & disk spill (`elide_middle` + `spill_dir`).
5. Iterative summary merging with Epistemic Stance (`UNVERIFIED: <claim> — <basis>`),
   summary input sampling, temporal date anchor, and tool-batch alignment.
6. Optional rolling micro-compaction (`micro_compact_step`, off by default for cache stability).
7. Dangling tool-call sequence repair after any compaction pass.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Callable, Coroutine
from datetime import datetime
from pathlib import Path
from typing import Any

from helpers.agent.context.token_window import AyuTokenWindow, count_transcript_tokens
from helpers.agent.context.transcript_hygiene import align_compaction_slice
from routers.payload_repair import close_dangling_tool_calls

logger = logging.getLogger("AYU.Agent.ContextEngine")

_MEDIA_PREFIXES = ("image", "audio", "input_audio", "video")
_TAIL_KEEP_TOOL_ROUNDS = 6
_TAIL_DEMOTE_MIN_CHARS = 1_500
_LEAN_TAIL_FLOOR_TOKENS = 10_000
_LEAN_TAIL_CAP_TOKENS = 25_000
_TAIL_MAX_THRESHOLD_FRACTION = 0.50
_MIN_SUMMARY_TOKENS = 4_000
_SUMMARY_MARKER = "[AYU Context Summary]"
_DEMOTED_STUB_RE = re.compile(r"\[[^\s\]]+ output demoted at compaction — [\d,]+ chars preserved")
_RE_FILE_PATH = re.compile(r"(?:[A-Za-z]:\\|/)?(?:[A-Za-z0-9_.-]+[/\\])+[A-Za-z0-9_.-]+\.[A-Za-z0-9]{1,8}")
_REASONING_KEYS = ("reasoning_content", "thinking", "thinking_blocks", "reasoning_details")

UNVERIFIED_SECTION_HEADING = "## Unverified / Working Hypotheses"
EPISTEMIC_STANCE_RULE = (
    "Never restate an uncertain claim (suspicion, hypothesis, unverified inference) as fact: "
    f'list each under {UNVERIFIED_SECTION_HEADING} as "UNVERIFIED: <claim> — <basis>".'
)


def compute_tail_budget(context_length: int, threshold_tokens: int) -> int:
    """Compute bounded recency tail budget so head + summary + tail stays below trigger."""
    floor = _LEAN_TAIL_FLOOR_TOKENS
    window_term = min(_LEAN_TAIL_CAP_TOKENS, int(context_length * 0.025))
    if threshold_tokens > 0:
        share = int(threshold_tokens * _TAIL_MAX_THRESHOLD_FRACTION)
        floor = min(floor, share)
        if threshold_tokens > _MIN_SUMMARY_TOKENS:
            window_term = min(window_term, share)
    return max(floor, window_term)


def elide_middle(text: str, *, max_chars: int = 1600, spill_path: str | None = None) -> str:
    """Keep 40% head + 60% tail of oversized text, noting spill path when available."""
    if len(text) <= max_chars:
        return text
    head = max(80, int(max_chars * 0.40))
    tail = max(80, max_chars - head - 80)
    omitted = len(text) - head - tail
    marker = f"\n...[{omitted} chars elided"
    if spill_path:
        marker += f"; full output saved at {spill_path}"
    marker += "]...\n"
    return f"{text[:head].rstrip()}{marker}{text[-tail:].lstrip()}"


def evict_stale_media(
    messages: list[dict[str, Any]],
    *,
    protect_tail: int = 4,
    keep_recent_images: int = 2,
) -> tuple[list[dict[str, Any]], int]:
    """Strip stale image/audio parts from older turns while keeping recent tail media intact."""
    cutoff = max(0, len(messages) - max(0, protect_tail))
    evicted = 0
    seen_images = 0
    out: list[dict[str, Any]] = [dict(m) for m in messages]

    for idx in range(len(out) - 1, -1, -1):
        msg = out[idx]
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        new_parts: list[Any] = []
        changed = False
        for part in content:
            if not isinstance(part, dict):
                new_parts.append(part)
                continue
            ptype = str(part.get("type") or "").lower()
            if ptype.startswith("image"):
                seen_images += 1
                if idx < cutoff and seen_images > keep_recent_images:
                    evicted += 1
                    changed = True
                    continue
            elif ptype.startswith(_MEDIA_PREFIXES) and idx < cutoff:
                evicted += 1
                changed = True
                continue
            new_parts.append(part)
        if changed:
            msg["content"] = new_parts if new_parts else "[stale media evicted to preserve context budget]"
    return out, evicted


def offload_images_on_overflow(messages: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Aggressively strip all image/media parts after an overflow/payload rejection."""
    cleaned, evicted = evict_stale_media(messages, protect_tail=0, keep_recent_images=0)
    if evicted:
        for msg in cleaned:
            if msg.get("content") == "[stale media evicted to preserve context budget]":
                msg["content"] = "[image offloaded to recover from context/payload limit]"
    return cleaned, evicted


def demote_stale_tail_tools(
    messages: list[dict[str, Any]],
    *,
    tail_start: int,
    keep_rounds: int = _TAIL_KEEP_TOOL_ROUNDS,
    min_chars: int = _TAIL_DEMOTE_MIN_CHARS,
    session_id: str = "",
    archive_fn: Callable[[str, str], str | None] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """
    Replace bulky tool outputs in the tail older than the newest `keep_rounds` with
    one-line recovery stubs (preserving archive/session_search pointers).
    """
    protected: set[int] = set()
    rounds_seen = 0
    prev_idx: int | None = None
    for idx in range(len(messages) - 1, max(0, tail_start) - 1, -1):
        if messages[idx].get("role") == "tool":
            if prev_idx is None or prev_idx - idx > 1:
                rounds_seen += 1
            prev_idx = idx
            if rounds_seen <= keep_rounds:
                protected.add(idx)

    out = list(messages)
    demoted = 0
    for idx in range(max(0, tail_start), len(out)):
        if idx in protected:
            continue
        msg = out[idx]
        if msg.get("role") != "tool":
            continue
        content = msg.get("content")
        if not isinstance(content, str) or len(content) < min_chars:
            continue
        if _DEMOTED_STUB_RE.match(content):
            continue
        tool_name = str(msg.get("name") or "tool")
        if tool_name in ("skill_view", "skill_creation"):
            continue
        spill_path = archive_fn(content, tool_name) if archive_fn else None
        ptr = f" Spill: {spill_path}." if spill_path else ""
        sess = f" Recover via session_search(query=..., session_id='{session_id}')." if session_id else ""
        stub = f"[{tool_name} output demoted at compaction — {len(content):,} chars preserved.{ptr}{sess}]"
        cpy = dict(msg)
        cpy["content"] = stub
        cpy["_ayu_demoted"] = True
        out[idx] = cpy
        demoted += 1
    return out, demoted


def prune_stale_reasoning(messages: list[dict[str, Any]], *, protect_tail: int = 4) -> tuple[list[dict[str, Any]], int]:
    """Strip old reasoning/thinking replay fields outside the protected tail."""
    cutoff = max(0, len(messages) - max(0, protect_tail))
    stripped = 0
    out: list[dict[str, Any]] = []
    for idx, msg in enumerate(messages):
        if idx < cutoff and msg.get("role") == "assistant" and any(k in msg for k in _REASONING_KEYS):
            cpy = dict(msg)
            for k in _REASONING_KEYS:
                cpy.pop(k, None)
            out.append(cpy)
            stripped += 1
        else:
            out.append(msg)
    return out, stripped


def extract_verbatim_user_asks(turns: list[dict[str, Any]], *, max_items: int = 4, max_chars: int = 320) -> list[str]:
    """Preserve exact user prompts from compacted turns so core constraints are never paraphrased away."""
    asks: list[str] = []
    for m in turns:
        if m.get("role") != "user":
            continue
        c = m.get("content")
        text = c if isinstance(c, str) else ""
        clean = text.strip()
        if not clean or clean.startswith("[") or clean in asks:
            continue
        asks.append(clean[:max_chars] + ("..." if len(clean) > max_chars else ""))
    return asks[-max_items:]


def extract_file_anchors(turns: list[dict[str, Any]], *, limit: int = 12) -> list[str]:
    """Collect unique file paths referenced across compacted turns."""
    anchors: list[str] = []
    for m in turns:
        chunks = [str(m.get("content") or "")]
        for tc in m.get("tool_calls") or []:
            fn = tc.get("function") or {}
            chunks.append(str(fn.get("arguments") or ""))
        for chunk in chunks:
            for hit in _RE_FILE_PATH.findall(chunk):
                if hit not in anchors:
                    anchors.append(hit)
                    if len(anchors) >= limit:
                        return anchors
    return anchors


def collect_pruned_skills(turns: list[dict[str, Any]]) -> list[str]:
    """Detect skill reads in compacted turns so the model knows to reload them if needed."""
    skills: list[str] = []
    for m in turns:
        for tc in m.get("tool_calls") or []:
            fn = tc.get("function") or {}
            if fn.get("name") in ("skill_view", "skill_creation"):
                raw_args = str(fn.get("arguments") or "")
                m_name = re.search(r'"(?:skill_name|name)"\s*:\s*"([^"]+)"', raw_args)
                if m_name and m_name.group(1) not in skills:
                    skills.append(m_name.group(1))
    return skills


def build_extractive_fallback_summary(turns: list[dict[str, Any]], *, prior_summary: str = "") -> str:
    """Deterministic fallback summary when the summarizer LLM fails, stalls, or refuses."""
    asks = extract_verbatim_user_asks(turns)
    anchors = extract_file_anchors(turns)
    skills = collect_pruned_skills(turns)
    tool_outcomes: list[str] = []
    for m in turns:
        if m.get("role") == "tool":
            tname = str(m.get("name") or "tool")
            preview = str(m.get("content") or "").strip().splitlines()[0][:120] if m.get("content") else ""
            entry = f"- `{tname}`: {preview}"
            if entry not in tool_outcomes:
                tool_outcomes.append(entry)
            if len(tool_outcomes) >= 8:
                break

    sections: list[str] = []
    if prior_summary:
        sections.append(f"Prior Context:\n{prior_summary[:1500]}")
    if asks:
        sections.append("User Instructions (Verbatim):\n" + "\n".join(f"- {a}" for a in asks))
    if anchors:
        sections.append("Referenced Files:\n" + ", ".join(f"`{p}`" for p in anchors))
    if tool_outcomes:
        sections.append("Recent Tool Outcomes:\n" + "\n".join(tool_outcomes))
    if skills:
        sections.append(f"[Pruned skills: {', '.join(skills)} — reload before relying on detailed instructions]")
    return "\n\n".join(sections) or "Earlier turns compressed deterministically."


def salvage_if_grown(
    original: list[dict[str, Any]],
    compacted: list[dict[str, Any]],
    *,
    protect_head: int = 2,
    protect_tail: int = 4,
) -> list[dict[str, Any]]:
    """Ensure compaction never returns a transcript larger in tokens than `original`."""
    orig_tokens = count_transcript_tokens(original)
    if count_transcript_tokens(compacted) < orig_tokens:
        return compacted

    # Hard-salvage: keep head + trimmed summary + protected tail (never overlap head/tail)
    head_end = min(max(0, protect_head), len(compacted))
    tail_start = max(head_end, len(compacted) - max(0, protect_tail))
    head = list(compacted[:head_end])
    tail = list(compacted[tail_start:])
    summary_msgs = [m for m in compacted[head_end:tail_start] if _SUMMARY_MARKER in str(m.get("content") or "")]
    if summary_msgs:
        s_copy = dict(summary_msgs[-1])
        s_copy["content"] = elide_middle(str(s_copy["content"]), max_chars=1200)
        salvaged = head + [s_copy] + tail
    else:
        salvaged = head + tail
    close_dangling_tool_calls(salvaged)
    return salvaged


def sample_middle_turns(
    middle: list[dict[str, Any]],
    *,
    max_chars_per_msg: int = 1_800,
    max_total_chars: int = 24_000,
) -> str:
    """Sample and bound middle-turn text so the summarizer prompt never overflows."""
    lines: list[str] = []
    total = 0
    for msg in middle:
        role = str(msg.get("role") or "unknown").upper()
        name = str(msg.get("name") or "")
        tag = f"{role}({name})" if name else role
        raw = msg.get("content")
        text = raw if isinstance(raw, str) else str(raw or "")
        if len(text) > max_chars_per_msg:
            text = elide_middle(text, max_chars=max_chars_per_msg)
        entry = f"{tag}: {text}"
        if total + len(entry) > max_total_chars:
            lines.append("...[remaining middle turns sampled out due to summarizer budget]...")
            break
        lines.append(entry)
        total += len(entry)
    return "\n\n".join(lines)


def build_compaction_prompt(
    middle: list[dict[str, Any]],
    *,
    prior_summary: str = "",
) -> list[dict[str, Any]]:
    """Construct an iterative, epistemically-anchored summarization prompt."""
    today = datetime.now().strftime("%Y-%m-%d")
    sampled = sample_middle_turns(middle)
    prior_block = f"Prior Summary (update and merge into this, do not drop active facts):\n{prior_summary}\n\n" if prior_summary else ""
    user_content = (
        f"Date anchor: {today}\n"
        f"{prior_block}"
        f"New turns to fold into the working summary:\n{sampled}\n\n"
        f"Rules:\n"
        f"1. Preserve concrete file paths, symbol names, tool outcomes, and user constraints.\n"
        f"2. {EPISTEMIC_STANCE_RULE}\n"
        f"3. Keep it concise and structured.\n\n"
        f"{UNVERIFIED_SECTION_HEADING}\n"
        f'[UNVERIFIED: <claim> — <basis so far>, one per line. If none, write "None."]'
    )
    return [
        {"role": "system", "content": "You are a precise technical context compressor."},
        {"role": "user", "content": user_content},
    ]


class AyuContextCompactor(AyuTokenWindow):
    """Multi-stage context window compactor for `DevAgent`."""

    def __init__(
        self,
        context_budget_tokens: int = 48_000,
        *,
        spill_dir: Path | None = None,
        session_id: str = "",
        enable_micro_compact: bool = False,
    ) -> None:
        super().__init__(context_budget_tokens=context_budget_tokens)
        self.spill_dir = spill_dir
        self.session_id = session_id
        self.enable_micro_compact = enable_micro_compact
        self._rolling_summary: str = ""

    def _maybe_spill(self, raw_text: str, prefix: str = "tool") -> str | None:
        if self.spill_dir is None or len(raw_text) < 1_500:
            return None
        try:
            self.spill_dir.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha256(raw_text.encode("utf-8", errors="replace")).hexdigest()[:12]
            path = self.spill_dir / f"{prefix}_{digest}.txt"
            if not path.exists():
                path.write_text(raw_text, encoding="utf-8", errors="replace")
            return str(path)
        except Exception:
            return None

    def proactive_prune(
        self,
        messages: list[dict[str, Any]],
        *,
        protect_head: int = 2,
        protect_tail: int = 6,
    ) -> list[dict[str, Any]]:
        """Stage 1: Evict stale multimodal parts, demote stale tail tools, and spill bulky outputs."""
        pruned_media, media_count = evict_stale_media(messages, protect_tail=protect_tail)
        if media_count:
            logger.debug("[ContextCompactor] Evicted %d stale media part(s).", media_count)

        tail_start = max(protect_head, len(pruned_media) - max(0, protect_tail) - 6)
        pruned_media, demoted = demote_stale_tail_tools(
            pruned_media,
            tail_start=tail_start,
            session_id=self.session_id,
            archive_fn=self._maybe_spill,
        )
        if demoted:
            logger.debug("[ContextCompactor] Demoted %d stale tail tool row(s).", demoted)

        cutoff_hi = len(pruned_media) - max(0, protect_tail)
        if self.spill_dir is not None and cutoff_hi > protect_head:
            for idx in range(protect_head, cutoff_hi):
                m = pruned_media[idx]
                if m.get("role") == "tool" and isinstance(m.get("content"), str) and len(m["content"]) > 2_000 and not m.get("_ayu_pruned") and not m.get("_ayu_demoted"):
                    spill_path = self._maybe_spill(m["content"], prefix=str(m.get("name") or "tool"))
                    m["content"] = elide_middle(m["content"], max_chars=900, spill_path=spill_path)
                    m["_ayu_pruned"] = True

        return super().proactive_prune(pruned_media)

    async def compact_transcript(
        self,
        messages: list[dict[str, Any]],
        *,
        summarizer: Callable[[list[dict[str, Any]]], Coroutine[Any, Any, tuple[str, str]]] | None = None,
        force: bool = False,
        protect_head: int = 2,
        protect_tail: int = 6,
    ) -> list[dict[str, Any]]:
        """Run media/reasoning eviction + iterative epistemic summarization + fallback + salvage."""
        staged, _ = evict_stale_media(messages, protect_tail=protect_tail)
        staged, _ = prune_stale_reasoning(staged, protect_tail=protect_tail)
        trigger = int(self.context_budget_tokens * self.threshold_ratio)
        if not force and count_transcript_tokens(staged) < trigger:
            return staged

        tail_budget = compute_tail_budget(self.context_budget_tokens, trigger)
        safe_start, safe_end = align_compaction_slice(staged, protect_head, max(protect_head, len(staged) - protect_tail))
        if safe_end > safe_start:
            middle = staged[safe_start:safe_end]
            prior = self._rolling_summary
            for m in staged[:safe_end]:
                c = m.get("content")
                if isinstance(c, str) and c.startswith(_SUMMARY_MARKER):
                    prior = c[len(_SUMMARY_MARKER):].strip()

            digest_text = ""
            if summarizer is not None:
                prompt_msgs = build_compaction_prompt(middle, prior_summary=prior)
                try:
                    raw_digest, finish_reason = await summarizer(prompt_msgs)
                    if str(finish_reason or "").lower() == "length":
                        logger.warning("[ContextCompactor] Discarding truncated (length) compaction digest.")
                        digest_text = ""
                    else:
                        digest_text = (raw_digest or "").strip()
                except Exception as exc:
                    logger.warning("[ContextCompactor] Summarizer failed (%s); using extractive fallback.", exc)

            if not digest_text:
                digest_text = build_extractive_fallback_summary(middle, prior_summary=prior)
            else:
                # Append verbatim user asks, file anchors, and pruned-skill markers if not already present
                asks = extract_verbatim_user_asks(middle)
                anchors = extract_file_anchors(middle)
                skills = collect_pruned_skills(middle)
                extras: list[str] = []
                if asks:
                    extras.append("User Instructions (Verbatim):\n" + "\n".join(f"- {a}" for a in asks))
                if anchors:
                    extras.append("Referenced Files: " + ", ".join(f"`{p}`" for p in anchors))
                if skills:
                    extras.append(f"[Pruned skills: {', '.join(skills)} — reload before relying on detailed instructions]")
                if extras:
                    digest_text = f"{digest_text}\n\n" + "\n".join(extras)

            self._rolling_summary = digest_text
            summary_msg = {
                "role": "system",
                "content": f"{_SUMMARY_MARKER} (tail_budget={tail_budget})\n{self._rolling_summary}",
            }
            compacted = list(staged[:safe_start]) + [summary_msg] + list(staged[safe_end:])
            close_dangling_tool_calls(compacted)
            return salvage_if_grown(messages, compacted, protect_head=protect_head, protect_tail=protect_tail)

        compacted = await super().compact_transcript(
            staged,
            summarizer=summarizer,
            force=force,
        )
        close_dangling_tool_calls(compacted)
        return salvage_if_grown(messages, compacted, protect_head=protect_head, protect_tail=protect_tail)
