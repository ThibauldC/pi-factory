from pi_factory.tracker.base import DESIGNING, READY_FOR_DESIGN, TrackerError
from pi_factory.tracker.local import LocalTracker


def test_local_tracker_persists_and_compare_sets_state(tmp_path):
    path = tmp_path / "tasks.sqlite"
    tracker = LocalTracker(path)
    issue = tracker.create_issue("demo", "title", "description")
    assert issue.state == READY_FOR_DESIGN
    assert issue.branch_name.startswith("local-factory/")
    tracker.set_state(issue, DESIGNING)
    assert LocalTracker(path).get_issue("demo", issue.number).state == DESIGNING
    stale = LocalTracker(path).get_issue("demo", issue.number)
    tracker.set_state(issue, READY_FOR_DESIGN)
    try:
        tracker.set_state(stale, DESIGNING)
    except TrackerError:
        pass
    else:
        raise AssertionError("stale state update was accepted")
    tracker.close_issue(issue, "not_planned")
    assert tracker.list_issues() == []
