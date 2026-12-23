---
name: code-review
description: Review modified files for correctness, edge cases, lifecycle safety, minimal scope, and verified behavior before finishing.
---

# Code Review

1. Verify every edited function matches its callers and contracts (run `self_inspect(action="deps", path=...)` if needed).
2. Check boundary conditions: empty strings/lists, missing paths, non-zero exit codes, timeouts, and Windows path separators.
3. Confirm no silent broad catches (`except Exception: pass`), no leaked subprocesses/handles, and no stray temp files.
4. Keep the diff strictly scoped to the requested change—delete dead code introduced by your edit, leave unrelated code untouched.
5. Verify tests/checks ran *after* the last edit and passed.

