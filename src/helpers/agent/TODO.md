# Core TODO

Deferred items to wire up later:

## DevAgent ↔ AYU Control Plane
- [ ] Maintain an active `DevAgent` run registry so live sessions can target running tasks by ID (or the active run).
- [ ] Expose `DevAgent.steer(instruction)` as a tool so AYU can queue mid-run operator corrections without restarting the task.
- [ ] Expose `DevAgent.ask_side_question(question)` as a tool so AYU can answer read-only questions about a running task without mutating its live transcript.
- [ ] Expose `DevAgent.request_interrupt()` as a tool so AYU can cooperatively cancel a running `DevAgent` and its child subagents.
- [ ] Add routing guidance in `src/speech/frontend_engine.py` so AYU classifies user utterances into: normal chat, new `spawn_dev_agent`, mid-run `steer`, read-only `ask_side_question`, or `interrupt`.
- [ ] Optional: expose profile selection (`guarded`, `minimal-frontier`, `research`, `verifier`) and `plan_only` when spawning `DevAgent`.

## Provider & Environment Follow-ups
- [ ] Decide whether to switch `PRIMARY_LLM_PROVIDER` in `.env` from `ollama` to `subq` (currently `subq` is first in `LLM_PROVIDER_ORDER`, while `DevAgent` reads `PRIMARY_LLM_PROVIDER` as `preferred_provider`).
- [ ] Investigate why Python's `tempfile.gettempdir()` falls back to `Z:\A.Y.U.bkp` instead of `C:\Users\theay\AppData\Local\Temp` in this environment.

