---
name: check-references-first
description: Locate existing modules, exported symbols, callers, and reusable helpers via Self-Graph before writing or editing code.
---

# Check References First

1. **Query the graph**: Call `self_inspect(action="lookup", query="<domain keyword>")` for the core concept in the goal (e.g., `tts`, `circuit_breaker`, `verification_ledger`).
2. **Trace dependencies**: For top matching files, call `self_inspect(action="deps", path="<rel_path>")` to see both outbound imports and inbound callers.
3. **Read real source**: Batch parallel `read_file` calls on the exact matching files (never guess function signatures or behavior from docstrings alone).
4. **Check existing outputs**: Confirm whether a matching skill or script already exists in `src/packages/skills/created/` or `src/packages/scripts/`.
5. **Decide reuse vs new**:
   - If a helper exists -> import and reuse it.
   - If an existing file matches the goal -> edit it surgically with `edit_file`.
   - Only create a new file when no suitable module exists.

