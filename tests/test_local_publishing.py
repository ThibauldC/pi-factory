"""Local-board publishing: config, Git transport, Azure adapter, handoff states and recovery."""

import dataclasses
import json
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from pi_factory import preflight
from pi_factory.codehost.azure import AzureRepos
from pi_factory.codehost.base import CodeHostError, PullRequest
from pi_factory.codehost.local import LocalCodeHosts
from pi_factory.config import ConfigError, parse_config
from pi_factory.gitops import GitError, GitOps
from pi_factory.phases import build as buildmod
from pi_factory.phases.common import Deps, Task, begin_phase
from pi_factory.runs import RunStore
from pi_factory.secrets import Secrets
from pi_factory.tracker import base as st
from pi_factory.tracker.local import LocalTracker

from .gitfix import make_remote, run

AZ = "https://dev.azure.com/org/Proj/_git/widget"


def cfg_for(tmp_path, **repo):
    src = tmp_path / "src"
    src.mkdir(exist_ok=True)
    run(src, "init", "--quiet")
    return {
        "factory": {"mode": "local", "state_root": str(tmp_path / "s")},
        "repos": {"w": {"local_path": str(src), "checks": ["true"], **repo}},
    }


# -- config ---------------------------------------------------------------------------------
def test_defaults_and_mixed_policies(tmp_path):
    data = cfg_for(tmp_path)
    assert parse_config(data).repos["w"].publish == "local"
    data["repos"]["p"] = {**data["repos"]["w"], "publish": "push", "publish_url": AZ}
    data["repos"]["q"] = {
        **data["repos"]["w"],
        "publish": "pr",
        "publish_url": "git@github.com:acme/widget.git",
    }
    repos = parse_config(data).repos
    assert [repos[k].publish for k in "wpq"] == ["local", "push", "pr"]
    assert repos["q"].pr_provider == "github" and repos["q"].repo == "acme/widget"


@pytest.mark.parametrize(
    ("url", "azure"),
    [
        (AZ, ("org", "Proj", "widget")),
        ("https://org@dev.azure.com/org/Proj/_git/widget", ("org", "Proj", "widget")),
        ("git@ssh.dev.azure.com:v3/org/Proj/widget", ("org", "Proj", "widget")),
    ],
)
def test_azure_urls(tmp_path, url, azure):
    data = cfg_for(tmp_path, publish="pr", publish_url=url)
    assert parse_config(data).repos["w"].azure == azure


@pytest.mark.parametrize(
    ("extra", "msg"),
    [
        ({"publish": "pr"}, "publish_url is required"),
        ({"publish": "push"}, "publish_url is required"),
        ({"publish_url": AZ}, "not allowed"),
        ({"publish": "x"}, "must be"),
        ({"publish": "push", "publish_url": "https://u:tok@github.com/a/b"}, "credentials"),
        ({"publish": "push", "publish_url": "https://tok@github.com/a/b"}, "credentials"),
        ({"publish": "push", "publish_url": "http://github.com/a/b"}, "https://"),
        ({"publish": "push", "publish_url": "file:///tmp/x"}, "https://"),
        ({"publish": "pr", "publish_url": "https://gitlab.com/a/b"}, "GitHub.com or Azure"),
        ({"publish": "pr", "publish_url": "https://dev.azure.com/org/_git/x"}, "GitHub.com or"),
    ],
)
def test_rejected_publishing_config(tmp_path, extra, msg):
    with pytest.raises(ConfigError, match=msg) as exc:
        parse_config(cfg_for(tmp_path, **extra))
    assert "repos.w" in str(exc.value)


# -- git transport --------------------------------------------------------------------------
@pytest.fixture
def pub(tmp_path):
    dest = make_remote(tmp_path, "dest")
    src = tmp_path / "src"
    run(tmp_path, "clone", "--quiet", str(make_remote(tmp_path, "origin")), str(src))
    data = cfg_for(tmp_path, publish="push", publish_url=AZ)
    data["repos"]["w"]["local_path"] = str(src)
    data["factory"].update(worktree_root=str(tmp_path / "wt"), repos_root=str(tmp_path / "repos"))
    cfg = parse_config(data)
    repo = dataclasses.replace(cfg.repos["w"], publish_url=str(dest))
    cfg = dataclasses.replace(cfg, repos={"w": repo})
    return tmp_path, dest, src, cfg, repo, GitOps(cfg)


