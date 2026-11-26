import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from pi_factory import launch
from pi_factory.childenv import build_child_env
from pi_factory.pi_rpc import BridgeSession, PiError

HERE = Path(__file__).parent


def make(tmp_path, behavior="success", **kw):
    procs = []

    def launcher(spec_path):
        spec = json.loads(Path(spec_path).read_text())
        Path(spec_path).unlink()
        argv = [sys.executable, str(HERE / "fake_bridge.py"), *spec["argv"][1:]]
        env = {
            **os.environ,
            "FAKE_BRIDGE": json.dumps({"behavior": behavior, **kw.pop("script", {})}),
        }
        proc = subprocess.Popen(argv, env=env, start_new_session=True)
        threading.Thread(target=proc.wait, daemon=True).start()  # reap, as Rex does
        procs.append(proc)

    session = BridgeSession(
        "/bin/pi",
        tmp_path,
        tmp_path / "sessions",
        "demo-1-design-1",
        run_dir=tmp_path / "run",
        launcher=launcher,
        abort_grace=1,
        term_grace=1,
        **kw,
    )
    return session, procs


def test_prompt_settles_with_text_and_usage(tmp_path):
    s, procs = make(tmp_path)
    s.start()
    r = s.prompt_and_wait("hi", 10)
    assert r.ok and r.text == "done" and r.stop_reason == "stop"
    assert r.usage["fake-model"]["total"] == 15
    assert "working" in s.ring.snapshot()
    s.close()
    assert procs[0].wait(5) == 0
    assert not list((tmp_path / "run").glob("launch-*"))  # spec consumed


def test_error_stop_reason_is_a_failure(tmp_path):
    s, _ = make(tmp_path, "error")
    s.start()
    r = s.prompt_and_wait("hi", 10)
    assert not r.ok and r.failure == "provider_error" and r.error == "boom"
    s.close()


def test_exit_mid_turn_is_exited(tmp_path):
    s, _ = make(tmp_path, "exit")
    s.start()
    r = s.prompt_and_wait("hi", 10)
    assert r.failure == "exited"
    s.close()


def test_timeout_escalates_and_stops_pi(tmp_path):
    s, procs = make(tmp_path, "hang")
    s.start()
    r = s.prompt_and_wait("hi", 0.5)
    assert r.failure == "timeout"
    procs[0].wait(10)
    assert not s.alive()


def test_owner_turn_counts_usage_but_not_result(tmp_path):
    s, _ = make(tmp_path, "owner")
    s.start()
    r = s.prompt_and_wait("hi", 10)
    assert r.ok and r.text == "done"
    assert r.usage["fake-model"]["total"] == 30  # owner turn + factory turn
    s.close()


def test_foreign_connection_is_ignored(tmp_path):
    s, _ = make(tmp_path, "foreign")
    s.start()
    assert s.prompt_and_wait("hi", 10).ok
    s.close()


def test_no_connection_fails_the_phase(tmp_path):
    s, procs = make(tmp_path, "never", connect_timeout=0.5)
    s.start()
    r = s.prompt_and_wait("hi", 10)
    assert r.failure == "exited" and "connect" in r.error
    procs[0].kill()


def test_launcher_failure_is_a_pi_error(tmp_path):
    def boom(spec):
        raise RuntimeError("rex down")

    s = BridgeSession(
        "/bin/pi", tmp_path, tmp_path / "s", "x", run_dir=tmp_path / "run", launcher=boom
    )
    with pytest.raises(PiError, match="rex down"):
        s.start()
    assert not list((tmp_path / "run").glob("launch-*"))


def test_cancel_stops_turn(tmp_path):
    s, _ = make(tmp_path, "hang")
    s.start()
    threading.Timer(0.5, s.cancel).start()
    assert s.prompt_and_wait("hi", 20).failure == "cancelled"


def test_launch_deletes_spec_and_keeps_scrubbed_env(tmp_path, monkeypatch):
    env = build_child_env(
        source={"HOME": "/h", "PATH": "/bin", "PI_FACTORY_X": "s"}, interactive=True
    )
    assert "CI" not in env and "TERM" not in env and "PI_FACTORY_X" not in env
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps({"argv": ["/bin/echo", "x"], "cwd": str(tmp_path), "env": env}))
    seen = {}
    monkeypatch.setattr(launch.os, "execve", lambda *a: seen.update(argv=a[1], env=a[2]))
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.delenv("COLORTERM", raising=False)
    launch.main(str(spec))
    assert not spec.exists()
    assert seen["env"] == {**env, "TERM": "xterm-256color"}
