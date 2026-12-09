# Contributing to A.Y.U

Thank you for your interest in contributing to **A.Y.U**! Please read these guidelines carefully before submitting any changes.

> **Looking for ideas or PR targets?**
> - [**`F-INTRINSICS.md`**](F-INTRINSICS.md) — Upcoming human intrinsics, common-sense synthesis, intelligent harness features, and bounded spontaneous events (with PR specs & acceptance criteria).
> - [**`C-INTRINSICS.md`**](C-INTRINSICS.md) — Currently implemented human intrinsics and their exact modules.
> - *When your PR implements an item from `F-INTRINSICS.md`, manually move its entry into `C-INTRINSICS.md` in the same PR.*

## 1. License & Strict Contribution Terms
This repository is governed by a **strict proprietary source-available license** ([LICENSE.md](LICENSE.md)).
- You **may** fork this repository **solely** to prepare and submit Pull Requests (PRs) back to the official upstream repository.
- You **may not** republish, redistribute, mirror, or maintain a standalone modified version of this software.
- By submitting a Pull Request, you agree that your contribution is assigned to the Copyright Holder (`AyuGod`) under the terms of [LICENSE.md](LICENSE.md).

## 2. How to Contribute
1. **Fork & Branch**: Fork the official repository and create a focused feature/fix branch from `main` (e.g., `fix/speech-vad-threshold` or `feat/mcp-bridge-timeout`).
2. **Keep Changes Scoped**: Make small, well-tested changes that address a single issue or feature.
3. **Never Commit Secrets**:
   - Do **not** commit `.env`, API keys, tokens, credentials, `*.db` files, logs, or personal memory vault files.
   - Use `.env.example` when documenting new environment variables.

## 3. Code Quality & Verification
Before opening a Pull Request, run the project checks locally:

```powershell
# Lint & formatting (Ruff)
ruff check src scripts tests

# Type checking
pyright

# Unit & integration tests
pytest
```

### Style Guidelines
- **Python**: Python 3.10+ (target 3.12), 100-character max line length (configured in `pyproject.toml`).
- **TypeScript**: Keep `src/dashboard.ts` clean and compiled output up to date if applicable.
- **Docstrings & Comments**: Document public functions/classes concisely and explain *why* for non-obvious logic.

## 4. Pull Request Checklist
- [ ] Changes are strictly scoped to the PR's goal.
- [ ] `ruff check`, `pyright`, and `pytest` pass locally.
- [ ] No secrets, `.env` files, databases, or local logs are included in the diff.
- [ ] You have read and agree to [LICENSE.md](LICENSE.md).