def test_push_goes_to_explicit_destination_only(pub):
    tmp, dest, src, cfg, repo, ops = pub
    run(src, "branch", "-m", "main")
    before = run(src, "for-each-ref")
    wt = ops.ensure_worktree(repo, 1, "local-factory/1-x")
    (wt / "a.txt").write_text("1")
    ops.commit_all(wt, "c")
    assert ops.commits_ahead(wt, repo) == 1
    ops.push_branch(repo, wt, "local-factory/1-x", attempted=False)
    assert run(dest, "rev-parse", "refs/heads/local-factory/1-x") == ops.head(wt)
    assert run(dest, "rev-parse", "refs/heads/main") != ops.head(wt)
    assert run(src, "for-each-ref") == before  # source checkout untouched
    ops.push_branch(repo, wt, "local-factory/1-x", attempted=True)  # replay: no force needed
    ops.push_branch(repo, wt, "local-factory/1-x", attempted=False)  # same commit is fine


def test_unsafe_refs_and_collisions_are_refused(pub):
    tmp, dest, src, cfg, repo, ops = pub
    wt = ops.ensure_worktree(repo, 1, "local-factory/1-x")
    for bad in ("main", "factory/1-x", "local-factory/a..b", "-x"):
        with pytest.raises(GitError, match="refusing"):
            ops.push_branch(repo, wt, bad)
    run(dest, "branch", "local-factory/1-x", "main")
    (wt / "a.txt").write_text("1")
    ops.commit_all(wt, "c")
    with pytest.raises(GitError, match="already has"):
        ops.push_branch(repo, wt, "local-factory/1-x", attempted=False)


def test_git_env_has_no_pr_secrets(pub, monkeypatch):
    monkeypatch.setenv("PI_FACTORY_AZURE_DEVOPS_PAT", "pat-secret-value")
    env = pub[5]._env(True)
    assert "pat-secret-value" not in " ".join(env.values())
    assert pub[5].check_destination(pub[4]) is None
    assert "not found" in pub[5].check_destination(dataclasses.replace(pub[4], base_branch="zz"))


# -- Azure adapter against a fake HTTP endpoint --------------------------------------------
class FakeAzure:
    def __init__(self, redirect=False):
        self.prs, self.calls, self.redirect = [], [], redirect
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do(self, method):
                n = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(n)) if n else None
                fake.calls.append((method, self.path, self.headers.get("Authorization")))
                if fake.redirect:
                    self.send_response(302)
                    self.send_header("Location", "http://127.0.0.2:1/x")
                    self.end_headers()
                    return
                out = {}
                if method == "POST":
                    out = {"pullRequestId": 7 + len(fake.prs), **body, "status": "active"}
                    fake.prs.append(out)
                elif "pullrequests" in self.path:
                    out = {"value": fake.prs}
                data = json.dumps(out).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PATCH = lambda self: self.do(self.command)

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_port}"


@pytest.fixture
def az(tmp_path):
    fake = FakeAzure()
    yield fake
    fake.srv.shutdown()


def az_repo(tmp_path):
    return parse_config(cfg_for(tmp_path, publish="pr", publish_url=AZ)).repos["w"]


def test_azure_create_then_find_and_url(tmp_path, az):
    host, repo = (
        AzureRepos(Secrets({"PI_FACTORY_AZURE_DEVOPS_PAT": "azpat123"}), base_url=az.url),
        az_repo(tmp_path),
    )
    assert host.check_access(repo) is None
    pr = host.create_pr(repo, "local-factory/1-x", "t", "b")
    assert pr.url == f"{az.url}/org/Proj/_git/widget/pullrequest/{pr.number}"
    assert pr.head == "local-factory/1-x" and pr.base == "main"
    assert host.create_pr(repo, "local-factory/1-x", "t", "b").number == pr.number
    assert len(az.prs) == 1 and host.find_open_pr(repo, "local-factory/1-x")
    assert az.calls[0][2].startswith("Basic ")


def test_azure_cross_origin_redirect_is_rejected(tmp_path):
    fake = FakeAzure(redirect=True)
    host = AzureRepos(Secrets({"PI_FACTORY_AZURE_DEVOPS_PAT": "azpat123"}), base_url=fake.url)
    with pytest.raises(CodeHostError):
        host.check_access(az_repo(tmp_path))
    fake.srv.shutdown()


# -- handoff, board states and recovery -----------------------------------------------------
class FakeHost:
    def __init__(self):
        self.prs, self.calls, self.fail = {}, [], False

    def find_open_pr(self, repo, branch):
        self.calls.append("find")
        return self.prs.get(branch)

    def create_pr(self, repo, branch, title, body):
        self.calls.append("create")
        if self.fail:
            raise CodeHostError("boom")
        self.prs[branch] = PullRequest(5, "https://git.example/pr/5", branch, "main", title)
        self.bodies = [body]
        return self.prs[branch]

    def update_pr(self, repo, number, body, title=None):
        self.calls.append("update")

    def is_mergeable(self, repo, number):
        return True


