---
name: pre-completion-checks
description: Run targeted syntax, import, test, and status checks before declaring any task complete.
---

# Pre-Completion Checks

1. Check syntax/imports for every new or edited Python file (`py_compile` or targeted import).
2. Run only the targeted unit/integration tests covering the changed modules.
3. Inspect `git status` / modified file list to confirm no stray probe files or secrets were left behind.
4. Report exact commands executed and pass/fail counts—never claim a check ran if it did not.

