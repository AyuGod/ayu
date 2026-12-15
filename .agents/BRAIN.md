# A.Y.U. Brain Architecture (`src/brain/`)

> So we have a folder `src/brain/` which defines how A.Y.U. thinks, remembers, feels, stays aware of the user's real-world context, protects privacy/safety, and behaves like a human companion. Below is the complete, plain-language map of every file in `src/brain/`, how its logic works, and where it is called across the codebase.

---

## High-Level Big Picture (How the 3 Subpackages Work Together)

`src/brain/` is split into three cooperating layers:

1. **`src/brain/memory/` — Long-Term & Conversational Memory ("The Vault & Diary")**
   - Stores verbatim chat/voice transcripts in SQLite (`memory.db`) with full-text search (FTS5), plus human-readable Markdown files (`SOUL.md`, `USER.md`, `MEMORIES.md`) and daily routine schedules (`daily_routine.json`).
   - Also provides the `save_memory` and `recall_memory` tools for the LLM.

2. **`src/brain/cognitive/` — The 7-Layer "Chief of Staff" Decision Engine ("The Rational Brain")**
   - Listens to incoming messages (WhatsApp, Instagram, Discord, Telegram, phone notifications) and PC hardware telemetry (active window, idle time, calls, screen sharing, password fields).
   - Filters out spam/noise, scores salience with trust & provenance gates, tracks open situations and promises/commitments, decides *when* to interrupt (3-action Bellman optimal stopping) and *how* to guard tool calls (`ActionGate` + `EgressGuard` + `DoubtEngine`), and learns from user feedback over time.

3. **`src/brain/awareness/` — Proactive Companion & Emotional Awareness ("The Empathetic Human Layer")**
   - Continuously fuses PC/phone presence, user mood/frustration (PAD 3D model), circadian rhythm, weather/hazards, and cognitive commitments into a `SituationSnapshot`.
   - Uses `SocialPolicyEngine` + `AffectiveStateEngine` + `PreSpeechReasoner` + `CompanionPhrasing` to decide *whether* to speak, wait for a natural pause (`TASK_BREAKPOINT`), show a quiet HUD card, or stay silent.
   - Generates context-aware startup greetings (`StartupGreeter`) and auto-tunes thresholds hands-free (`PreferenceAutoTuner`).

---

## External Caller Map (Where `src/brain/` Is Called Outside `src/brain/`)

| Caller File | What It Imports / Calls from `src/brain/` | Purpose |
|---|---|---|
| `src/core/cognitive_bridge.py` | `CognitiveAdapter`, `CognitiveConfig`, `EmbedderSpec`, `Prov`, `Identity`, `PersonContextTracker`, `DoubtClarifier`, `AcousticCoherenceAnalyzer`, `ProactiveEvent`, `ModalityTier`, `ProactivePOV`, `build_startup_greeting_prompt`, `start_pc_monitor`, `stop_pc_monitor`, `read_hardware_call_state`, `emit_security_alert_signal` | Main bridge connecting A.Y.U.'s voice/chat runtime to `CognitiveAdapter`, `ProactiveAdapter`, PC monitor daemon, person contradiction tracking, and startup greetings. |
| `src/core/situation.py` | `ProactiveAdapter`, `ProactiveCoordinator`, `ProactiveEvent`, `ProactivePOV`, `ModalityTier`, `SituationEngine`, `SituationSnapshot`, `SocialPolicyEngine`, `UserFlowState` | Hosts the singleton `ProactiveAdapter` and exposes situation snapshots to the core runtime. |
| `src/core/memory.py` | `brain.memory.manager` (`MemoryManager`, `DatabaseManager`, `VaultManager`, `get_memory_manager`, `save_memory`, `recall_memory`, etc.) | Re-exports/wraps the memory manager for `core`. |
| `src/core/system.py` | `MemoryManager`, `get_memory_manager` | System-level access to memory status and initialization. |
| `src/core/guardrails.py` | `IRREVERSIBLE_ACTIONS`, `OutputSanitizer`, `scrub_secrets` | Enforces irreversible tool guardrails and scrubs secrets/dangerous URLs on egress. |
| `src/core/sqlite_safe.py` | `get_cognitive_watcher` | Logs SQLite resilience/recovery events to `cognitive.jsonl`. |
| `src/core/daemon_manager.py` | `python -m brain.cognitive.daemon` | Launches and monitors the standalone PC telemetry daemon process. |
| `src/speech/frontend_engine.py` | `get_memory_manager`, `DoubtClarifier`, `build_startup_greeting_prompt` | Logs voice turns to `memory.db`, asks spoken doubt clarifications, and builds human-like boot greetings. |
| `src/speech/tone/engine.py` | `SituationSnapshot`, `UserFlowState`, `AffectiveState`, `CareStance` | Shapes vocal tone/pace based on user flow state and A.Y.U.'s affective care stance. |
| `src/speech/filters/intent_classifier.py` | `classify_addressee_nli` | Uses local ONNX NLI to tell if the user is talking to A.Y.U. or to another human nearby. |
| `src/dashboard.ts/window.py` | `DoubtEngine` | Resolves/clarifies ambiguous targets in dashboard actions and forwards UI feedback/status via `cognitive_bridge`. |
| `src/dashboard.ts/chat/chat_manager.py` | `DoubtEngine` | Pre-flight grounding & ambiguity clarification in dashboard chat. |
| `src/mgc/adapters/cognitive_adapter.py` & `src/mgc/sinks.py` | `get_cognitive_tap`, `get_event_spine`, `SensorEvent` | Feeds incoming/outgoing WhatsApp, Instagram, Discord, Telegram messages into `ActiveCognitiveTap` and `EventSpine`. |
| `src/connections/phone/phone_bridge.py` | `SensorCoverageMonitor` | Reports Android companion heartbeat/redaction status to the coverage matrix. |
| `src/tools/builtins/memory_tools.py` | `get_memory_manager` | Exposes `save_memory` / `recall_memory` to the tool runtime. |
| `src/tools/registry/dispatcher.py` | `DoubtEngine`, `GroundingDecision`, `detect_locale` | Pre-flight target grounding before executing tools. |
| `src/tools/registry/bg_process_registry.py` | `emit_job_completion_signal` | Emits proactive notifications when background jobs finish. |
| `src/actions/user.py` | `VaultManager` | Reads/updates `USER.md` and `SOUL.md` user profile data. |
| `src/actions/system/open_app.py` | `map_evolution`, `DoubtEngine`, `detect_locale` | Resolves ambiguous app names and evolves `app.map` when launching apps. |
| `src/helpers/agent/autonomous_runner.py` | `brain.awareness.proactive.system.runtime_signals` | Emits job completion / security alerts during autonomous runs. |
| `src/helpers/agent/tools/file_workspace.py` | `DoubtEngine`, `GroundingDecision` | Grounds file/directory paths before workspace edits. |
| `src/helpers/ai/learning/reflexion_engine.py` | `EmbedderSpec`, `create_embedder`, `get_nli_classifier` | Uses local ONNX embeddings and NLI for reflexion learning. |
| `src/.launcher/bootstrap.py` | `download_onnx_model` | Downloads the local ONNX embedding model during setup/bootstrap. |
| `run_cognitive_tui.py` | `brain.cognitive.tui.main`, `set_cognitive_config` | Root launcher for the interactive Cognitive TUI. |
| `run_mgc.py` | `brain.cognitive.tui.main` | Launches the Cognitive TUI when invoked with `cog` or `cognitive`. |

