# Spec Delta

## Purpose

Have a second, independent pi session review every build before it is committed and handed to a
human, and send requested changes back to the implementer a bounded number of times.

## ADDED Requirements

### Requirement: Independent review after the checks
When all checks pass in a build round and `review.max_rounds` is greater than zero, the factory SHALL start a new pi session, separate from the implementer session, with the configured read-only tools (default `read`, `grep`, `find`, `ls`). The prompt SHALL contain the issue, the approved design, the implementer's last summary and the branch's diff against the base, working tree included. The reviewer SHALL end its reply with `VERDICT: APPROVE` or `VERDICT: CHANGES`. The factory SHALL commit, push and open a PR only after an approving review.

#### Scenario: Approved on the first review
- **WHEN** the checks pass and the reviewer replies ending with `VERDICT: APPROVE`
- **THEN** the build continues to commit, push and PR, and the PR body records one review

#### Scenario: Review disabled
- **WHEN** `review.max_rounds` is 0
- **THEN** no reviewer session starts and the build behaves as before

### Requirement: Requested changes go back to the implementer
When the reviewer's reply ends with `VERDICT: CHANGES`, or has no verdict line, the factory SHALL send the reviewer's whole reply as a follow-up turn to the same implementer session of the build round. It SHALL then run all the checks again, with the usual bounded repair rounds, and start a new reviewer session.

#### Scenario: Changes then approve
- **WHEN** the first review asks for a missing test and the second review approves
- **THEN** the implementer session `<issue>-build-<round>` receives the first review's findings, the checks run again, two review sessions `…-review-1` and `…-review-2` ran, and the PR is opened

### Requirement: Bounded reviews
The factory SHALL start at most `review.max_rounds` (default 3) review sessions per build round. If the last allowed review does not approve, the factory SHALL move the issue to `factory:blocked` with the review attached and push nothing.

#### Scenario: Reviews exhausted
- **WHEN** `review.max_rounds` is 1 and the reviewer requests changes
- **THEN** the issue is blocked, the comment says the reviewer still requested changes after 1 review, and no PR exists

### Requirement: The reviewer does not change the code
The factory SHALL block the issue if the branch diff differs after a review from what it was before.

#### Scenario: Reviewer edits a file
- **WHEN** the reviewer session modifies a file in the worktree
- **THEN** the issue moves to `factory:blocked` stating that the reviewer changed the working tree

### Requirement: Review configuration
The configuration SHALL accept a `[review]` table with `max_rounds` (non-negative integer, default 3), `timeout_minutes` (default 20), `tools`, `model` and `thinking`, and a per-repository `[repos.<key>.review]` table with `model` and `thinking` that override the global ones.

#### Scenario: Negative bound rejected
- **WHEN** `review.max_rounds` is -1
- **THEN** configuration validation fails naming `review.max_rounds`

### Requirement: Review step recovery
The run record SHALL track a `review` step between `checks` and `commit`. A build resumed at the `review` step SHALL rerun that review without counting it again.

#### Scenario: Restart during a review
- **WHEN** the factory restarts while review 2 of a build round is running
- **THEN** after recovery review 2 runs again and `reviews_used` stays 2
