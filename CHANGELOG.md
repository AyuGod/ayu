# Changelog

All notable changes to **A.Y.U.** are automatically generated from git history.
Reverted and net-zero commits are automatically excluded.

## [2026-12-03]

### Added
- Add pyrefly check step to CI workflow (`b7543d2`)
  - Files (1 modified): `.github/workflows/ci.yml`
- Add dependabot, OSV-Scanner, repo-guards, setup_help template, and Ubuntu lint job (`d106c2b`)
  - Files (4 added, 1 modified): `.github/ISSUE_TEMPLATE/setup_help.yml`, `.github/dependabot.yml`, `.github/workflows/ci.yml`, `.github/workflows/osv-scanner.yml`, `.github/workflows/repo-guards.yml`
- **ci:** add automated git changelog generator with revert cancellation (`9f47c41`)
  - Files (4 added): `.github/workflows/changelog.yml`, `CHANGELOG.md`, `scripts/generate_changelog.py`, `tests/test_generate_changelog.py`

### Changed
- Rename CONTRIBUTIONS.md to CONTRIBUTING.md (`114e771`)
  - GitHub only surfaces CONTRIBUTING.md as the contributing guide. Update README and PR template links to match.
  - Files (1 added, 2 modified, 1 deleted): `.github/PULL_REQUEST_TEMPLATE.md`, `CONTRIBUTING.md`, `CONTRIBUTIONS.md`, `README.md`
- changed tools structure and made it dynamic (`8781b41`)
  - Files (12 added, 15 modified): `scripts/check_tool_discovery.py`, `src/tools/builtins/__init__.py`, `src/tools/builtins/clarify_tool.py`, `src/tools/builtins/env_config_tool.py`, `src/tools/builtins/exec_tools.py`, +22 more

### Fixed
- fix Windows COM/comtypes startup race between CallWatcher and audio_devices (`58285be`)
  - Files (2 added, 2 modified): `src/actions/call_assistant.py`, `src/core/com_guard.py`, `src/speech/audio_devices.py`, `tests/test_com_guard_concurrency.py`

### Removed
- remove leftover shim and duplicate env_config_tool (`279043d`)
  - Files (3 deleted): `src/tools/registry/dev_tools.py`, `src/tools/registry/env_config_tool.py`, `src/tools/registry/voice_tools.py`

### Docs
- Expand README.md architecture diagram and sync workspace updates (`6704285`)
  - Files (5 modified): `.github/workflows/changelog.yml`, `README.md`, `src/core/com_guard.py`, `src/tools/mcp/bridge/bridge_manager.py`, `tests/test_com_guard_concurrency.py`

---

## [2026-12-02]

### Added
- Add GitHub issue forms, PR template, CODEOWNERS, and CI workflow (`3b180ea`)
  - Files (6 added): `.github/CODEOWNERS`, `.github/ISSUE_TEMPLATE/bug_report.yml`, `.github/ISSUE_TEMPLATE/config.yml`, `.github/ISSUE_TEMPLATE/feature_request.yml`, `.github/PULL_REQUEST_TEMPLATE.md`, +1 more
- Add CodeQL analysis workflow configuration (`b3dd8c1`)
  - Files (1 added): `.github/workflows/codeql.yml`
- Create SECURITY.md for security policy (`bbad39a`)
  - Added a security policy document outlining supported versions and vulnerability reporting.
  - Files (1 added): `SECURITY.md`

### Changed
- Pin Python version and update pyproject.toml / uv.lock (`725dff1`)
  - Files (1 added, 2 modified): `.python-version`, `pyproject.toml`, `uv.lock`
- Consolidate launcher into src/.launcher and update dependencies (`7c88562`)
  - Files (11 added, 8 modified, 20 deleted): `README.md`, `pyproject.toml`, `requirements.txt`, `run_dts.py`, `src/.launcher/__init__.py`, +34 more
- Update dashboard, speech, bootstrap voice enrollment, and GitHub config (`23a4aee`)
  - Files (1 added, 47 modified): `.github/CODEOWNERS`, `.github/ISSUE_TEMPLATE/bug_report.yml`, `.github/ISSUE_TEMPLATE/config.yml`, `.github/ISSUE_TEMPLATE/feature_request.yml`, `.github/PULL_REQUEST_TEMPLATE.md`, +43 more
- Initial public release (`865325b`)
  - Files (623 added): `.dockerignore`, `.editorconfig`, `.env.example`, `.gitattributes`, `.gitignore`, +618 more

### Fixed
- Fix GitHub MathJax rendering and expand AYU_COGNITIVE_PAPER.md with 7-layer cascade from src/brain/cognitive/docs (`ed392b2`)
  - Files (1 modified): `docs/AYU_COGNITIVE_PAPER.md`

### Docs
- Scope AYU_COGNITIVE_PAPER.md to src/brain math and refine README.md (`9016748`)
  - Files (2 modified): `README.md`, `docs/AYU_COGNITIVE_PAPER.md`
- Polish README.md copy, subsystem roles, and issues invitation (`5d3ef2d`)
  - Files (1 modified): `README.md`
- Unify A.Y.U. narration in README.md and add NASA/Mapbox placeholders in .env.example (`703b3cc`)
  - Files (2 modified): `.env.example`, `README.md`
- Refine README.md with cognitive, dynamic learning, and codebase hygiene focus (`a5f60ca`)
  - Files (1 modified): `README.md`
- Update README.md with persona, architecture overview, and ayu CLI quick start (`d67499b`)
  - Files (1 added, 1 modified, 1 deleted): `README.md`, `src/speech/frontend_engine.py`, `src/speech/live_session_main.py`

---
