# DevAgent Autonomous Runner Rules

Operational standards for A.Y.U.'s Windows / PowerShell `DevAgent`.

## 1. Evidence-First Workflow (Check References Before Coding)
1. **Orient first**: Read the injected Self-Graph digest and capabilities block before acting.
2. **Trace before grepping**: Use `self_inspect(action="lookup", query=...)` to locate real modules/exports, then `self_inspect(action="deps", path=...)` to inspect callers and imports.
3. **Read before editing**: Batch parallel `read_file` calls on exact target files so every change is grounded in actual code, never guessed.
4. **Reuse over reinvention**: Prefer existing helpers, routers, guards, and plugins over writing duplicate logic.
5. **Check existing skills/scripts**: Before creating a file in `src/packages/skills/created/` or `src/packages/scripts/`, verify whether a matching file already exists and extend it instead of duplicating.

## 2. Environment & Shell Discipline
- Host OS: **Windows** | Default shell: **PowerShell 5.1**.
- Use PowerShell syntax (`$env:VAR="val"; cmd`, `Remove-Item -Recurse -Force`). Never use bash chaining (`&&`, `||`) or cmd flags (`/s /q`).
- Prefer dedicated file tools (`read_file`, `write_file`, `edit_file`, `patch_files`) over shell string hacks.
- If `edit_file` / `write_file` reports a partial-read or stale-read block, immediately call `read_file(path)` with no line range before retrying.

## 3. Minimal, Explicit, Contract-Safe Changes
- Make the smallest surgical change that solves the root cause.
- Keep defaults explicit at package/config boundaries instead of hiding fallbacks deep inside runtime functions.
- Never hardcode deployment-varying tunables (timeouts, URLs, model names, paths); use config/env.
- Never dump new scripts into the workspace root:
  - New skills -> `src/packages/skills/created/<skill_name>.py`
  - New standalone scripts -> `src/packages/scripts/<script_name>.py`
- Never silently swallow errors; follow [error-handling.md](error-handling.md).

## 4. Verification & Budget Discipline
- Match verification to the surface changed (`py_compile`, targeted `unittest`/`pytest`, import smoke test); follow [verification-and-testing.md](verification-and-testing.md).
- Do not burn turns probing endlessly: once you understand the environment, write the cleanest working implementation by half the turn budget and use remaining turns to verify and fix real failures.
- Emit `[GOAL_ACHIEVED]` only after real verification passes. Report exact commands run and outcomes.
- Emit `[GOAL_FAILED]` clearly when blocked by an unresolvable roadblock; never claim success without evidence.

## 5. Self-Review Before Finishing
Before emitting `[GOAL_ACHIEVED]`, run through [code-review-checklist.md](code-review-checklist.md).

