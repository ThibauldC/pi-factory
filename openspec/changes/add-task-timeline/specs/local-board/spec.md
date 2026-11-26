# Spec Delta

## ADDED Requirements

### Requirement: Task detail opens full page
Opening a card SHALL show the task detail over the whole page, not as a side panel, and SHALL provide a way to close it.

#### Scenario: Card opened
- **WHEN** the owner clicks a card
- **THEN** the task detail covers the full viewport until closed

### Requirement: Step timeline
The task detail SHALL show the run's history in order as a colour-coded flow diagram: each design or build round, its steps, repair rounds, review verdicts, outcomes and blocks. A review that asks for changes SHALL be shown as sending the task back to build. `GET /api/task/<key>` SHALL return the history as `events`.

#### Scenario: Review sends work back
- **WHEN** a build round's review requests changes and the implementer is asked to fix them
- **THEN** the timeline shows the review as "changes requested" followed by a return to build

#### Scenario: No history
- **WHEN** a run record has no recorded events
- **THEN** the timeline is empty and the rest of the detail still shows
