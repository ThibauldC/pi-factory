# Proposal

## Why

The repository checks only prove that the code builds and that existing tests pass. Before a human
reviews a pull request, nobody has read the change against the issue and the approved design. The
agent that wrote the code is a poor judge of its own work, so a second, independent pi session
should review it first.

## What Changes

- After the checks pass in a build round, a fresh **read-only** pi session reviews the diff against
  the issue, the approved design and the implementer's summary. It ends with
  `VERDICT: APPROVE` or `VERDICT: CHANGES`.
- On `CHANGES`, the full review goes back to the **same implementer session**. The checks run again
  and a new reviewer session reviews the result.
- The number of reviews per build round is bounded by `review.max_rounds` (default 3). If the last
  allowed review still asks for changes, the issue is blocked with that review attached.
  `max_rounds = 0` turns the review off.
- New `[review]` configuration (`max_rounds`, `timeout_minutes`, `tools`, `model`, `thinking`) and
  a per-repository `[repos.<key>.review]` model/thinking override.
- The PR body records how many reviews it took to get approval.

## Capabilities

### New Capabilities

- `independent-review`: the reviewer session, the verdict, the loop back to the implementer and its bound.

### Modified Capabilities

None in the main spec tree. This extends the build phase of the in-flight `add-initial-factory`
change: the `review` step sits between `checks` and `commit`, and a new `[review]` table joins its
configuration.

## Impact

`config.py`, `runs.py` (new `review` step, `reviews_used`), `phases/common.py` (a session role),
`phases/build.py`, `gitops.py` (diff against the base), two new prompts, docs and tests. No new
runtime dependencies. Each build round can start up to `max_rounds` extra pi sessions, one at a
time, so a task never runs more than one pi child.
