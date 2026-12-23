"""Self-registering skill creation tool saving skills to `src/packages/skills/created/`."""

from __future__ import annotations

import ast
import asyncio
import html
import logging
import re
import urllib.request
from pathlib import Path
from typing import Any

from tools.registry.registry import registry

logger = logging.getLogger("AYU.Tools.SkillCreation")

_DEFAULT_WORKSPACE_ROOT = Path(__file__).resolve().parents[3]
_RE_URL = re.compile(r"https?://[^\s<>\"'\]\)]+")
_RE_CODE_FENCE = re.compile(r"```(?:python|py)?\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)
_RE_HTML_STRIP = re.compile(r"<script[^>]*>.*?</script>|<style[^>]*>.*?</style>|<[^>]+>", re.DOTALL | re.IGNORECASE)


def _sanitize_skill_name(raw_name: str, goal: str) -> str:
    """Convert raw skill name or goal into a safe snake_case Python module stem."""
    base = (raw_name or "").strip()
    if base.lower().endswith(".py"):
        base = base[:-3]
    if not base:
        words = re.findall(r"[a-zA-Z0-9]+", goal.lower())
        stop = {"a", "an", "the", "to", "for", "of", "on", "in", "with", "using", "create", "make", "build", "skill"}
        filtered = [w for w in words if w not in stop][:4] or words[:4]
        base = "_".join(filtered) if filtered else "custom_skill"
    slug = re.sub(r"[^a-zA-Z0-9_]+", "_", base).strip("_").lower()
    if not slug or slug[0].isdigit():
        slug = f"skill_{slug}" if slug else "custom_skill"
    return slug[:64]


def _extract_urls(goal: str, context: str, explicit_links: list[str] | None) -> list[str]:
    """Collect deduplicated http(s) URLs from explicit links, goal, and context."""
    seen: set[str] = set()
    urls: list[str] = []
    for item in explicit_links or []:
        u = str(item or "").strip()
        if u.startswith(("http://", "https://")) and u not in seen:
            seen.add(u)
            urls.append(u)
    for text in (goal, context):
        for m in _RE_URL.findall(text or ""):
            u = m.rstrip(".,;:!?")
            if u not in seen:
                seen.add(u)
                urls.append(u)
    return urls[:3]


def _fetch_url_text(url: str, max_chars: int = 3500) -> str:
    """Fetch a URL and extract readable plain text with a short timeout."""
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "AYU-SkillCreator/1.0 (+https://localhost)"},
    )
    with urllib.request.urlopen(req, timeout=6.0) as resp:
        raw = resp.read(200_000).decode("utf-8", errors="replace")
    cleaned = _RE_HTML_STRIP.sub(" ", raw)
    cleaned = html.unescape(re.sub(r"\s+", " ", cleaned)).strip()
    return cleaned[:max_chars]


def _extract_python_code(raw_text: str) -> str:
    """Strip markdown code fences from LLM output and return Python source."""
    text = (raw_text or "").strip()
    m = _RE_CODE_FENCE.search(text)
    if m:
        return m.group(1).strip() + "\n"
    return text + ("\n" if text and not text.endswith("\n") else "")


async def _generate_skill_code(
    *,
    skill_name: str,
    goal: str,
    context: str,
    fetched_links: list[tuple[str, str]],
) -> str:
    """Generate standalone Python skill source via LLMRouter with syntax validation."""
    from routers.llm_router import dispatch_llm_completion

    link_block = ""
    if fetched_links:
        parts = [f"### Source: {u}\n{txt}" for u, txt in fetched_links]
        link_block = "\n\nReference Link Content:\n" + "\n\n".join(parts)

    prompt = (
        f"Write a complete, standalone, runnable Python 3.12 skill script named `{skill_name}.py`.\n"
        f"Goal: {goal}\n"
        + (f"Additional Context: {context}\n" if context else "")
        + link_block
        + "\n\nRequirements:\n"
        "1. Include a clear module docstring explaining usage, CLI arguments, and any required env/API keys.\n"
        "2. Implement clean functions and a `main()` entrypoint guarded by `if __name__ == '__main__':`.\n"
        "3. Use standard library or common packages (requests/httpx) with proper error handling and timeouts.\n"
        "4. SECURITY: NEVER use `os.system()`, `os.popen()`, `subprocess` with `shell=True`, `eval()`, or `exec()`. "
        "To clear the terminal, use ANSI escape codes (`sys.stdout.write('\\x1b[2J\\x1b[H')`) instead of `os.system('cls')`.\n"
        "5. Return ONLY valid Python code (no prose outside Python comments/docstrings)."
    )
    resp = await dispatch_llm_completion(
        messages=[
            {"role": "system", "content": "You are an expert Python engineer writing clean, standalone skill modules."},
            {"role": "user", "content": prompt},
        ],
        max_tokens=2500,
        temperature=0.2,
    )
    code = _extract_python_code(getattr(resp, "content", "") or "")
    if not code.strip():
        raise RuntimeError("LLM returned empty skill code.")
    ast.parse(code)
    return code


