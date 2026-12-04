# Proposal

## Why

The SQLite board currently says **In review** when the work exists only in a local worktree. Some projects need a pull request on GitHub or Azure Repos; others only need a pushed branch.

## What Changes

- Let each local-board project choose `local` (default), `push`, or `pr`. Publishing requires an explicit Git remote and does not change where tasks live.
- Support PR creation and updates on GitHub.com and Azure Repos in Azure DevOps Services (`dev.azure.com`). Push-only projects use Git and do not call a PR API.
- **BREAKING (local board status):** Show **Local review** for work that stays in the worktree and **Pushed** for work published without a PR. Reserve **In review** for work with a pushed branch and a recorded PR link. Relabel existing local review cards without publishing them.
- On a publishing failure, show **Blocked** and keep the local commit. Do not force-push, push to the base branch, or merge.

## Capabilities

### New Capabilities

- `local-publishing`: Per-project Git publishing, PR handoff, and resulting states on the SQLite board.

### Modified Capabilities

None in the main spec tree. This capability supersedes the local review handoff described in the in-flight `local-factory` and `local-visual-board` changes. The GitHub Issues workflow stays unchanged.

## Impact

Changes touch local configuration, service wiring and preflight, Git operations, code-host adapters, build recovery, the SQLite tracker, and the board. No new Python runtime dependencies. Azure Boards, self-hosted Azure DevOps Server, and GitHub Enterprise PR APIs are out of scope.
