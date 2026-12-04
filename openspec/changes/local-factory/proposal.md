# Proposal: local factory board

## Why

The GitHub Issues factory works well headlessly on the VPS, but local development needs an independent task queue and visible task output. A local board should allow creating work and advancing the same design/build approval gates without sharing tasks or credentials with the VPS.

## What Changes

- Add an explicit `factory.mode = "local"` profile with isolated local Git repositories, worktrees and state; keep GitHub mode the default.
- Add a standard-library SQLite task tracker and curses board for creating tasks, following workflow, approving/retrying work and closing local tasks.
- In local mode, after checks and commit, stop at local review unless the project opts into publishing (`add-local-publishing`). By default never call GitHub or push. Preserve task branches/worktrees when tasks are closed.
- Mirror bounded, redacted user-visible agent and command output to per-task transcript files and optionally named Rex tabs.

## Capabilities

### New Capabilities
- `local-factory`: isolated local task source, board, workflow, local review handoff, transcripts and optional Rex integration.

### Modified Capabilities
- None; GitHub mode remains unchanged.

## Impact

Standard library only. Local task database and artifacts live under the configured local state root. The existing GitHub Issues deployment remains unchanged and uses its own roots and credentials.
