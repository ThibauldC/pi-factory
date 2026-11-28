import dataclasses

from pi_factory.phases.build import review_verdict

from .test_build_phase import build, setup_env


def with_reviews(env, n):
    env.deps.config = dataclasses.replace(
        env.deps.config, review=dataclasses.replace(env.deps.config.review, max_rounds=n)
    )
    return env


def session_ids(env):
    return [s["argv"][s["argv"].index("--session-id") + 1] for s in env.pi.starts()]


def test_review_verdict_reads_the_last_verdict_line():
    assert review_verdict("looks fine\nVERDICT: APPROVE") == "approve"
    assert review_verdict("VERDICT: APPROVE?\n**VERDICT: CHANGES**") == "changes"
    assert review_verdict("VERDICT: minor") == "minor"
    assert review_verdict("no verdict here") == "changes"


def test_changes_go_back_to_the_same_build_session_then_approve(make_env):
    env = with_reviews(
        setup_env(
            make_env,
            [
                {"edits": {"a.txt": "1"}, "text": "added a"},
                {"text": "a.txt: needs a test\nVERDICT: CHANGES"},
                {"edits": {"a_test.txt": "t"}, "text": "added the test"},
                {"text": "VERDICT: APPROVE"},
            ],
        ),
        3,
    )
    task, rec = build(env)
    assert rec.outcome == "in_review" and rec.reviews_used == 2
    ids = session_ids(env)[1:]  # after the design session
    assert ids == [
        "pi-relay-1-build-1",
        "pi-relay-1-build-1-review-1",
        "pi-relay-1-build-1",  # the fix resumes the implementer's session
        "pi-relay-1-build-1-review-2",
    ]
    review_start = env.pi.starts()[2]["argv"]
    assert review_start[review_start.index("--tools") + 1] == "read,grep,find,ls"
    prompts = env.pi.prompts()
    assert "added a" in prompts[2] and "+1" in prompts[2]  # summary and diff reach the reviewer
    assert "needs a test" in prompts[3]
    assert "added the test" in prompts[4] and "a_test.txt" in prompts[4]
    assert "approved after 2 review(s)" in env.github.open_prs()[0]["body"]


def test_review_budget_exhausted_blocks(make_env):
    env = with_reviews(
        setup_env(make_env, [{"edits": {"a.txt": "1"}}, {"text": "bad\nVERDICT: CHANGES"}]), 1
    )
    task, rec = build(env)
    assert rec.outcome == "blocked" and env.github.state(1) == "blocked"
    assert "after 1 review(s)" in env.github.comments(1)[-1]["body"]
    assert env.github.open_prs() == []


def advisory_env(make_env, reply):
    env = setup_env(make_env, [{"edits": {"a.txt": "1"}}, {"text": reply}])
    repo = dataclasses.replace(env.cfg.repos["pi-relay"], review_max_rounds=1, review_advisory=True)
    env.cfg.repos["pi-relay"] = repo  # tasks read the repo from here
    return with_reviews(env, 3)


def test_advisory_review_opens_pr_with_minor_findings(make_env):
    env = advisory_env(make_env, "bad prose\nVERDICT: MINOR")
    task, rec = build(env)
    assert rec.outcome == "in_review"
    body = env.github.open_prs()[0]["body"]
    assert "advisory" in body and "bad prose" in body


def test_advisory_review_still_blocks_on_changes(make_env):
    env = advisory_env(make_env, "off-by-one in a.txt\nVERDICT: CHANGES")
    task, rec = build(env)
    assert rec.outcome == "blocked" and env.github.open_prs() == []


def test_reviewer_that_edits_the_tree_blocks(make_env):
    env = with_reviews(
        setup_env(
            make_env,
            [{"edits": {"a.txt": "1"}}, {"edits": {"a.txt": "2"}, "text": "VERDICT: APPROVE"}],
        ),
        2,
    )
    task, rec = build(env)
    assert rec.outcome == "blocked"
    assert "reviewer changed the working tree" in env.github.comments(1)[-1]["body"]


def test_history_records_review_sending_work_back(make_env):
    env = with_reviews(
        setup_env(
            make_env,
            [
                {"edits": {"a.txt": "1"}},
                {"text": "needs a test\nVERDICT: CHANGES"},
                {"edits": {"t.txt": "t"}},
                {"text": "VERDICT: APPROVE"},
            ],
        ),
        3,
    )
    _, rec = build(env)
    marks = [(e["kind"], e.get("verdict") or e.get("outcome") or e.get("step")) for e in rec.events]
    assert ("review", "changes") in marks and ("review", "approve") in marks
    assert marks.index(("review", "changes")) < marks.index(("review", "approve"))
    assert marks[-1] == ("outcome", "in_review")
    assert any(e["kind"] == "phase" and e["phase"] == "build" for e in rec.events)
