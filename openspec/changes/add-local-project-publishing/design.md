# Design

## Context

`service.py` currently couples the SQLite tracker to a no-op code host, and `build.py` skips push and PR in local mode. The local cache's `origin` points at `local_path`, not the source checkout's upstream. The build already records separate `commit`, `push`, and `pr` steps; the new policies can use those checkpoints. See [proposal.md](proposal.md) for scope and [the delta](specs/local-publishing/spec.md) for the state contract.

## Goals / Non-Goals

- Keep local boards and the GitHub Issues service independent. Select a publisher per project without selecting a new tracker or process mode.
- Reuse the existing build checkpoints and `CodeHost` protocol. Keep provider-specific code out of the phases.
- Do not add credential provisioning, automatic token refresh, remote review ingestion, or remote cleanup.

## Decisions

### Separate the local source from the publishing destination

Add the following fields to local-mode repositories; keep `local_path`, `base_branch`, and `checks`:

```toml
[repos.widget]
local_path = "~/src/widget"
base_branch = "main"
checks = ["uv run pytest"]
publish = "pr" # local (default), push, or pr
publish_url = "https://dev.azure.com/example/Engineering/_git/widget"
```

Require `publish_url` for `push` and `pr`; reject it for `local`. Never infer a destination from the checkout's current `origin`. Accept non-interactive HTTPS or SSH Git remotes. For `pr`, recognize canonical GitHub.com and Azure DevOps Services clone URL forms and derive the API repository identity from the same URL. Reject credential-bearing URLs, unsupported protocols, and unsupported PR hosts. Leave GitHub-mode config unchanged.

Keep the existing cache and worktree layout. The factory fetches the configured remote base into a separate namespace for publishing-enabled projects and uses it to start new task branches and check whether commits are ahead. It does not edit the source checkout or repoint the existing cache's `origin`. Preserve existing task commits and worktrees; never rebase or reset a branch with task commits. Push only the validated task ref to the explicit destination, without relying on tracking config or default push rules. Refuse first publication if a remote task ref is already occupied and cannot be matched to a recorded attempt by this task.

### Select a code host only for PR projects

Resolve a `CodeHost` per project during service wiring. Reuse the GitHub adapter and implement Azure Repos against the [Azure DevOps Services Git REST API](https://learn.microsoft.com/en-us/rest/api/azure/devops/git/pull-requests/create?view=azure-devops-rest-7.1). Match an active PR in the configured repo by both source and target refs. Create one if absent; on retry, find it before creating again. Keep provider-aware access errors and return a browser URL, not an API endpoint. Reuse the existing PR body sections but omit `Closes #N` for SQLite tasks. Push-only and local-only projects do not need a code-host adapter.

### Keep Git and PR credentials separate

Run local publishing Git commands with operator-configured non-interactive SSH or an approved host-scoped Git credential helper. Use Git's normal credential exchange; do not place secret values in child environments, arguments, URLs, or Git config. Use the owner-only secrets file for PR API credentials (`PI_FACTORY_GITHUB_TOKEN` or `PI_FACTORY_AZURE_DEVOPS_PAT`), in the factory process only. Keep authentication on its intended origin; reject cross-origin PR API redirects and avoid sending secrets through diagnostics. Use a local secrets file via the existing `--secrets` / `PI_FACTORY_SECRETS_FILE` path when publishing PRs. Neither the local-only configuration nor the `board` command needs this file. Startup preflight checks the configured Git destinations and, for PR projects only, required credentials and repository API access. Push or PR write permissions can still fail at runtime.

### Record the handoff before moving the card

Select the policy at build start. Save the non-secret publishing target and policy for recovery, and record the task commit/ref before the first push. Reuse the existing checkpoints: after a successful push, `push` finishes as **Pushed**; `pr` looks up or creates the PR and saves its number and URL before **In review**. Retries reuse the task branch. Resume only against the recorded destination and base or block with a clear error. If the configuration changes after an attempted publication, require a new task to target another repository or base. Reuse the local notes and request-changes behavior for all three handoffs, without claiming a PR exists for local-only or push-only work. Expose the PR as a link in the card detail, with validated URL and text escaping.

## Risks / Trade-offs

- Push and PR creation cannot share a transaction. If creation fails after a push, keep the remote branch and the local worktree. Report the failed step, then find any existing PR when retrying.
- Independent boards can choose the same branch name in a shared repo. Refuse unexpected existing refs on first publication; reserve the factory branch namespace for one board per remote in this version.
- Azure organizations can disable PATs. Projects in those organizations can still use `push` with approved Git credentials; Entra acquisition and refresh for the PR API are outside this version.

## Migration Plan

1. On local-board startup, migrate pre-feature open **In review** cards to **Local review** once. Leave closed tasks, run history, and worktree paths intact. Old in-flight builds without a recorded publishing policy resume as local-only.
2. Opt in one repository at a time. Validate its remote and credentials with `pi-factory check`. An existing card does not publish unless the owner explicitly requeues it.
3. Switch a project back to `local` to stop future publishing; this leaves remote branches and PRs intact. Back up the local SQLite database before upgrading if binary rollback is needed: the older board cannot display the new states.
4. Update the project context and reconcile the unsynced local-board requirements when applying this change so the previous local-only handoff does not remain the stated rule.
