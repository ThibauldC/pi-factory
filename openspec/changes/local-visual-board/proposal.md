# Proposal

## Why

Local mode is hard to use day to day. The curses board is one text line per task, driven by single-key commands. Agent output is a flattened transcript that a Rex tab follows with `tail -F`. The owner cannot see the workflow at a glance, cannot move work around naturally, and cannot watch or step into the agent the way they do when using pi themselves.

## What Changes

- Add a visual kanban board for local mode. It is a web page served by the factory process on loopback, with one column per workflow state. The owner can create tasks, drag cards between columns to approve, retry, request changes, finish or cancel, and see live state, step, round, elapsed time, tokens and recent activity for tasks the factory is working on.
- In local mode, run each pi phase as the real interactive pi interface in a named Rex tab for the task. A small factory-owned pi extension (the "bridge") connects pi to the factory over a private Unix socket. The factory keeps driving prompts, timeouts, failure detection, usage accounting, cancellation and shutdown through the bridge. The owner can watch the session live and type into it.
- **BREAKING (local mode only)**: Remove the curses board. `pi-factory board` now opens the web board.
- **BREAKING (local mode only)**: Remove the per-task `transcript.txt` and its `tail -F` Rex tab. The pi session file and the interactive tab replace it. Check-command output is shown on the board's task detail.
- **BREAKING (local mode only)**: Rex becomes required in local mode, and preflight fails without it.
- GitHub mode is unchanged. It keeps headless `pi --mode rpc` and the read-only dashboard.

## Capabilities

### New Capabilities
- `local-board`: the local-mode web kanban. It covers columns, allowed card moves, task creation, live task status, the Rex shortcut, and how the page is served and protected.
- `interactive-agent-sessions`: how local mode runs pi interactively in a Rex tab while keeping factory control of turns, timeouts, failures, usage, cancellation, environment scrubbing and restart.

### Modified Capabilities
- None. `openspec/specs/` holds no archived capabilities yet. The local-factory change that introduced the curses board and transcripts is unarchived and carries no spec deltas. This change supersedes its board and transcript items. GitHub-mode `agent-sessions` and `status-dashboard` behaviour does not change.

## Impact

- Code: `board.py` is rewritten as web board routes in the existing dashboard server. `rex.py` changes from transcript tabs to interactive pi tabs. `pi_rpc.py` gains a sibling bridge-backed session with the same turn interface. `phases/common.py` chooses the session type by mode. `preflight.py` gains a Rex check for local mode. `cli.py` changes the `board` command.
- New files: a pi extension (`bridge.ts`, shipped as package data and loaded with `-e`) and a small launcher that starts pi in the Rex pane with a scrubbed environment.
- Runtime dependencies: none added. The Python side uses the standard library only, the board uses plain HTML, CSS and JavaScript, and the extension uses only pi's extension API and Node built-ins.
- Memory: the factory and its HTTP server measured about 30 MB RSS. Each pi child is 40–190 MB whether it runs headless or interactive.
