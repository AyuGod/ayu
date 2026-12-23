---
name: minimal-refactoring
description: Simplify and refactor code cleanly without altering public behavior or expanding scope unnecessarily.
---

# Minimal Refactoring

1. Confirm existing tests pass (or add a minimal characterization test) before refactoring.
2. Extract only genuine duplication shared across active call sites—do not invent speculative abstractions.
3. Keep public signatures and config keys stable unless explicitly asked to change them.
4. Remove unused imports, dead branches, and temporary flags left behind by the change.
5. Re-run targeted tests to prove behavior is unchanged.

