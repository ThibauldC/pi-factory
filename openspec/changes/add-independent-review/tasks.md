# Tasks

## 1. Configuration

- [x] 1.1 Add `ReviewConfig` (`max_rounds`, `timeout_minutes`, `tools`, `model`, `thinking`) and `repos.<key>.review` to `config.py`; resolve `phase_settings(..., "review")`. Test defaults, overrides and a negative bound. Document in `docs/configuration.md`.

## 2. Review loop

- [x] 2.1 Add the `review` step and `reviews_used` to the run record; reset it when a build round starts.
- [x] 2.2 Let `open_session` open a role session (`…-review-<n>`) with the role's settings and tools.
- [x] 2.3 Add `GitOps.diff_from_base` (commits plus working tree, new files included).
- [x] 2.4 In `run_build`, after passing checks: run the reviewer, parse the last verdict line, send changes to the same implementer session via `prompts/review_fix.md`, rerun the checks, and block when the bound is reached. Block if the reviewer changes the tree. Record each review under `commands/` and the review count in the PR body.
- [x] 2.5 Tests: approve after changes in the same build session, budget exhausted, reviewer edits the tree, verdict parsing. Existing tests run with the reviewer off.

## 3. Docs

- [x] 3.1 README flow and architecture, `docs/operations.md`, `docs/configuration.md`. Run `uv run pytest`, `uv run ruff check` and `uv run ruff format --check`.
- [ ] 3.2 Add a test that resumes a build at the `review` step.
