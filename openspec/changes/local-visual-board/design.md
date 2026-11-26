# Design: local visual board and interactive agent sessions

## Context

Local mode today (change `local-factory`) has three parts. A curses board (`board.py`) shows one line per task and uses single-key commands. Each pi phase runs headless as `pi --mode rpc` (`pi_rpc.PiSession`). Agent output is flattened into `runs/<key>/transcript.txt`, and a Rex tab follows that file with `tail -F` (`rex.py`). The factory already runs a loopback `http.server` (`dashboard.py`), but only in GitHub mode. `LocalTracker` already moves state with compare-and-set (`set_state` and `close_issue` fail when the state changed underneath).

The VM is small and shared, so the idle footprint matters. pi is the only heavy process.

## Goals / Non-Goals

**Goals**
- Give a web kanban for local mode, served from the factory process with no new process or dependency.
- Show each local pi phase as the real interactive pi TUI in a Rex tab while the factory keeps full control of the phase.
- Keep GitHub mode byte-for-byte unchanged in behaviour.

**Non-Goals**
- No board for GitHub mode. The read-only dashboard stays.
- No multi-user access, auth system or remote exposure of the board.
- No websockets, frontend build step, JS framework or a server in another language.
- No new memory controls. `factory.max_concurrent` already limits how many pi processes run at once.

## Decisions

### D1. Board lives in the existing HTTP server, in Python
In local mode the factory starts the same `ThreadingHTTPServer` it uses for the dashboard and serves the board routes on it. One server thread, static HTML/CSS/JS strings, JSON for a few dozen cards. Measured cost: the factory plus server is about 30 MB RSS. Each pi child is 40–190 MB.
- *Alternative:* a Go or Rust board (5–10 MB or 2–5 MB). Rejected: it would be a second process next to Python, so total memory goes up. It would also need a second language, a build step and IPC for state reads and compare-and-set moves.

### D2. Board data flow: poll JSON, mutate with POST
- `GET /` returns one HTML page with inline CSS and JS.
- `GET /api/board` returns all open tasks plus recently closed ones (last 20) as JSON. The page polls every 2 s.
- `GET /api/task/<repo>-<n>` returns the detail: description, comments (author, time and body), run record summary, tokens, and the last 200 lines of agent activity and of check output.
- `POST /api/tasks` creates a task. `POST /api/task/<repo>-<n>/comments` takes `{body}` and posts as the owner without moving the task. The inline comment form stays mounted while detail data is polled.
- `POST /api/task/<repo>-<n>/move` takes `{from, to, note?}`. The server checks `from` against the task's current state. A stale `from` or a lost compare-and-set returns 409, and the page re-fetches. A note passed with a move is saved in the same transaction as the state change.
- The board never moves a task into `Designing` or `Building`. Only the scheduler does that.

### D3. Allowed moves
| From | To | Effect |
|---|---|---|
| (new) | Ready for design | `create_issue` |
| Design review | Ready for build | approve design |
| Design review | Ready for design | redesign; an optional note is saved as a task note |
| Local review / Pushed / In review | Ready for build | request changes; a comment since the last build review or a note with the move is required |
| Local review / Pushed / In review | Done | `close_issue(completed)` |
| Blocked | Ready for design / Ready for build | retry |
| any open state | Canceled | `close_issue(not_planned)`; a running phase is stopped by the existing closed-issue path |

The JS allows dragging only along these edges. The server enforces the same table and rejects anything else with 400. Notes are context for pi, never commands. This rule already holds today.

### D4. Board protection
- Local mode binds only to a loopback address. Config validation rejects a non-loopback `dashboard_listen` in local mode.
- Mutating requests must be `POST` with `Content-Type: application/json`, a `Host` header that matches the bound loopback address, an `Origin` that matches it when present, and an `X-Board-Token` header. The token is a random per-process value embedded in the page. This blocks cross-site requests and DNS rebinding from browser tabs.
- All text is escaped or set with `textContent` on the client. Redaction (`secrets.redact`) applies to every string the API returns.

### D5. Interactive pi through a bridge extension
Each local phase runs pi in its interactive TUI, in a Rex tab named `<repo>#<n>` in the `local-factory` session. pi is started with `-e <package>/bridge/bridge.ts --factory-bridge <socket>` and the same session dir, session id, model, thinking and tools arguments that `build_command` produces today, minus `--mode rpc`.

The bridge is a small TypeScript extension. It uses only pi's extension API and Node's `net` module. On `session_start` it connects to the Unix socket and sends `hello {session_id, session_file, pid}`. Messages are JSON lines:

| Direction | Message | Bridge action / meaning |
|---|---|---|
| F→B | `prompt {id, text}` | `pi.sendUserMessage(text)` |
| F→B | `abort` | `ctx.abort()` |
| F→B | `shutdown` | `ctx.shutdown()` |
| B→F | `activity {text}` | short lines from tool calls and assistant messages, for the board's activity tail |
| B→F | `settled {id?, ok, stop_reason, error?, text, usage}` | sent on `agent_settled`; usage is summed from that run's assistant messages, per model |
| B→F | `bye` | sent on `session_shutdown` |

