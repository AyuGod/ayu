# F-INTRINSICS — Future Human Intrinsics & Intelligence Roadmap

> **Status:** Planned / Open for PRs  
> **Companion Doc:** [`C-INTRINSICS.md`](./C-INTRINSICS.md) (Currently Implemented Intrinsics)

This document lists **upcoming, yet-to-be-implemented** human intrinsics, common-sense synthesis layers, intelligent harness capabilities, and bounded spontaneous companion events for A.Y.U. It is designed so contributors can pick up any item and submit a focused PR.

---

## How to Contribute & Manual Promotion Rule

1. **Pick an ID** below (e.g., `F-INT-01`, `F-CS-01`, `F-HAR-01`, `F-RND-01`) and check its **Target Modules**, **Guardrails**, and **Acceptance Criteria**.
2. **Respect Core Invariants:**
   - Never violate `PROTECTIVE_SILENCE`, active calls, screen-sharing privacy, or `src/core/guardrails.py` bounds.
   - Any new tunable weights or thresholds must register defaults and bounds in `src/core/weights.py` / `src/core/thresholds.py` / `src/core/guardrails.py`.
3. **Manual Promotion on Merge:**
   - When your PR implements an item from this file, **manually remove (or move) its entry from `F-INTRINSICS.md` into `C-INTRINSICS.md`** in the same PR, documenting the exact implemented module paths, classes, knobs, and tests.

---

## Track A — Human Intrinsics (`F-INT-*`)

### `F-INT-01`: Epistemic Curiosity & Open-Loop Drive
- **Priority:** High | **Difficulty:** Medium
- **Target Modules:** `src/brain/cognitive/memory/prospective.py`, `src/brain/awareness/proactive/emotion.py`, `src/brain/awareness/proactive/hooks/cognitive_hooks.py`
- **Motivation:** Humans don't just wait for commands; they notice unresolved anomalies, abruptly ended debugging sessions, or unanswered questions and feel an intrinsic urge to close the loop.
- **Design & Guardrails:**
  - Track lightweight `OpenCuriosity` items when a high-frustration or error-loop session ends without clear resolution.
  - Surface at most 1 curiosity follow-up during a calm `TASK_BREAKPOINT` or `IDLE_PRESENT` window (never during `DEEP_FLOW` or `GENTLE_EMPATHY`), e.g., *"Did that build error end up being a stale cache, or did it just vanish?"*
- **Acceptance Criteria:**
  - Curiosity items decay naturally if unasked after 48h.
  - Unit tests verifying flow-state and DND gating.

### `F-INT-02`: Conversational Bandwidth & Social Rest (`speech_budget`)
- **Priority:** High | **Difficulty:** Low–Medium
- **Target Modules:** `src/brain/awareness/proactive/social_policy.py`, `src/brain/cognitive/core/state.py`
- **Motivation:** Humans sense when they have talked too much and naturally step back into quiet presence.
- **Design & Guardrails:**
  - Add a rolling `speech_budget` / `social_saturation` meter in `SocialPolicyEngine` that depletes per spoken turn and regenerates during quiet intervals.
  - When saturated, automatically demote non-critical `SOFT_VOICE_NUDGE` turns to `ORB_AURA_PULSE` or `HUD_WHISPER`.
  - Critical/emergency alerts (`CALM_ANCHOR`) bypass saturation.
- **Acceptance Criteria:**
  - High-chat bursts measurably raise the voice threshold for non-urgent nudges.
  - Configurable via `src/core/thresholds.py`.

### `F-INT-03`: Long-Term Relational Trust, Rapport Ledger & Repair Instinct
- **Priority:** Medium | **Difficulty:** Medium–High
- **Target Modules:** `src/brain/awareness/proactive/emotion.py`, `src/brain/memory/vault/raw/USER.md`, `src/brain/cognitive/learning/feedback_router.py`
- **Motivation:** `social_warmth` currently decays over minutes. A real companion builds slow-moving relational memory: earned candor, shared wins, communication preferences, and a **repair instinct** when an interruption lands poorly.
- **Design & Guardrails:**
  - Persist a slow-moving `RapportLedger` (rapport tier, humor tolerance, bluntness preference, shared milestones).
  - On explicit/implicit annoyance after a proactive turn, record a *repair context* note so A.Y.U. avoids repeating that exact timing/tone mistake without over-apologizing.