@pytest.fixture
def board(tmp_path, monkeypatch):
    """One SQLite board, a temp destination remote, fake provider; the agent turn is stubbed."""
    dest = make_remote(tmp_path, "dest")
    src = tmp_path / "src"
    run(tmp_path, "clone", "--quiet", str(make_remote(tmp_path, "origin")), str(src))
    data = cfg_for(tmp_path, publish="local")
    data["factory"].update(worktree_root=str(tmp_path / "wt"), repos_root=str(tmp_path / "repos"))
    data["repos"] = {
        k: {"local_path": str(src), "checks": ["true"], "publish": p, **u}
        for k, p, u in (
            ("loc", "local", {}),
            ("pus", "push", {"publish_url": AZ}),
            ("prr", "pr", {"publish_url": "https://github.com/acme/widget"}),
        )
    }
    cfg = parse_config(data)
    repos = {
        k: dataclasses.replace(r, publish_url=str(dest) if r.publish != "local" else None)
        for k, r in cfg.repos.items()
    }
    cfg = dataclasses.replace(
        cfg, repos=repos, review=dataclasses.replace(cfg.review, max_rounds=0)
    )
    host = FakeHost()
    tracker = LocalTracker(tmp_path / "t.sqlite3")
    deps = Deps(
        cfg,
        tracker,
        LocalCodeHosts({"github": host}),
        GitOps(cfg),
        RunStore(cfg.runs_dir, cfg.archive_dir),
    )

    class Session:
        pid = 1

        def start(self):
            pass

        def close(self):
            pass

    def fake_open(deps, task, rec, **kw):
        wt = deps.git.worktree_path(task.repo, task.worktree_name)
        (wt / f"f{rec.round}.txt").write_text("x")
        return Session()

    monkeypatch.setattr(buildmod, "open_session", fake_open)
    monkeypatch.setattr(
        buildmod, "run_turn", lambda *a, **k: SimpleNamespace(text="did it", ok=True)
    )
    return SimpleNamespace(deps=deps, tracker=tracker, host=host, dest=dest, cfg=cfg)


def build_task(b, key):
    issue = b.tracker.create_issue(key, "Add thing", "d")
    b.tracker.set_state(issue, st.READY_FOR_BUILD)
    return Task(b.tracker.get_issue(key, issue.number), b.cfg.repos[key], "build")


def do_build(b, task):
    rec = begin_phase(b.deps, task)
    buildmod.run_build(b.deps, task, rec)
    return rec


def dest_branches(b):
    return run(b.dest, "for-each-ref", "--format=%(refname)", "refs/heads/local-factory").split()


def test_all_three_policies_on_one_board(board):
    out = {}
    for key in ("loc", "pus", "prr"):
        task = build_task(board, key)
        out[key] = (do_build(board, task), board.tracker.get_issue(key, task.issue.number))
    assert [out[k][1].state for k in ("loc", "pus", "prr")] == [
        st.LOCAL_REVIEW,
        st.PUSHED,
        st.IN_REVIEW,
    ]
    assert [out[k][0].outcome for k in ("loc", "pus", "prr")] == [
        "local_review",
        "pushed",
        "in_review",
    ]
    assert len(dest_branches(board)) == 2  # local stayed local
    assert (
        board.host.calls.count("create") == 1 and out["prr"][0].pr_url == "https://git.example/pr/5"
    )
    assert "Closes" not in board.host.bodies[0]
    assert out["pus"][0].pr_url == "" and out["pus"][0].publish["url"].endswith("dest.git")


def test_pr_failure_blocks_and_keeps_commit_and_branch_then_retry_does_not_duplicate(board):
    task = build_task(board, "prr")
    board.host.fail = True
    rec = do_build(board, task)
    assert board.tracker.get_issue("prr", task.issue.number).state == st.BLOCKED
    assert len(dest_branches(board)) == 1
    wt = board.deps.git.worktree_path(task.repo, task.worktree_name)
    assert board.deps.git.commits_ahead(wt, task.repo) == 1
    # retry (owner requeues): same branch, push is a no-op replay, PR found/created once
    board.host.fail = False
    issue = board.tracker.get_issue("prr", task.issue.number)
    board.tracker.set_state(issue, st.READY_FOR_BUILD)
    task = Task(board.tracker.get_issue("prr", issue.number), task.repo, "build")
    rec = do_build(board, task)
    assert rec.outcome == "in_review" and len(board.host.prs) == 1


