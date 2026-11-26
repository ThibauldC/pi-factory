# Design

- **Storage**: `RunRecord.events`, a list of `{ts, kind, ...}` dicts, capped at the last 500. It lives in `run.json`, so it survives restarts and needs no new store. Kinds: `phase` (phase, round), `step` (step), `repair` (number), `review` (number, verdict `approve|changes`), `outcome` (outcome), `blocked` (reason).
- **Recording**: `RunStore.set_step` appends a `step` event; the other kinds are appended at the place they happen in `begin_phase`, `run_build` and `block_issue`.
- **Rendering**: client-side from the events; no server-side layout. "Sent back to build" is a `review` event with `changes` followed by a `pi_turn` step. Colours are per kind, with text labels as well so colour is not the only signal.
- **Full page**: the existing detail element becomes a fixed full-viewport overlay; the rest of the detail content is unchanged.
