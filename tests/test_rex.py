import json
from types import SimpleNamespace

from pi_factory import rex
from pi_factory.rex import Transcript


def test_transcript_redacts_and_removes_terminal_controls(tmp_path):
    from pi_factory.secrets import register_secret

    register_secret("secret-token")
    path = tmp_path / "task.txt"
    Transcript(path).append("hello secret-token\x1b[31m red\x1b[0m")
    assert path.read_text() == "hello [redacted] red\n"


def test_transcript_cap_has_marker(tmp_path):
    transcript = Transcript(tmp_path / "task.txt")
    transcript.LIMIT = 300
    transcript.append("x" * 400)
    data = transcript.path.read_bytes()
    assert data.startswith(b"[transcript truncated]\n")
    assert len(data) <= transcript.LIMIT


def test_ensure_tab_creates_session_and_opens_task_window(tmp_path, monkeypatch):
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
            return SimpleNamespace(returncode=0, stdout='{"session_id":"abc"}')
        if args[:3] == ["rex", "session", "inspect"]:
            return SimpleNamespace(returncode=0, stdout='{"windows":[]}')
        return SimpleNamespace(returncode=0, stdout="{}")

    monkeypatch.setattr(rex.subprocess, "run", fake_run)
    transcript = tmp_path / "transcript.txt"
    rex.ensure_tab("repo#1", transcript)
    command = calls[-1]
    assert calls[1][:3] == ["rex", "new", "local-factory"]
    assert command[:6] == ["rex", "window", "new", "-s", "abc", "repo#1"]
    assert "--focus=false" in command
    assert command[-3:] == ["tail", "-F", str(transcript)]