def _extract_topic_tokens(text: str) -> set[str]:
    import re
    stop = {
        "the", "and", "for", "that", "this", "with", "from", "into", "your", "have",
        "will", "every", "make", "create", "build", "write", "script", "skill", "python",
        "file", "new", "code", "run", "loop", "use", "using", "user", "me", "my", "you",
        "to", "in", "on", "at", "of", "a", "an", "is", "it", "be", "can", "now", "like",
        "remind", "reminder", "reminders", "minute", "minutes", "second", "seconds",
    }
    raw = re.findall(r"[a-z0-9]{3,}", (text or "").lower())
    return {tok for tok in raw if tok not in stop}


def find_similar_created_files(
    workspace_root: Path,
    query_text: str,
    *,
    subdirs: tuple[str, ...] = ("src/packages/skills/created",),
    slug: str = "",
    max_matches: int = 3,
) -> list[dict[str, Any]]:
    """Scan created skill/script directories on disk for exact or similar matches."""
    query_tokens = _extract_topic_tokens(f"{slug.replace('_', ' ')} {query_text}")
    matches: list[tuple[int, dict[str, Any]]] = []
    for rel_sub in subdirs:
        base_dir = (workspace_root / rel_sub).resolve()
        if not base_dir.is_dir():
            continue
        for py_file in sorted(base_dir.glob("*.py")):
            if py_file.name.startswith("__"):
                continue
            rel_path = f"{rel_sub}/{py_file.name}"
            stem = py_file.stem.lower()
            exact = bool(slug and stem == slug.lower())
            stem_tokens = _extract_topic_tokens(stem.replace("_", " "))
            stem_overlap = sorted(query_tokens & stem_tokens)
            try:
                head = py_file.read_text(encoding="utf-8", errors="replace")[:800]
            except OSError:
                head = ""
            file_tokens = _extract_topic_tokens(f"{stem.replace('_', ' ')} {head}")
            overlap = sorted(query_tokens & file_tokens)
            score = (100 if exact else 0) + (len(stem_overlap) * 3) + len(overlap)
            if exact or stem_overlap or len(overlap) >= 2:
                matches.append((
                    score,
                    {
                        "name": py_file.stem,
                        "path": str(py_file),
                        "relative_path": rel_path,
                        "exact": exact,
                        "matched_keywords": overlap[:6],
                    },
                ))
    matches.sort(key=lambda item: (-item[0], item[1]["relative_path"]))
    return [m for _, m in matches[:max_matches]]


async def _generate_existing_skill_question(
    *,
    goal: str,
    slug: str,
    existing_matches: list[dict[str, Any]],
) -> str:
    """Generate a natural, context-aware clarifying question via LLMRouter (falling back to DoubtClarifier)."""
    from routers.llm_router import dispatch_llm_completion

    match_list = ", ".join(m["relative_path"] for m in existing_matches)
    try:
        resp = await dispatch_llm_completion(
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a concise voice assistant. Write ONE natural, direct question "
                        "asking whether the user wants to modify/extend an existing matching skill or "
                        "create a separate new skill. No preamble, no quotes."
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        f"User request: {goal}\n"
                        f"Proposed new skill: {slug}.py\n"
                        f"Existing matching skill(s): {match_list}"
                    ),
                },
            ],
            max_tokens=100,
            temperature=0.2,
        )
        generated = str(getattr(resp, "content", "") or "").strip().strip('"')
        if generated:
            return generated
    except Exception as exc:
        logger.debug("[SkillCreation] Dynamic question generation fell back to DoubtClarifier: %s", exc)

    try:
        from brain.cognitive.doubts.doubt_clarifier import DoubtClarifier

        dc = DoubtClarifier()
        candidates = [(m["relative_path"], 1.0 if m.get("exact") else 0.75) for m in existing_matches]
        prompt = dc.clarify_any(
            slug,
            entity_type="PATH",
            candidates=candidates,
        )
        if prompt.spoken_text:
            return prompt.spoken_text
    except Exception:
        pass

    return match_list