def test_continuation_updates_existing_pr(board):
    task = build_task(board, "prr")
    do_build(board, task)
    issue = board.tracker.get_issue("prr", task.issue.number)
    board.tracker.set_state(issue, st.READY_FOR_BUILD, note="more")
    do_build(board, Task(board.tracker.get_issue("prr", issue.number), task.repo, "build"))
    assert board.host.calls.count("create") == 1 and "update" in board.host.calls


def test_rejected_push_blocks_without_pr(board):
    task = build_task(board, "prr")
    run(board.dest, "branch", f"{task.issue.branch_name}", "main")  # collides with a stranger
    do_build(board, task)
    assert board.tracker.get_issue("prr", task.issue.number).state == st.BLOCKED
    assert "create" not in board.host.calls


def test_retargeting_after_publication_is_refused(board):
    task = build_task(board, "pus")
    do_build(board, task)
    issue = board.tracker.get_issue("pus", task.issue.number)
    board.tracker.set_state(issue, st.READY_FOR_BUILD, note="n")
    repos = dict(board.cfg.repos)
    repos["pus"] = dataclasses.replace(repos["pus"], base_branch="other")
    board.deps.config = dataclasses.replace(board.cfg, repos=repos)
    t2 = Task(board.tracker.get_issue("pus", issue.number), repos["pus"], "build")
    do_build(board, t2)
    assert board.tracker.get_issue("pus", issue.number).state == st.BLOCKED


def test_legacy_runs_resume_local_only(board):
    task = build_task(board, "prr")
    rec = board.deps.runs.create(task.issue.key, "prr")
    assert rec.policy == ""  # "" means pre-feature: build() treats it as local-only
    assert buildmod._publishing_problem(task, rec, "local") == ""


def test_legacy_review_cards_migrate_once_without_push(tmp_path):
    path = tmp_path / "t.sqlite3"
    t = LocalTracker(path)
    issue = t.create_issue("w", "a", "d")
    with sqlite3.connect(path) as db:
        db.execute("UPDATE tasks SET state='factory:in-review'")
        db.execute("PRAGMA user_version = 0")
    assert LocalTracker(path).get_issue("w", issue.number).state == st.LOCAL_REVIEW
    with sqlite3.connect(path) as db:
        db.execute("UPDATE tasks SET state='factory:in-review'")  # a real new In review card
    assert LocalTracker(path).get_issue("w", issue.number).state == st.IN_REVIEW


# -- startup --------------------------------------------------------------------------------
def test_preflight_checks_destinations_and_credentials(board):
    results = preflight.check_publishing(board.cfg, None, board.deps.codehost, board.deps.git)
    by = {r.name: r for r in results}
    assert by["publish:pus"].ok and by["publish:prr"].ok and "publish:loc" not in by
    assert not by["github:prr"].ok and "secrets" in by["github:prr"].detail


def test_board_command_loads_no_secrets(tmp_path, monkeypatch):
    from pi_factory import cli

    src = tmp_path / "src"
    src.mkdir()
    run(src, "init", "--quiet")
    conf = tmp_path / "l.toml"
    conf.write_text(
        f'[factory]\nmode = "local"\n[repos.w]\nlocal_path = "{src}"\nchecks = ["true"]\n'
        'publish = "pr"\npublish_url = "https://github.com/a/b"\n'
    )

    def boom(*a, **k):
        raise AssertionError("secrets loaded")

    monkeypatch.setattr(cli, "load_secrets", boom)
    monkeypatch.setattr("webbrowser.open", lambda url: True)
    assert cli.main(["board", "--config", str(conf)]) == 0


def test_local_github_pr_projects_do_not_need_issues_enabled(tmp_path):
    from pi_factory.codehost.github import GitHub

    host = GitHub(Secrets({"PI_FACTORY_GITHUB_TOKEN": "ghp_x1234"}), require_issues=False)
    host._repo_info = lambda repo: {"permissions": {"push": True}, "has_issues": False}
    assert host.check_access(None) is None
    host.require_issues = True
    assert "issues are disabled" in host.check_access(SimpleNamespace(repo="a/b"))