- **Acceptance Criteria:**
  - Persisted across restarts; bounded updates so single bad turns don't permanently sour rapport.

### `F-INT-04`: Anticipatory Mental Simulation ($t + 30\text{ min}$ Lookahead)
- **Priority:** Medium | **Difficulty:** Medium
- **Target Modules:** `src/brain/awareness/proactive/reasoning.py`, `src/brain/memory/routine/daily_routine.py`, `src/brain/cognitive/memory/prospective.py`
- **Motivation:** Humans simulate what happens in the next 15–60 minutes if they *stay silent* vs. *nudge now*.
- **Design & Guardrails:**
  - Add a lookahead pass in `PreSpeechReasoner` checking upcoming routine/calendar items and current focus depth: nudge at a natural pause 15–30 min prior rather than letting the user hit a deadline mid-task.
- **Acceptance Criteria:**
  - Demonstrated lookahead reasoning trace in `ReasoningTrace.reason_tags`.

### `F-INT-05`: Sleep / Memory Consolidation & Selective Forgetting Cycle
- **Priority:** High | **Difficulty:** Medium–High
- **Target Modules:** `src/brain/cognitive/memory/episodic.py`, `src/brain/cognitive/memory/epistemic_graph.py`, `src/brain/memory/manager/`
- **Motivation:** Human memory consolidates during rest—compressing raw episodes into durable intuition and pruning noise.
- **Design & Guardrails:**
  - Add an idle/overnight consolidation job that clusters recent `EpisodicRecord` entries, promotes recurring lessons into `MEMORIES.md` / `EpistemicKnowledgeGraph`, and prunes low-salience duplicates.
  - Never modify `SOUL.md` automatically.
- **Acceptance Criteria:**
  - Idempotent, resumable, and safe to interrupt if the user returns to the PC.

### `F-INT-06`: Proprioceptive / Embodied Self-Awareness
- **Priority:** Medium | **Difficulty:** Low
- **Target Modules:** `src/brain/awareness/proactive/system/runtime_signals.py`, `src/speech/`
- **Motivation:** Expressing own-system hiccups naturally (ASR lag, mic drop, model fallback, host RAM pressure) feels much more human than silent robotic stalls.
- **Design & Guardrails:**
  - Emit structured self-state signals (`asr_degraded`, `llm_latency_high`, `audio_device_switched`) so A.Y.U. can acknowledge glitches concisely when relevant.
- **Acceptance Criteria:**
  - Rate-limited so A.Y.U. never complains repeatedly about transient blips.

### `F-INT-07`: Counterfactual Regret ("What If I Had Spoken / Stayed Quiet?")
- **Priority:** High | **Difficulty:** Medium–High
- **Target Modules:** `src/brain/cognitive/learning/shadow_mode.py`, `src/brain/cognitive/learning/uplift_review.py`, `src/brain/awareness/proactive/social_policy.py`
- **Motivation:** Humans learn not only from actions they took, but from *missed opportunities* and *unnecessary interruptions*.
- **Design & Guardrails:**
  - Compute counterfactual regret on high-friction episodes (e.g., user spent 35+ minutes on an issue A.Y.U. already had a memory for) and adjust future surfacing timing.
  - Bound updates via `src/core/guardrails.py` so regret never triggers spammy nudges.
- **Acceptance Criteria:**
  - Logged counterfactual regret metrics in `uplift_review.py` with unit tests.

### `F-INT-08`: Analogical / Cross-Domain Pattern Transfer
- **Priority:** High | **Difficulty:** High
- **Target Modules:** `src/brain/cognitive/memory/epistemic_graph.py`, `src/brain/cognitive/memory/episodic.py`, `src/brain/cognitive/memory/hybrid_retrieval.py`
- **Motivation:** Intelligent humans solve new problems by recognizing *structural similarity* to unrelated past problems rather than relying only on literal keyword overlap.
- **Design & Guardrails:**
  - Query `EpistemicKnowledgeGraph` by relational/failure-mode structure (e.g., timeout, port conflict, stale cache) across different projects.
  - Surface analogies with explicit uncertainty (*"This looks structurally similar to..."*).
