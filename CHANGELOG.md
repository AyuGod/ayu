# Changelog

All notable changes to **A.Y.U.** are automatically generated from git history.
Reverted and net-zero commits are automatically excluded.

## [2026-12-05]

### Added
- **speech,cognitive:** add transcript normalizer, ADB phone bridge, and proactive/NLI updates (`d64a5cb`)
  - Files (9 added, 28 modified): `.env.example`, `src/.launcher/ayu.ps1`, `src/.launcher/bootstrap.py`, `src/actions/call_assistant.py`, `src/actions/user.py`, +32 more

---

## [2026-12-04]

### Added
- **proactive:** add companion voice alerts and logging for informative messages (`b4802d4`)
  - Files (10 modified): `.env.example`, `src/brain/awareness/proactive/communication/social_signals.py`, `src/brain/awareness/proactive/delivery/companion_phrasing.py`, `src/brain/awareness/proactive/reasoning.py`, `src/brain/cognitive/adapter.py`, +5 more

### Fixed
- **instagram,agent:** restore config exports, scrub handles, and route voice code fixes to DevAgent (`4d9cd34`)
  - Files (10 modified): `src/connections/instagram/config.py`, `src/connections/instagram/mcp/schemas.py`, `src/connections/instagram/service.py`, `src/helpers/agent/autonomous_runner.py`, `src/helpers/agent/tools/editing/concurrent_file_lock.py`, +5 more

---

## [2026-12-03]

### Added
- **cognitive:** add multilingual informative detector and repo readiness cleanup (`db4cec4`)
  - Files (3 added, 312 modified): `.github/ISSUE_TEMPLATE/bug_report.yml`, `README.md`, `assets/globe/hooks/globe_supervisor.py`, `assets/globe/hooks/overseer_hook.py`, `scripts/audit_win32_safety.py`, +310 more
- Add pyrefly check step to CI workflow (`ac9c29c`)
  - Files (1 modified): `.github/workflows/ci.yml`
- Add dependabot, OSV-Scanner, repo-guards, setup_help template, and Ubuntu lint job (`d98f0a2`)
  - Files (4 added, 1 modified): `.github/ISSUE_TEMPLATE/setup_help.yml`, `.github/dependabot.yml`, `.github/workflows/ci.yml`, `.github/workflows/osv-scanner.yml`, `.github/workflows/repo-guards.yml`
- **ci:** add automated git changelog generator with revert cancellation (`27babac`)
  - Files (4 added): `.github/workflows/changelog.yml`, `CHANGELOG.md`, `scripts/generate_changelog.py`, `tests/test_generate_changelog.py`