> **Test Suites (`tests/`)**: 20+ test files directly exercise `src/brain/` (notably `test_proactive_awareness.py`, `test_routine_and_mood.py`, `test_cognitive_v3.py`, `test_pc_daemon.py`, `test_informative_detector.py`, `test_audit_bugfixes.py`, `test_learning_grounding_and_doubt.py`, `test_universal_doubt_clarifier.py`, and `test_nli_classifier.py`).

---

## 1. Root Package (`src/brain/`)

- **`src/brain/__init__.py`**: Package root. Re-exports the main `brain.memory` API (`DatabaseManager`, `MemoryManager`, `VaultManager`, `get_memory_manager`, `save_memory`, `recall_memory`, `handle_memory_tool`, `MEMORY_TOOL_SPECS`).
- **`src/brain/README.MD`**: Short overview table of the three subpackages (`cognitive/`, `awareness/`, `memory/`).

---

## 2. Memory Subsystem (`src/brain/memory/`)

### Package Root
- **`src/brain/memory/__init__.py`**: Re-exports `MemoryManager`, `DatabaseManager`, `VaultManager`, `MEMORY_TOOL_SPECS`, path helpers, and `load_memory_map`.

### `src/brain/memory/manager/`
- **`__init__.py`**: Re-exports all manager submodules and provides lazy backward-compatible module attributes (`USER_SECTION_MAP`, `SYSTEM_SECTION_MAP`, etc.).
- **`memory_manager.py`**:
  - **What it does**: Unified facade (`MemoryManager`) connecting SQLite `memory.db` and the Markdown vault (`SOUL.md`, `USER.md`, `MEMORIES.md`).
  - **How it works**: Tracks `active_session_id`, logs user/assistant/tool turns, implements `save_memory` (writes to both `memory_kv` in SQLite and routes to `USER.md` if `target="operator"` or `MEMORIES.md` if `target="memory"`), and implements `recall_memory` (searches Markdown vault + SQLite KV + FTS5 message history + `cognitive_bridge.recall_hybrid()` and deduplicates results). Also builds the system prompt context via `build_system_context()` and defines `MEMORY_TOOL_SPECS` + `handle_memory_tool()` for Gemini function calling.
  - **Called from**: `src/core/memory.py`, `src/core/system.py`, `src/speech/frontend_engine.py`, `src/tools/builtins/memory_tools.py`.
- **`database_manager.py`**:
  - **What it does**: Thread-safe SQLite manager (`DatabaseManager`) for `memory.db`.
  - **How it works**: Uses `threading.local()` connections tracked in a `WeakSet` (with `open_resilient_sqlite`), runs schema migrations on init, and provides `start_conversation`, `end_conversation`, `log_message`, `get_messages`, `search_messages` (FTS5 `MATCH` with `LIKE` fallback), and `kv_set` / `kv_get` / `kv_search` / `kv_get_all`.
  - **Called from**: `MemoryManager`.
- **`vault_manager.py`**:
  - **What it does**: Reads, validates, searches, and updates `USER.md`, `SOUL.md`, and `MEMORIES.md` in `vault/raw/`.
  - **How it works**: Uses `memory.map` section mappings so `append_memory()` inserts dated bullets (`- [YYYY-MM-DD] [TAG] Title: Content`) under the right heading in `MEMORIES.md` (replacing in-place if the title already exists), and `update_user_preference()` updates `- **Key**: Value` in `USER.md` and appends a row to `## 7. Profile Changelog`. `search_vault()` scans all 3 Markdown files by line and returns matching snippets with section names.
  - **Called from**: `MemoryManager`, `src/actions/user.py`, `src/brain/awareness/proactive/startup.py`.
- **`memory_map.py`**:
  - **What it does**: Loads, caches, and hot-reloads `vault/memory.map` by checking file modification time (`mtime`). Maps short section keys (like `"habits"`, `"bugfix"`, `"roadmap"`) to exact Markdown headings and tags.
  - **Called from**: `VaultManager`, `brain/memory/manager/__init__.py`.
- **`migrations.py`**:
  - **What it does**: Versioned, idempotent SQLite migration runner (`run_migrations`, `get_current_version`) for `memory.db`.
  - **How it works**: Creates `schema_info`, `conversations`, `messages`, `memory_kv`, `messages_fts` (FTS5 virtual table + insert/update/delete sync triggers), and `migrations_applied` (v1.0.0 -> v1.1.0).
  - **Called from**: `DatabaseManager.__init__()`.
- **`vault_schema.py`**:
  - **What it does**: Validates on startup that `USER.md`, `MEMORIES.md`, and `SOUL.md` still contain their required `##` headings (`validate_vault`, `validate_vault_file`) so structural drift is logged early.
  - **Called from**: `VaultManager._validate_on_startup()`.
- **`structured_logger.py`**:
  - **What it does**: Sets up the `AYU.Memory` logger hierarchy with single-line JSON formatting (`StructuredFormatter`) or plain-text fallback.
  - **Called from**: `database_manager.py`, `vault_manager.py`, `memory_manager.py`, `memory_map.py`.

### `src/brain/memory/routine/`
- **`__init__.py`**: Exports `DailyRoutineStore`, `RoutineItem`, `TomorrowAnchor`, `get_daily_routine_store`.
- **`daily_routine.json`**: Stores default wake/sleep targets (`wake_time`, `sleep_target`, `min_sleep_hours`, `early_morning_cutoff`), a `weekly_template` (`mon`..`sun`), and `dated_items` (`YYYY-MM-DD`).
- **`daily_routine.py`**:
  - **What it does**: Thread-safe, `mtime`-cached routine manager (`DailyRoutineStore`).
  - **How it works**: Merges `weekly_template` + `dated_items` for any date, parses natural-language voice/chat updates (`upsert_from_text`, e.g. `"I have an 8:30 AM lab tomorrow"`), syncs tomorrow-morning commitments from `CognitiveAdapter` (`sync_from_commitments`), imports `.ics` calendar files (`import_ics`), and computes `get_tomorrow_early_anchor()` (earliest morning item before `09:00` + estimated sleep hours remaining if the user sleeps now). Never lets auto-synced items overwrite `"manual"` entries.
  - **Called from**: `ProactiveCoordinator`, `TemporalRhythmSignals`, `StartupGreeter`.

### `src/brain/memory/vault/`
- **`memory.map`**: JSON routing table mapping topic keywords (e.g., `environment`, `habits`, `architecture`, `bugfix`, `roadmap`) to Markdown headings in `USER.md` and `MEMORIES.md`.
- **`memory.db`** (+ `-shm`/`-wal`): SQLite WAL database storing conversations, messages, FTS5 index, and `memory_kv`.
- **`social/insta.db`** (+ `-shm`/`-wal`): SQLite database for Instagram social state.
- **`raw/SOUL.md`**: A.Y.U.'s core identity, voice, temperament, and foundational operational laws.
- **`raw/USER.md`**: The human operator's profile, technical environment, coding habits, active projects, and changelog.
- **`raw/MEMORIES.md`**: Distilled architectural decisions, bugfixes, system insights, and persistent facts.

---

## 3. Proactive Awareness Subsystem (`src/brain/awareness/`)

### Top-Level
- **`src/brain/awareness/README.md`**: Overview of `proactive/` and `vision/`.
- **`src/brain/awareness/__init__.py`**: Re-exports core proactive classes (`ProactiveAdapter`, `ProactiveCoordinator`, `SituationEngine`, `SocialPolicyEngine`, `AffectiveStateEngine`, `PreSpeechReasoner`, `contracts` types).
- **`src/brain/awareness/self/README.md`**: Placeholder note (`Self Awarennees`).

