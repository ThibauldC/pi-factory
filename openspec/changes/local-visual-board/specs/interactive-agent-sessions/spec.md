# Spec Delta

## Purpose

Controls how local mode runs each pi phase as the interactive pi interface in a Rex tab, while the factory keeps control of prompts, turn completion, timeouts, failures, usage, cancellation, environment scrubbing and restart.

## ADDED Requirements

### Requirement: Interactive pi in a named Rex tab
In local mode, each design or build phase SHALL run as one interactive pi process in a non-focused Rex tab named `<repo>#<n>` in the `local-factory` session. The phase SHALL use the same session directory, session identifier, model, thinking level, tool set and trust rules as headless phases. The tab SHALL close when pi exits, so no pi process stays running between phases. GitHub mode SHALL keep headless `pi --mode rpc`.

#### Scenario: Build phase starts
- **WHEN** build round 1 of `demo#3` starts in local mode
- **THEN** a Rex tab `demo#3` shows the pi interface running that phase's session `demo-3-build-1`

#### Scenario: Idle factory
- **WHEN** no local task is in Designing or Building
- **THEN** no pi process started by the factory is running

### Requirement: Rex required in local mode
Local-mode preflight SHALL fail when the `rex` command is missing or the Rex server does not answer.

#### Scenario: Rex missing
- **WHEN** `pi-factory check` runs in local mode and `rex` is not on PATH
- **THEN** the check fails and names Rex as missing

### Requirement: Factory-controlled turns through a bridge
A factory-owned pi extension (the bridge) SHALL connect the interactive pi to the factory over a private Unix socket. The factory SHALL send each phase prompt through the bridge. It SHALL treat a turn as finished only when pi reports that the run has settled. It SHALL take the final assistant text, stop reason and per-model token usage from that report. The socket SHALL be in a directory only the factory user can access. The factory SHALL accept only the one connection whose session identifier matches the phase.

#### Scenario: Prompt and completion
- **WHEN** the factory sends the design prompt for `demo#3`
- **THEN** the prompt appears in the pi tab, and when pi settles the factory records the final text and token usage in the run record

#### Scenario: Foreign connection
- **WHEN** a connection to the socket presents a different session identifier
- **THEN** it is closed and the phase keeps waiting for the right one

### Requirement: Failure detection
The factory SHALL treat each of these as a failed turn and handle it like the matching headless failure: no bridge connection within 30 seconds of launch; the connection dropping or pi exiting mid-turn; an error stop reason; an aborted run.

#### Scenario: pi exits mid-turn
- **WHEN** the pi process in the tab exits while a factory turn is running
- **THEN** the turn fails with failure `exited` and the phase follows its existing failure path

#### Scenario: Bridge never connects
- **WHEN** pi starts but no bridge connection arrives within 30 seconds
- **THEN** the phase fails, the pi process group is terminated, and the tab closes

### Requirement: Timeouts, cancellation and shutdown
On turn timeout or cancellation, the factory SHALL first ask the bridge to abort, then ask it to shut pi down, then send SIGTERM and SIGKILL to pi's process group. Each step SHALL use the same grace periods as headless sessions. On factory shutdown, the factory SHALL ask each bridge to shut pi down and SHALL leave run records at their step, as headless sessions do. If the bridge loses its connection to the factory, it SHALL shut pi down.

#### Scenario: Turn timeout
- **WHEN** a build turn exceeds its timeout
- **THEN** the factory aborts the run, then asks pi to shut down, then signals the process group if pi is still alive

#### Scenario: Factory restarts mid-phase
- **WHEN** the factory process stops while a phase is running
- **THEN** pi in the tab shuts itself down, and on restart recovery resumes the phase from its session file

### Requirement: Owner input
The owner SHALL be able to type into the pi tab while a phase runs. Input during a factory turn SHALL be handled by pi before the turn settles. A run the owner starts between factory prompts SHALL count toward the run's token usage but SHALL NOT be taken as a phase result. The factory SHALL wait for pi to be idle before it sends its next prompt.

#### Scenario: Owner steers mid-turn
- **WHEN** the owner types a message while the factory's build turn is running
- **THEN** pi takes the message into the current run, and the factory turn finishes when pi settles

#### Scenario: Owner turn between prompts
- **WHEN** the owner starts a run after the factory turn has settled
- **THEN** its usage is added to the run record and the factory sends its next prompt only after that run settles

### Requirement: Scrubbed environment for interactive pi
Interactive pi SHALL receive exactly the allowlisted child environment used for headless pi, plus the terminal type of its Rex pane. It SHALL NOT receive `CI=1` or `TERM=dumb`. It SHALL NOT inherit the Rex server's environment. No secret or environment value SHALL appear on the Rex or pi command line. Any launch file holding the environment SHALL be readable only by the factory user and SHALL be deleted before pi starts.

#### Scenario: Secret in the factory environment
- **WHEN** the factory process has `PI_FACTORY_GITHUB_TOKEN` set
- **THEN** the interactive pi process environment does not contain it

#### Scenario: Launch file
- **WHEN** pi has started in the tab
- **THEN** the launch file no longer exists

### Requirement: Activity stream and check output
The bridge SHALL send short activity lines (assistant text and tool names and results) to the factory, which keeps the most recent lines for the board. Local mode SHALL NOT write `transcript.txt` or open a `tail -F` tab. Check and setup output SHALL be written to a per-task `checks.log`, capped at 1 MiB with the newest output kept, with secrets redacted and terminal control sequences removed.

#### Scenario: No transcript
- **WHEN** a local phase runs
- **THEN** no `transcript.txt` is written for the task

#### Scenario: Check log cap
- **WHEN** check output for a task exceeds 1 MiB
- **THEN** `checks.log` keeps only the newest 1 MiB of output
