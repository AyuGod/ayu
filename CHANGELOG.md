# Changelog

All notable changes to **A.Y.U.** are automatically generated from git history.
Reverted and net-zero commits are automatically excluded.

## [2026-12-28]

### Added
- Add NOCA computer, UIA & Brave-first browser controllers, dynamic windows-mcp fallback, and DevAgent/startup fixes (`1462f56`)
  - Files (4 added, 8 modified): `src/actions/system/__init__.py`, `src/actions/system/browser_controller.py`, `src/actions/system/computer_controller.py`, `src/actions/system/computer_uia.py`, `src/brain/awareness/proactive/startup.py`, +7 more

---

## [2026-12-25]

### Changed
- Centralize DevAgent state, wire durable goals & pruning, fix shell fallback and self-window curiosity (`7a1444c`)
  - Files (18 modified): `src/brain/awareness/proactive/memory/curiosity_signals.py`, `src/brain/awareness/proactive/startup.py`, `src/brain/cognitive/attention/informative_detector.py`, `src/brain/cognitive/daemon/hardware_probes.py`, `src/brain/cognitive/memory/session_search.py`, +13 more

---

## [2026-12-24]

### Added
- **agent:** wire evidence-first self-graph harness, rules/skills, plugins & direct whatsapp MCP launch (`1021ad2`)
  - Files (21 added, 4 modified): `src/brain/awareness/self/context/self_graph.py`, `src/helpers/agent/.packages/plugins/README.md`, `src/helpers/agent/.packages/plugins/deliverables/plugin.py`, `src/helpers/agent/.packages/plugins/jobs/plugin.py`, `src/helpers/agent/.packages/plugins/lsp/plugin.py`, +20 more

### Fixed
- **agent:** remove filler narration, hand off session context, wire ledger & skill duplicate check (`aee0708`)
  - Files (3 added, 26 modified): `src/brain/cognitive/daemon/app.map`, `src/dashboard.ts/compiled/web/script.js`, `src/dashboard.ts/compiled/web/script.js.map`, `src/dashboard.ts/compiled/web/ui/hud_terminal.js`, `src/dashboard.ts/compiled/web/ui/hud_terminal.js.map`, +24 more

### Docs
- update CODE_OF_CONDUCT.md (`891ec9b`)
  - Files (1 modified): `CODE_OF_CONDUCT.md`
- remove duplicate src/core/C-INTRINSICS.md (keep root copy) (`59ab1f5`)
  - Files (1 deleted): `src/core/C-INTRINSICS.md`
- add CODE_OF_CONDUCT.md (Contributor Covenant v2.1) (`e9c3288`)
  - Files (1 added): `CODE_OF_CONDUCT.md`

---

## [2026-12-23]

### Added
- **speech,docs:** resample native-rate mic capture to 16kHz and refresh README (`e49a2d1`)
  - Files (2 modified): `README.md`, `src/speech/frontend_engine.py`
- **hardware:** proactive hotplug alerts, multi-prober fallback, and ArduPilot/HUD/social updates (`00fb7e4`)
  - Files (19 modified): `src/brain/cognitive/daemon/app.map`, `src/connections/instagram/browser/launcher.py`, `src/dashboard.ts/compiled/web/ayu.bundle.js`, `src/dashboard.ts/compiled/web/script.js`, `src/dashboard.ts/compiled/web/script.js.map`, +14 more

### Fixed
- **speech:** prevent mid-turn biometric lockout and tool-cancellation deadlock (`2969c7b`)
  - Files (1 modified): `src/speech/frontend_engine.py`

---

## [2026-12-22]

### Added
- 3-way screen awareness, dynamic memory sync, turn isolation, and MGC boot cache (`050b78d`)
  - Files (7 added, 23 modified): `pyproject.toml`, `requirements.txt`, `src/brain/awareness/proactive/contracts.py`, `src/brain/awareness/proactive/delivery/companion_phrasing.py`, `src/brain/awareness/proactive/memory/curiosity_signals.py`, +25 more

