# Code Review Checklist for DevAgent

Run mentally before emitting `[GOAL_ACHIEVED]`:

- [ ] **References checked**: Did you run `self_inspect(lookup/deps)` and reuse existing helpers instead of duplicating?
- [ ] **Minimal diff**: Are all edits strictly scoped to the goal with no unrelated churn?
- [ ] **Correctness & edge cases**: Handled empty inputs, missing files, timeouts, non-zero exit codes, and Windows paths?
- [ ] **No silent catches**: No multi-statement `try ... except Exception: pass` hiding bugs?
- [ ] **Lifecycle & cleanup**: Subprocesses, sockets, files, and background tasks are closed or bounded?
- [ ] **No secrets / junk files**: No credentials, API keys, temp probe files, or stray root-level scripts left behind?
- [ ] **Docs/comments accurate**: Comments explain non-obvious contracts, not control-flow narration.
- [ ] **Verified**: Targeted test / compile check executed and passed *after* the last code edit?

