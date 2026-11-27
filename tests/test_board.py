import dataclasses
import json
import urllib.error
import urllib.request
from contextlib import nullcontext
from html.parser import HTMLParser
from types import SimpleNamespace

import pytest

from pi_factory import board as boardmod
from pi_factory import cli, preflight, rex
from pi_factory.config import ConfigError, load_config
from pi_factory.dashboard import Dashboard
from pi_factory.phases.build import build_prompt
from pi_factory.phases.common import Deps, Task, post_comment_once
from pi_factory.runs import RunStore
from pi_factory.scheduler import Scheduler
from pi_factory.tracker import base as st
from pi_factory.tracker.local import LocalTracker

from .gitfix import make_config

STATES = [
    st.READY_FOR_DESIGN, st.DESIGNING, st.DESIGN_REVIEW, st.READY_FOR_BUILD,
    st.BUILDING, st.LOCAL_REVIEW, st.PUSHED, st.IN_REVIEW, st.BLOCKED,
]  # fmt: skip


@pytest.fixture
def ctx(tmp_path):
    cfg = dataclasses.replace(make_config(tmp_path, {"app": tmp_path}), mode="local")
    tracker = LocalTracker(tmp_path / "t.sqlite3")
    runs = RunStore(cfg.runs_dir, cfg.archive_dir)
    sched = Scheduler(Deps(cfg, tracker, None, None, runs))
    dash = Dashboard(sched, runs, cfg, port=0).start()
    yield dash, tracker
    dash.stop()


def call(
    dash, method, path, body=None, token=True, host=None, origin=None, ctype="application/json"
):
    headers = {"Host": host or f"127.0.0.1:{dash.port}", "Content-Type": ctype}
    if token:
        headers["X-Board-Token"] = dash.board.token
    if origin:
        headers["Origin"] = origin
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        f"http://127.0.0.1:{dash.port}{path}", data=data, method=method, headers=headers
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def make_task(tracker, state):
    issue = tracker.create_issue("app", "T", "d")
    if state != st.READY_FOR_DESIGN:
        tracker.set_state(issue, state)
    return issue


def move(dash, issue, frm, to, note=""):
    return call(dash, "POST", f"/api/task/{issue.key}/move", {"from": frm, "to": to, "note": note})


def test_page_and_board_columns(ctx):
    dash, tracker = ctx
    make_task(tracker, st.DESIGN_REVIEW)
    with urllib.request.urlopen(f"http://127.0.0.1:{dash.port}/") as r:
        page = r.read().decode()
    assert dash.board.token in page
    assert "Approve design" in page and "b.onclick=()=>move(t,to)" in page
    code, data = call(dash, "GET", "/api/board")
    assert code == 200 and data["cards"][0]["state"] == st.DESIGN_REVIEW
    assert data["columns"] == STATES


@pytest.mark.parametrize("frm", STATES)
@pytest.mark.parametrize("to", [*STATES, "done", "canceled"])
def test_every_move_follows_the_table(ctx, frm, to):
    dash, tracker = ctx
    issue = make_task(tracker, frm)
    note = "please fix"
    code, _ = move(dash, issue, frm, to, note)
    allowed = (frm, to) in boardmod.MOVES
    assert code == (200 if allowed else 400)
    after = tracker.get_issue("app", issue.number)
    assert (after.closed or after.state != frm) == allowed


def test_stale_move_is_409(ctx):
    dash, tracker = ctx
    issue = make_task(tracker, st.READY_FOR_BUILD)
    assert move(dash, issue, st.DESIGN_REVIEW, st.READY_FOR_BUILD)[0] == 409
    assert tracker.get_issue("app", issue.number).state == st.READY_FOR_BUILD


def test_request_changes_needs_note_and_saves_it(ctx):
    dash, tracker = ctx
    issue = make_task(tracker, st.IN_REVIEW)
    assert move(dash, issue, st.IN_REVIEW, st.READY_FOR_BUILD)[0] == 400
    assert tracker.get_issue("app", issue.number).state == st.IN_REVIEW
    assert move(dash, issue, st.IN_REVIEW, st.READY_FOR_BUILD, "tighten it")[0] == 200
    assert [c.body for c in tracker.get_issue("app", issue.number).comments] == ["tighten it"]


def test_comment_thread_answers_design_without_changing_the_task(ctx):
    dash, tracker = ctx
    issue = make_task(tracker, st.DESIGN_REVIEW)
    deps = dash.scheduler.deps
    rec = deps.runs.create(issue.key, issue.repo)
    design = post_comment_once(tracker, issue, "design-1", "Retry on 4xx?")
    assert post_comment_once(tracker, issue, "design-1", "duplicate").id == design.id
    url = f"/api/task/{issue.key}"
    answer = "No. The line `pi-factory `app-1/design-2` is just a quote. <b>Literal HTML</b>"
    assert call(dash, "POST", f"{url}/comments", {"body": answer, "author": "pi-factory"})[0] == 201
    code, data = call(dash, "GET", url)
    assert code == 200 and data["state"] == st.DESIGN_REVIEW and data["description"] == "d"
    assert [(c["author"], c["body"]) for c in data["comments"]] == [
        ("pi-factory", "Retry on 4xx?"),
        ("You", answer),
    ]
    assert [float(c["created_at"]) for c in data["comments"]] == sorted(
        float(c["created_at"]) for c in data["comments"]
    )
    assert not dash.scheduler.wake.is_set()
    assert move(dash, issue, st.DESIGN_REVIEW, st.READY_FOR_BUILD)[0] == 200
    task = Task(tracker.get_issue(issue.repo, issue.number), dash.config.repos[issue.repo], "build")
    prompt = build_prompt(deps, task, rec, continuation=False)
    assert "Retry on 4xx?" in prompt
    assert prompt.count(answer) == 1
    assert rec.design_comment_id == design.id


