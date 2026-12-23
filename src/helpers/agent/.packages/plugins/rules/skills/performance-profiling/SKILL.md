---
name: performance-profiling
description: Diagnose latency bottlenecks, retry loops, and slow startup paths using measured evidence before optimizing.
---

# Performance Profiling

1. Measure first (timestamps, step durations, retry counts) to find the real bottleneck before editing code.
2. Look for repeated I/O, dead endpoint retries, cold subprocess spawns, and uncached scans.
3. Fix the largest measured bottleneck with the smallest change (caching, fail-fast cooldown, parallel independent calls).
4. Re-measure after the fix and report the before/after numbers.

