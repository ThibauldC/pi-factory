"""Per-project code host for the local board: only ``pr`` projects have one."""

from __future__ import annotations

from ..config import RepoConfig
from .base import CodeHost


class LocalCodeHosts:
    """Routes each call to the adapter of the project's PR provider. Projects that use
    ``local`` or ``push`` never reach a provider: calls answer "no PR" without a request."""

    def __init__(self, hosts: dict[str, CodeHost]):
        self.hosts = hosts

    def _host(self, repo: RepoConfig) -> CodeHost | None:
        return self.hosts.get(repo.pr_provider) if repo.publish == "pr" else None

    def check_access(self, repo):
        host = self._host(repo)
        return host.check_access(repo) if host else None

    def default_branch(self, repo):
        host = self._host(repo)
        return host.default_branch(repo) if host else repo.base_branch

    def find_open_pr(self, repo, branch):
        host = self._host(repo)
        return host.find_open_pr(repo, branch) if host else None

    def create_pr(self, repo, *args):
        host = self._host(repo)
        if host is None:
            raise RuntimeError("this project does not publish pull requests")
        return host.create_pr(repo, *args)

    def update_pr(self, repo, *args):
        host = self._host(repo)
        if host is None:
            raise RuntimeError("this project does not publish pull requests")
        return host.update_pr(repo, *args)

    def is_mergeable(self, repo, number):
        host = self._host(repo)
        return host.is_mergeable(repo, number) if host else None

    def pr_state(self, repo, number):
        host = self._host(repo)
        return host.pr_state(repo, number) if host else "open"
