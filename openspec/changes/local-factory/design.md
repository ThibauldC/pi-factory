# Design: local factory board

## Decisions

- Explicit `factory.mode = "local"`; GitHub remains the default. Local mode uses local clone paths and separate state/worktree roots, skips secrets, GitHub adapters and GitHub preflight.
- SQLite is the local task source. A curses board and worker tracker share it, using short transactions and conditional state updates. Task notes are context, never control commands.
- Reuse the existing workflow states and scheduler. Local build commits then enters `Local review` by default (see `add-local-publishing` for per-project `push` and `pr` policies); it never merges. Done/Canceled archive run metadata but retain the worktree and branch.
- Pi remains an RPC child. Transcript events stream to a per-task capped file; Rex follows the file in a non-focused task tab. Rex is optional and must not affect worker progress.
- Bound transcripts to 32 MiB per task, sanitize terminal controls and redact secrets. Do not include prompts, raw RPC or hidden reasoning.

## Risks

The current scheduler's closed-issue cleanup deletes worktrees, so local completion must use a separate archive/cleanup path. A task database update racing a worker requires compare-and-set state transitions. Rex sessions may disappear; the board must reopen a transcript tab. Git and task artifacts contain potentially sensitive source code and need private local permissions.

## Verification

Exercise SQLite transitions, approvals/retries/cancellation and restart recovery using temporary roots and a local test repository. Assert zero GitHub calls and pushes. Test transcript size, redaction, Rex unavailable/reopen paths, and all GitHub-mode regression tests.
