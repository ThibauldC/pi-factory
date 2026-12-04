# Tasks

## 1. History
- [x] 1.1 Add `RunRecord.events`, `RunStore.add_event` (capped) and record `step` events in `set_step`. Test.
- [x] 1.2 Record `phase`, `repair`, `review`, `outcome` and `blocked` events. Test a build with a review that sends changes back.
- [x] 1.3 Return `events` from `GET /api/task/<key>`.

## 2. Board
- [x] 2.1 Full-page task detail and the colourful step timeline.
- [x] 2.2 Run `uv run pytest`, `uv run ruff check`, `uv run ruff format --check`.
