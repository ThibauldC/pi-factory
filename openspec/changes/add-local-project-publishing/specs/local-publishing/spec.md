# Spec Delta

## Purpose

Let projects on the SQLite board choose whether successful builds stay local, publish a branch, or open a pull request. Each handoff state tells the owner what the factory produced.

## ADDED Requirements

### Requirement: Per-project publishing policy
Local-board projects SHALL support `local`, `push`, and `pr` publishing policies. `local` SHALL be the default and require no publishing credentials. `push` and `pr` SHALL require an explicit Git remote; `pr` SHALL require a supported provider (GitHub.com or Azure DevOps Services Azure Repos). All tasks and review notes SHALL remain in SQLite. The GitHub Issues workflow SHALL retain its existing behavior.

#### Scenario: Mixed projects on one board
- **WHEN** a local board has a local-only project, a push-only project, and a PR project
- **THEN** each project uses its configured policy, and all three use the same local board without creating remote issues or work items

#### Scenario: No opt-in
- **WHEN** a project omits its publishing policy
- **THEN** it runs without a publishing remote, publishing credentials, or remote requests

#### Scenario: Invalid PR configuration
- **WHEN** a project selects `pr` without a remote or supplies a remote for an unsupported PR provider
- **THEN** configuration validation identifies the project and rejects the configuration before dispatch

### Requirement: Local review and push-only handoffs
After checks pass and the task has a local commit, the factory SHALL move a `local` task to **Local review** and show its branch and worktree. For `push`, it SHALL move the task to **Pushed** only after the configured remote accepts the task branch, show the branch and destination, and make no PR API calls.

#### Scenario: Push only to Azure Repos or GitHub
- **WHEN** a `push` build passes and pushes to its configured remote
- **THEN** the card shows **Pushed**, the commit exists on the remote task branch, and the factory has neither queried nor opened a PR

#### Scenario: Local-only build
- **WHEN** a `local` build passes and commits its changes
- **THEN** the card shows **Local review** and points to the retained local worktree, without publishing the branch

### Requirement: Pull request handoff
For `pr`, the factory SHALL push the task branch, then open or update its PR against the configured base branch on the same remote repository. The card SHALL enter **In review** only after the push and PR operation succeed and a usable PR URL is recorded. The board SHALL show that URL. A PR for a local task SHALL NOT contain an issue-closing keyword derived from its SQLite task number.

#### Scenario: Open a PR on either supported provider
- **WHEN** a `pr` build passes for a GitHub.com or Azure Repos project without an open PR for the task
- **THEN** the remote contains the commit on the task branch, the PR targets the configured base branch, and the **In review** card links to that PR

#### Scenario: Continue a reviewed task
- **WHEN** the owner requests changes from **In review** and the next build passes
- **THEN** the factory pushes to the same task branch and updates the existing open PR for that branch and base

### Requirement: Safe publishing and recovery
The factory SHALL publish only the task ref to the configured destination after checks pass. It SHALL NOT push to the base branch, force-push, merge, or deploy. Interrupted publishing SHALL be safe to replay against the same destination without creating a duplicate PR. The factory SHALL NOT silently retarget a task with a pending or prior publication to a different repository or base branch.

#### Scenario: Push succeeds but PR creation fails
- **WHEN** the push succeeds and the PR operation fails
- **THEN** the card shows **Blocked** with a redacted publishing error, the commit and pushed branch remain intact, and the card does not enter **In review**

#### Scenario: Rejected push
- **WHEN** a remote rejects the task branch push
- **THEN** the card shows **Blocked**, the local commit remains, and the factory does not attempt PR creation or a force-push

#### Scenario: Interruption after PR creation
- **WHEN** a run resumes after the provider accepted the PR but before the factory recorded the result
- **THEN** the factory finds the existing PR for the task branch and base rather than creating another

### Requirement: Publishing credential isolation
The factory SHALL keep publishing secrets out of subprocess arguments and environments, worktrees, Git configuration, agent inputs, and user-visible records. PR authentication SHALL be scoped to the configured provider and SHALL NOT follow redirects to another origin. `push` and `pr` SHALL support non-interactive Git authentication.

#### Scenario: Open the local board without publishing credentials
- **WHEN** the board command opens an existing local board with publishing projects configured
- **THEN** the command does not load publishing credentials or contact a publishing provider

### Requirement: Local board handoff and upgrade
The local board SHALL allow the owner to move **Local review**, **Pushed**, and **In review** to **Ready for build** with a note or to **Done**. Existing cancellation rules SHALL still apply. On upgrade the factory SHALL move pre-feature local **In review** cards to **Local review** without publishing or rebuilding them. The factory SHALL NOT close or merge tasks on the owner's behalf.

#### Scenario: Upgrade a board with a local build waiting for review
- **WHEN** a local board with an existing **In review** task upgrades and its project opts into `pr`
- **THEN** the card shows **Local review**, its worktree and commit remain, and the factory makes no push or PR for that task without an explicit new build request

#### Scenario: Mark a push-only task done
- **WHEN** the owner marks a **Pushed** task **Done**
- **THEN** the local card closes while its worktree, branch, and pushed ref stay intact