### `src/brain/awareness/proactive/` (Core Orchestration)
- **`__init__.py`**: Re-exports all proactive contracts, engines, `ProactiveAdapter`, and `StartupGreeter`.
- **`contracts.py`**:
  - **What it does**: Defines all shared data types for proactive awareness:
    - `ProactivePOV`: `COGNITIVE`, `SENSORY`, `COMMUNICATION`, `MEMORY`, `SYSTEM`, `ENVIRONMENTAL`, `TEMPORAL`.
    - `UserFlowState`: `HARD_VETO`, `SPEAKING_OR_LISTENING`, `DEEP_FLOW`, `ACTIVE_TASK`, `TASK_BREAKPOINT`, `RETURNED_FROM_AWAY`, `IDLE_PRESENT`, `AWAY`.
    - `ModalityTier` (`IntEnum`): `SILENT_RECORD (0)` -> `ORB_AURA_PULSE (1)` -> `HUD_WHISPER (2)` -> `SOFT_VOICE_NUDGE (3)` -> `URGENT_VOICE_INTERRUPT (4)`.
    - `ProactiveEvent`: Typed trigger with `severity`, `urgency`, `confidence`, `ttl_s`, `dedup_key`, `decayed_priority()` (uses `core.weights` + exponential half-life decay).
    - `ScreenContext`, `SituationSnapshot`, `SocialDecision`, `CompanionTurn`.
    - `resolve_max_tier()`: Promotes routine events to voice when `settings.json` enables it.
- **`adapter.py`**:
  - **What it does**: Plug-and-play host adapter (`ProactiveAdapter`) wrapping `ProactiveCoordinator`, `SituationEngine`, and `SocialPolicyEngine`.
  - **How it works**: `ProactiveAdapter.auto()` wires everything together and subscribes to `EventSpine`. `mount()` attaches `speak` and `notify_ui` callbacks. `attach(engine)` plugs into `LiveSessionEngine` by registering `service_hooks["evaluate_proactive_assistance"]` (ticks `CognitiveAdapter`, polls `ProactiveAdapter.tick()`, and calls `engine.send_text_turn()` when voice is not busy). Also provides `emit()`, `sync_voice_state()`, `notify_user_text()`, `notify_input_agitation()`, `record_feedback()`, `observe_user_reaction()`, and an optional background polling thread (`start()` / `stop()`).
  - **Called from**: `src/core/situation.py`, `src/core/cognitive_bridge.py`.
- **`coordinator.py`**:
  - **What it does**: Central orchestrator (`ProactiveCoordinator`) running the perception -> situation -> policy -> emotion -> reasoning -> phrasing pipeline.
  - **How it works**: `subscribe_event_spine()` listens to `EventSpine` (`window_switch`, `visual_breakpoint`, `input_agitation`, `user_text`, `vad_state`, `idle_transition`, `call_state`) and wakes the async loop. Each `step()` syncs commitments to `DailyRoutineStore` (every 10m), evaluates `SituationEngine`, polls `PreferenceAutoTuner.poll_implicit_outcomes()`, collects candidate `ProactiveEvent`s from all 7 signal producers (gated by `core.settings`), runs `SocialPolicyEngine.evaluate_staging()`, updates `AffectiveStateEngine`, runs `PreSpeechReasoner.deliberate()`, renders `CompanionPhrasing.render()`, auto-snoozes dispatched commitments (+1h), and logs state/turns/reasoning to `.logs/.state/` JSON/JSONL files.
  - **Called from**: `ProactiveAdapter`.
- **`situation.py`**:
  - **What it does**: Computes `SituationSnapshot` (`SituationEngine`).
  - **How it works**: Fuses live hardware state (`read_live_hw_snapshot` via seqlock or Win32 probes), active window profile (`read_active_window_profile`, masking titles/docs if `SENSITIVE`), `StudyGuard` status, `PhoneBridge` cross-device presence, window-switch cadence, AFK/return-from-away transitions, post-call decompression guard (10s–55s), and `UserMoodEngine` PAD/frustration scores. Classifies `UserFlowState`, computes `intervenability`, and runs 3-action Bellman optimal stopping (`forecast_slots` + `plan_timing` over 8 x 3-min slots) to output `ACT_NOW`, `DEFER`, or `DIGEST`.
  - **Called from**: `ProactiveCoordinator`, `ProactiveAdapter.evaluate_situation()`.
- **`social_policy.py`**:
  - **What it does**: Decides *if*, *when*, and *how loudly* to deliver staged `ProactiveEvent`s (`SocialPolicyEngine`).
  - **How it works**: Holds events in `_staging` (pausing TTL decay while user is `AWAY`/unresponsive), enforces per-topic exponential backoff cooldowns (`1x` to `8x` of `base_cooldown_s`), checks voice guardrails (`core.guardrails.evaluate_voice_guardrail`) + `min_voice_gap_s`, selects `ModalityTier` via `EscalationManager` + flow-state rules, and coalesces up to 3 compatible items into one `SocialDecision` (or drains sequentially on `RETURNED_FROM_AWAY`). Also tracks `DualController` annoyance/miss rates on feedback.
  - **Called from**: `ProactiveCoordinator`.
- **`emotion.py`**:
  - **What it does**: Models A.Y.U.'s own companion emotional state and `CareStance` (`AffectiveStateEngine`).
  - **How it works**: Tracks `valence`, `arousal`, `stress_load`, and `social_warmth` with asymmetric exponential inertia (`tau_inertia_s = 300s`, fast attack on stress, slow release). Selects one of 6 stances: `CALM_ANCHOR`, `PROTECTIVE_SILENCE`, `GENTLE_EMPATHY`, `ENCOURAGING_PARTNER`, `CURIOUS_COMPANION`, or `WARM_PRESENCE`.
  - **Called from**: `ProactiveCoordinator`, `ProactiveAdapter.record_feedback()`, `src/speech/tone/engine.py`.
- **`reasoning.py`**:
  - **What it does**: Pre-speech inner deliberation (`PreSpeechReasoner`) producing an inspectable `ReasoningTrace`.
  - **How it works**: Checks 5 rules before any `SocialDecision` is spoken: (1) Critical emergencies bypass quiet gaps (or pulse orb if `ABSOLUTE` privacy lock); (2) `PROTECTIVE_SILENCE` defers spoken items or holds quietly; (3) `GENTLE_EMPATHY` softens routine voice items to `HUD_WHISPER` and uses `gentle_care` tone for empathy/care items; (4) `ENCOURAGING_PARTNER` uses `upbeat_note`; (5) `DEEP_FLOW` defers non-urgent voice items until the next breakpoint.
  - **Called from**: `ProactiveCoordinator.step()`.
- **`preference_tuner.py`**:
  - **What it does**: Hands-free, non-UI preference auto-tuner (`PreferenceAutoTuner`).
  - **How it works**: Tracks delivered alerts (`_PendingDelivery`) and learns from: (1) zero-keyword multilingual NLI on the user's spoken reaction (`observe_user_reaction` -> `ENGAGED_POSITIVE` / `DISMISS_NEGATIVE`), (2) cross-device follow-through (`poll_implicit_outcomes` — did the user open that app on PC/Phone or reply within 90s?), (3) AFK-guarded silent-ignore detection (never penalizes if user was AFK), and (4) optional voice barge-in (`record_barge_in`). Updates `weights.json` affinity immediately and nudges `thresholds.json` after streak triggers.
  - **Called from**: `ProactiveCoordinator`, `ProactiveAdapter`.
