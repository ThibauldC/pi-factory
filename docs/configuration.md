# Configuration

The factory reads one TOML file (default `~/.config/pi-factory/factory.toml`, override with
`pi-factory run --config <path>`) and one secrets file (default
`~/.config/pi-factory/secrets.env`, mode 0600). Unknown keys, missing required keys, wrong
types and an empty repository list stop the factory at startup, and the error names the key
by its full dotted path (for example `repos.pi-relay.chekcs`).

Target repositories need no factory-specific files.

## factory.toml

Only `[github]` (with `owner`) and at least one `[repos.<key>]` are required. Everything
else shows its default below.

```toml
[github]
owner = "olivia"              # GitHub login of the person who gets assigned issues in
                              # design-review and blocked
# api_url = "https://api.github.com"
bot_name = "pi-factory-bot"   # commit author name for factory commits
bot_email = "123456+pi-factory-bot@users.noreply.github.com"

[factory]
poll_interval_seconds = 120   # GitHub poll interval
max_concurrent = 2            # global cap on running tasks (one per repo at most)
pi_path = "~/.pi/agent/bin/pi"
state_root = "~/factory/state"        # runs/ and archive/ live here
worktree_root = "~/factory/worktrees" # <repo key>/<issue number>
repos_root = "~/factory/repos"        # cached bare clones
retention_days = 7                    # archived runs older than this are deleted
dashboard_listen = "127.0.0.1:8787"   # must be a loopback address

[design]
timeout_minutes = 15
tools = ["read", "grep", "find", "ls"]  # add read-only extension tools (e.g. web search) here
# model = "..."                         # unset: pi's own default
# thinking = "medium"

[build]
timeout_minutes = 45          # per implementer or repair turn
command_timeout_minutes = 20  # per setup or check command
repair_rounds = 2
# model = "..."
# thinking = "high"

[review]                      # independent reviewer after the checks pass
max_rounds = 3                # review sessions per build round; 0 turns review off
timeout_minutes = 20          # per review turn
tools = ["read", "grep", "find", "ls"]  # read-only, like the design phase
# Per repository, [repos.<key>.review] also accepts max_rounds (overrides the value above) and
# advisory = true: MINOR findings still open after the last review go in the PR body instead of
# blocking (a last verdict of CHANGES still blocks).
# model = "..."               # a different model than the builder gives a more independent view

[repos.pi-relay]              # the key is yours: used in run directories, worktree paths
                              # and on the dashboard (letters, digits, _ . -)
repo = "acme/pi-relay"        # the GitHub repository, as owner/name; issues in it are the work
# url = "https://github.com/acme/pi-relay.git"   # clone URL; default derived from `repo`
base_branch = "main"          # must be the repository's default branch, or `Closes #N`
                              # will not close the issue when the PR merges
setup = "pnpm install --frozen-lockfile"
checks = ["pnpm typecheck", "pnpm lint", "pnpm test", "pnpm build"]  # run in order
env_passthrough = []          # extra environment variable names setup/check/pi may see

[repos.pi-relay.design]       # optional per-repo overrides
# model = "..."
[repos.pi-relay.build]
# thinking = "high"
[repos.pi-relay.review]
# model = "..."
```

An issue targets the repository it lives in, so there is no routing label. Two entries must
not name the same GitHub repository, and `repo` must look like `owner/name`.

Model resolution for each phase is: repository override, then the global phase setting,
then pi's own default (no `--model` flag is passed).

For a local SQLite task board and a local Git clone instead of GitHub, see the
[local factory guide](local-development.md). Local mode omits `[github]` and
`secrets.env` and requires `local_path` for each configured repo.

## secrets.env

Loaded by systemd as the unit's `EnvironmentFile=` and also read (and permission-checked) by
the factory. It must be mode 0600 or the factory refuses to start. The value never reaches
pi, check commands, prompts, logs, run records or the dashboard. There is one secret: the
factory needs no credentials for any other service.

```env
# Classic `repo` token of the GitHub machine account (tracker and code host)
PI_FACTORY_GITHUB_TOKEN=ghp_xxx
```

### Local publishing (local mode only)

Each `[repos.<key>]` in local mode may set a publishing policy. `publish_url` is the only
destination; the source checkout's `origin` is never used.

```
publish = "local"   # default: keep the commit in the worktree; needs no remote or credentials
publish = "push"    # push the task branch to publish_url; no PR API calls
publish = "pr"      # push, then open or update a PR against base_branch
publish_url = "https://dev.azure.com/org/Project/_git/repo"
```

`publish_url` is required for `push` and `pr` and rejected for `local`. It must be an HTTPS or
SSH Git remote without credentials. For `pr` it must be a GitHub.com
(`https://github.com/owner/name`, `git@github.com:owner/name.git`) or Azure DevOps Services
(`https://dev.azure.com/org/Project/_git/repo`, `git@ssh.dev.azure.com:v3/org/Project/repo`)
clone URL; the PR repository is derived from it. Azure DevOps Server, Azure Boards and GitHub
Enterprise PR APIs are not supported.

PR credentials go in the secrets file (and only `pr` projects read it):
`PI_FACTORY_GITHUB_TOKEN` (`repo` scope) or `PI_FACTORY_AZURE_DEVOPS_PAT` (scope *Code: Read &
write*; organizations that disable PATs can still use `push`). `pi-factory board` never loads it.
