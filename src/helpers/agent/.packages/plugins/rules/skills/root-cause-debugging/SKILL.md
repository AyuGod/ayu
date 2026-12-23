---
name: root-cause-debugging
description: Structured reproduce-isolate-fix-verify loop that prevents endless probing and turn exhaustion.
---

# Root-Cause Debugging

1. **Reproduce once**: Run the minimal command or test that shows the exact failure output and exit code.
2. **Hypothesize from evidence**: Read the traceback and inspect the exact lines via `read_file`. Do not shotgun-test random alternatives across turns.
3. **Max 2 probes before acting**: If an environment probe fails twice or takes too long, pick the simplest known-working fallback and write the implementation now.
4. **Fix the root cause**: Apply the smallest edit at the owning module (avoid masking errors with try/except fallbacks).
5. **Verify the fix**: Re-run the exact failing test/command and confirm exit code `0`. Remove any temporary probe files you created.