- **`startup.py`**:
  - **What it does**: Builds human-like, context-aware boot greetings (`StartupGreeter`, `build_startup_greeting_prompt`).
  - **How it works**: Resolves the user's preferred name (`USER.md` -> `MEMORIES.md` -> `app_settings.json` -> `CognitiveArchive` -> OS fallback), checks boot continuity (`proactive_startup.json`: first boot today vs quick restart < 30m vs returning session), inspects live screen/call state (masking sensitive windows), collects earlier today's session notes (`voice_session` archive + `proactive_events.jsonl` + `cognitive.jsonl`), and gathers unannounced commitments & routine items. Renders a 1–2 sentence natural prompt for the live voice model.
  - **Called from**: `src/speech/frontend_engine.py`, `src/core/cognitive_bridge.py`.

### `src/brain/awareness/proactive/` Signal Producers & Delivery
- **`communication/__init__.py`** & **`communication/social_signals.py`** (`CommunicationSocialSignals`):
  - **What it does**: Converts `CognitiveAdapter` deliveries (`from_cognitive_delivery`), tails `informative_detector.jsonl` for `is_informative=True` messages (holding them while user is away and speaking when `idle_s < 15s` unless ToM says user is already viewing that app), and detects `POST_CALL_WRAPUP` after calls >= 60s (aborted if user looks frustrated).
- **`delivery/__init__.py`** & **`delivery/companion_phrasing.py`** (`CompanionPhrasing`):
  - **What it does**: Converts a `SocialDecision` + `SituationSnapshot` + `AffectiveState` + `ReasoningTrace` into a `CompanionTurn` with `spoken_prompt`, `display_title`, `display_body`, and `channel_name`. Enforces strict `[PC]` vs `[Phone]` separation, No-Narration rules, vocal tone cues from `speech.tone.ToneEngine`, and `sanitize_egress_text()`.
- **`environmental/__init__.py`** & **`environmental/world_signals.py`** (`EnvironmentalWorldSignals`):
  - **What it does**: Rate-limited (default 15m) checks for local severe weather/rain (`SEVERE_WEATHER_OR_RAIN`), nearby earthquakes/wildfires/cyclones (`NEARBY_HAZARD_ALERT`), and approaching NASA satellites when user is in Research/Globe (`SATELLITE_PASS_ALERT`).
- **`memory/__init__.py`** & **`memory/cognitive_signals.py`** (`MemoryCognitiveSignals`):
  - **What it does**: Polls `CognitiveAdapter` for overdue/due-soon commitments (`COMMITMENT_OVERDUE`, `COMMITMENT_DUE_SOON`), runs associative memory recall when the user opens a new non-sensitive document (`ASSOCIATIVE_TASK_RECALL`, cosine >= 0.80), and surfaces `UNUSUAL_SILENCE_DETECTED` from Hawkes absence detection every 15m.
- **`memory/curiosity_signals.py`** (`CuriositySignalProducer`):
  - **What it does**: Zero-LLM epistemic curiosity: (1) `CURIOSITY_INFO_GAP` when user dwells >= 120s on an unfamiliar non-sensitive document/topic (`Novelty * Dwell * R_effective >= 0.42`), and (2) `DMN_ASSOCIATIVE_CALLBACK` (Default-Mode Network drift) during `IDLE_PRESENT`/`TASK_BREAKPOINT` querying `HybridAssociativeRetriever`.
- **`memory/speculative_prep.py`** (`SpeculativePrepEngine`, `SpeculativeBrief`):
  - **What it does**: Anticipatory L0/L1 away/call brief generator (*"I've already taken the liberty..."*). While the user is `AWAY`, in a call, or in `unresponsive_hold`, it records the start timestamp; when the user returns (`RETURNED_FROM_AWAY` or `just_returned_from_hold`, min gap `300s`), it queries `cognitive.db` `person_claims` and `ExpectationMonitor` overdue commitments to build a read-only `SpeculativeBrief` + optional `L1_DRAFT` reply (never auto-sends without `ActionGate`) and emits `SPECULATIVE_PREP_READY` (`HUD_WHISPER` -> `SOFT_VOICE_NUDGE`).
  - **Called from**: `ProactiveCoordinator`, `CompanionPhrasing` (formats `SPECULATIVE_PREP_READY` into a proactive offer).
- **`sensory/__init__.py`** & **`sensory/presence_signals.py`** (`SensoryPresenceSignals`):
  - **What it does**: Emits `USER_RETURNED_PRESENCE` when returning from `AWAY`, `CONTEXT_THRASH_EMPATHY` when `frustration_score` exceeds threshold at a breakpoint (tailored to `error_loop`, `vocal_stress`, `input_agitation`, `fatigue_strain`, or `ping_pong`), `VICTORY_MILESTONE` when high frustration drops smoothly, and `STUDY_GUARD_INTERVENTION` if `StudyGuard` is active.
- **`sensory/user_mood.py`** (`UserMoodEngine`, `UserMoodSnapshot`):
  - **What it does**: Computes 3D PAD (`pleasure`, `arousal`, `dominance`), `frustration_score`, `mood_label`, and `dominant_driver` from 6 decaying signals: chat/transcript sentiment, vocal stress (RMS + burst rate when not in call), sustained error-window dwell (via local ONNX NLI on window titles), tight A<->B window ping-pong, rate-only Backspace/Undo agitation (disabled on sensitive screens), and late-night/long-work fatigue.
- **`system/__init__.py`** & **`system/runtime_signals.py`** (`SystemRuntimeSignals`, `emit_job_completion_signal`, `emit_security_alert_signal`):
  - **What it does**: Monitors RAM (`ram_warn_pct`, sustained `ram_crit_pct`) and battery (`battery_warn_pct`, `battery_crit_pct`) via `psutil`, and provides global emitters for `BACKGROUND_TASK_DONE`, `SECURITY_INJECTION_BLOCKED`, and `PENDING_CONFIRMATION` (auto-registered with `ActionGate`).
  - **Called from**: `ProactiveCoordinator`, `src/core/cognitive_bridge.py`, `src/tools/registry/bg_process_registry.py`, `src/helpers/agent/autonomous_runner.py`.
- **`temporal/__init__.py`** & **`temporal/rhythm_signals.py`** (`TemporalRhythmSignals`):
  - **What it does**: Emits `MORNING_ORIENTATION` (6–10 AM, deduplicated against `startup.py` recent boot), `DEEP_WORK_BREAK_NUDGE` (after 90m continuous work at a breakpoint), `LATE_NIGHT_CARE` (23:00–03:59, checks `DailyRoutineStore.get_tomorrow_early_anchor()` to warn if remaining sleep < `min_sleep_hours`), and `END_OF_DAY_WRAPUP` (19:30–21:30).