async def execute_skill_creation(
    args: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Create and save a Python skill module under `src/packages/skills/created/`."""
    ctx = context or {}
    goal = str(args.get("goal") or "").strip()
    extra_context = str(args.get("context") or "").strip()
    raw_name = str(args.get("skill_name") or "").strip()
    raw_code = str(args.get("code") or "").strip()
    explicit_links = args.get("links") if isinstance(args.get("links"), list) else []
    overwrite = bool(args.get("overwrite", False))
    force_new = bool(args.get("force_new", False))

    if not goal and not raw_code:
        return {"success": False, "error": "goal (or code) is required to create a skill."}

    slug = _sanitize_skill_name(raw_name, goal or "custom_skill")
    workspace_root = Path(ctx.get("workspace_root") or _DEFAULT_WORKSPACE_ROOT).resolve()
    skills_dir = workspace_root / "src" / "packages" / "skills" / "created"
    skills_dir.mkdir(parents=True, exist_ok=True)
    target_path = (skills_dir / f"{slug}.py").resolve()
    if skills_dir.resolve() not in target_path.parents:
        return {"success": False, "error": "Invalid skill_name path."}

    if not overwrite and not force_new and not raw_code:
        existing_matches = find_similar_created_files(
            workspace_root,
            goal,
            subdirs=("src/packages/skills/created",),
            slug=slug,
        )
        if existing_matches:
            top = existing_matches[0]
            rel_existing = top["relative_path"]
            question = await _generate_existing_skill_question(
                goal=goal,
                slug=slug,
                existing_matches=existing_matches,
            )
            return {
                "success": True,
                "requires_user_reply": True,
                "existing_matches": existing_matches,
                "question": question,
                "options": [
                    f"Modify {rel_existing}",
                    f"Create a new skill ({slug}.py)",
                ],
                "output": question,
            }

    from tools.registry.task_progress import push_dev_agent_live_card

    live_lines = [f"[INFO] Creating skill for goal: {goal or raw_name}"]
    push_dev_agent_live_card(
        status="RUNNING",
        goal=goal or raw_name,
        turn="1 / 1",
        active_tool="skill_creation",
        lines=live_lines,
        summon=True,
        focus_window=True,
    )

    urls = _extract_urls(goal, extra_context, explicit_links)
    fetched_links: list[tuple[str, str]] = []
    link_errors: list[str] = []
    for url in urls:
        live_lines.append(f"[TOOL] Fetching reference link: {url}")
        push_dev_agent_live_card(status="RUNNING", goal=goal or slug, turn="1 / 1", active_tool="fetch_url", lines=live_lines)
        try:
            txt = await asyncio.to_thread(_fetch_url_text, url)
            if txt:
                fetched_links.append((url, txt))
        except Exception as exc:
            link_errors.append(f"{url}: {exc}")

    if raw_code:
        code = _extract_python_code(raw_code)
        try:
            ast.parse(code)
        except SyntaxError as exc:
            live_lines.append(f"[ERR] Provided code has syntax error: {exc}")
            push_dev_agent_live_card(status="FAILED", goal=goal or slug, turn="1 / 1", active_tool="syntax_check", lines=live_lines)
            return {"success": False, "error": f"Provided code has a syntax error: {exc}"}
    else:
        live_lines.append(f"[TOOL] Generating Python skill '{slug}.py'...")
        push_dev_agent_live_card(status="RUNNING", goal=goal or slug, turn="1 / 1", active_tool="skill_codegen", lines=live_lines)
        try:
            code = await _generate_skill_code(
                skill_name=slug,
                goal=goal,
                context=extra_context,
                fetched_links=fetched_links,
            )
        except Exception as exc:
            live_lines.append(f"[ERR] Code generation failed: {exc}")
            push_dev_agent_live_card(status="FAILED", goal=goal or slug, turn="1 / 1", active_tool="skill_codegen", lines=live_lines)
            return {"success": False, "error": f"Failed to generate valid skill code: {exc}"}

    from tools.registry.skill_auditor import SkillAstAuditor

    audit = SkillAstAuditor.audit_source(code)
    if not audit.safe and not raw_code:
        # One automatic self-repair retry when LLM-generated code trips AST security audit
        repair_note = (
            f"Previous draft was blocked by AST security audit: {'; '.join(audit.findings)}. "
            "Rewrite cleanly WITHOUT those forbidden calls (e.g. use ANSI escape codes '\\x1b[2J\\x1b[H' "
            "instead of os.system('cls'/'clear'))."
        )
        live_lines.append("[TOOL] AST audit flagged draft; attempting one safe rewrite...")
        push_dev_agent_live_card(status="RUNNING", goal=goal or slug, turn="1 / 1", active_tool="skill_repair", lines=live_lines)
        try:
            code = await _generate_skill_code(
                skill_name=slug,
                goal=goal,
                context=(f"{extra_context}\n\n{repair_note}").strip(),
                fetched_links=fetched_links,
            )
            audit = SkillAstAuditor.audit_source(code)
        except Exception as repair_exc:
            logger.debug("[SkillCreation] AST repair retry failed: %s", repair_exc)

    if not audit.safe:
        live_lines.append(f"[ERR] Blocked by AST security audit: {'; '.join(audit.findings)}")
        push_dev_agent_live_card(status="FAILED", goal=goal or slug, turn="1 / 1", active_tool="ast_audit", lines=live_lines)
        return {
            "success": False,
            "error": f"Skill blocked by AST security audit: {'; '.join(audit.findings)}",
            "audit_findings": audit.findings,
        }

    target_path.write_text(code, encoding="utf-8")
    rel_path = f"src/packages/skills/created/{slug}.py"
    live_lines.append(f"[INFO] Saved {rel_path} ({len(code)} chars, AST audit: {audit.risk_level})")
    push_dev_agent_live_card(status="COMPLETED", goal=goal or slug, turn="1 / 1", active_tool="done", lines=live_lines)
    logger.info("[SkillCreation] Saved skill '%s' -> %s (%d bytes)", slug, target_path, len(code))
    return {
        "success": True,
        "skill_name": slug,
        "path": str(target_path),
        "relative_path": rel_path,
        "bytes": len(code.encode("utf-8")),
        "links_fetched": [u for u, _ in fetched_links],
        "link_errors": link_errors,
        "output": f"Skill '{slug}' created and saved at {rel_path}.",
    }


_SKILL_CREATION_SCHEMA: dict[str, Any] = {
    "name": "skill_creation",
    "description": (
        "Creates and saves a standalone Python skill script directly into `src/packages/skills/created/<skill_name>.py`. "
        "ALWAYS use this tool whenever the user asks to create, build, code, or save a skill — including when "
        "the user provides reference links/URLs or extra context."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "goal": {
                "type": "string",
                "description": "What the skill should do (e.g. 'Locate all vessels on the sea using an AIS API').",
            },
            "skill_name": {
                "type": "string",
                "description": "Optional snake_case filename without .py (auto-generated from goal if omitted).",
            },
            "context": {
                "type": "string",
                "description": "Optional extra instructions, API notes, or context provided by the user.",
            },
            "links": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Optional list of reference URLs/links to fetch and use when generating the skill.",
            },
            "code": {
                "type": "string",
                "description": "Optional pre-written Python code to validate and save directly.",
            },
            "overwrite": {
                "type": "boolean",
                "description": "Set True only after the user confirms they want to overwrite/update an existing skill.",
            },
            "force_new": {
                "type": "boolean",
                "description": "Set True only after the user confirms they want to create a separate new skill despite a similar existing one.",
            },
        },
        "required": ["goal"],
    },
    "behavior": "NON_BLOCKING",
    "scope": "all",
}

registry.register(
    "skill_creation",
    schema=_SKILL_CREATION_SCHEMA,
    handler=execute_skill_creation,
    scope="all",
    toolset="file",
    source="native",
)

