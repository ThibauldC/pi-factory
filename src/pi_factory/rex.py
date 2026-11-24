"""Best-effort, read-only Rex tabs for per-task transcripts."""

from __future__ import annotations

import json
import re
import subprocess
import threading
from pathlib import Path

from .secrets import redact

SESSION = "local-factory"
_LOCK = threading.Lock()


def clean(text: str) -> str:
    text = redact(text)
    return re.sub(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))", "", text)


class Transcript:
    LIMIT = 32 * 1024 * 1024

    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)

    def append(self, text: str) -> None:
        self.write(text + "\n")

    def write(self, text: str) -> None:
        try:
            with self.path.open("ab") as f:
                f.write(clean(text).encode("utf-8", "replace"))
            size = self.path.stat().st_size
            if size > self.LIMIT:
                marker = b"[transcript truncated]\n"
                tail_size = max(0, self.LIMIT - len(marker))
                with self.path.open("rb") as f:
                    f.seek(max(0, size - tail_size))
                    tail = f.read()
                self.path.write_bytes(marker + tail)
        except OSError:
            pass


def _session_id() -> str | None:
    try:
        result = subprocess.run(["rex", "ls", "--json"], capture_output=True, text=True, timeout=2)
        data = json.loads(result.stdout) if result.returncode == 0 else {}
        sessions = data.get("sessions", []) if isinstance(data, dict) else data
        return next(
            (
                str(item.get("session_id") or item.get("id"))
                for item in sessions
                if isinstance(item, dict)
                and (item.get("label") or item.get("name")) == SESSION
                and (item.get("session_id") or item.get("id"))
            ),
            None,
        )
    except (OSError, subprocess.SubprocessError, ValueError, AttributeError):
        return None


def ensure_tab(title: str, transcript: Path) -> None:
    """Ensure a task tab in local-factory; Rex failures never affect task execution."""
    try:
        with _LOCK:
            _ensure_tab(title, transcript)
    except (OSError, subprocess.SubprocessError, ValueError):
        pass


def _ensure_tab(title: str, transcript: Path) -> None:
    target = _session_id()
    if target is None:
        subprocess.run(["rex", "new", SESSION, "--json"], capture_output=True, text=True, timeout=2)
        target = _session_id()  # inspect after timeout before retrying creation
    if target is None:
        return
    result = subprocess.run(
        ["rex", "session", "inspect", target, "--json"],
        capture_output=True,
        text=True,
        timeout=2,
    )
    details = json.loads(result.stdout) if result.returncode == 0 else {}
    windows = details.get("windows", []) if isinstance(details, dict) else []
    if any(isinstance(w, dict) and (w.get("name") or w.get("label")) == title for w in windows):
        return
    subprocess.run(
        [
            "rex",
            "window",
            "new",
            "-s",
            target,
            title,
            "--shell=none",
            "--focus=false",
            "--keep-open",
            "--json",
            "--",
            "tail",
            "-F",
            str(transcript),
        ],
        capture_output=True,
        timeout=2,
    )