### `src/brain/awareness/proactive/hooks/`
- **`__init__.py`**: Re-exports all hook symbols and provides `probe_all_hooks_health()`.
- **`cognitive_hooks.py`**: Clean re-export hub of verified symbols from `brain.cognitive` (timing math, `EscalationManager`, `EventSpine`, `PerceptualScreenDiffDetector`, `AcousticCoherenceAnalyzer`, `DiurnalHawkesAbsenceDetector`, `DualController`, `SplitHeadLearner`, `ExpectationMonitor`).
- **`hardware_hooks.py`**: Reads `SharedHwState` seqlock first (with 3s staleness check) and falls back to direct Win32 probes (`win32_sensors` + `hardware_probes`). Provides `read_live_hw_snapshot()`, `read_active_window_profile()`, `read_hardware_call_state()`. (Called by `SituationEngine` and `src/core/cognitive_bridge.py`.)
- **`user_and_focus_hooks.py`**: Safe, non-blocking wrappers around `actions.user`, `actions.system.device_location`, and `actions.study_guard` (read-only; never activates camera).
- **`globe_weather_hooks.py`**: Dynamically loads `assets/globe/.abilities/hazards.py` (`HazardTracker`) and `weather_clouds.py` (`WeatherAndNightProvider`), queries Open-Meteo (15m TTL cache) for rain/wind, computes `haversine_km()` to nearby earthquakes/wildfires/cyclones, and wraps `actions.globe_satellites`.

---

## 4. Cognitive Engine (`src/brain/cognitive/`)

### Top-Level & CLI
- **`__init__.py`**: Lazy-loading package root (`_LAZY_EXPORTS`) exporting 70+ symbols across all cognitive layers.
- **`__main__.py`**: CLI entrypoint (`python -m brain.cognitive download-model | reindex | tui`).
- **`adapter.py`**:
  - **What it does**: Canonical plug-and-use facade (`CognitiveAdapter`, `ToolAuthorization`) over `AyuEngine` v4.1, M1–M6 SQLite memory, ONNX embedder, security gates, and learning.
  - **How it works**:
    - `on_message(envelope)`: Handles both `outgoing` (resolves open situations, spawns commitments, updates `ExpectationMonitor` & `WorkingFocusManager`) and `incoming` (checks `ExplicitUserRules`, scrubs secrets, embeds text, checks `WorkingFocusManager` deduplication/novelty, scores urgency via NLI, runs `AyuEngine.handle_incoming()`, and if `ARCHIVED_ONLY`, runs `InformativeMessageDetector`).
    - `tick()`: Polls `ExpectationMonitor` + `AyuEngine.tick()`, routes deliveries through `EscalationManager` and `DeliveryPort`.
    - `authorize_tool()`: Runs prompt-injection check, Layer-6 `SelfCheckValidator`, `ActionGate` dual-provenance cap, and single-use HMAC `ConfirmationAuthority` tokens.
    - `build_context_block()`: Assembles privacy-scrubbed telemetry, open commitments, digest items, and `HybridAssociativeRetriever` context for LLM prompts.
    - `observe_window_dwell()`, `record_feedback()`, `reindex_embeddings()`, `nightly()`, `get_digest_briefing()`, `get_why_explanation()`.
  - **Called from**: `src/core/cognitive_bridge.py`.
- **`ports.py`**: Host-agnostic `Protocol` boundaries (`SensorPort`, `DeliveryPort`, `ConfirmationPort`, `CallWatcherPort`) plus `DefaultLocalSensorPort` (reads `SharedHwState` seqlock or Win32 fallback + tracks host VAD/speaking/focus), `CallbackDeliveryPort`, and `CallbackConfirmationPort`.
- **`utils.py`**: Shared math & text helpers (`clamp`, `sigmoid`, `unit`, `unit_vec`, `norm`).
- **`watcher.py`**: Thread-safe append-only JSONL event logger (`CognitiveWatcher`, `get_cognitive_watcher`) writing to `.ayu/logs/cognitive.jsonl` with `tail()` and `stream_cli()`. (Called by `AyuEngine`, `PCMonitorDaemon`, `ChatTap`, `src/core/sqlite_safe.py`.)
- **`tui.py`**: Terminal UI dashboard (`CognitiveTUI`) with 7 screens (Quick Setup Wizard, Fine-Tune 3 Knobs, Connected Apps & MGC Health, Commitments Tracker, 2-Minute Daily Uplift Review, Activity Logs, Save/Reset).
- **`config.json`**: Default JSON knob values (`focus_strictness: 0.6`, `hourly_budget_max: 2`, `privacy_mode: "STRICT_LOCAL"`).
- **`cognitive.db`** (+ `-shm`/`-wal`): SQLite WAL database for the cognitive engine.

### `src/brain/cognitive/config/` & `src/brain/cognitive/core/`
- **`config/__init__.py`** & **`config/knobs.py`**: Re-export `UserKnobs`, `CompiledParams`, `Params`, `clamp`, `compile_knobs` from `core/knobs.py`.
- **`core/__init__.py`**: Exports `CognitiveConfig`, `EmbedderSpec`, `ExplicitUserRules`, `CognitiveStateManager`, and lazy-loads `AyuEngine` / legacy `CognitiveEngineV3`.
- **`core/config.py`**: Zero-hardcoding config loader (`CognitiveConfig`, `EmbedderSpec`, `get_cognitive_config`, `set_cognitive_config`). Resolves paths from constructor args -> `COGNITIVE_*` env vars -> `cognitive.json` -> platform AppData/XDG dir, and auto-inspects ONNX model directories (`embedder.json` / `config.json`).
- **`core/knobs.py`**: Compiles 3 user-facing knobs (`focus_strictness`, `hourly_budget_max`, `privacy_mode`) into mathematical parameters (`CompiledParams`: `theta_base`, `theta_single >= theta_base + 0.10`, `c0`, `theta_topic`, `alpha_annoy`, `beta_miss`, `s_floor`, `tau_a_s`).
- **`core/rules.py`**: Deterministic operator rules (`ExplicitUserRules`) that outrank ML scoring: NLI/keyword critical-stakes override, screen-sharing privacy veto, explicit DND, "no voice until" timer, muted topics, quiet hours, and VIP contacts.
- **`core/state.py`**: Thread-safe `CognitiveStateManager` & `CognitiveStateSnapshot` holding live PAD affect, cognitive load, idle/dwell, acoustic receptivity, visual breakpoint, and attention budget.
- **`core/engine.py`**:
  - **What it does**: Master orchestrator (`AyuEngine`, `Incoming`, `Outcome`, `Delivery`, plus deprecated `CognitiveEngineV3` / `EngineDecision` / `get_cognitive_engine()`).
  - **How it works**:
    - `handle_incoming()`: Checks `ColdArchive` dedupe -> computes `sender_trust` & Platt-calibrated urgency -> evaluates `SalienceEngine` -> updates `SessionBaseline`, `CommitmentLedger`, and `DiurnalHawkesAbsenceDetector` -> routes unverified high-urgency claims to `QuarantineGate` (Path B) -> assigns to `SituationStore` -> checks `ExposureTracker.is_redundant()` (ToM) -> runs leaky DDM `Situation.observe()` + `DualController.theta_eff()` + exploration `delivery_propensity()` -> queues `Proposal` or adds to `DigestStore`, persisting to SQLite.
    - `handle_outgoing()`: Calls `CommitmentLedger.apply_outgoing()`, increments `SenderStats` (only user replies grow trust), binds `AddressBook`, updates ToM `MOBILE_REPLIED`.
    - `tick()`: Pulls due commitments from `CommitmentLedger`, runs `arbitrate()` (3-lane knapsack), checks `veto_class(hw)` and `plan_timing()` (Bellman optimal stopping), and emits `Delivery` objects.
    - `record_feedback()` / `get_anomalous_absences()` / `nightly()`: Routes user feedback into bandit/dual-ascent/split-head learners, exposes Hawkes silence anomalies, evicts stale `HotIndex` items, expires `DigestStore` and idle `SituationStore` items, and saves `ContextualLinUCBBandit` weights.

