# Design

## Context

`run_build` runs setup, one implementer turn, the checks with bounded repair turns on the same
session, then commit, push and PR. Inspired by the Data Factory flow (implement → checks → review
→ publish, with requested changes going back to implement), the review slots in after the checks.

## Decisions

### A fresh read-only session per review

Each review opens a new pi session `<issue>-build-<round>-review-<n>` with the review tools
(default `read, grep, find, ls`, the same as the design phase). A fresh session per review keeps
the reviewer independent of earlier reviews and of the implementer. The model and thinking level
resolve like the other phases: `repos.<key>.review`, then `[review]`, then pi's default. Choosing
a different model than the builder gives a more independent view.

The implementer session is closed before the reviewer starts, so a task never runs two pi
children. To send changes back, the factory reopens the implementer session by its id, which
resumes its conversation.

### What the reviewer sees

The issue, the approved design, the implementer's last summary, and the diff of the branch against
the merge base, working tree included (new files are marked intent-to-add so they appear). The diff
is cut at 60 KiB; the reviewer can read the files themselves. The factory compares the diff before
and after the review and blocks if the reviewer changed the working tree.

### Verdict as a last line, findings as prose

The reply must end with `VERDICT: APPROVE` or `VERDICT: CHANGES`; the last such line wins. A reply
without one counts as changes. The findings only need to reach the implementer, another LLM, so
the factory forwards the whole review text verbatim instead of parsing a structured block (Data
Factory uses a JSON block plus a format-retry turn because its code reads the findings). Upgrade to
JSON if findings ever need to be rendered or counted.

### Bound and accounting

`reviews_used` is counted per build round and reset when a round starts, like `repairs_used`. Each
review-fix turn is followed by the full check run; its check results are a new attempt
(`repairs_used + reviews_used`), so earlier attempts are kept. Review fixes do not use the repair
budget, but check failures after a fix do.

### Recovery

`review` is a run step between `checks` and `commit`. A build resumed at `review` reruns that
review without counting it again. A crash during a review-fix turn is at step `pi_turn` and resumes
the implementer session as before.
