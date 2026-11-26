# Tasks

## 1. Prototype gate (throwaway, outside the repo)

- [x] 1.1 In a scratch directory, write a minimal `bridge.ts` extension and a tiny Python socket server (no factory changes). Show that a prompt sent from the server appears in the interactive pi TUI and runs.
- [x] 1.2 Show that the server receives a `settled` message on `agent_settled` with final text, stop reason and per-model token usage.
- [x] 1.3 Show that `abort` and `shutdown` from the server stop the run and exit pi, and that the bridge shuts pi down when the socket closes.
- [x] 1.4 Show that launching through an exec launcher with a scrubbed environment from a `rex window new --shell=none` pane works (TUI renders, extension loads).
- [x] 1.5 Record the result in `design.md`. If any of 1.1–1.4 fails, switch D5–D7 to the viewer fallback and revise the specs and these tasks before continuing.

## 2. Interactive sessions

- [x] 2.1 Add `src/pi_factory/bridge/bridge.ts` as package data, using the protocol in design D5. Add a fake bridge client in `tests/` that plays the scripted behaviours of `fake_pi.py` (success, error stop reason, hang, exit mid-turn, usage, owner turn).
- [x] 2.2 Add `pi_factory/launch.py`: read the 0600 spec, delete it, add the pane's `TERM`/`COLORTERM`, and `execve` pi. Test that the spec is deleted and that the environment equals `build_child_env` without `CI`/`TERM=dumb`.
- [x] 2.3 Add `BridgeSession` to `pi_rpc.py` with the `PiSession` surface: socket in a 0700 directory, a single matching `hello`, 30 s connect timeout, turn = `prompt` → `settled`, failure mapping, abort → shutdown → SIGTERM/SIGKILL escalation, owner-turn usage. Test it with the fake bridge.
- [x] 2.4 Change `rex.py` to open an interactive pi tab through the launcher, and make Rex failures at launch fail the phase. `open_session` in `phases/common.py` picks `BridgeSession` in local mode.
- [x] 2.5 Replace transcript writing with a bounded `checks.log` (1 MiB, redacted, control sequences removed). Remove `transcript.txt` writes and the `tail -F` tab.
- [x] 2.6 Local preflight: require `rex` and a reachable Rex server.

## 3. Web board

- [x] 3.1 Config: in local mode, start the HTTP server and reject non-loopback `dashboard_listen`.
- [x] 3.2 Board API in the existing server: `GET /api/board`, `GET /api/task/<key>`, `POST /api/tasks`, `POST /api/task/<key>/move`, plus the move table from D3 enforced server-side with compare-and-set (400 for a disallowed move, 409 for a stale one). Test every allowed and disallowed move and the stale case.
- [x] 3.3 Request protection from D4: Host/Origin checks, per-process token, JSON-only POST, redaction. Test cross-origin, missing token and an HTML-in-title case.
- [x] 3.4 Board page: inline HTML/CSS/JS, columns, drag along allowed edges only, create form, card status, detail panel, 2 s polling, Rex focus action.
- [x] 3.5 Replace curses `board.py`: `pi-factory board` prints and opens the URL. Update `scripts/start-local-factory` to drop the Board tab.

## 4. Docs and verification

- [x] 4.1 Update `docs/local-development.md` (board URL, interactive tabs, Rex required, no transcript) and mark the superseded items in `openspec/changes/local-factory/tasks.md`.
- [x] 4.2 Run the GitHub-mode regression tests unchanged. Run `uv run pytest`, `uv run ruff check` and `uv run ruff format --check`.
- [x] 4.3 Add an opt-in smoke test (`PI_FACTORY_SMOKE=1`) that runs one design turn through the real pi with the bridge, in a scratch directory.
