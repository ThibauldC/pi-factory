"""Command line entry point: ``pi-factory run`` and ``pi-factory check``."""

from __future__ import annotations

import argparse
import socket
import subprocess
import sys
import time
from typing import Any

from . import logs, preflight, rex
from .config import ConfigError, load_config
from .secrets import SecretsError, load_secrets
from .service import build_services, report, run_service


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pi-factory",
        description="Turn GitHub issues into reviewed pull requests by driving pi.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("run", "run the factory (preflight checks first)"),
        ("check", "run the preflight checks and exit"),
        ("board", "open the local task board"),
    ):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--config", default=None, help="path to factory.toml")
        p.add_argument("--secrets", default=None, help="path to secrets.env")
        if name == "board":
            p.add_argument("--rex-session", help="open a Ladybird tab in this Rex session")
    return parser


def _wait_for_board(host: str, port: int) -> None:
    deadline = time.monotonic() + 10
    while True:
        try:
            with socket.create_connection((host, port), timeout=0.5):
                return
        except OSError as exc:
            if time.monotonic() >= deadline:
                raise RuntimeError("board did not start; check the Factory tab") from exc
            time.sleep(0.1)


def main(argv: list[str] | None = None, **service_overrides: Any) -> int:
    args = build_parser().parse_args(argv)
    logs.setup_logging()
    try:
        cfg = load_config(args.config)
        needs_secrets = cfg.mode == "github" or (
            args.command != "board" and any(r.publish == "pr" for r in cfg.repos.values())
        )  # the board opener and local-only/push-only boards never read the secrets file
        secrets = load_secrets(args.secrets) if needs_secrets else None
    except (ConfigError, SecretsError) as exc:
        print(f"pi-factory: {exc}", file=sys.stderr)
        return 1
    if args.command == "board":
        if cfg.mode != "local":
            print("pi-factory: board requires factory.mode = 'local'", file=sys.stderr)
            return 1
        host, port = cfg.dashboard.host, cfg.dashboard.port
        url_host = f"[{host}]" if ":" in host else host
        url = f"http://{url_host}:{port}/"
        print(url, flush=True)
        if args.rex_session:
            try:
                _wait_for_board(host, port)
                rex.open_board_tab(args.rex_session, url)
            except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                print(f"pi-factory: {exc}", file=sys.stderr)
                return 1
        else:
            import webbrowser

            webbrowser.open(url)
        return 0
    services = build_services(cfg, secrets, **service_overrides)
    if args.command == "check":
        deps = services.deps
        results = preflight.run_checks(cfg, secrets, deps.tracker, deps.codehost, git=deps.git)
        return 0 if report(results) else 1
    return run_service(services)


if __name__ == "__main__":
    raise SystemExit(main())
