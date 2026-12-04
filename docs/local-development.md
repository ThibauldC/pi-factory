# Local factory

Local mode uses a SQLite task board and a local Git clone. By default it does not read GitHub
credentials, call GitHub, push branches, open PRs or merge; projects can opt in to
[publishing](#publishing). Its task database, run records, transcript files,
clone cache and worktrees must use roots separate from the VPS service.

## Configure

Create `~/.config/pi-factory/local.toml`, substituting your local clone path and project checks:

```toml
[factory]
mode = "local"
state_root = "~/.local/state/pi-factory"
worktree_root = "~/.local/share/pi-factory/worktrees"
repos_root = "~/.local/share/pi-factory/repos"
poll_interval_seconds = 2
max_concurrent = 1
pi_path = "~/.pi/agent/bin/pi"

[repos.app]
local_path = "~/src/app"      # existing local Git clone
base_branch = "main"
checks = ["pytest"]
# setup = "uv sync"
```

Local repo source paths are resolved from the config and must refer to existing Git clones.
The local worktree gets a separate branch and never modifies the source checkout.

## Start and operate

Install Rex and a version of Ladybird that supports `--headless=terminal`. The startup script
finds `ladybird` on `PATH` or `Ladybird.app` in `/Applications`.

```sh
./scripts/start-local-factory
```

The script checks prerequisites, starts the `Factory` tab in the `local-factory` Rex session,
then waits for the dashboard and opens it in a separate `Board` tab running Ladybird. It does
not open your default browser. Override the config path with
`PI_FACTORY_LOCAL_CONFIG=/path/to/local.toml`.

The board is served on `factory.dashboard_listen` (loopback only, default
`http://127.0.0.1:8787/`). To open it in your default browser on purpose, run
`uv run pi-factory board --config ~/.config/pi-factory/local.toml` while the factory is running.
Click a card to see its original description, the comment thread, agent activity and check
output. Write in **Comments** and press **Comment** to answer questions or add context. Comments
appear in order, marked **You** or **pi-factory**.

Post answers before dragging a design to **Ready for build**, or drag it to **Ready for design**
if you want a revised design. To request changes to a build, comment after the latest build review
and then drag the card to **Ready for build**. You can also comment before retrying a blocked task.
A comment alone doesn't move the card or interrupt a running phase; the next phase reads it.

## Rex task tabs

Each design or build phase runs the interactive pi in a non-focused `<repo>#<number>` Rex tab.
The factory drives it through a bridge extension on a private Unix socket and the tab closes when
pi exits. You can type into the tab; your input is handled by pi before the factory's turn
settles. There is no transcript: the pi session file is the record, and check/setup output goes
to `state_root/runs/<repo>-<number>/checks.log` (1 MiB, newest kept, redacted).

To stop the factory, press Ctrl-C in the `Factory` tab, or run this from another terminal:

```sh
rex send-key -s local-factory -w Factory ctrl+c
```

Active run records remain resumable. Once the worker stops, run `rex kill local-factory` to
close the remaining tabs before starting it again.

Local Canceled tasks, and Done tasks that were never published, retain their worktrees and
branches. After reviewing or copying the changes, remove the worktree and branch manually with Git.
A published task that becomes Done is cleaned up automatically (see Publishing). Remove archived run data and the
SQLite record only when you no longer need that history.

## Publishing

Set `publish = "local"` (default), `"push"` or `"pr"` and `publish_url` per repo (see
[configuration](configuration.md#local-publishing-local-mode-only)). Tasks, notes and review
stay in SQLite; nothing is created as a provider issue or work item. The board shows:

- **Local review**: checks passed and committed; the branch and worktree stay local.
- **Pushed**: the remote accepted the task branch (`push` projects); no PR exists.
- **In review**: the branch is pushed and the PR link is recorded (shown in the card details).

All three can be moved to **Ready for build** (a note or comment is required) or **Done**;
cancellation is unchanged. A failed push or PR step shows **Blocked**; the local commit and any
pushed branch stay. The factory never force-pushes, pushes to the base branch, or merges. Retry
by moving the card to **Ready for build**: the same branch is pushed again and an existing PR for
the branch and base is found rather than duplicated.

**Git setup.** Publishing uses your own non-interactive Git: an SSH key in an agent
(`SSH_AUTH_SOCK`) or a host-scoped credential helper. Prompts are disabled. No PR secret is put
in a Git argument, URL, environment or config. `pi-factory check` verifies each destination.

**Reserved namespace.** Task branches are `local-factory/<n>-<slug>`. Use one board per remote;
first publication is refused if the remote already has that ref from another source.

**Upgrading.** The first start after upgrading moves existing **In review** cards to **Local
review** without pushing. To publish one without rebuilding, set the project's policy, open the card and press
**Publish**: the factory pushes the existing commit (and opens the PR for `pr`) with no agent turn
and no re-run of checks. Moving it to **Ready for build** with a note runs a full build instead. A task already published cannot be retargeted to another URL or base; create
a new task. Setting a project back to `local` stops future publishing and leaves remote branches
and PRs alone. Runs that started before this feature resume local-only. Back up
`state_root/tasks.sqlite3` before upgrading: an older binary cannot display the new states.

**Done and cleanup.** For `pr` projects the factory checks each **In review** card's PR about
once a minute and moves the card to **Done** when the PR is merged (a closed, unmerged PR is left
for you to decide). When a published task is Done, by merge or by your drag, the factory removes
its local worktree and branch and deletes the remote `local-factory/*` branch. The remote branch
is only deleted if it still points at the commit the factory pushed; if someone added commits, it
is kept and the failure is logged. **Canceled** and never-published tasks keep their worktree and
branch.