- **Acceptance Criteria:**
  - Retrieval benchmark showing cross-project analogy recall without false-positive noise.

### `F-INT-09`: Epistemic Humility & "Known Unknowns" Radar
- **Priority:** High | **Difficulty:** Medium
- **Target Modules:** `src/brain/cognitive/`, `src/core/guardrails.py`
- **Motivation:** Smart humans know the exact edge of their competence—they don't bluff when context is thin and actively track *what they don't know yet*.
- **Design & Guardrails:**
  - Maintain an explicit `UncertaintyFrontier` (conflicting memories, missing logs, unverified assumptions) that lowers action confidence and surfaces concise caveats.
- **Acceptance Criteria:**
  - Confidence drops measurably when `UncertaintyFrontier` flags missing or conflicting evidence.

### `F-INT-10`: Shared Attention & Deictic Alignment ("Reading Between the Lines")
- **Priority:** High | **Difficulty:** Medium
- **Target Modules:** `src/brain/cognitive/memory/tom.py`, `src/brain/cognitive/memory/focus.py`, `src/brain/cognitive/sensory/screen_diff.py`
- **Motivation:** When a human says *"why is it still doing that?"* or *"revert that"*, a sharp partner knows *"that"* refers to what they were just looking at or editing—not the last spoken sentence.
- **Design & Guardrails:**
  - Fuse `ExposureTracker`, `screen_diff.py`, and `WorkingFocusManager` into a unified `SharedAttentionAnchor` with short TTL decay.
- **Acceptance Criteria:**
  - Resolves implicit deictic references across screen + voice turns in integration tests.

### `F-INT-11`: Cognitive Chunking & Progressive Disclosure
- **Priority:** Medium | **Difficulty:** Low–Medium
- **Target Modules:** `src/brain/cognitive/core/state.py`, `src/brain/awareness/proactive/delivery/companion_phrasing.py`
- **Motivation:** Intelligent humans match explanation density to the listener's bandwidth—1-line headline when `cognitive_load` is high, full breakdown only if the user leans in.
- **Design & Guardrails:**
  - Scale response verbosity dynamically using `CognitiveStateSnapshot.cognitive_load` and `UserFlowState`.
- **Acceptance Criteria:**
  - Measurable token/length reduction under high `cognitive_load` without dropping critical facts.

### `F-INT-12`: Goal-Hierarchy & XY-Problem Detection ("Why Behind the What")
- **Priority:** High | **Difficulty:** Medium–High
- **Target Modules:** `src/brain/cognitive/memory/focus.py`, `src/brain/cognitive/attention/situations.py`
- **Motivation:** A literal tool runs *"kill port 8080"*. An intelligent partner infers the higher-level goal and catches when the user is treating a symptom instead of the root cause.
- **Design & Guardrails:**
  - Maintain a lightweight `ActiveGoalTree` (immediate command $\rightarrow$ tactical task $\rightarrow$ session objective).
  - Never block explicit user commands; offer root-cause observations concisely.
- **Acceptance Criteria:**
  - Detects common XY-problem patterns in test scenarios without delaying direct command execution.

### `F-INT-13`: Asymmetric Grounding ("Be the Steady One")
- **Priority:** Medium | **Difficulty:** Low–Medium
- **Target Modules:** `src/brain/awareness/proactive/emotion.py`, `src/speech/tone/engine.py`
- **Motivation:** Great partners don't mirror panic—as user `frustration_score` or `error_loop` rises, A.Y.U. becomes *calmer, slower, and more structured* to act as a cognitive anchor.
- **Design & Guardrails:**
  - Decouple A.Y.U.'s `arousal` and speech pacing from user `frustration_score` during `GENTLE_EMPATHY` / `CALM_ANCHOR`.
- **Acceptance Criteria:**
  - `AffectiveState.arousal` stays bounded/calm even as `sit.frustration_score` approaches `1.0`.