The factory side is `BridgeSession` in `pi_rpc.py`. It has the same `start / prompt_and_wait / cancel / request_shutdown / close / alive / pid` surface as `PiSession`. `phases/common.open_session` picks `BridgeSession` when `mode == "local"` and `PiSession` otherwise. Phase code does not change.

- *Alternative:* keep headless RPC and only render it nicer (the "viewer"). This is the fallback if the prototype gate (D9) fails.

### D6. Owner input while a phase runs
The owner can type in the pi tab.
- Text typed during a factory turn is queued by pi as steering or follow-up. The factory turn ends at `agent_settled`, after pi has handled it.
- A turn the owner starts between factory prompts ends with a `settled` that has no `id`. Its usage is added to the run record, but it is not taken as the phase's result.
- The factory waits for pi to be idle before it sends the next prompt.

### D7. Launch, environment and process control
- The factory writes a 0600 launch spec (`argv`, `cwd`, `env`) in the run dir. It then runs `rex window new -s <session> <repo>#<n> --shell=none --focus=false -- <python> -I -m pi_factory.launch <spec>`. The launcher reads the spec, deletes it, adds `TERM`/`COLORTERM` from its own pane, and calls `os.execve` on pi. So the environment pi sees is exactly `build_child_env(passthrough)`, without `CI=1` and `TERM=dumb`. Nothing from the Rex server's environment leaks in, and no values appear on a command line.
- The socket lives in a 0700 directory under the run dir. The factory accepts one connection whose `hello.session_id` matches, then stops listening.
- Timeout or cancel: `abort`, wait `abort_grace`; then `shutdown`, wait `term_grace`; then SIGTERM and SIGKILL to the `hello.pid` process group. The same graces as `PiSession` apply.
- No `hello` within 30 s, or the socket dropping mid-turn, is a phase failure with `failure="exited"`. The existing failure handling covers it.
- If the bridge loses its socket (for example, the factory restarted), it calls `ctx.shutdown()`. pi does not outlive the factory's control. Recovery then resumes the session the way it does today.
- The tab closes when pi exits, so no pi process remains between phases.

### D8. What replaces the transcript
`transcript.txt` and its `tail -F` tab go away. The pi session file is the full record. The board shows agent activity from the existing `agent_ring`, which is filled by bridge `activity` messages. Check output goes to the existing `check_ring` and is also written to a bounded, redacted `checks.log` per task (1 MiB, tail kept), so finished tasks still show it. The `Transcript` class is reused for that file under a new name.

### D9. Prototype gate before any factory code
The open risk is pi's extension API. The first task is a throwaway prototype in a scratch directory outside the repo: one bridge extension and a tiny socket server, with no factory changes. It must show all four of these:
1. A prompt sent from outside appears in the pi TUI and runs.
2. The server gets a `settled` with token usage.
3. `shutdown` exits pi on request.
4. Launching through the `env -i`-style launcher from a Rex pane works.

If any of them fails, D5–D7 are replaced by the viewer fallback: headless RPC stays, and the Rex tab renders the bridge-less activity stream. The design and specs are then revised before implementation continues.

### Prototype result (pi 1.6.0, Rex)
All four gate checks passed: a prompt sent over the socket appeared in the TUI and ran; `settled` carried text, stop reason and per-model usage; `abort` produced `settled` with `aborted`; `shutdown` produced `bye` and exited pi; closing the socket made pi shut itself down (a few seconds later, since interactive shutdown waits for idle); launch via an `execve` launcher with a scrubbed environment from `rex new --shell=none` rendered the TUI and loaded the extension. D5–D7 stand. The bridge sends prompts with `deliverAs: "followUp"` so a prompt sent while the owner's run is active queues behind it.

## Risks / Trade-offs

- [pi extension API changes] → The bridge depends only on documented API (`sendUserMessage`, `agent_settled`, `abort`, `shutdown`, `registerFlag`). `pi-factory check` loads the bridge against the installed pi in local preflight.
- [Owner types something destructive] → Accepted. It is the owner's own machine and session. The run record notes that owner turns happened.
- [Rex missing or down] → Rex becomes required in local mode. Preflight fails without it. If Rex dies mid-phase, pi dies with its pane. The socket drops and the phase fails normally.
- [Browser CSRF / DNS rebinding] → D4 (loopback only, Host and Origin checks, per-process token, JSON-only POST).
- [Interactive pi uses more memory than headless] → Measured to be in the same 40–190 MB range. `max_concurrent` bounds the total.

## Migration Plan

Local mode only. Remove `board.py` (curses) and the transcript tab code. `pi-factory board` prints the board URL and opens it with the system browser opener when one is available. `scripts/start-local-factory` waits for the dashboard and opens it in Ladybird's terminal mode in a separate Rex `Board` tab. Old `transcript.txt` files stay on disk and are not read. Rollback means reverting the change. The local comments table adds authorship. Older factory comments are identified by their existing recovery markers.

## Open Questions

- None blocking. The prototype result (D9) decides whether D5–D7 stand.
