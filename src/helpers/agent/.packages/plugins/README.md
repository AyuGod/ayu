# DevAgent Plugins & Rules Package

- `rules/` — Operational rules (`AGENTS.md`, `error-handling.md`, `verification-and-testing.md`, `code-review-checklist.md`) and lazy-loadable skills (`rules/skills/*/SKILL.md`).
- `deliverables/` — Tracks created/modified files per run for handoff and summaries.
- `spill/` — Spills oversized tool outputs to disk with a head+tail preview.
- `skill_loader/` — Discovers `SKILL.md` frontmatter and loads full bodies on demand.
- `jobs/` — Lightweight background PowerShell job controller (`start`/`status`/`logs`/`stop`).
- `lsp/` — Zero-dependency AST definition & reference lookup.
- `session_query/` — Bounded search wrapper over `SessionRecallIndex` (SQLite FTS5).

