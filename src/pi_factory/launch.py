"""Start interactive pi from a private launch spec (design D7).

Run as ``python -I -m pi_factory.launch <spec>`` inside a Rex pane. The 0600 spec holds the
argv, cwd and scrubbed environment; it is deleted before pi starts, so no environment value
sits on a command line or on disk while pi runs.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def main(spec_path: str) -> None:
    path = Path(spec_path)
    spec = json.loads(path.read_text())
    path.unlink()
    env = dict(spec["env"])
    for name in ("TERM", "COLORTERM"):
        if name in os.environ:
            env[name] = os.environ[name]
    os.chdir(spec["cwd"])
    os.execve(spec["argv"][0], spec["argv"], env)


if __name__ == "__main__":
    main(sys.argv[1])