def test_publish_existing_local_review_commit_without_agent_or_checks(board, monkeypatch):
    from pi_factory.board import Board, BoardError

    loc = build_task(board, "loc")
    do_build(board, loc)  # a local project's card, built before the agent is stubbed out
    task = build_task(board, "prr")
    # a pre-feature card: committed in the worktree, parked in Local review, never published
    wt = board.deps.git.ensure_worktree(task.repo, task.worktree_name, task.issue.branch_name)
    (wt / "done.txt").write_text("x")
    board.deps.git.commit_all(wt, "old work")
    rec = begin_phase(board.deps, task)
    rec.outcome = "local_review"
    board.deps.runs.save(rec)
    issue = board.tracker.get_issue("prr", task.issue.number)
    board.tracker.set_state(issue, st.LOCAL_REVIEW)

    dash = SimpleNamespace(
        scheduler=SimpleNamespace(deps=board.deps, wake=threading.Event()),
        runs=board.deps.runs,
        config=board.cfg,
    )
    b = Board(dash)
    b.publish(issue.key)
    assert board.tracker.get_issue("prr", issue.number).state == st.READY_FOR_BUILD

    def no_agent(*a, **k):
        raise AssertionError("agent or checks ran")

    monkeypatch.setattr(buildmod, "open_session", no_agent)
    monkeypatch.setattr(buildmod, "run_checks", no_agent)
    t2 = Task(board.tracker.get_issue("prr", issue.number), task.repo, "build")
    rec = do_build(board, t2)
    assert rec.outcome == "in_review" and rec.pr_url and not rec.publish_only
    assert dest_branches(board) == [f"refs/heads/{task.issue.branch_name}"]
    assert rec.round == 1  # same round, not a new one

    # not publishable: local project, or not in Local review
    with pytest.raises(BoardError):
        b.publish(issue.key)
    with pytest.raises(BoardError, match="does not publish"):
        b.publish(f"loc-{loc.issue.number}")


def sched_for(board):
    from pi_factory.scheduler import Scheduler

    return Scheduler(board.deps)


def test_merged_pr_closes_card_then_cleanup_deletes_worktree_and_remote_branch(board):
    task = build_task(board, "prr")
    do_build(board, task)
    key, branch = task.issue.key, task.issue.branch_name
    wt = board.deps.git.worktree_path(task.repo, task.worktree_name)
    assert wt.exists() and dest_branches(board) == [f"refs/heads/{branch}"]
    state = {"v": "open"}
    board.host.pr_state = lambda repo, number: state["v"]
    sched = sched_for(board)
    sched.poll_once()
    assert board.tracker.get_issue("prr", task.issue.number).state == st.IN_REVIEW  # still open
    state["v"] = "closed"  # abandoned: owner decides
    sched._merge_checked.clear()
    sched.poll_once()
    assert board.tracker.get_issue("prr", task.issue.number).state == st.IN_REVIEW
    state["v"] = "merged"
    sched._merge_checked.clear()
    sched.poll_once()
    assert board.tracker.get_issue("prr", task.issue.number).closed
    assert not wt.exists() and dest_branches(board) == []
    assert board.deps.runs.load(key) is None  # archived


def test_done_push_task_and_keep_for_canceled_or_local(board):
    pus, loc = build_task(board, "pus"), build_task(board, "loc")
    do_build(board, pus)
    do_build(board, loc)
    can = build_task(board, "prr")
    do_build(board, can)
    for t, why in ((pus, "completed"), (loc, "completed"), (can, "not_planned")):
        board.tracker.close_issue(board.tracker.get_issue(t.issue.repo, t.issue.number), why)
    sched_for(board).poll_once()
    wt = board.deps.git.worktree_path
    assert not wt(pus.repo, pus.worktree_name).exists()
    assert wt(loc.repo, loc.worktree_name).exists()  # local-only: the commit exists nowhere else
    assert wt(can.repo, can.worktree_name).exists()
    assert dest_branches(board) == [f"refs/heads/{can.issue.branch_name}"]


def test_remote_branch_advanced_by_someone_else_is_not_deleted(board):
    task = build_task(board, "pus")
    do_build(board, task)
    other = board.dest.parent / "other"
    run(board.dest.parent, "clone", "--quiet", str(board.dest), str(other))
    run(other, "checkout", "--quiet", task.issue.branch_name)
    (other / "z.txt").write_text("z")
    run(other, "add", "-A")
    run(other, "commit", "--quiet", "-m", "theirs")
    run(other, "push", "--quiet", "origin", "HEAD")
    board.tracker.close_issue(board.tracker.get_issue("pus", task.issue.number), "completed")
    sched_for(board).poll_once()
    assert dest_branches(board) == [f"refs/heads/{task.issue.branch_name}"]
    assert board.deps.git.worktree_path(task.repo, task.worktree_name).exists()