### `src/brain/cognitive/sensory/`
- **`__init__.py`**: Re-exports sensory classes.
- **`bus.py`**: Thread-safe in-memory circular ring buffer (`EventSpine`, `SensorEvent`, `get_event_spine`, capacity 5000) decoupling high-frequency producers from subscribers. (Called by `PCMonitorDaemon`, `ProactiveCoordinator`, `ProactiveAdapter`, `src/mgc/`.)
- **`coverage.py`**: `CoverageMonitor` (`SensorCoverageMonitor`) tracking channel health (`ONLINE`, `DEGRADED`, `OFFLINE`, `MDM_BLOCKED`, `PLATFORM_UNSUPPORTED`) and recording gap intervals in SQLite so SLA timers pause when a channel is blind. (Called by `AyuEngine`, `ExpectationMonitor`, `src/connections/phone/phone_bridge.py`.)
- **`hawkes.py`**: `DiurnalHawkesAbsenceDetector` — models each contact's weekday vs weekend 24-hour arrival rate with Hawkes self-excitation and applies Benjamini-Hochberg FDR (`q=0.05`) to flag statistically significant silences without weekend false alarms.
- **`pseudonymizer.py`**: `ReversiblePseudonymizer` — legacy Greek-token wrapper (`[PERSON_ALPHA]`) delegating secret scrubbing to `security.pseudonymizer.scrub_secrets`.
- **`screen_diff.py`**: `PerceptualScreenDiffDetector` — pure-NumPy 32x32 2D-DCT 64-bit perceptual hash (`pHash`) that detects visual screen changes (`hamming_distance >= 12`) followed by a 2–45s micro-pause to signal task breakpoints without OCR.
- **`screen_glimpse.py`**: `ScreenGlimpseReader`, `GlimpseResult` — privacy-first, dwell-gated active-window text reader. Reads visible focused UI text via Win32 UIAutomation (`_default_uia_reader`) *only* when `is_sensitive=False`, `(dwell_s >= 60s or frustration_score >= 0.60)`, and `cooldown_s` (`45s`) has elapsed, without ever saving screenshots to disk. Extracts concrete error signatures (`*Error`, `*Exception`, `FAILED`, `ERR_*`, `panic:`, `fatal:`, `Traceback`) and tracks repeat counts by SHA-1 hash. (Called by `SituationEngine.evaluate()`.)
- **`vad_worker.py`**: `LightweightEnergyVAD` (NumPy STE + ZCR) and `AcousticCoherenceAnalyzer` (distinguishes `SILENCE`, `SELF_TALK` while typing, `ACTIVE_CALL` when remote audio or 400–1800ms turn-taking gaps are detected, and `AMBIENT`). `StandaloneAcousticSensor` exposes lock-free `mp.Value` receptivity. (Called by `src/core/cognitive_bridge.py`.)

