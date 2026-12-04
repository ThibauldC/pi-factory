# Spec Delta

## Purpose

Gives the owner a visual kanban for local mode: see every task by workflow state, create tasks, move them between states, and watch running work, served by the factory process on loopback.

## ADDED Requirements

### Requirement: Served by the factory process on loopback
In local mode the factory SHALL serve the board from its existing HTTP server, with no separate process. It SHALL listen only on a loopback address (default `127.0.0.1:8787`). Configuration validation SHALL reject a non-loopback listen address in local mode. The board SHALL use plain HTML, CSS and JavaScript with no build step and no runtime dependencies.

#### Scenario: Board available in local mode
- **WHEN** the factory runs with `factory.mode = "local"`
- **THEN** `GET /` on the configured loopback address returns the board page

#### Scenario: Non-loopback address rejected
- **WHEN** a local-mode config sets `dashboard_listen = "0.0.0.0:8787"`
- **THEN** config validation fails and names `factory.dashboard_listen`

#### Scenario: GitHub mode unchanged
- **WHEN** the factory runs in GitHub mode
- **THEN** the read-only dashboard is served as before and no board routes exist

### Requirement: One column per workflow state
The board SHALL show one column each for Ready for design, Designing, Design review, Ready for build, Building, Local review, Pushed, In review and Blocked, plus a Done/Canceled column with the 20 most recently closed tasks. Each card SHALL show the task reference, title and repository.

#### Scenario: Task appears in its state column
- **WHEN** task `demo#3` is in `factory:design-review`
- **THEN** its card is in the Design review column

### Requirement: Live status on cards
For tasks the factory is working on, the card SHALL show step, round, elapsed time and token totals. The board SHALL refresh its data at least every 2 seconds without a full page reload.

#### Scenario: Running build
- **WHEN** `demo#3` is in the checks step of build round 2
- **THEN** its card shows step checks, round 2, the elapsed time and the tokens used so far, and these update without a reload

### Requirement: Task detail
Opening a card SHALL show the description, the comment thread, the run outcome, the token totals, and the last 200 lines of agent activity and of check output. Check output SHALL remain visible after the task stops running.

#### Scenario: Failed checks after the run
- **WHEN** a build ended Blocked because checks failed
- **THEN** the task detail shows the tail of the failing check output

### Requirement: Create tasks
The board SHALL let the owner create a task by choosing a configured repository and entering a title and an optional description. The new task SHALL start in Ready for design.

#### Scenario: Unknown repository
- **WHEN** a create request names a repository key that is not configured
- **THEN** the response is 400 and no task is created

### Requirement: Task comments
The owner SHALL be able to post a comment inline on a task without changing its state or its original description. Comments from the owner and the factory SHALL appear oldest first with author and timestamp. Refreshing task details SHALL preserve an in-progress comment. The next phase SHALL read owner comments as context, never as commands.

#### Scenario: Answer a design question before approving
- **WHEN** the owner comments on a task in Design review and later moves it to Ready for build
- **THEN** the comment appears after the factory design and the build receives the owner's answer as context

### Requirement: Allowed card moves only
The board SHALL allow only these moves, both in the UI and on the server:
- Design review → Ready for build (approve design);
- Design review → Ready for design (redesign, optional note);
- Local review, Pushed or In review → Ready for build (request changes, feedback since the last build review or a note accompanying the move required);
- Local review, Pushed or In review → Done;
- Blocked → Ready for design or Ready for build (retry);
- any open state → Canceled.

The board SHALL NOT move a task into Designing or Building. Every move SHALL be a compare-and-set against the state the client saw. Notes SHALL be stored as task context and SHALL NOT be interpreted as commands.

#### Scenario: Approve a design by dragging
- **WHEN** the owner drags `demo#3` from Design review to Ready for build
- **THEN** the task's state becomes `factory:ready-for-build`

#### Scenario: Disallowed move
- **WHEN** a client asks to move a task from Ready for design to Building
- **THEN** the response is 400 and the state does not change

#### Scenario: Stale move
- **WHEN** a client asks to move `demo#3` from Design review, but the task is already in Ready for build
- **THEN** the response is 409, the state does not change, and the page re-fetches the board

#### Scenario: Request changes without a note
- **WHEN** the owner moves a task from In review to Ready for build without a note
- **THEN** the move is refused and the state does not change

#### Scenario: Cancel a running task
- **WHEN** the owner moves a task in Building to Canceled
- **THEN** the task is closed as not planned and the running phase is stopped

### Requirement: Board request protection
Requests that change state SHALL be accepted only as `POST` with a JSON body, a `Host` header that matches the bound loopback address, a matching `Origin` header when one is sent, and a valid per-process board token. Other requests that change state SHALL be refused without any change. Every string the board returns SHALL pass through secret redaction and SHALL be rendered as text, never as HTML.

#### Scenario: Cross-site request
- **WHEN** a page from another origin POSTs a move to the board
- **THEN** the response is 403 and the state does not change

#### Scenario: Missing token
- **WHEN** a POST arrives without the board token
- **THEN** the response is 403 and the state does not change

#### Scenario: Script in a task title
- **WHEN** a task title contains `<script>`
- **THEN** the board shows it as literal text and no script runs

### Requirement: Rex shortcut
For a task with a running pi phase, the card SHALL offer an action that focuses that task's Rex tab.

#### Scenario: Jump to the agent
- **WHEN** the owner uses the Rex action on a running task's card
- **THEN** the `<repo>#<n>` tab in the `local-factory` Rex session is focused

### Requirement: Board command
`pi-factory board` SHALL print the board URL and, by default, open it in the system browser when an opener is available. It SHALL NOT start a curses interface.

#### Scenario: Open the board
- **WHEN** the owner runs `pi-factory board --config local.toml`
- **THEN** the board URL is printed and, if possible, opened in a browser

#### Scenario: Start the factory in Rex
- **WHEN** the owner runs `scripts/start-local-factory`
- **THEN** the script waits for the dashboard and opens it in a separate Ladybird `Board` tab in the `local-factory` Rex session, without opening the system browser