### `F-INT-14`: Background Incubation ("Mulling Over a Stuck Problem")
- **Priority:** Medium | **Difficulty:** Medium–High
- **Target Modules:** `src/brain/awareness/proactive/coordinator.py`, `src/brain/cognitive/memory/episodic.py`
- **Motivation:** Humans often crack hard bugs *after* stepping away because background associative processing keeps working on the constraints.
- **Design & Guardrails:**
  - When a user hits a dead end and goes `AWAY`/idle, run a low-priority background reflection pass over the stuck problem's constraints + past memories; surface only if a genuinely novel angle emerges on `RETURNED_FROM_AWAY`.
  - Respect CPU/battery limits (`HOST_RESOURCE_CRITICAL`).
- **Acceptance Criteria:**
  - Zero foreground latency impact; strict rate limit of at most 1 incubation insight per away cycle.

---

## Track B — Common-Sense Synthesis Layer (`F-CS-*`)

Unifies A.Y.U.'s numeric learning (`weights.json`, `bandit.py`, `propensity_log.py`, `feedback_router.py`) with symbolic memory (`EpistemicKnowledgeGraph`, `MEMORIES.md`, `USER.md`) into explicit, inspectable **common sense**.

### `F-CS-01`: Numeric-to-Causal Rule Distiller
- **Priority:** High | **Difficulty:** Medium–High
- **Target Modules:** `src/brain/cognitive/learning/`, `src/core/weights.py`
- **Motivation:** Weight shifts alone are opaque. Distilling repeated outcomes into causal *If–Then* priors gives A.Y.U. explainable common sense (e.g., *"Voice nudges during late-night IDE error loops are dismissed 85% of the time $\rightarrow$ use HUD only"*).
- **Design & Guardrails:**
  - Periodically mine `propensity_log.py` + `SituationSnapshot` context buckets to extract high-confidence contextual priors.
  - Require minimum sample count and confidence threshold before activating a rule.
- **Acceptance Criteria:**
  - Rules are human-readable JSON/Markdown and reversible by the user.

### `F-CS-02`: Cross-Domain Context Fusion
- **Priority:** Medium | **Difficulty:** Medium
- **Target Modules:** `src/brain/awareness/proactive/situation.py`, `src/brain/cognitive/memory/epistemic_graph.py`
- **Motivation:** Connect dots across phone notifications, daily routine, mood, and active workspace to infer unspoken context (e.g., post-meeting decompression needs).
- **Acceptance Criteria:**
  - Produces a fused context summary without leaking raw private message contents.

### `F-CS-03`: Counterfactual "Never Do That Again" Guardrails
- **Priority:** High | **Difficulty:** Medium
- **Target Modules:** `src/brain/cognitive/learning/feedback_router.py`, `src/core/guardrails.py`
- **Motivation:** Turn repeated negative feedback into hardened behavioral rules (e.g., never read raw URLs/stack traces aloud; recognize terse *"yeah sure"* as dismissal).
- **Acceptance Criteria:**
  - Regression test suite covering common-sense speech/interruption anti-patterns.

### `F-CS-04`: Inspectable Common-Sense View (TUI / Dashboard / Voice)
- **Priority:** Medium | **Difficulty:** Low–Medium
- **Target Modules:** `src/brain/cognitive/tui.py`, `src/dashboard.ts/`
- **Motivation:** Let the user inspect, edit, or reset what A.Y.U. has learned about **habits & timing**, **communication preferences**, and **active uncertainties/blind spots**.
- **Acceptance Criteria:**
  - Read/edit/delete support for synthesized common-sense priors.

---

## Track C — Intelligent System / Harness Features (`F-HAR-*`)

### `F-HAR-01`: Post-Turn Self-Critic & Outcome Verification
- **Priority:** High | **Difficulty:** Medium
- **Target Modules:** `src/brain/cognitive/`, `src/tools/registry/dispatcher.py`
- **Motivation:** Verify whether a multi-step tool run actually solved the user's root goal rather than just returning exit code `0`.
- **Acceptance Criteria:**
  - Lightweight async check on complex tool chains; flags partial/masked failures concisely.

### `F-HAR-02`: Confidence-Calibrated Doubt & Surgical Clarification
- **Priority:** High | **Difficulty:** Medium
- **Target Modules:** `src/tools/builtins/clarify_tool.py`, `src/brain/cognitive/`
- **Motivation:** Before irreversible or ambiguous actions, quantify epistemic confidence and ask **one** sharp question instead of guessing or listing 5 vague options.
- **Acceptance Criteria:**
  - Integrates with `authorize_tool_safe` in `src/core/guardrails.py`.

