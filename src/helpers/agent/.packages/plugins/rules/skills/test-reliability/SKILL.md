---
name: test-reliability
description: Write deterministic, isolated, fast tests that avoid flakes, global-state leaks, and network dependence.
---

# Test Reliability

1. Use `tempfile.TemporaryDirectory()` for filesystem writes; clean up automatically.
2. Mock external HTTP/LLM/MCP boundaries so unit tests run deterministically offline.
3. Avoid arbitrary `sleep` races; assert concrete state, return values, and negative/invalid cases.
4. Restore any patched globals or environment variables inside context managers.
5. Verify a failing case fails for the intended reason.

