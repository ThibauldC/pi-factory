import sqlite3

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


def test_existing_comments_keep_text_and_gain_authorship(tmp_path):
    path = tmp_path / "tasks.sqlite"
    tagged = "A factory question\n\n— pi-factory `demo-1/design-1`"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE comments (id INTEGER PRIMARY KEY, number, body, created)")
        db.executemany(
            "INSERT INTO comments(number,body,created) VALUES(1,?,?)",
            [(tagged, 10.0), ("Earlier answer", 11.0)],
        )
    tracker = LocalTracker(path)
    issue = tracker.create_issue("demo", "Existing", "Description")
    tracker.post_user_comment(issue, tagged)
    tracker.post_comment(issue, "Factory follow-up")
    comments = LocalTracker(path).list_comments(issue)
    assert [(c.body, c.author, c.is_bot, c.trusted) for c in comments] == [
        (tagged, "pi-factory", True, False),
        ("Earlier answer", "You", False, True),
        (tagged, "You", False, True),
        ("Factory follow-up", "pi-factory", True, False),
    ]
