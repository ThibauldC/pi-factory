# Proposal

## Why

The board shows only a task's current state. The owner cannot see how a task got there: how many design and build rounds ran, whether the independent review sent the work back to build, or where it blocked. The side panel is also too narrow to show a journey.

## What Changes

- Record a bounded, ordered history of events in the run record: phase starts, steps, repair rounds, review verdicts, outcomes and blocks.
- Return that history from `GET /api/task/<key>`.
- Open a task from the board as a full-page view instead of a side panel. The view shows the history as a colourful timeline: one colour per kind of step (design, build, checks, review, repair, commit, push, PR, blocked), with an explicit marker when a review sent the work back to build.

## Capabilities

### Modified Capabilities
- `local-board`: the task detail opens full page and shows the run's step timeline.

## Impact

- Code: `runs.py` (history field and `add_event`), `phases/common.py` and `phases/build.py` (record events), `board.py` (API and page).
- Existing run records without a history show an empty timeline. No new dependencies.
