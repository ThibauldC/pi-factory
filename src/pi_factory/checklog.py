"""A bounded, redacted log file for check and setup output (local mode)."""

from __future__ import annotations

import re
from pathlib import Path

from .secrets import redact


def clean(text: str) -> str:
    text = redact(text)
    return re.sub(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))", "", text)


class CheckLog:
    LIMIT = 1024 * 1024  # newest output wins

    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)

    def append(self, text: str) -> None:
        try:
            with self.path.open("ab") as f:
                f.write(clean(text + "\n").encode("utf-8", "replace"))
            size = self.path.stat().st_size
            if size > self.LIMIT:
                marker = b"[log truncated]\n"
                with self.path.open("rb") as f:
                    f.seek(size - (self.LIMIT - len(marker)))
                    tail = f.read()
                self.path.write_bytes(marker + tail)
        except OSError:
            pass

    def tail(self, lines: int = 200) -> list[str]:
        try:
            return self.path.read_text("utf-8", "replace").splitlines()[-lines:]
        except OSError:
            return []
