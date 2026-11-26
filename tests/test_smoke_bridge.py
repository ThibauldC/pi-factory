"""Opt-in smoke test (PI_FACTORY_SMOKE=1): one turn through the real interactive pi and the
bridge extension, with a fake launcher that runs pi on a pty-less stdin in a scratch directory."""

import json
import os
import subprocess
import threading
from pathlib import Path

import pytest

from pi_factory.pi_rpc import BridgeSession

PI = Path(os.environ.get("PI_FACTORY_PI", "~/.pi/agent/bin/pi")).expanduser()

pytestmark = pytest.mark.skipif(
    os.environ.get("PI_FACTORY_SMOKE") != "1" or not PI.exists(),
    reason="set PI_FACTORY_SMOKE=1 (and have pi installed) to run the real-pi smoke test",
)


def test_one_turn_through_the_bridge(tmp_path):
    cwd = tmp_path / "wt"
    cwd.mkdir()

    def launch(spec_path):
        spec = json.loads(Path(spec_path).read_text())
        Path(spec_path).unlink()
        # a pty gives the interactive TUI a terminal without needing Rex
        import pty

        master, slave = pty.openpty()
        env = {**spec["env"], "TERM": "xterm-256color"}
        proc = subprocess.Popen(
            spec["argv"], cwd=spec["cwd"], env=env, stdin=slave, stdout=slave, stderr=slave,
            start_new_session=True,
        )  # fmt: skip
        threading.Thread(target=proc.wait, daemon=True).start()
        threading.Thread(target=drain, args=(master,), daemon=True).start()

    def drain(fd):
        try:
            while os.read(fd, 65536):
                pass
        except OSError:
            pass

    s = BridgeSession(
        PI, cwd, tmp_path / "sessions", "smoke-bridge", run_dir=tmp_path / "run",
        launcher=launch, thinking="minimal", tools=["read"],
    )  # fmt: skip
    s.start()
    try:
        r = s.prompt_and_wait("Reply with exactly the single word OK. Do not use any tools.", 180)
    finally:
        s.close()
    assert r.ok, r.error
    assert "OK" in r.text
    assert sum(u["input"] for u in r.usage.values()) > 0
