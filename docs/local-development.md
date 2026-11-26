# Local factory

Local mode uses a SQLite task board and a local Git clone. It does not read GitHub credentials,
call GitHub, push branches, open PRs or merge. Its task database, run records, transcript files,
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
Drag cards to approve or request changes; click a card for notes, agent activity and check
output. Notes are context for pi, never commands.

## Rex task tabs

Each design or build phase runs the interactive pi in a non-focused `<repo>#<number>` Rex tab.
The factory drives it through a bridge extension on a private Unix socket and the tab closes when
pi exits. You can type into the tab; your input is handled by pi before the factory's turn
settles. There is no transcript: the pi session file is the record, and check/setup output goes
to `state_root/runs/<repo>-<number>/checks.log` (1 MiB, newest kept, redacted).

Stop the factory with Ctrl-C in its tab; active run records remain resumable. Closing a task tab or the whole Rex session does not stop the factory or delete task
data. Local Done/Canceled tasks retain their worktrees and branches. After reviewing or copying
the changes, remove the worktree and branch manually with Git. Remove archived run data and the
SQLite record only when you no longer need that history.
