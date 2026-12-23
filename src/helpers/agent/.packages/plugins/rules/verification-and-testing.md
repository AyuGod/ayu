# Verification & Testing Rules for DevAgent

Focused verification and test-reliability standards before finishing any task.

## Rules
1. **Match evidence to the change**:
   - New standalone Python script/skill -> `py_compile` + smoke run (or targeted unit test).
   - Modified module -> run targeted `unittest` / `pytest` covering that module and its callers.
   - Config/JSON change -> parse and validate the exact schema.
2. **Test behavior, not guesses**:
   - Assert observable outputs, exit codes, files written, or returned fields—never assume success because no exception printed.
   - Include at least one negative/invalid case when adding validation or guards.
3. **Respect workspace & turn budget**:
   - Run targeted tests, not the entire repo suite, unless explicitly asked or the change is repository-wide.
   - Do not re-run a passing test unchanged.
4. **Truthful reporting**:
   - Report only commands you actually executed and their real pass/fail counts.
   - If a test fails, read the traceback, isolate the root cause, fix it, and re-run that targeted test.
   - Never silence or bypass a failing test just to finish the turn.
5. **Real entry paths**:
   - Verify through the real tool/module entry point when practical; flag clearly if an external service (e.g., offline API, Ollama) prevented live verification.

