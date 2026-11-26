import json
from types import SimpleNamespace

from pi_factory import rex
from pi_factory.checklog import CheckLog


def test_check_log_redacts_and_removes_terminal_controls(tmp_path):
    from pi_factory.secrets import register_secret

    register_secret("secret-token")
    log = CheckLog(tmp_path / "checks.log")
    log.append("hello secret-token\x1b[31m red\x1b[0m")
    assert log.path.read_text() == "hello [redacted] red\n"


def test_check_log_keeps_newest_1mib(tmp_path):
    log = CheckLog(tmp_path / "checks.log")
    log.LIMIT = 300
    log.append("a" * 400)
    log.append("tail")
    data = log.path.read_bytes()
    assert data.startswith(b"[log truncated]\n") and data.endswith(b"tail\n")
    assert len(data) <= log.LIMIT


def test_launch_tab_creates_session_and_runs_launcher(monkeypatch):
    calls = []
    created = False

    def fake_run(args, **kwargs):
        nonlocal created
        calls.append(args)
        if args[:3] == ["rex", "ls", "--json"]:
            sessions = [{"label": "local-factory", "session_id": "abc"}] if created else []
            return SimpleNamespace(returncode=0, stdout=json.dumps({"sessions": sessions}))
        if args[:3] == ["rex", "new", "local-factory"]:
            created = True
        return SimpleNamespace(returncode=0, stdout="{}", stderr="")

    monkeypatch.setattr(rex.subprocess, "run", fake_run)
    rex.launch_tab("repo#1", "/tmp/spec.json")
    cmd = calls[-1]
    assert cmd[:6] == ["rex", "window", "new", "-s", "abc", "repo#1"]
    assert "--focus=false" in cmd and "--shell=none" in cmd
    assert cmd[-4:] == ["-I", "-m", "pi_factory.launch", "/tmp/spec.json"]
