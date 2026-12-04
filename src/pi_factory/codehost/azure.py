"""Azure Repos (Azure DevOps Services, dev.azure.com) implementation of :class:`CodeHost`.

Only the PR operations the local publisher needs. The PAT goes in a Basic header to
``dev.azure.com`` only; cross-origin redirects are refused by the shared opener.
"""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from ..config import RepoConfig
from ..githubapi import OPENER
from ..secrets import Secrets
from .base import CodeHostError, PullRequest

API = "api-version=7.1"
MAX_DESCRIPTION = 4000  # Azure rejects longer PR descriptions


class AzureRepos:
    def __init__(
        self, secrets: Secrets, *, base_url: str = "https://dev.azure.com", timeout: float = 30.0
    ):
        self.secrets = secrets
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _prefix(self, repo: RepoConfig) -> str:
        org, project, name = repo.azure  # type: ignore[misc]
        return f"/{org}/{project}/_apis/git/repositories/{name}"

    def _request(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        sep = "&" if "?" in path else "?"
        token = base64.b64encode(f":{self.secrets.azure_devops_pat()}".encode()).decode()
        req = urllib.request.Request(
            f"{self.base_url}{path}{sep}{API}",
            data=json.dumps(body).encode() if body is not None else None,
            method=method,
            headers={
                "Authorization": f"Basic {token}",
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": "pi-factory",
            },
        )
        where = f"{method} {path.split('?')[0]}"
        try:
            with OPENER.open(req, timeout=self.timeout) as resp:
                text = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            kind = (
                "access" if exc.code in (401, 403, 404)
                else "transient" if exc.code >= 500 or exc.code == 429
                else "other"
            )  # fmt: skip
            raise CodeHostError(f"Azure DevOps HTTP {exc.code} on {where}", kind) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise CodeHostError(f"Azure DevOps request failed: {exc}", "transient") from exc
        try:
            # a sign-in redirect page (HTML) means the PAT was not accepted
            return json.loads(text or "null")
        except ValueError as exc:
            raise CodeHostError(f"Azure DevOps answered {where} without JSON", "access") from exc

    def _pr(self, repo: RepoConfig, node: dict[str, Any]) -> PullRequest:
        org, project, name = repo.azure  # type: ignore[misc]
        number = int(node["pullRequestId"])
        return PullRequest(
            number=number,
            url=f"{self.base_url}/{org}/{project}/_git/{name}/pullrequest/{number}",
            head=str(node.get("sourceRefName", "")).removeprefix("refs/heads/"),
            base=str(node.get("targetRefName", "")).removeprefix("refs/heads/"),
            title=node.get("title", ""),
        )

    # -- CodeHost protocol -----------------------------------------------------------------
    def check_access(self, repo: RepoConfig) -> str | None:
        try:
            self._request("GET", self._prefix(repo))
        except CodeHostError as exc:
            if exc.kind == "access":
                return f"the Azure DevOps PAT cannot access {repo.publish_url}: {exc}"
            raise
        return None

    def default_branch(self, repo: RepoConfig) -> str:
        node = self._request("GET", self._prefix(repo)) or {}
        return str(node.get("defaultBranch", "")).removeprefix("refs/heads/")

    def find_open_pr(self, repo: RepoConfig, branch: str) -> PullRequest | None:
        query = urllib.parse.urlencode(
            {
                "searchCriteria.status": "active",
                "searchCriteria.sourceRefName": f"refs/heads/{branch}",
                "searchCriteria.targetRefName": f"refs/heads/{repo.base_branch}",
            }
        )
        nodes = (self._request("GET", f"{self._prefix(repo)}/pullrequests?{query}") or {}).get(
            "value"
        ) or []
        return self._pr(repo, nodes[0]) if nodes else None

    def create_pr(self, repo: RepoConfig, branch: str, title: str, body: str) -> PullRequest:
        existing = self.find_open_pr(repo, branch)
        if existing:
            return existing
        node = self._request(
            "POST",
            f"{self._prefix(repo)}/pullrequests",
            {
                "sourceRefName": f"refs/heads/{branch}",
                "targetRefName": f"refs/heads/{repo.base_branch}",
                "title": title,
                "description": body[:MAX_DESCRIPTION],
            },
        )
        return self._pr(repo, node)

    def update_pr(self, repo: RepoConfig, number: int, body: str, title: str | None = None) -> None:
        fields: dict[str, Any] = {"description": body[:MAX_DESCRIPTION]}
        if title is not None:
            fields["title"] = title
        self._request("PATCH", f"{self._prefix(repo)}/pullrequests/{number}", fields)

    def pr_state(self, repo: RepoConfig, number: int) -> str:
        node = self._request("GET", f"{self._prefix(repo)}/pullrequests/{number}") or {}
        return {"completed": "merged", "abandoned": "closed"}.get(node.get("status"), "open")

    def is_mergeable(self, repo: RepoConfig, number: int) -> bool | None:
        node = self._request("GET", f"{self._prefix(repo)}/pullrequests/{number}") or {}
        return {"succeeded": True, "conflicts": False}.get(node.get("mergeStatus"))
