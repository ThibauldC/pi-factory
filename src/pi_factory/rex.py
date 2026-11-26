"""Rex tabs for the local board and interactive pi sessions."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import threading

SESSION = "local-factory"
_LOCK = threading.Lock()


def _run(args: list[str], timeout: float = 10) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout)


def _session_id() -> str | None:
    try:
        result = _run(["rex", "ls", "--json"])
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


def _ensure_session() -> str:
    target = _session_id()
    if target is None:
        _run(["rex", "new", SESSION, "--json"])
        target = _session_id()  # inspect after a timeout before retrying creation
    if target is None:
        raise RuntimeError(f"cannot find or create the Rex session {SESSION}")
    return target


def launch_tab(title: str, spec_path: str) -> None:
    """Open a non-focused tab that runs the launcher. Raises on any Rex failure."""
    with _LOCK:
        target = _ensure_session()
        result = _run(
            [
                "rex", "window", "new", "-s", target, title,
                "--shell=none", "--focus=false", "--json", "--",
                sys.executable, "-I", "-m", "pi_factory.launch", spec_path,
            ]
        )  # fmt: skip
    if result.returncode != 0:
        raise RuntimeError(f"rex window new failed: {(result.stderr or result.stdout)[:200]}")


def open_board_tab(session_id: str, url: str) -> None:
    ladybird = shutil.which("ladybird") or shutil.which(
        "/Applications/Ladybird.app/Contents/MacOS/Ladybird"
    )
    if not ladybird:
        raise RuntimeError("Ladybird not found; install Ladybird.app or put ladybird on PATH")
    result = _run(
        [
            "rex", "window", "new", "-s", session_id, "Board", "--shell=none", "--",
            ladybird, "--headless=terminal", "--device-pixel-ratio=1.5", "--temporary-profile", url,
        ]
    )  # fmt: skip
    if result.returncode != 0:
        raise RuntimeError(f"rex window new failed: {(result.stderr or result.stdout)[:200]}")


def focus_tab(title: str) -> bool:
    target = _session_id()
    if target is None:
        return False
    try:
        return _run(["rex", "window", "focus", "-s", target, title]).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def close_tab(title: str) -> None:
    target = _session_id()
    if target is not None:
        try:
            _run(["rex", "window", "close", "-s", target, title])
        except (OSError, subprocess.SubprocessError):
            pass
