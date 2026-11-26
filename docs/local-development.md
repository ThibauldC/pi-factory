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

Validate config and prerequisites, then start the local worker and board:

```sh
uv run pi-factory check --config ~/.config/pi-factory/local.toml
uv run pi-factory run --config ~/.config/pi-factory/local.toml
# in another terminal
uv run pi-factory board --config ~/.config/pi-factory/local.toml
```

The board keys: `n` creates a task (repo key, title, description); `a` approves a design;
`r` requests redesign; `b` approves a build; `f` records review feedback and queues another
build; `d` marks an in-review task done; `c` cancels. Active runs are stopped when a task
leaves its active state. The design and build gates remain explicit. After checks, the factory
commits locally and leaves the task in review; the branch and worktree remain for inspection.

## Rex

Rex must be installed and its server reachable; `pi-factory check` fails otherwise. Start the
factory in the `local-factory` Rex session and open the board:

```sh
./scripts/start-local-factory
```

Override the config path with `PI_FACTORY_LOCAL_CONFIG=/path/to/local.toml`.

The board is a web page served by the factory on `factory.dashboard_listen` (loopback only,
default `http://127.0.0.1:8787/`). `pi-factory board --config local.toml` prints the URL and
opens it. Drag cards along the allowed edges (approve/redesign a design, request changes or
finish a review, retry blocked work, cancel); click a card for notes, agent activity and check
output. Notes are context for pi, never commands.

Each design or build phase runs the interactive pi in a non-focused `<repo>#<number>` Rex tab.
The factory drives it through a bridge extension on a private Unix socket and the tab closes when
pi exits. You can type into the tab; your input is handled by pi before the factory's turn
settles. There is no transcript: the pi session file is the record, and check/setup output goes
to `state_root/runs/<repo>-<number>/checks.log` (1 MiB, newest kept, redacted).

Stop the factory with Ctrl-C in its tab; active run records remain resumable. Closing a task tab or the whole Rex session does not stop the factory or delete task
data. Local Done/Canceled tasks retain their worktrees and branches. After reviewing or copying
the changes, remove the worktree and branch manually with Git. Remove archived run data and the
SQLite record only when you no longer need that history.