### Changed
- chore(actions)(deps): bump astral-sh/setup-uv from 5 to 7 (#5) (`1a4d63a`)
  - Bumps [astral-sh/setup-uv](https://github.com/astral-sh/setup-uv) from 5 to 7. - [Release notes](https://github.com/astral-sh/setup-uv/releases) - [Commits](https://github.com/astral-sh/setup-uv/compare/v5...v7) --- u...
  - Files (1 modified): `.github/workflows/repo-guards.yml`
- chore(actions)(deps): bump actions/setup-python from 5 to 7 (#4) (`d69ca63`)
  - Bumps [actions/setup-python](https://github.com/actions/setup-python) from 5 to 7. - [Release notes](https://github.com/actions/setup-python/releases) - [Commits](https://github.com/actions/setup-python/compare/v5...v...
  - Files (2 modified): `.github/workflows/changelog.yml`, `.github/workflows/ci.yml`
- chore(actions)(deps): bump actions/checkout from 4 to 7 (#3) (`1ee72c3`)
  - Bumps [actions/checkout](https://github.com/actions/checkout) from 4 to 7. - [Release notes](https://github.com/actions/checkout/releases) - [Changelog](https://github.com/actions/checkout/blob/main/CHANGELOG.md) - [C...
  - Files (3 modified): `.github/workflows/changelog.yml`, `.github/workflows/ci.yml`, `.github/workflows/repo-guards.yml`
- chore(actions)(deps): bump the actions-minor-patch group with 2 updates (#2) (`653a1e7`)
  - Bumps the actions-minor-patch group with 2 updates: [google/osv-scanner-action/.github/workflows/osv-scanner-reusable.yml](https://github.com/google/osv-scanner-action) and [hadolint/hadolint-action](https://github.co...
  - Files (2 modified): `.github/workflows/osv-scanner.yml`, `.github/workflows/repo-guards.yml`
- Rename CONTRIBUTIONS.md to CONTRIBUTING.md (`c0fd810`)
  - GitHub only surfaces CONTRIBUTING.md as the contributing guide. Update README and PR template links to match.
  - Files (1 added, 2 modified, 1 deleted): `.github/PULL_REQUEST_TEMPLATE.md`, `CONTRIBUTING.md`, `CONTRIBUTIONS.md`, `README.md`
- changed tools structure and made it dynamic (`c5fbac9`)
  - Files (12 added, 15 modified): `scripts/check_tool_discovery.py`, `src/tools/builtins/__init__.py`, `src/tools/builtins/clarify_tool.py`, `src/tools/builtins/env_config_tool.py`, `src/tools/builtins/exec_tools.py`, +22 more

### Fixed
- **security:** upgrade vulnerable deps and remediate CodeQL alerts (`51c8740`)
  - Files (12 modified, 37 deleted): `pyproject.toml`, `requirements.txt`, `run_dash.bat`, `run_dash.py`, `src/actions/map.py`, +44 more
- fix Windows COM/comtypes startup race between CallWatcher and audio_devices (`911e4b3`)
  - Files (2 added, 2 modified): `src/actions/call_assistant.py`, `src/core/com_guard.py`, `src/speech/audio_devices.py`, `tests/test_com_guard_concurrency.py`

### Removed
- remove leftover shim and duplicate env_config_tool (`788db99`)
  - Files (3 deleted): `src/tools/registry/dev_tools.py`, `src/tools/registry/env_config_tool.py`, `src/tools/registry/voice_tools.py`

### Docs
- Highlight harder cognitive & learning algorithms in README hook (`ede45d9`)
  - Files (1 modified): `README.md`
- Expand README.md architecture diagram and sync workspace updates (`897c59d`)
  - Files (5 modified): `.github/workflows/changelog.yml`, `README.md`, `src/core/com_guard.py`, `src/tools/mcp/bridge/bridge_manager.py`, `tests/test_com_guard_concurrency.py`

---

## [2026-12-02]

### Added
- Add GitHub issue forms, PR template, CODEOWNERS, and CI workflow (`021ec1e`)
  - Files (6 added): `.github/CODEOWNERS`, `.github/ISSUE_TEMPLATE/bug_report.yml`, `.github/ISSUE_TEMPLATE/config.yml`, `.github/ISSUE_TEMPLATE/feature_request.yml`, `.github/PULL_REQUEST_TEMPLATE.md`, +1 more
- Add CodeQL analysis workflow configuration (`8dec293`)
  - Files (1 added): `.github/workflows/codeql.yml`
- Create SECURITY.md for security policy (`cbca26c`)
  - Added a security policy document outlining supported versions and vulnerability reporting.
  - Files (1 added): `SECURITY.md`

### Changed
- Pin Python version and update pyproject.toml / uv.lock (`66c4e8a`)
  - Files (1 added, 2 modified): `.python-version`, `pyproject.toml`, `uv.lock`
- Consolidate launcher into src/.launcher and update dependencies (`630fafa`)
  - Files (11 added, 8 modified, 20 deleted): `README.md`, `pyproject.toml`, `requirements.txt`, `run_dts.py`, `src/.launcher/__init__.py`, +34 more
- Update dashboard, speech, bootstrap voice enrollment, and GitHub config (`82ef22b`)
  - Files (1 added, 47 modified): `.github/CODEOWNERS`, `.github/ISSUE_TEMPLATE/bug_report.yml`, `.github/ISSUE_TEMPLATE/config.yml`, `.github/ISSUE_TEMPLATE/feature_request.yml`, `.github/PULL_REQUEST_TEMPLATE.md`, +43 more
- Initial public release (`c6f0b15`)
  - Files (623 added): `.dockerignore`, `.editorconfig`, `.env.example`, `.gitattributes`, `.gitignore`, +618 more

### Fixed
- Fix GitHub MathJax rendering and expand AYU_COGNITIVE_PAPER.md with 7-layer cascade from src/brain/cognitive/docs (`fbcefe1`)
  - Files (1 modified): `docs/AYU_COGNITIVE_PAPER.md`

### Docs
- Scope AYU_COGNITIVE_PAPER.md to src/brain math and refine README.md (`43ed0ab`)
  - Files (2 modified): `README.md`, `docs/AYU_COGNITIVE_PAPER.md`
- Polish README.md copy, subsystem roles, and issues invitation (`ac77157`)
  - Files (1 modified): `README.md`
- Unify A.Y.U. narration in README.md and add NASA/Mapbox placeholders in .env.example (`7a50181`)
  - Files (2 modified): `.env.example`, `README.md`
- Refine README.md with cognitive, dynamic learning, and codebase hygiene focus (`9c424be`)
  - Files (1 modified): `README.md`
- Update README.md with persona, architecture overview, and ayu CLI quick start (`cf57798`)
  - Files (1 added, 1 modified, 1 deleted): `README.md`, `src/speech/frontend_engine.py`, `src/speech/live_session_main.py`

---
