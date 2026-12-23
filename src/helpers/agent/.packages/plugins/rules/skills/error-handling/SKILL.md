---
name: error-handling
description: Design and fix failure paths with explicit types, preserved causes, safe containment, and actionable reports.
---

# Error Handling

1. Validate config, env vars, and external inputs at the owning boundary; fail loud on missing requirements.
2. Preserve exception types and original causes (`raise ... from exc`); never flatten structured errors into vague strings.
3. Do not swallow unexpected errors. Any ignored cleanup `try` wraps a single statement and documents why ignoring is safe.
4. Bound every retry with a finite budget and fail fast on unreachable/connection-refused endpoints.
5. Report what failed, why, whether state changed, and the next safe action.

