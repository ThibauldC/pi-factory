# Design

- **Storage**: `RunRecord.events`, a list of `{ts, kind, ...}` dicts, capped at the last 500. It lives in `run.json`, so it survives restarts and needs no new store. Kinds: `phase` (phase, round), `step` (step), `repair` (number), `review` (number, verdict `approve|changes`), `outcome` (outcome), `blocked` (reason).
- **Recording**: `RunStore.set_step` appends a `step` event; the other kinds are appended at the place they happen in `begin_phase`, `run_build` and `block_issue`.
- **Rendering**: client-side SVG flow diagram like the reference Data Factory "Flow" tab: one coloured box per step left to right (wrapping into rows), an amber labelled arc where the task is sent back to build, red outline for failures, dashed boxes for steps still to come while running.
- **Full page**: the existing detail element becomes a fixed full-viewport overlay; the rest of the detail content is unchanged.
