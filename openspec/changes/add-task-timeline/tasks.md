# Tasks

## 1. History
- [ ] 1.1 Add `RunRecord.events`, `RunStore.add_event` (capped) and record `step` events in `set_step`. Test.
- [ ] 1.2 Record `phase`, `repair`, `review`, `outcome` and `blocked` events. Test a build with a review that sends changes back.
- [ ] 1.3 Return `events` from `GET /api/task/<key>`.

## 2. Board
- [ ] 2.1 Full-page task detail and the colourful step timeline.
- [ ] 2.2 Run `uv run pytest`, `uv run ruff check`, `uv run ruff format --check`.
