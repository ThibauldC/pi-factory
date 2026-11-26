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

Local Done/Canceled tasks retain their worktrees and branches. After reviewing or copying the
changes, remove the worktree and branch manually with Git. Remove archived run data and the
SQLite record only when you no longer need that history.