### `src/brain/cognitive/daemon/`
- **`__init__.py`** & **`__main__.py`**: Exports daemon APIs and runs `service.main()`.
- **`service.py`**: CLI runner (`python -m brain.cognitive.daemon run|start|stop|status`). (Called by `src/core/daemon_manager.py`.)
- **`monitor.py`**: `PCMonitorDaemon` (`start_pc_monitor`, `stop_pc_monitor`, `get_shared_hw_state`) — background loop polling idle time, foreground window, active calls, DND/fullscreen, password fields, and `PerceptualScreenDiffDetector`, writing atomically into 64-byte `SharedHwState` seqlock and publishing `SensorEvent`s to `EventSpine`. (Called by `AyuEngine`, `src/core/cognitive_bridge.py`.)
- **`win32_sensors.py`**: Low-level Win32 `ctypes` probes (`ensure_default_desktop`, `get_idle_seconds`, `get_foreground_window_info`, `get_user_notification_state`, `detect_active_calls`, `detect_password_focus`).
- **`hardware_probes.py`**: Authoritative OS probes: Windows `CapabilityAccessManager\ConsentStore` (mic/webcam), CoreAudio/WASAPI (`pycaw`) recording & playback sessions (excluding A.Y.U.'s own PID), `ES_PASSWORD`/`EM_GETPASSWORDCHAR` password field checks, WNF/CloudStore Windows 11 DND detection, and monitor geometry fullscreen detection.
- **`app_profiler.py`**: `DynamicAppProfiler` — extracts PE version metadata (`version.dll`), window class, and active document from window titles, and scores them against `app.map` to classify apps (`DEVELOPMENT`, `COMMUNICATION`, `BROWSER`, `SENSITIVE`, etc.). Submits unknown apps to `MapEvolutionWorker`.
- **`app.map`**: JSON taxonomy of app categories, weights, concepts, window classes, `keyword_category_map`, and file extensions.
- **`map_evolution.py`**: `MapEvolutionWorker` — detects unmapped apps (`is_outside_map`), queries Gemini Flash models (`query_gemini_for_map_decision`) to classify them, atomically updates `app.map` (`apply_decision_to_app_map`), and logs audits. (Called by `DynamicAppProfiler`, `PCMonitorDaemon`, `src/actions/system/open_app.py`, `src/core/cognitive_bridge.py`.)
- **`chat_tap.py`**: `ICognitiveTap`, `NullCognitiveTap`, `ActiveCognitiveTap` (`ChatIngressDaemon`, `get_cognitive_tap`) — non-blocking queue + per-sender burst coalescing for MGC chat gateways (`on_incoming_message`), synchronous outgoing situation resolution (`on_outgoing_message`), and prompt context retrieval. (Called by `src/mgc/adapters/cognitive_adapter.py`, `src/mgc/sinks.py`.)

### `src/brain/cognitive/attention/`
- **`__init__.py`**: Exports attention classes.
- **`salience.py`**:
  - `TokenBucket`: Continuous-refill rate limiter.
  - `PlattCalibrator`: Logistic calibration (`urgency_calibrator_default`).
  - `sender_trust()`: Sigmoid over replies, contacts, dismissals, and recency (`0.119` for unknown senders).
  - `SalienceEngine` / `BoundedTrustSalienceEngine`: Non-negative weighted salience * bounded multiplicative trust gate, caps untrusted content stakes at `0.84` (prevents stakes laundering), detects scam keywords, and flags `quarantine_eligible` emergencies for `QuarantineGate` (burst 2, refill 1/4h, merges same sender, overflows to `DIGEST_FLAGGED`).
- **`situations.py`**:
  - `Situation` & `SituationStore` (`SituationTracker`): Clusters events by `0.5*cos(v, centroid) + 0.3*[same_thread] + 0.2*Jaccard(entities)` with bounded centroid drift toward `genesis` (`>= 0.5`). Each `Situation` runs a leaky DDM accumulator with prior-mean sharp-rise detection (`>= 0.35`), flood guard (max 1 direct fire/120s, 3/hour), exponential refractory period, and re-opening on new directed requests after resolution.
- **`expectation_monitor.py`**: `ExpectationMonitor` — tracks 168-bin `(day_of_week, hour)` conversation session starts (30m gap) in `arrival_baselines` and evaluates `CommitmentLedger` SLAs (`check_overdue_expectations`), suspending timers if `CoverageMonitor` says the channel is not `ONLINE`.
- **`resolution.py`**: `ResolutionEngine` — matches outgoing user actions against open situations by `thread_id` or shared entities and resolves or spawns deferred/waiting commitments via `SplitStateCommitmentEngine`.
- **`informative_detector.py`**: `InformativeMessageDetector`, `InformativeVerdict` — multilingual, zero-regex triage for `ARCHIVED_ONLY` messages: Stage 0 (Unicode/Shannon entropy noise gate + attachment check) -> Stage 1 (per-thread Welford novelty + ONNX `multilingual-e5-small` prototype margin + online L2-regularized SGD linear separator) -> Stage 1.5 (local ONNX NLI cross-encoder for context/negation at $0) -> Stage 2 (SHA-256 cached, DM/group `TokenBucket` rate-limited LLM verification via `routers.llm_router` with dynamic prototype/SGD adaptation and logging to `informative_detector.jsonl`).

### `src/brain/cognitive/arbitration/`
- **`__init__.py`**: Exports `AttentionWorkspace`, `Proposal`, `TimingArbiter`, `TimingDecision`, `EscalationManager`, `NotificationChannel`.
- **`workspace.py`**:
  - `Proposal`, `arbitrate()`, `knapsack_exact()`: 3-lane arbitration (`CRITICAL` requires trusted origin + `crit_bucket`; `COMMITMENT` uses `commit_bucket` and overflows to digest without dropping; `ROUTINE` solves exact submodular knapsack maximizing `x·pi - 0.5 x^T S x` with cosine similarity lateral inhibition under hourly budget).
  - `DigestStore` & `AttentionWorkspace`: Holds deferred items (24h TTL for routine, never expires for commitments).
- **`timing.py`**:
  - `SharedHwState` & `HwSnapshot`: 64-byte lock-free seqlock with CRC32 and 3.0s staleness guard.
  - `veto_class()`: `ABSOLUTE` (screen share/password) | `HARD` (call/DND) | `UNKNOWN` (stale/torn) | `NONE`.
  - `receptivity()`: `R_soft = 0.35*R_idle + 0.25*R_vad + 0.20*R_vis + 0.20*R_circ`, zeroed if `veto != NONE`.
  - `forecast_slots()` & `plan_timing()`: 3-action Bellman backward induction (`ACT_NOW`, `DEFER`, `DIGEST`) over `K` future slots.
- **`escalation.py`**: `EscalationManager` & `NotificationChannel` (`AURA_PULSE` -> `HUD_NOTICE` -> `VOICE_INTERRUPT` -> `CRITICAL_ALERT`) with voice-veto demotion and unacknowledged ack-timeout escalation.

### `src/brain/cognitive/doubts/`
- **`__init__.py`**: `DoubtEngine` singleton facade combining `GroundingResolver`, `DoubtClarifier`, and `MistakeVault` (imported from `helpers.ai.learning.mistake_vault`). (Called by `src/dashboard.ts/`, `src/tools/registry/dispatcher.py`, `src/actions/system/open_app.py`, `src/helpers/agent/tools/file_workspace.py`.)
- **`grounding_resolver.py`**: `GroundingResolver`, `GroundingResult`, `GroundingDecision`, `compute_similarity()`, `normalize_slug()`, plus pluggable providers:
  - `PathGroundingProvider`: Checks exact path, then walks up to nearest valid ancestor directory and fuzzy-matches missing path segments; includes an empty-directory husk liveness probe (downgrades `>= 0.88` to `0.82` `DOUBT` if an auto-matched directory is empty).
  - `AppGroundingProvider`: Maps common app aliases (`vscode`, `chrome`, `terminal`, etc.) and delegates unknown multi-word apps to `open_app` discovery.
  - `DeviceGroundingProvider`: Queries `adb devices -l` (or injected lister), resolves generic aliases (`"phone"`, `"my phone"`) if a single device is online, and flags ambiguity when multiple ADB devices match.
  - `ContactGroundingProvider`: Merges `AddressBook`, `cognitive.db` (`known_contacts`), and MGC `messages.db` senders to resolve names/emails/phones.
  - Returns `EXACT_MATCH`, `AUTO_CORRECT` (`>= 0.88`), `DOUBT` (`0.45–0.88` or multiple close matches), or `NOT_FOUND`.
- **`doubt_clarifier.py`**: `DoubtClarifier` + `LocaleRegistry` + `detect_locale()` (via `lingua` 75+ languages). Turns `GroundingResult` or ambiguous tools/symbols/intents into natural spoken questions, enforces anti-nag cooldowns (`should_ask()`), and saves confirmed aliases to `MistakeVault`. (Called by `src/core/cognitive_bridge.py`, `src/speech/frontend_engine.py`.)

### `src/brain/cognitive/memory/`
- **`__init__.py`**: Exports all cognitive memory managers.
- **`schema.py`**: `init_database()` — initializes `cognitive.db` (WAL, `foreign_keys=ON`, `secure_delete=ON`) with 12+ tables: `sensor_coverage`, `coverage_gaps`, `events` + `events_fts` (FTS5), `embeddings` (INT8), `facts`, `fact_evidence`, `commitments`, `commitment_learned_prototypes`, `sender_stats`, `known_contacts`, `kg_nodes`, `kg_edges`, `intentions`, `situations`, `arrival_baselines`, `decision_log`, `erase_rules`, `user_knowledge`, `user_rules`, `audit_log`, `persons`, `person_aliases`, `person_claims`.
- **`embedder.py`**: `OnnxTextEmbedder` (runs local ONNX Runtime + HuggingFace `tokenizers` with zero PyTorch/Transformers bloat), `HashingEmbedder` (CRC32 fallback), `create_embedder()`, and `download_onnx_model()`.
- **`nli_classifier.py`**: `OnnxNliClassifier` (`multilingual-MiniLMv2-L6-mnli-xnli`, FP32 or auto-quantized INT8 via `AYU_NLI_PRECISION`) with LRU cache. Powers `classify_urgency_nli()`, `classify_proactive_reaction_nli()`, `classify_addressee_nli()`, and contradiction scoring.
- **`focus.py`**: Subsystem M1 (`WorkingFocusManager`) — 200-item ring buffer with 60s SHA256 deduplication, exponentially decayed focus vector `F_t` (`tau_F=600s`), novelty `N(e) = 1 - max cos`, and topic-switch alignment check.
- **`episodic.py`**: Subsystem M2 (`ColdArchive`, `HotIndex`, `EpisodicMemoryManager`, `EpisodicRecord`, `quantize_int8`, `dequantize`) — permanent SQLite FTS5 + INT8 vector archive with score-aware RRF hybrid search (`search_fts()`), cascading erasure via `fact_evidence`, and RAM `HotIndex` (<= 5000 items) with `search_similar()`, `record_episode()`, `run_hot_index_eviction()` (`prune_active_forgetting`), and `reconsolidate()` (Ebbinghaus spacing-effect stability boost on retrieval).
- **`semantic.py`**: Subsystem M3 (`SemanticMemoryManager`, `SemanticFact`) — Bayesian confidence updates on confirmations/contradictions, superseding below 0.25, and anti-hallucination sleep consolidation (`>= 80%` replay consistency).
- **`epistemic_graph.py`**: Subsystem M4 (`EpistemicKnowledgeGraph`, `KGNode`, `KGEdge`) — bi-temporal knowledge graph (`valid_from`, `valid_to`), Hub-Discounted (IDF) Personalized PageRank, 30-day edge decay, and entity alias merging with undo log.
- **`prospective.py`**: Subsystem M5 (`ProspectiveMemoryManager`, `Intention`) — context-cued future intentions triggered by time, person, app, breakpoint, or topic vector, with exponential snooze backoff (expires after 4 snoozes).
- **`tom.py`**: Subsystem M6 (`ExposureTracker`, `TheoryOfMindModel`, `EpistemicState`, `is_user_viewing_platform`) — estimates user knowledge `K_f(t)` and `seen_through` watermark from screen dwell and mobile actions (`MOBILE_REPLIED`, `MOBILE_OPENED`, `MOBILE_DISMISSED` never advances watermark). Exempts critical alerts, open commitments, and deadlines <= 6h.
- **`hybrid_retrieval.py`**: `HybridAssociativeRetriever` — combines M3 semantic facts, M4 KG PPR, and M2 episodic (HotIndex + ColdArchive FTS5) using `0.35*cos + 0.30*PPR + 0.15*Retention + 0.20*Importance`, MMR diversity reranking (`lambda=0.70`), and token-budget knapsack packing.
- **`commitment_classifier.py`**: `DualCommitmentClassifier` — Stage 0 noise gate -> Stage 1 EN/Hinglish structural + ONNX prototype margin -> Stage 2 cached Gemini Flash Lite cross-check for ambiguous commitments and reply relations.
- **`commitment_engine.py`**: `CommitmentLedger` (`SplitStateCommitmentEngine`), `Commitment` (`CommitmentRecord`), `CommitmentType`, `DurableJournal` (fsynced JSONL), `analyze_outgoing()` (clause-level ONNX NLI cross-encoder returning `OutgoingAnalysis`), and `parse_deadline()` (EN + Hinglish + semantic anchors). Enforces typed closure (`DONE` closes `SELF_PROMISE`/`INCOMING_REQUEST` but never `WAITING_ON_OTHER`), monotonic overdue priority growth, 72h `expire_stale()` auto-expiry, `proactive_snooze()` (+1h without incrementing manual `snooze_count`), `on_incoming_reply()`, and `manage_commitment()` (voice/tool handler for `list`, `complete`, `dismiss`, `reschedule`/`defer`/`snooze`).
- **`person_context.py`**: `PersonContextTracker` & `PersonAnomaly` — resolves cross-platform handles to canonical `person_id`, tracks Welford reply latency z-scores (`REPLY_LATENCY_DRIFT`), detects `PERSON_CONTRADICTION` via embeddings + ONNX NLI (`P(contra) * sim * decay`), and flags `UNRESOLVED_DEFLECTION`. (Called by `src/core/cognitive_bridge.py`.)
- **`session_baseline.py`**: `SessionBaseline` — 7x24 empirical Bayes shrinkage Poisson model estimating probability of silence over a gap.

### `src/brain/cognitive/execution/`
- **`__init__.py`**: Re-exports execution & explainability classes.
- **`digest.py`**: Re-exports `DigestStore` and `DigestItem` from `arbitration/workspace.py`.
- **`self_check.py`**: Layer-6 counterfactual contract (`DeliberationSelfCheck` Pydantic schema, `SelfCheckPromptBuilder`, `SelfCheckValidator`). Deterministically clamps overconfident LLM stances against `HwSnapshot` vetoes, irreversible tool locks, untrusted provenance/taint, and conformal bounds.
- **`tier_router.py`**: `ValueOfComputationRouter` (routes between Tier 0 Reflex <5ms, Tier 1 Distilled Habit <50ms, and Tier 2 LLM Deliberation when VOC > 0 or novelty/risk is high) and `ConformalActionGate` (requires singleton `{useful}` at 90% coverage for L3 autonomy).
- **`why_reporter.py`**: `WhyReporter` & `WhyCard` — builds human-readable explanations (`to_markdown()`, `to_dict()`) backing the UI "Why?" button.

### `src/brain/cognitive/learning/`
- **`__init__.py`**: Re-exports all learning modules.
- **`bandit.py`**: `ContextualLinUCBBandit` (disjoint ridge-regression delay arms: `now`, `5m`, `15m`, `60m`, `breakpoint` with OPE propensities and SQLite BLOB persistence) and `ThompsonActionBandit` (Beta-Bernoulli channel selection).
- **`dual_ascent.py`**: `DualController` (`DualAscentCalibrator`) — two-way Lagrangian threshold controller (`theta_eff = theta_base + lam_a - lam_m`) with anti-windup and leak, preventing "silence collapse".
- **`feedback_router.py`**: `route_feedback()` (disentangles relevance `y_rel` from timing `y_time` using `R_soft` at delivery), `delivery_propensity()` (bounded exploration band `+-0.10` for IPS), `SplitHeadLearner` (non-negative projected logistic heads), plus `select_uplift_cards`, `wilson_upper`, `net_value_lcb`.
- **`propensity_log.py`**: `PropensityLogger` — stores frozen context + propensity records and computes clipped Inverse Propensity Scoring (`V_IPS`).
- **`shadow_mode.py`**: `ShadowEvaluationHarness` — silent observer mode that logs counterfactual decisions and correlates them with subsequent operator actions.
- **`uplift_review.py`**: `select_daily_uplift_review_cards()` — picks up to 5 borderline suppressed items (`0.85 * theta_eff <= salience < theta_eff`) for the 2-minute daily review.
- **`db_flusher.py`**: `AsyncBatchDatabaseFlusher` — non-blocking queue that flushes telemetry/decision logs to SQLite in atomic batches every 30s.

### `src/brain/cognitive/security/`
- **`__init__.py`**: Re-exports security primitives.
- **`provenance.py`**: Totally ordered `Provenance` (`Prov`) lattice (`0=EXTERNAL_UNTRUSTED`, `1=EXTERNAL_CONTACT`, `2=USER_IMPLICIT`, `3=USER_EXPLICIT`), `meet()` (`P_derived = min P_i`), `can_execute_autonomous()`, `cap_autonomy_level()`.
- **`pseudonymizer.py`**: `scrub_secrets()` (irreversibly masks Luhn-verified cards, Verhoeff-verified Aadhaar, PAN, UPI, Indian phones, OTPs, API keys), `ContactGazetteer` (Jaro-Winkler >= 0.92), `Pseudonymizer` (reversible `[PERSON_1]` / `[PERSON_AMBIG]`), `Identity`, `AddressBook`.
- **`action_gate.py`**: `ActionGate` (`ProvenanceActionGate`), `AutonomyLevel` (`L0`–`L3`), `IRREVERSIBLE` tool set, `action_cap()`, `ConfirmationAuthority` (single-use HMAC-SHA256 tokens bound to action hash + nonce + expiry), `SplitConformal`, and prompt-injection detection.
- **`egress_guard.py`**: `EgressGuard` & `OutputSanitizer` — blocks remote egress in `STRICT_LOCAL` mode, runs synchronous secret/contact scrubbing, enforces a 150ms fail-closed async NER barrier (falling back to local on timeout), and defangs dangerous URLs (`javascript:`, `data:`, raw IP URLs).

### `src/brain/cognitive/docs/` (Reference Specifications)
- **`architecture.md`**: Full v2.0 mathematical specification of the 7-layer cognitive cascade and integrations.
- **`gemini_view.md`**: Deep architectural audit & critique of `architecture.md`.
- **`v3_implementation_plan.md`**: v3.0 "Chief of Staff" production deployment plan and invariants.
- **`code-review.md`**: Historical code review of the archived `awareness/decision/` and earlier flat `memory/memory_manager.py` subsystems (not the active `awareness/proactive/` and `memory/manager/` paths).