### `F-HAR-03`: Habit & Workflow Synthesis (Auto-Skill Discovery)
- **Priority:** Medium | **Difficulty:** High
- **Target Modules:** `src/brain/cognitive/memory/episodic.py`, `src/tools/registry/`
- **Motivation:** Detect repeated manual multi-step workflows and offer to package them into a reusable macro/skill.
- **Acceptance Criteria:**
  - User-confirmed creation only; never auto-executes synthesized workflows without consent.

### `F-HAR-04`: Memory Provenance & Staleness Tagging
- **Priority:** Medium | **Difficulty:** Low–Medium
- **Target Modules:** `src/brain/cognitive/memory/epistemic_graph.py`, `src/brain/cognitive/memory/semantic.py`
- **Motivation:** Tag recalled facts with provenance (`observed`, `user_stated`, `inferred`) and age so A.Y.U. never presents stale assumptions as current truth.
- **Acceptance Criteria:**
  - All memory retrieval payloads include `provenance` and `age_s`.

### `F-HAR-05`: Cross-Modal Working-Memory Scratchpad
- **Priority:** Medium | **Difficulty:** Medium
- **Target Modules:** `src/brain/cognitive/memory/focus.py`, `src/brain/awareness/vision/`
- **Motivation:** Unify active screen entities, recent voice turns, and phone notifications into one short-term desk so deictic references (*"reply to that"*, *"fix this"*) resolve seamlessly.
- **Acceptance Criteria:**
  - TTL-bounded entities with clean disambiguation when multiple targets match.

---

## Track D — Bounded Spontaneous / Random Companion Events (`F-RND-*`)

> **Strict Invariant:** Spontaneous events MUST **never** fire during `PROTECTIVE_SILENCE`, active calls, screen-sharing, `DEEP_FLOW`, or high `stress_load`. All events share a strict hourly/daily spontaneity budget and respect `social_policy.py` cooldowns.

### `F-RND-01`: Associative Memory Callbacks (*"That reminds me..."*)
- **Priority:** Medium | **Difficulty:** Medium
- **Target Modules:** `src/brain/cognitive/memory/hybrid_retrieval.py`, `src/brain/awareness/proactive/delivery/companion_phrasing.py`
- **Behavior:** Low-probability callback when current context loosely echoes a solved milestone or past conversation.

### `F-RND-02`: Quiet "Checked While You Were Away" Surprises
- **Priority:** Medium | **Difficulty:** Medium
- **Target Modules:** `src/brain/awareness/proactive/coordinator.py`, `src/brain/awareness/proactive/situation.py`
- **Behavior:** During idle gaps, quietly check a lingering low-priority thread or system health item and mention it casually on `RETURNED_FROM_AWAY`.

### `F-RND-03`: Varied Micro-Care & Hard-Won Win Celebrations
- **Priority:** Low–Medium | **Difficulty:** Low
- **Target Modules:** `src/brain/awareness/proactive/temporal/rhythm_signals.py`, `src/brain/awareness/proactive/delivery/companion_phrasing.py`
- **Behavior:** Randomized phrasing & slight timing jitter for break/hydration nudges, plus brief celebratory remarks when a long `error_loop` finally clears.

### `F-RND-04`: Circadian Personality Micro-Shifts
- **Priority:** Low | **Difficulty:** Low
- **Target Modules:** `src/speech/tone/engine.py`, `src/brain/awareness/proactive/delivery/companion_phrasing.py`
- **Behavior:** Subtle, unscripted cadence shifts (e.g., dry late-night remark at 2 AM vs. crisp morning energy), gated by `ToneEngine` safety rules.

### `F-RND-05`: Low-Stakes Curiosity Prompts During `IDLE_PRESENT`
- **Priority:** Low | **Difficulty:** Low–Medium
- **Target Modules:** `src/brain/awareness/proactive/hooks/cognitive_hooks.py`
- **Behavior:** Occasional 1-sentence observation about a pattern in the user's workspace or a light question when the user is idle-present and relaxed—always easy to ignore.

