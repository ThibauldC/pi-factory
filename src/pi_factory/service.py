"""Wire the real adapters together and run the factory service."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Any

from . import logs, preflight
from .codehost.github import GitHub
from .config import FactoryConfig
from .dashboard import Dashboard
from .gitops import GitOps
from .phases.common import Deps
from .runs import RunStore
from .scheduler import Scheduler, install_signal_handlers
from .secrets import Secrets
from .tracker.github import GitHubTracker
from .tracker.local import LocalTracker


@dataclass
class Services:
    deps: Deps
    secrets: Secrets


def build_services(cfg: FactoryConfig, secrets: Secrets, **overrides: Any) -> Services:
    """Real adapters. ``github_api_url`` exists only so tests can point at a fake."""
    api_url = overrides.get("github_api_url") or cfg.github.api_url
    if cfg.mode == "local":

        class NoCodeHost:
            def check_access(self, repo):
                return None

            def default_branch(self, repo):
                return repo.base_branch

            def find_open_pr(self, repo, branch):
                return None

            def create_pr(self, *args):
                raise RuntimeError("PRs are disabled in local mode")

            def update_pr(self, *args):
                raise RuntimeError("PRs are disabled in local mode")

            def is_mergeable(self, *args):
                return None

        tracker = LocalTracker(cfg.state_root / "tasks.sqlite3")
        codehost = NoCodeHost()
        git = GitOps(cfg)
    else:
        tracker = GitHubTracker(cfg, secrets, api_url=api_url)
        codehost = GitHub(secrets, api_url=api_url)
        git = GitOps(cfg, token=secrets.github_token)
    runs = RunStore(cfg.runs_dir, cfg.archive_dir)
    return Services(Deps(cfg, tracker, codehost, git, runs), secrets)


def report(results: list[preflight.CheckResult], out=None) -> bool:
    out = out or sys.stdout
    ok = True
    for r in results:
        print(f"[{'ok' if r.ok else 'FAIL'}] {r.name}: {r.detail}", file=out)
        ok = ok and r.ok
    return ok


def run_service(services: Services) -> int:
    """Preflight, then recovery + scheduling + dashboard until SIGTERM/SIGINT."""
    deps = services.deps
    cfg = deps.config
    results = preflight.run_checks(cfg, services.secrets, deps.tracker, deps.codehost)
    for r in results:
        logs.event("preflight", check=r.name, ok=r.ok, detail=r.detail)
    if not all(r.ok for r in results):
        return 1
    scheduler = Scheduler(deps)
    dashboard = Dashboard(scheduler, deps.runs, cfg).start() if cfg.mode == "github" else None
    install_signal_handlers(scheduler)
    logs.event(
        "factory_started",
        repos=",".join(cfg.repos),
        dashboard=(f"{cfg.dashboard.host}:{dashboard.port}" if dashboard else "disabled"),
        max_concurrent=cfg.max_concurrent,
    )
    try:
        scheduler.run_forever()  # recovery of interrupted runs happens in the first poll
    finally:
        logs.event("factory_stopping")
        scheduler.stop()
        if dashboard:
            dashboard.stop()
    logs.event("factory_stopped")
    return 0
