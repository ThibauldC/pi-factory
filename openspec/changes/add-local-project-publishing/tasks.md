# Tasks

## 1. Per-project settings and Git transport

- [ ] 1.1 Parse and validate `publish` and `publish_url` in `config.py`; derive the PR repository from the validated URL. Add config tests for the default, mixed policies, canonical GitHub and Azure HTTPS/SSH URLs, and rejected credentials, schemes, hosts, and missing destinations. Document the fields in `docs/configuration.md`.
- [ ] 1.2 In `gitops.py`, fetch the publication base separately from the local cache origin and push only the named task ref to the explicit destination. Test with a temporary Git remote: leave the source checkout and base ref untouched, reject unsafe refs and collisions, preserve existing task commits, and keep new publishing credentials out of Git child arguments and environments. Document non-interactive Git setup and the reserved branch namespace in `docs/local-development.md`.

## 2. Code hosts and startup

- [ ] 2.1 Wire local PR projects to the existing GitHub adapter and add an Azure Repos adapter behind `CodeHost`. Test against fake HTTP endpoints: repository access, source and target matching, create versus update, safe retry after an accepted create, usable browser URLs, and cross-origin redirect rejection. Verify the GitHub Issues flow keeps its existing PR semantics.
- [ ] 2.2 Update `service.py`, `cli.py`, and preflight to load only the needed PR credentials and check the configured destinations with provider-specific errors. Test a mixed board, missing PR credentials, and a board opener that contacts no provider and loads no secret file. Document local secrets and Azure PAT scope and policy limits alongside the Git setup.

## 3. Build handoff and board

- [ ] 3.1 Add the local-only review and pushed states to the SQLite tracker and board. Add an idempotent upgrade for legacy open review cards, retain request-changes, Done, and Canceled actions, and render the recorded PR link in card details. Test migration without a push, card moves and notes, link validation/escaping, and unchanged GitHub label requirements. Document the three states and backup steps in `docs/local-development.md`.
- [ ] 3.2 Route local builds by policy through the existing commit, push, and PR steps. Record the target and PR result before advancing the board, preserve local notes for follow-up builds, and omit issue-closing keywords from local PR bodies. Test no API calls for `local` or `push`, a successful handoff and continuation for both PR providers, and failures that leave the commit intact and the card Blocked.
- [ ] 3.3 Reuse the recorded destination for recovery; reject unsafe retargeting and resume pre-feature runs as local-only. Test interruptions after push and PR acceptance and verify that retry neither force-pushes nor duplicates a PR. Document how to requeue an existing card to publish and what happens when opting out.
- [ ] 3.4 Reconcile the project context and the unsynced `local-factory` and `local-visual-board` artifacts with the new handoff so older planning text no longer specifies an unconditional local-only build. Verify the updated requirements preserve the board's existing approval and cancellation rules.

## 4. Integration checks

- [ ] 4.1 Exercise all three policies on one SQLite board using temporary repositories and fake providers. Verify branch contents, the PR URL, the pushed-only state, and that no local task creates or closes an issue or work item on the provider. Run `uv run pytest`, `uv run ruff check`, and `uv run ruff format --check`.
