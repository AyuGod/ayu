# Error Handling Rules for DevAgent

Core failure-handling standards for autonomous coding and debugging.

## Core Rules
1. **Fail loud on misconfiguration**: Missing required files, env vars, or invalid arguments should fail clearly at load/entry—never silently skip.
2. **Preserve error identity**: Keep exception types, status codes, and original causes (`raise ... from exc`). Do not flatten structured errors into vague strings.
3. **Never route on message prose when a type/code exists**: Prefer status codes, exception classes, or explicit enum discriminants.
4. **No bare swallow (`except Exception: pass`)**:
   - Keep ignored cleanup `try` blocks to a **single statement** (e.g., removing a temp file nothing reads).
   - State *which* failure is expected and *why* ignoring it keeps state valid.
   - Logging alone is not recovery; stop dependent work if state may be invalid.
5. **Bounded retries only**:
   - Retries require safe idempotency, cancellation awareness, and a finite budget.
   - Use fail-fast circuit breaking for unreachable/connection-refused endpoints instead of retrying dead providers repeatedly.
6. **Actionable reports**:
   - Every failure summary states: (a) what operation failed, (b) why, (c) whether state was modified, and (d) the concrete next action.
   - Never claim rollback, success, or safe retry unless actually verified.

