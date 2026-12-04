# Local pi-factory in Rex

## Context

Run a factory on the local machine alongside the existing VPS deployment. Give each local task an inspectable tab under a Rex session named `local-factory`, and provide a terminal board for following and creating tasks.

Verified GitHub `main` at `c5e72fbb` (`refactor: remove linear integration`) directly from the remote. It uses GitHub Issues and `factory:*` labels as its task board, with headless Pi. This checkout's cached `origin/main` is stale (`d4d6e64`); base implementation on current remote `main`, not on the old Linear wiring. The VPS keeps its GitHub Issues workflow; the local board never shares its queue.

## Approach

Add an explicit `factory.mode = "local"` profile; the current GitHub mode remains the default. Local mode uses separate state, clone, and worktree roots, accepts a local Git clone path as a repository source, and does not load factory secrets or call the GitHub API. The existing scheduler runs both approval gates. After checks, commit to the local task branch and show its worktree path, branch and check results in `In Review`. No push, PR, or merge. Retain the local branch/worktree when you mark a task Done or Canceled; otherwise the existing cleanup would delete the only copy of the work. Document manual cleanup.

Use a small standard-library `curses` terminal board (`pi-factory board --config …`) in a Rex `Board` tab. Rex hosts the UI; no Rex plugin, browser, or extra server. A grouped list by workflow state is enough for v1; select a task for its design, review notes, check summary and live transcript. Support creating a task (repo, title, description), approving or requesting a redesign, retrying a build with feedback, and marking Done/Canceled. Both the board and `LocalTracker` use the same SQLite store with short transactions and state-checked updates so a stale UI or worker cannot overwrite a user's cancellation. Notes are context, not commands. Use a short local polling interval for updates and cancellation.

Keep Pi under factory RPC supervision. When a task first runs, open one read-only Rex transcript tab keyed by repo and task number; reuse it across phases, retries, and factory restarts if it still exists. Tabs should not steal focus; closing one must not affect the task, and the board can reopen it. Rex failures must not block tasks. Reuse `--shell=none`, explicit session IDs, and argv launches; validate IDs/paths and do not pass secrets, issue text or prompts to Rex.

### What the transcript shows

- Stream assistant replies, tool names and user-visible results Pi emits, Pi stderr, phase/repair boundaries, and stdout/stderr from factory-run setup and checks. Do not add the existing dashboard's 160-character tool summary or 500-character line/200-line limits to this stream. Some tools (or programs buffering their own output) may truncate or delay output before the factory receives it.
- Do not dump hidden reasoning, whole prompts, raw RPC traffic, or credentials. Redact known secrets before persistence or display and strip terminal control sequences. Keep the existing bounded dashboard buffers unchanged.
- Write the transcript to a private per-task file via `RunStore` and follow it in Rex. Use a fixed per-task size cap (32 MiB for v1) with an explicit truncation marker, and archive it with the run. The board can reopen retained output independently of Rex scrollback. Do not block Pi or checks on a viewer or a transcript write error.

## Files to modify

- `src/pi_factory/{config,cli,service,preflight}.py`: profile selection, local defaults and preflight, a `board` command, and local-only Rex wiring. Guard the local state root against starting two schedulers and avoid the GitHub dashboard port in local mode.
- `src/pi_factory/tracker/local.py` (new), `src/pi_factory/board.py` (new): SQLite-backed `Tracker`, board queries and state-checked operator actions. Map local status to the existing `Issue` fields. Assignments are unnecessary on the local board.
- `src/pi_factory/{worker,scheduler,gitops}.py`, `src/pi_factory/phases/{build,common}.py`, and `src/pi_factory/runs.py`: skip GitHub access for local runs; hand off after commit using a resumable `local_review` step and reuse the existing review transition/note handling. Use prior successful build review metadata rather than PR presence for local continuations, and archive terminal local tasks without deleting their work. Namespace local task branches separately to avoid reusing a VPS branch. Skip the authenticated Git helper for local reads. Keep concrete tracker adapters out of phases.
- `src/pi_factory/rex.py` (new), `src/pi_factory/{pi_rpc,commands}.py`, `src/pi_factory/phases/common.py`: launch/follow transcripts and tee user-visible events before summary/capture limits. Attach the writer when the scheduler starts a task, so replay and recovery use the same transcript.
- `README.md`, `docs/configuration.md`, `docs/operations.md`, OpenSpec requirements for the local capability, and `tests/`.

## Reuse

- `Issue` and `Tracker` (`src/pi_factory/tracker/base.py`), `post_comment_once`, `swap_state`, `open_session`, and `run_logged_command` (`src/pi_factory/phases/common.py`), plus scheduler dispatch/cancellation and `recovery.assess`.
- `GitOps` (`src/pi_factory/gitops.py`) for bare caches, worktrees, and commits, and `RunStore` (`src/pi_factory/runs.py`) for artifacts and retention.
- `PiSession._handle` and `_read_stderr` already collect assistant/tool events and stderr. `run_command` reads checks/setup output before applying its capture limit. Add an optional transcript path at these points rather than polling `RingBuffer.snapshot()` and losing earlier output.
- Rex `new --window … --json` and `window new --shell=none --focus=false --keep-open --json`; look up existing IDs before creating tabs, including after an ambiguous timeout.

## Steps

- [x] Base implementation on current GitHub `main`; document the local profile and workflow contract in OpenSpec.
- [x] Add the isolated local profile, SQLite tracker, and resumable post-commit review without GitHub writes. Preserve local work after completion/cancellation.
- [x] Add the terminal board and validate the operator transitions with a fake factory lifecycle.
- [x] Add the per-task transcript and Rex tab lifecycle, and document how to start, inspect, and clean up the local factory.
- [x] Run local and GitHub regression checks.

## Verification

- Use temporary roots, fake Pi and fake Rex, and a test Git repository. Exercise task creation, both review gates, retry with feedback, check failure, active cancellation, and restart during local handoff. Assert no GitHub calls or Git pushes in local mode, and confirm the finished commit survives marking Done.
- Test output beyond the current dashboard truncation limits, distinct task transcripts, redaction/control-character handling, visible size cap, and retained output. Test closing/reopening a tab, Rex unavailability, and duplicate-tab prevention after a restart.
- Manually confirm the board and per-task tabs in a scratch Rex session. Do not inspect or change production state. Run existing GitHub-mode tests and `uv run pytest`, `uv run ruff check`, and `uv run ruff format --check` after implementation.