def test_request_changes_uses_comment_posted_after_current_review(ctx):
    dash, tracker = ctx
    issue = make_task(tracker, st.IN_REVIEW)
    path = f"/api/task/{issue.key}/comments"
    assert call(dash, "POST", path, {"body": "older feedback"})[0] == 201
    post_comment_once(tracker, issue, "build-2-in-review", "Build ready.")
    assert move(dash, issue, st.IN_REVIEW, st.READY_FOR_BUILD)[0] == 400
    assert call(dash, "POST", path, {"body": "new feedback"})[0] == 201
    assert move(dash, issue, st.IN_REVIEW, st.READY_FOR_BUILD)[0] == 200
    assert [c.body for c in tracker.list_trusted_comments(issue)] == [
        "older feedback",
        "new feedback",
    ]


def test_comment_rejects_invalid_input_and_uses_board_request_protection(ctx):
    dash, tracker = ctx
    issue = make_task(tracker, st.BLOCKED)
    path = f"/api/task/{issue.key}/comments"
    for body in ({}, {"body": "  "}, {"body": 7}, {"body": "x" * (boardmod.MAX_TEXT + 1)}):
        assert call(dash, "POST", path, body)[0] == 400
    for headers in (
        {"token": False}, {"origin": "http://evil.example"},
        {"host": "evil.example"}, {"ctype": "text/plain"},
    ):  # fmt: skip
        assert call(dash, "POST", path, {"body": "hi"}, **headers)[0] == 403
    assert call(dash, "POST", "/api/task/app-999/comments", {"body": "hi"})[0] == 404
    assert tracker.list_comments(issue) == []


def test_cancel_closes_as_not_planned(ctx):
    dash, tracker = ctx
    issue = make_task(tracker, st.BUILDING)
    assert move(dash, issue, st.BUILDING, "canceled")[0] == 200
    assert tracker.get_issue("app", issue.number).close_reason == "not_planned"


def test_create_task_and_unknown_repo(ctx):
    dash, tracker = ctx
    assert call(dash, "POST", "/api/tasks", {"repo": "nope", "title": "x"})[0] == 400
    assert tracker.list_issues() == []
    code, data = call(dash, "POST", "/api/tasks", {"repo": "app", "title": "x", "description": "d"})
    assert code == 201 and tracker.list_issues()[0].state == st.READY_FOR_DESIGN


def test_create_form_template_is_editable_and_saved(ctx):
    dash, tracker = ctx

    class FormParser(HTMLParser):
        in_description = False
        description = ""

        def handle_starttag(self, tag, attrs):
            if tag == "textarea" and dict(attrs).get("id") == "desc":
                self.in_description = True

        def handle_data(self, data):
            if self.in_description:
                self.description += data

        def handle_endtag(self, tag):
            if tag == "textarea":
                self.in_description = False

    with urllib.request.urlopen(f"http://127.0.0.1:{dash.port}/") as response:
        page = response.read().decode()
    parser = FormParser()
    parser.feed(page)
    assert "## What to change" in parser.description
    assert "## Acceptance criteria" in parser.description
    description = parser.description.replace("## What to change\n", "## What to change\nFix it\n")
    code, data = call(
        dash, "POST", "/api/tasks", {"repo": "app", "title": "Fix", "description": description}
    )
    assert code == 201
    assert tracker.list_issues()[0].description == description
    assert call(dash, "GET", f"/api/task/{data['key']}")[1]["description"] == description
    assert "defaultValue" in page  # successful creation restores the template


def test_request_protection(ctx):
    dash, tracker = ctx
    issue = make_task(tracker, st.DESIGN_REVIEW)
    body = {"from": st.DESIGN_REVIEW, "to": st.READY_FOR_BUILD}
    path = f"/api/task/{issue.key}/move"
    assert call(dash, "POST", path, body, origin="http://evil.example")[0] == 403
    assert call(dash, "POST", path, body, token=False)[0] == 403
    assert call(dash, "POST", path, body, host="evil.example")[0] == 403
    assert call(dash, "POST", path, body, ctype="text/plain")[0] == 403
    assert call(dash, "GET", "/api/board", host="evil.example")[0] == 403
    assert tracker.get_issue("app", issue.number).state == st.DESIGN_REVIEW


