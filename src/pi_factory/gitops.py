"""Git operations: bare cached clones, per-issue worktrees, bot commits, scoped pushes (D5).

The GitHub token reaches git only through an inline credential helper that reads it from an
environment variable set on that one git child process. It is never written into a remote
URL, ``.git/config`` or a worktree file. Factory git commands also run with hooks disabled,
so nothing planted in the shared repository can run with the token in its environment.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

from . import logs
from .childenv import build_child_env
from .config import FactoryConfig, RepoConfig
from .naming import issue_ref
from .secrets import RedactedError

TOKEN_ENV = "PI_FACTORY_GIT_TOKEN"
# Reads the token from the environment at call time; contains no secret itself.
CREDENTIAL_HELPER = f'!f() {{ echo username=x-access-token; echo "password=${TOKEN_ENV}"; }}; f'
GIT_TIMEOUT = 600.0
PUBLISH_NAMESPACE = "local-factory/"  # reserved for one board per remote


class GitError(RedactedError):
    pass


class GitOps:
    def __init__(
        self,
        config: FactoryConfig,
        token: Callable[[], str] | None = None,
        runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    ):
        self.config = config
        self._token = token
        self._run = runner or subprocess.run

    # -- paths -----------------------------------------------------------------------------
    def bare_path(self, repo: RepoConfig) -> Path:
        return self.config.repos_root / f"{repo.key}.git"

    def worktree_path(self, repo: RepoConfig, number: int | str) -> Path:
        """``<worktree_root>/<repo key>/<issue number>``."""
        return self.config.worktree_root / repo.key / str(number)

    # -- running git -----------------------------------------------------------------------
    def _env(self, with_token: bool) -> dict[str, str]:
        env = build_child_env()
        env["GIT_TERMINAL_PROMPT"] = "0"
        env["GIT_CONFIG_NOSYSTEM"] = "1"
        if with_token and self._token is not None:
            env[TOKEN_ENV] = self._token()
        # Local publishing uses the operator's own non-interactive Git/SSH setup, never a secret
        # of ours: the agent socket is a path, and BatchMode keeps ssh from prompting.
        if "SSH_AUTH_SOCK" in os.environ:
            env["SSH_AUTH_SOCK"] = os.environ["SSH_AUTH_SOCK"]
        env.setdefault("GIT_SSH_COMMAND", "ssh -o BatchMode=yes")
        return env

    def git(
        self,
        cwd: Path | None,
        *args: str,
        network: bool = False,
        identity: bool = False,
        check: bool = True,
        timeout: float = GIT_TIMEOUT,
    ) -> subprocess.CompletedProcess[str]:
        cmd = ["git", "-c", "core.hooksPath=/dev/null"]
        if network and self._token is not None:
            cmd += ["-c", "credential.helper=", "-c", f"credential.helper={CREDENTIAL_HELPER}"]
        if identity:
            cmd += [
                "-c",
                f"user.name={self.config.github.bot_name}",
                "-c",
                f"user.email={self.config.github.bot_email}",
            ]
        cmd += list(args)
        try:
            proc = self._run(
                cmd,
                cwd=cwd,
                env=self._env(network),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise GitError(f"git {args[0]} timed out after {timeout:g}s") from exc
        except OSError as exc:
            raise GitError(f"cannot run git: {exc.strerror or exc}") from exc
        if check and proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()[-600:]
            raise GitError(f"git {args[0]} failed ({proc.returncode}): {detail}")
        return proc

    # -- clone cache -----------------------------------------------------------------------
    def ensure_clone(self, repo: RepoConfig) -> Path:
        """Create the bare cache if needed, then fetch every remote branch into
        ``refs/remotes/origin/*``."""
        bare = self.bare_path(repo)
        if not (bare / "HEAD").exists():
            # init + remote add (not `clone --bare`) so no stale local heads are copied: remote
            # branches live only in refs/remotes/origin/*, local heads are the issue branches.
            bare.parent.mkdir(parents=True, exist_ok=True)
            self.git(None, "init", "--bare", "--quiet", str(bare))
            self.git(bare, "remote", "add", "origin", repo.url)
        self.fetch(repo)
        return bare

    def base_ref(self, repo: RepoConfig) -> str:
        """The ref new task branches start from: the publishing remote's base in its own
        namespace for publishing projects, else the cache origin's."""
        if repo.publish != "local":
            return f"refs/publish/{repo.base_branch}"
        return f"refs/remotes/origin/{repo.base_branch}"

    def fetch(self, repo: RepoConfig) -> None:
        bare = self.bare_path(repo)
        self.git(bare, "fetch", "--quiet", "--prune", "origin", network=True)
        if repo.publish != "local":
            ref = f"refs/heads/{repo.base_branch}:{self.base_ref(repo)}"
            self.git(
                bare, "fetch", "--quiet", "--no-tags", repo.publish_url, f"+{ref}", network=True
            )

    def check_destination(self, repo: RepoConfig) -> str | None:
        """None when the publishing remote answers and has the base branch, else a problem."""
        proc = self.git(
            None, "ls-remote", "--heads", repo.publish_url, f"refs/heads/{repo.base_branch}",
            network=True, check=False, timeout=60,
        )  # fmt: skip
        if proc.returncode != 0:
            return f"cannot reach {repo.publish_url}: {(proc.stderr or '').strip()[-300:]}"
        if not proc.stdout.strip():
            return f"base branch '{repo.base_branch}' not found in {repo.publish_url}"
        return None

    def has_ref(self, bare: Path, ref: str) -> bool:
        return self.git(bare, "rev-parse", "--verify", "--quiet", ref, check=False).returncode == 0

    # -- worktrees -------------------------------------------------------------------------
    def ensure_worktree(self, repo: RepoConfig, number: int | str, branch: str) -> Path:
        """Return the issue's worktree, creating it (and the branch) when needed."""
        bare = self.ensure_clone(repo)
        wt = self.worktree_path(repo, number)
        base_ref = self.base_ref(repo)
        if not self.has_ref(bare, base_ref):
            raise GitError(
                f"base branch '{repo.base_branch}' not found in {repo.publish_url or repo.url}"
            )
        if (wt / ".git").exists():
            self._advance_untouched_branch(wt, base_ref)
            return wt
        wt.parent.mkdir(parents=True, exist_ok=True)
        self.git(bare, "worktree", "prune")
        if self.has_ref(bare, f"refs/heads/{branch}"):
            self.git(bare, "worktree", "add", "--quiet", str(wt), branch)
        elif self.has_ref(bare, f"refs/remotes/origin/{branch}"):
            self.git(bare, "worktree", "add", "--quiet", "-b", branch, str(wt), f"origin/{branch}")
        else:
            self.git(bare, "worktree", "add", "--quiet", "-b", branch, str(wt), base_ref)
        logs.event("worktree_ready", issue_ref(repo.key, int(number)), path=wt, branch=branch)
        return wt

    def _advance_untouched_branch(self, wt: Path, base_ref: str) -> None:
        """A branch with no commits of its own and a clean tree follows the latest base."""
        ahead = self.git(wt, "rev-list", "--count", f"{base_ref}..HEAD").stdout.strip()
        if ahead == "0" and not self.status(wt):
            self.git(wt, "reset", "--hard", "--quiet", base_ref)

    def remove_worktree(self, repo: RepoConfig, number: int | str, branch: str) -> None:
        bare = self.bare_path(repo)
        wt = self.worktree_path(repo, number)
        if bare.exists():
            self.git(bare, "worktree", "remove", "--force", str(wt), check=False)
        shutil.rmtree(wt, ignore_errors=True)
        if bare.exists():
            self.git(bare, "worktree", "prune", check=False)
            if branch:
                self.git(bare, "branch", "-D", branch, check=False)

    # -- working tree state ----------------------------------------------------------------
    def status(self, wt: Path) -> str:
        return self.git(wt, "status", "--porcelain").stdout.strip()

    def discard_changes(self, wt: Path) -> None:
        self.git(wt, "reset", "--hard", "--quiet")
        self.git(wt, "clean", "-fdq")

    def head(self, wt: Path) -> str:
        return self.git(wt, "rev-parse", "HEAD").stdout.strip()

    def commits_ahead(self, wt: Path, repo: RepoConfig) -> int:
        base = self.base_ref(repo)
        return int(self.git(wt, "rev-list", "--count", f"{base}..HEAD").stdout.strip() or 0)

    def diff_from_base(self, wt: Path, repo: RepoConfig) -> str:
        """Everything the branch changes against the base: commits plus the working tree,
        new files included (marked intent-to-add, which the next commit picks up anyway)."""
        self.git(wt, "add", "-A", "-N")
        base = self.git(wt, "merge-base", self.base_ref(repo), "HEAD").stdout.strip()
        return self.git(wt, "diff", base).stdout

    # -- commit and push -------------------------------------------------------------------
    def commit_all(self, wt: Path, message: str) -> bool:
        """Commit every change as the bot. Returns False when there was nothing to commit
        (which also makes replaying a crashed commit step safe)."""
        if not self.status(wt):
            return False
        self.git(wt, "add", "-A")
        self.git(wt, "commit", "--quiet", "--no-gpg-sign", "-m", message, identity=True)
        return True

    def push_branch(
        self, repo: RepoConfig, wt: Path, branch: str, *, attempted: bool = True
    ) -> None:
        """Push the issue branch. Only that ref is named; the base branch is refused and
        nothing is ever forced. A publishing project pushes to its explicit destination;
        ``attempted`` is false on first publication, when an occupied remote ref is refused."""
        if branch == repo.base_branch or not branch or branch.startswith("-"):
            raise GitError(f"refusing to push '{branch}': never push to the base branch")
        ref = f"refs/heads/{branch}"
        if repo.publish == "local":
            self.git(wt, "push", "--quiet", "origin", f"{ref}:{ref}", network=True)
            return
        if (
            not branch.startswith(PUBLISH_NAMESPACE)
            or self.git(None, "check-ref-format", ref, check=False).returncode
        ):
            raise GitError(f"refusing to publish '{branch}': not a valid task branch")
        remote = self.remote_sha(repo, ref)
        if remote and not attempted and remote != self.git(wt, "rev-parse", ref).stdout.strip():
            raise GitError(f"the remote already has {ref}; it is not from an earlier attempt")
        self.git(wt, "push", "--quiet", repo.publish_url, f"{ref}:{ref}", network=True)

    def remote_sha(self, repo: RepoConfig, ref: str) -> str:
        out = self.git(None, "ls-remote", repo.publish_url, ref, network=True).stdout.split()
        return out[0] if out else ""

    def delete_remote_branch(self, repo: RepoConfig, branch: str) -> None:
        """Delete the task branch from the publishing remote, once the task is Done. Only a
        ``local-factory/*`` branch whose remote tip equals the cached local branch is deleted:
        a branch someone else advanced is left alone."""
        ref = f"refs/heads/{branch}"
        if repo.publish == "local" or not branch.startswith(PUBLISH_NAMESPACE):
            raise GitError(f"refusing to delete '{branch}'")
        bare = self.bare_path(repo)
        local = self.git(bare, "rev-parse", "--verify", "--quiet", ref, check=False).stdout.strip()
        remote = self.remote_sha(repo, ref)
        if not remote:
            return  # already gone (for example, deleted when the PR merged)
        if remote != local:
            raise GitError(f"the remote {ref} differs from the local branch; not deleting it")
        self.git(bare, "push", "--quiet", repo.publish_url, f":{ref}", network=True)