### Tests & CI
- chore(actions)(deps): bump google/osv-scanner-action/.github/workflows/osv-scanner-reusable.yml (#7) (`de90a04`)
  - Bumps the actions-minor-patch group with 1 update: [google/osv-scanner-action/.github/workflows/osv-scanner-reusable.yml](https://github.com/google/osv-scanner-action). Updates `google/osv-scanner-action/.github/workf...
  - Files (1 modified): `.github/workflows/osv-scanner.yml`

---

## [2026-12-21]

### Added
- **agent:** add Tier 1-3 upgrades, audit/live fixes, unified DB, and Vercel/Ollama providers (`c6d4476`)
  - Files (14 added, 21 modified): `.env.example`, `src/core/config.py`, `src/helpers/agent/__init__.py`, `src/helpers/agent/autonomous_runner.py`, `src/helpers/agent/cache_keepalive.py`, +30 more

### Changed
- **agent:** add read-parallel dispatch and organize into core/context/guards/memory/orchestration (`de60ea9`)
  - Files (29 added, 14 modified, 21 deleted): `src/helpers/agent/__init__.py`, `src/helpers/agent/autonomous_runner.py`, `src/helpers/agent/cache_keepalive.py`, `src/helpers/agent/call_inspector.py`, `src/helpers/agent/context/__init__.py`, +59 more
- commit remaining speech, tools, interceptor, and script cleanup changes (`bd8d610`)
  - Files (7 modified, 2 deleted): `scripts/audit_win32_safety.py`, `scripts/capture_chat_ss.py`, `src/brain/cognitive/daemon/app.map`, `src/helpers/ai/interceptor.py`, `src/speech/frontend_engine.py`, +4 more

---

## [2026-12-19]

### Added
- add AI-controlled HUD wings, holographic terminals, Sentinel lip-sync fix, and encrypted .sen asset loader (`2deef66`)
  - Files (38 added, 33 modified): `.gitignore`, `README.md`, `pyproject.toml`, `requirements.txt`, `scripts/pack_sentinel.py`, +66 more

---

## [2026-12-16]

### Added
- **agent,ui:** add Hermes-inspired core resilience, skill_creation with AST audit, FTS5 session_search, and auto-focusing DevAgent live card (`91edc8d`)
  - Files (15 added, 17 modified): `.gitignore`, `src/brain/cognitive/adapter.py`, `src/brain/cognitive/execution/self_check.py`, `src/brain/cognitive/memory/session_search.py`, `src/core/guardrails.py`, +27 more
- Create README.md (`f92d00e`)
  - Files (1 added): `src/mgc/README.md`

### Docs
- Update README.md (`9c7b5d1`)
  - Files (1 modified): `secrets/README.md`

---

## [2026-12-15]

### Added
- **dashboard:** wire Helios ayu.tsx default core and 3D gravitational orbital louver cards (`e369b1c`)
  - Files (19 added, 58 modified): `.agents/BRAIN.md`, `package.json`, `src/brain/awareness/proactive/adapter.py`, `src/brain/awareness/proactive/communication/social_signals.py`, `src/brain/awareness/proactive/contracts.py`, +72 more

---

## [2026-12-10]

### Changed
- updated (`982a1b4`)
  - Files (1 modified): `README.md`

---

## [2026-12-09]

### Added
- **core,brain,speech:** centralize guardrails, thresholds, weights, and proactive/speech updates (`b88d114`)
  - Files (8 added, 47 modified): `src/brain/awareness/proactive/adapter.py`, `src/brain/awareness/proactive/communication/social_signals.py`, `src/brain/awareness/proactive/contracts.py`, `src/brain/awareness/proactive/coordinator.py`, `src/brain/awareness/proactive/delivery/companion_phrasing.py`, +50 more

### Docs
- update README.md (`fb9a296`)
  - Files (1 modified): `README.md`
- rewrite README.md in third-person engineering style with Wiki & intrinsics links (`cfb3c66`)
  - Files (1 modified): `README.md`
- add C-INTRINSICS and F-INTRINSICS badges and links to README and CONTRIBUTING (`61c16d5`)
  - Files (2 modified): `CONTRIBUTING.md`, `README.md`
- add C-INTRINSICS.md and F-INTRINSICS.md with F-INT-07..14 (`c7870bd`)
  - Files (2 added): `C-INTRINSICS.md`, `F-INTRINSICS.md`

---

## [2026-12-08]

### Added
- **phone:** move to connections/phone, add priority/spam call policy, protect startup/proactive turns, and fix open_app hang (`18c5b70`)
  - Files (6 added, 30 modified, 2 deleted): `assets/globe/.abilities/overlay_renderer.ts`, `assets/globe/compiled/.abilities/overlay_renderer.js`, `assets/globe/compiled/.abilities/overlay_renderer.js.map`, `assets/globe/compiled/web/main.js`, `assets/globe/compiled/web/main.js.map`, +33 more
- **cognitive,speech,tools:** split doubts engine, harden ADB/app/WhatsApp routing, and fix crash/turn guards (`dc2c9ca`)
  - Files (11 added, 27 modified, 2 deleted): `pyproject.toml`, `src/actions/system/open_app.py`, `src/brain/cognitive/doubts/__init__.py`, `src/brain/cognitive/doubts/doubt_clarifier.py`, `src/brain/cognitive/doubts/grounding_resolver.py`, +35 more

---

## [2026-12-07]

### Changed
- ignore src/server/dronzer (`42c86c6`)
  - Files (1 modified): `.gitignore`

---

## [2026-12-05]

### Added
- **speech,cognitive:** add transcript normalizer, ADB phone bridge, and proactive/NLI updates (`bd2f1f2`)
  - Files (9 added, 28 modified): `.env.example`, `src/.launcher/ayu.ps1`, `src/.launcher/bootstrap.py`, `src/actions/call_assistant.py`, `src/actions/user.py`, +32 more

---

## [2026-12-04]

### Added
- **proactive:** add companion voice alerts and logging for informative messages (`2727f09`)
  - Files (10 modified): `.env.example`, `src/brain/awareness/proactive/communication/social_signals.py`, `src/brain/awareness/proactive/delivery/companion_phrasing.py`, `src/brain/awareness/proactive/reasoning.py`, `src/brain/cognitive/adapter.py`, +5 more

### Fixed
- **instagram,agent:** restore config exports, scrub handles, and route voice code fixes to DevAgent (`aac0fbd`)
  - Files (10 modified): `src/connections/instagram/config.py`, `src/connections/instagram/mcp/schemas.py`, `src/connections/instagram/service.py`, `src/helpers/agent/autonomous_runner.py`, `src/helpers/agent/tools/editing/concurrent_file_lock.py`, +5 more

---

## [2026-12-03]

### Added
- **cognitive:** add multilingual informative detector and repo readiness cleanup (`eed91e0`)
  - Files (3 added, 293 modified): `.github/ISSUE_TEMPLATE/bug_report.yml`, `README.md`, `assets/globe/hooks/globe_supervisor.py`, `assets/globe/hooks/overseer_hook.py`, `scripts/audit_win32_safety.py`, +291 more
- Add pyrefly check step to CI workflow (`b83f0ea`)
  - Files (1 modified): `.github/workflows/ci.yml`
- Add dependabot, OSV-Scanner, repo-guards, setup_help template, and Ubuntu lint job (`bec8c0f`)
  - Files (4 added, 1 modified): `.github/ISSUE_TEMPLATE/setup_help.yml`, `.github/dependabot.yml`, `.github/workflows/ci.yml`, `.github/workflows/osv-scanner.yml`, `.github/workflows/repo-guards.yml`
- **ci:** add automated git changelog generator with revert cancellation (`65d3a13`)
  - Files (4 added): `.github/workflows/changelog.yml`, `CHANGELOG.md`, `scripts/generate_changelog.py`, `tests/test_generate_changelog.py`

### Changed
- chore(actions)(deps): bump astral-sh/setup-uv from 5 to 7 (#5) (`0756b91`)
  - Bumps [astral-sh/setup-uv](https://github.com/astral-sh/setup-uv) from 5 to 7. - [Release notes](https://github.com/astral-sh/setup-uv/releases) - [Commits](https://github.com/astral-sh/setup-uv/compare/v5...v7) --- u...
  - Files (1 modified): `.github/workflows/repo-guards.yml`
- chore(actions)(deps): bump actions/setup-python from 5 to 7 (#4) (`1578872`)
  - Bumps [actions/setup-python](https://github.com/actions/setup-python) from 5 to 7. - [Release notes](https://github.com/actions/setup-python/releases) - [Commits](https://github.com/actions/setup-python/compare/v5...v...
  - Files (2 modified): `.github/workflows/changelog.yml`, `.github/workflows/ci.yml`
- chore(actions)(deps): bump actions/checkout from 4 to 7 (#3) (`76b2208`)
  - Bumps [actions/checkout](https://github.com/actions/checkout) from 4 to 7. - [Release notes](https://github.com/actions/checkout/releases) - [Changelog](https://github.com/actions/checkout/blob/main/CHANGELOG.md) - [C...
  - Files (3 modified): `.github/workflows/changelog.yml`, `.github/workflows/ci.yml`, `.github/workflows/repo-guards.yml`
- chore(actions)(deps): bump the actions-minor-patch group with 2 updates (#2) (`d7afa06`)
  - Bumps the actions-minor-patch group with 2 updates: [google/osv-scanner-action/.github/workflows/osv-scanner-reusable.yml](https://github.com/google/osv-scanner-action) and [hadolint/hadolint-action](https://github.co...
  - Files (2 modified): `.github/workflows/osv-scanner.yml`, `.github/workflows/repo-guards.yml`
- Rename CONTRIBUTIONS.md to CONTRIBUTING.md (`4c7c9ad`)
  - GitHub only surfaces CONTRIBUTING.md as the contributing guide. Update README and PR template links to match.
  - Files (1 added, 2 modified, 1 deleted): `.github/PULL_REQUEST_TEMPLATE.md`, `CONTRIBUTING.md`, `CONTRIBUTIONS.md`, `README.md`
- changed tools structure and made it dynamic (`7691ae8`)
  - Files (12 added, 15 modified): `scripts/check_tool_discovery.py`, `src/tools/builtins/__init__.py`, `src/tools/builtins/clarify_tool.py`, `src/tools/builtins/env_config_tool.py`, `src/tools/builtins/exec_tools.py`, +22 more

### Fixed
- **security:** upgrade vulnerable deps and remediate CodeQL alerts (`39e23e7`)
  - Files (11 modified, 37 deleted): `pyproject.toml`, `requirements.txt`, `run_dash.bat`, `run_dash.py`, `src/actions/map.py`, +43 more
- fix Windows COM/comtypes startup race between CallWatcher and audio_devices (`16e665e`)
  - Files (2 added, 2 modified): `src/actions/call_assistant.py`, `src/core/com_guard.py`, `src/speech/audio_devices.py`, `tests/test_com_guard_concurrency.py`

### Removed
- remove leftover shim and duplicate env_config_tool (`c0ecb31`)
  - Files (3 deleted): `src/tools/registry/dev_tools.py`, `src/tools/registry/env_config_tool.py`, `src/tools/registry/voice_tools.py`

### Docs
- Highlight harder cognitive & learning algorithms in README hook (`2487858`)
  - Files (1 modified): `README.md`
- Expand README.md architecture diagram and sync workspace updates (`e7adabc`)
  - Files (5 modified): `.github/workflows/changelog.yml`, `README.md`, `src/core/com_guard.py`, `src/tools/mcp/bridge/bridge_manager.py`, `tests/test_com_guard_concurrency.py`

---

## [2026-12-02]

### Added
- Add GitHub issue forms, PR template, CODEOWNERS, and CI workflow (`a4dd836`)
  - Files (6 added): `.github/CODEOWNERS`, `.github/ISSUE_TEMPLATE/bug_report.yml`, `.github/ISSUE_TEMPLATE/config.yml`, `.github/ISSUE_TEMPLATE/feature_request.yml`, `.github/PULL_REQUEST_TEMPLATE.md`, +1 more
- Add CodeQL analysis workflow configuration (`5dc1f08`)
  - Files (1 added): `.github/workflows/codeql.yml`
- Create SECURITY.md for security policy (`6002fac`)
  - Added a security policy document outlining supported versions and vulnerability reporting.
  - Files (1 added): `SECURITY.md`

### Changed
- Pin Python version and update pyproject.toml / uv.lock (`01cf667`)
  - Files (1 added, 2 modified): `.python-version`, `pyproject.toml`, `uv.lock`
- Consolidate launcher into src/.launcher and update dependencies (`2e58f80`)
  - Files (11 added, 8 modified, 20 deleted): `README.md`, `pyproject.toml`, `requirements.txt`, `run_dts.py`, `src/.launcher/__init__.py`, +34 more
- Update dashboard, speech, bootstrap voice enrollment, and GitHub config (`f99b9fd`)
  - Files (1 added, 47 modified): `.github/CODEOWNERS`, `.github/ISSUE_TEMPLATE/bug_report.yml`, `.github/ISSUE_TEMPLATE/config.yml`, `.github/ISSUE_TEMPLATE/feature_request.yml`, `.github/PULL_REQUEST_TEMPLATE.md`, +43 more

### Fixed
- Fix GitHub MathJax rendering and expand AYU_COGNITIVE_PAPER.md with 7-layer cascade from src/brain/cognitive/docs (`76f9ade`)
  - Files (1 modified): `docs/AYU_COGNITIVE_PAPER.md`

### Docs
- Scope AYU_COGNITIVE_PAPER.md to src/brain math and refine README.md (`d13540d`)
  - Files (2 modified): `README.md`, `docs/AYU_COGNITIVE_PAPER.md`
- Polish README.md copy, subsystem roles, and issues invitation (`e143654`)
  - Files (1 modified): `README.md`

---