def test_html_title_is_returned_as_data_and_page_uses_textcontent(ctx):
    dash, tracker = ctx
    tracker.create_issue("app", "<script>alert(1)</script>", "")
    _, data = call(dash, "GET", "/api/board")
    assert data["cards"][0]["title"] == "<script>alert(1)</script>"
    assert 'id="comment-form"' in boardmod.PAGE
    assert "prompt(" not in boardmod.PAGE
    assert "innerHTML" not in boardmod.PAGE


def test_detail_shows_check_log_after_run(ctx):
    dash, tracker = ctx
    issue = make_task(tracker, st.BLOCKED)
    from pi_factory.checklog import CheckLog

    CheckLog(dash.runs.run_dir(issue.key) / "checks.log").append("FAILED test_x")
    _, data = call(dash, "GET", f"/api/task/{issue.key}")
    assert data["checks"] == ["FAILED test_x"]


def test_github_mode_has_no_board_routes(make_env):
    env = make_env()
    dash = Dashboard(Scheduler(env.deps), env.runs, env.cfg, port=0).start()
    try:
        assert dash.board is None
        req = urllib.request.Request(f"http://127.0.0.1:{dash.port}/api/board")
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(req)
        assert exc.value.code == 404
    finally:
        dash.stop()


def test_local_config_rejects_non_loopback_listen(tmp_path):
    repo = tmp_path / "r"
    (repo / ".git").mkdir(parents=True)
    cfg = tmp_path / "c.toml"
    cfg.write_text(
        f'[factory]\nmode = "local"\ndashboard_listen = "0.0.0.0:8787"\n'
        f'[repos.app]\nlocal_path = "{repo}"\nchecks = ["true"]\n'
    )
    with pytest.raises(ConfigError, match="factory.dashboard_listen"):
        load_config(str(cfg))


def test_preflight_requires_rex(monkeypatch):
    monkeypatch.setattr(preflight.shutil, "which", lambda name: None)
    result = preflight.check_rex()
    assert not result.ok and "rex" in result.detail


@pytest.fixture
def board_args(tmp_path):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    config = tmp_path / "local.toml"
    config.write_text(
        f'[factory]\nmode = "local"\nstate_root = "{tmp_path}/state"\n'
        'dashboard_listen = "127.0.0.1:9876"\n'
        f'[repos.app]\nlocal_path = "{repo}"\nchecks = ["true"]\n'
    )
    return ["board", "--config", str(config)]


def test_board_command_prints_url(board_args, capsys, monkeypatch):
    opened = []
    monkeypatch.setattr("webbrowser.open", opened.append)
    assert cli.main(board_args) == 0
    assert capsys.readouterr().out.strip() == "http://127.0.0.1:9876/"
    assert opened == ["http://127.0.0.1:9876/"]


def test_board_command_opens_ladybird_in_rex_after_board_is_ready(board_args, monkeypatch):
    events = []
    ladybird = "/Applications/Ladybird.app/Contents/MacOS/Ladybird"

    def connect(address, *, timeout):
        assert address == ("127.0.0.1", 9876)
        events.append("connect")
        if len(events) == 1:
            raise ConnectionRefusedError
        return nullcontext()

    def run(args):
        events.append(args)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(cli.socket, "create_connection", connect)
    monkeypatch.setattr(rex.shutil, "which", lambda name: ladybird if name == ladybird else None)
    monkeypatch.setattr(rex, "_run", run)
    monkeypatch.setattr("webbrowser.open", lambda url: pytest.fail("opened the system browser"))

    assert cli.main([*board_args, "--rex-session", "session:factory"]) == 0
    assert events == [
        "connect", "connect",
        [
            "rex", "window", "new", "-s", "session:factory", "Board", "--shell=none", "--",
            ladybird, "--headless=terminal", "--temporary-profile", "http://127.0.0.1:9876/",
        ],
    ]  # fmt: skip


def test_board_command_reports_missing_ladybird_without_fallback(board_args, capsys, monkeypatch):
    monkeypatch.setattr(cli.socket, "create_connection", lambda *a, **kw: nullcontext())
    monkeypatch.setattr(rex.shutil, "which", lambda name: None)
    monkeypatch.setattr(rex, "_run", lambda args: pytest.fail("opened a Rex tab"))
    monkeypatch.setattr("webbrowser.open", lambda url: pytest.fail("opened the system browser"))

    assert cli.main([*board_args, "--rex-session", "session:factory"]) == 1
    result = capsys.readouterr()
    assert result.out.strip() == "http://127.0.0.1:9876/"
    assert "Ladybird not found" in result.err


def test_task_detail_is_full_page_and_returns_events(ctx):
    dash, tracker = ctx
    issue = make_task(tracker, st.BUILDING)
    rec = dash.runs.create(issue.key, "app")
    dash.runs.add_event(rec, "review", number=1, verdict="changes")
    dash.runs.save(rec)
    assert call(dash, "GET", f"/api/task/{issue.key}")[1]["events"][0]["verdict"] == "changes"
    assert "#detail{position:fixed;inset:0" in boardmod.PAGE
