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

Start the board in a named Rex session, then run the factory in another tab:

```sh
created=$(rex new local-factory --window Board -c "$PWD" --json --shell=none -- \
  uv run pi-factory board --config ~/.config/pi-factory/local.toml)
session=$(printf '%s' "$created" | jq -er '.session_id')
rex window new -s "$session" Factory -c "$PWD" --shell=none --keep-open --focus=false -- \
  uv run pi-factory run --config ~/.config/pi-factory/local.toml
```

The factory opens (or reuses) a non-focused `<repo>#<number>` tab when a task starts. It tails a
private transcript containing assistant output, tool names/results, stderr and setup/check
output—not prompts, raw RPC or hidden reasoning. Known secrets are redacted, terminal control
sequences removed, and each transcript is capped at 32 MiB with a truncation marker. Press `t`
on a selected board task to reopen its transcript tab. If Rex is unavailable, tasks continue and
the transcript remains at `state_root/runs/<repo>-<number>/transcript.txt`.

Stop the factory with Ctrl-C in its tab; active run records remain resumable. Quit the board
with `q`. Closing a task tab or the whole Rex session does not stop the factory or delete task
data. Local Done/Canceled tasks retain their worktrees and branches. After reviewing or copying
the changes, remove the worktree and branch manually with Git. Remove archived run data and the
SQLite record only when you no longer need that history.
