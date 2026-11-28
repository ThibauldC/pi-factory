"""Typed factory configuration with strict TOML validation.

Every setting has the default given in the specs. Unknown keys, missing required keys,
wrong types and an empty repository list are all errors, and each error names the
offending key by its full dotted path (for example ``repos.pi-relay.chekcs``).
"""

from __future__ import annotations

import os
import re
import tomllib
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_CONFIG_PATH = "~/.config/pi-factory/factory.toml"
DEFAULT_DESIGN_TOOLS = ("read", "grep", "find", "ls")

_MISSING: Any = object()


class ConfigError(Exception):
    """The configuration file is invalid. The message names the offending key."""


DEFAULT_API_URL = "https://api.github.com"
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
KEY_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


@dataclass(frozen=True)
class GitHubConfig:
    """The one GitHub identity: the owner is who gets assigned at gates; the bot is the
    machine account that comments, pushes and opens PRs."""

    owner: str
    api_url: str = DEFAULT_API_URL
    bot_name: str = "pi-factory-bot"
    bot_email: str = "pi-factory-bot@users.noreply.github.com"


@dataclass(frozen=True)
class DashboardConfig:
    host: str = "127.0.0.1"
    port: int = 8787


@dataclass(frozen=True)
class PhaseSettings:
    """Per-phase settings; ``None`` means "use pi's own default"."""

    model: str | None = None
    thinking: str | None = None


@dataclass(frozen=True)
class DesignConfig:
    timeout_seconds: float = 15 * 60
    tools: tuple[str, ...] = DEFAULT_DESIGN_TOOLS
    settings: PhaseSettings = field(default_factory=PhaseSettings)


@dataclass(frozen=True)
class BuildConfig:
    timeout_seconds: float = 45 * 60
    command_timeout_seconds: float = 20 * 60
    repair_rounds: int = 2
    settings: PhaseSettings = field(default_factory=PhaseSettings)


@dataclass(frozen=True)
class ReviewConfig:
    """The independent reviewer: a fresh read-only pi session per review, at most
    ``max_rounds`` per build round (0 turns the review off)."""

    max_rounds: int = 3
    timeout_seconds: float = 20 * 60
    tools: tuple[str, ...] = DEFAULT_DESIGN_TOOLS
    settings: PhaseSettings = field(default_factory=PhaseSettings)


@dataclass(frozen=True)
class RepoConfig:
    key: str
    repo: str  # "owner/name"
    url: str  # clone URL
    checks: tuple[str, ...]
    local_path: Path | None = None
    base_branch: str = "main"
    setup: str | None = None
    env_passthrough: tuple[str, ...] = ()
    design: PhaseSettings = field(default_factory=PhaseSettings)
    build: PhaseSettings = field(default_factory=PhaseSettings)
    review: PhaseSettings = field(default_factory=PhaseSettings)
    review_max_rounds: int | None = None  # overrides [review].max_rounds for this repo
    review_advisory: bool = False  # unresolved review findings go in the PR, not a block
    publish: str = "local"  # local mode only: "local", "push" or "pr"
    publish_url: str | None = None
    pr_provider: str = ""  # "github" or "azure" for publish = "pr"
    azure: tuple[str, str, str] | None = None  # (organization, project, repository)

    @property
    def owner(self) -> str:
        return self.repo.split("/", 1)[0]

    @property
    def name(self) -> str:
        return self.repo.split("/", 1)[1]


@dataclass(frozen=True)
class FactoryConfig:
    github: GitHubConfig
    repos: dict[str, RepoConfig]
    mode: str = "github"
    dashboard: DashboardConfig = field(default_factory=DashboardConfig)
    design: DesignConfig = field(default_factory=DesignConfig)
    build: BuildConfig = field(default_factory=BuildConfig)
    review: ReviewConfig = field(default_factory=ReviewConfig)
    poll_interval_seconds: float = 120.0
    max_concurrent: int = 2
    pi_path: Path = field(default_factory=lambda: Path("~/.pi/agent/bin/pi").expanduser())
    state_root: Path = field(default_factory=lambda: Path("~/factory/state").expanduser())
    worktree_root: Path = field(default_factory=lambda: Path("~/factory/worktrees").expanduser())
    repos_root: Path = field(default_factory=lambda: Path("~/factory/repos").expanduser())
    retention_days: float = 7.0
    min_free_disk_bytes: int = 2 * 1024**3

    @property
    def runs_dir(self) -> Path:
        return self.state_root / "runs"

    @property
    def archive_dir(self) -> Path:
        return self.state_root / "archive"

    def phase_settings(self, repo_key: str, phase: str) -> PhaseSettings:
        """Resolve model and thinking: repo+phase override, then global phase, then pi default."""
        if phase not in ("design", "build", "review"):
            raise ValueError(f"unknown phase {phase!r}")
        repo = getattr(self.repos[repo_key], phase)
        glob = getattr(self, phase).settings
        return PhaseSettings(
            model=repo.model or glob.model,
            thinking=repo.thinking or glob.thinking,
        )


class _Table:
    """Reads keys from a TOML table and reports whatever is left over as unknown."""

    def __init__(self, data: Any, path: str):
        if not isinstance(data, dict):
            raise ConfigError(f"{path or 'config'} must be a table")
        self.data = data
        self.path = path
        self.seen: set[str] = set()

    def _full(self, key: str) -> str:
        return f"{self.path}.{key}" if self.path else key

    def get(self, key: str, kind: str, default: Any = _MISSING) -> Any:
        self.seen.add(key)
        if key not in self.data:
            if default is _MISSING:
                raise ConfigError(f"missing required key {self._full(key)}")
            return default
        return _check_type(self._full(key), self.data[key], kind)

    def table(self, key: str, required: bool = False) -> _Table:
        self.seen.add(key)
        if key not in self.data:
            if required:
                raise ConfigError(f"missing required table {self._full(key)}")
            return _Table({}, self._full(key))
        return _Table(self.data[key], self._full(key))

    def done(self) -> None:
        unknown = sorted(set(self.data) - self.seen)
        if unknown:
            raise ConfigError(f"unknown key {self._full(unknown[0])}")


def _check_type(path: str, value: Any, kind: str) -> Any:
    ok: bool
    if kind == "str":
        ok = isinstance(value, str) and value != ""
    elif kind == "int":
        ok = isinstance(value, int) and not isinstance(value, bool)
    elif kind == "bool":
        ok = isinstance(value, bool)
    elif kind == "number":
        ok = isinstance(value, int | float) and not isinstance(value, bool)
    elif kind == "strlist":
        ok = isinstance(value, list) and all(isinstance(v, str) and v for v in value)
    else:  # pragma: no cover - programming error
        raise AssertionError(kind)
    if not ok:
        article = {
            "str": "a non-empty string",
            "int": "an integer",
            "number": "a number",
            "bool": "true or false",
        }.get(kind, "a list of non-empty strings")
        raise ConfigError(f"{path} must be {article}")
    return value


def _positive(path: str, value: float) -> float:
    if value <= 0:
        raise ConfigError(f"{path} must be greater than zero")
    return value


def _path(value: str) -> Path:
    return Path(os.path.expanduser(value))


def _phase_settings(t: _Table) -> PhaseSettings:
    settings = PhaseSettings(
        model=t.get("model", "str", None), thinking=t.get("thinking", "str", None)
    )
    return settings


def _parse_listen(value: str, path: str) -> tuple[str, int]:
    host, sep, port_s = value.rpartition(":")
    if not sep or not host or not port_s.isdigit() or not 0 < int(port_s) < 65536:
        raise ConfigError(f"{path} must look like 127.0.0.1:8787")
    host = host.strip("[]")
    if not (host == "localhost" or host == "::1" or host.startswith("127.")):
        raise ConfigError(f"{path} must be a loopback address (got {host}); use tailscale serve")
    return host, int(port_s)


PUBLISH_POLICIES = ("local", "push", "pr")
_SCP_RE = re.compile(r"^([A-Za-z0-9_.-]+)@([A-Za-z0-9.-]+):(?!//)(.+)$")


def parse_remote(url: str) -> tuple[str, list[str]]:
    """Validate a non-interactive HTTPS or SSH Git remote. Returns ``(host, path parts)``.
    Raises ValueError with the reason. Credentials in the URL are always rejected."""
    if url.startswith("-") or any(c.isspace() or ord(c) < 32 for c in url):
        raise ValueError("is not a valid Git remote URL")
    m = _SCP_RE.match(url)
    if m:
        host, path = m.group(2).lower(), m.group(3)
    else:
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("https", "ssh") or not parts.hostname:
            raise ValueError("must be an https:// or ssh:// URL or user@host:path")
        if parts.query or parts.fragment or parts.password is not None:
            raise ValueError("must not contain credentials, a query or a fragment")
        host, path = parts.hostname.lower(), parts.path
        if parts.username and not (
            parts.scheme == "ssh"
            or (host == "dev.azure.com" and parts.username == path.strip("/").split("/")[0])
        ):
            raise ValueError("must not contain credentials")  # tokens are often the username
    path = path.strip("/").removesuffix(".git").strip("/")
    segments = path.split("/") if path else []
    if not segments or any(p in ("", ".", "..") for p in segments):
        raise ValueError("must name a repository path")
    return host, segments


def _pr_target(url: str) -> tuple[str, str, tuple[str, str, str] | None]:
    """``(provider, "owner/name", azure identity)`` for a supported PR remote."""
    host, seg = parse_remote(url)
    if host == "github.com" and len(seg) == 2 and REPO_RE.match("/".join(seg)):
        return "github", "/".join(seg), None
    if host == "dev.azure.com" and len(seg) == 4 and seg[2] == "_git":
        return "azure", "", (seg[0], seg[1], seg[3])
    if host == "ssh.dev.azure.com" and len(seg) == 4 and seg[0] == "v3":
        return "azure", "", (seg[1], seg[2], seg[3])
    raise ValueError("is not a GitHub.com or Azure DevOps Services (dev.azure.com) repository")


def _parse_repo(key: str, data: Any, mode: str = "github") -> RepoConfig:
    t = _Table(data, f"repos.{key}")
    if not KEY_RE.match(key):
        raise ConfigError(f"repos.{key}: the repository key may only use letters, digits, _ . -")
    local_path = _path(t.get("local_path", "str", "")) if "local_path" in t.data else None
    if local_path is not None and (not local_path.is_dir() or not (local_path / ".git").exists()):
        raise ConfigError(f"repos.{key}.local_path must be an existing git repository")
    repo = t.get("repo", "str", key if mode == "local" else _MISSING)
    if mode != "local" and not REPO_RE.match(repo):
        raise ConfigError(f"repos.{key}.repo must look like owner/name (got {repo!r})")
    if mode == "local" and local_path is None:
        raise ConfigError(f"repos.{key}.local_path is required in local mode")
    if mode == "local" and "url" in t.data:
        raise ConfigError(f"repos.{key}.url is not allowed in local mode; use local_path")
    url = t.get(
        "url", "str", str(local_path) if mode == "local" else f"https://github.com/{repo}.git"
    )
    base_branch = t.get("base_branch", "str", "main")
    publish, publish_url, pr_provider, azure = "local", None, "", None
    if mode == "local":
        publish = t.get("publish", "str", "local")
        publish_url = t.get("publish_url", "str", None)
        if publish not in PUBLISH_POLICIES:
            raise ConfigError(f"repos.{key}.publish must be 'local', 'push' or 'pr'")
        if publish == "local" and publish_url:
            raise ConfigError(f"repos.{key}.publish_url is not allowed when publish = 'local'")
        if publish != "local":
            if not publish_url:
                raise ConfigError(f"repos.{key}.publish_url is required when publish = '{publish}'")
            try:
                if publish == "pr":
                    pr_provider, pr_repo, azure = _pr_target(publish_url)
                    repo = pr_repo or repo
                else:
                    parse_remote(publish_url)
            except ValueError as exc:
                raise ConfigError(f"repos.{key}.publish_url {exc}") from exc
    setup = t.get("setup", "str", None)
    checks = t.get("checks", "strlist")
    env_passthrough = t.get("env_passthrough", "strlist", [])
    dt, bt, vt = t.table("design"), t.table("build"), t.table("review")
    design, build, review = _phase_settings(dt), _phase_settings(bt), _phase_settings(vt)
    review_max_rounds = vt.get("max_rounds", "int", None)
    if review_max_rounds is not None and review_max_rounds < 0:
        raise ConfigError(f"repos.{key}.review.max_rounds must not be negative")
    review_advisory = vt.get("advisory", "bool", False)
    dt.done()
    bt.done()
    vt.done()
    t.done()
    if not checks:
        raise ConfigError(
            f"repository '{key}' needs at least one check command (repos.{key}.checks is empty)"
        )
    return RepoConfig(
        key=key,
        repo=repo,
        url=url,
        checks=tuple(checks),
        local_path=local_path,
        base_branch=base_branch,
        setup=setup,
        env_passthrough=tuple(env_passthrough),
        design=design,
        build=build,
        review=review,
        review_max_rounds=review_max_rounds,
        review_advisory=review_advisory,
        publish=publish,
        publish_url=publish_url,
        pr_provider=pr_provider,
        azure=azure,
    )


def parse_config(data: dict[str, Any]) -> FactoryConfig:
    """Validate a parsed TOML document and build a :class:`FactoryConfig`."""
    root = _Table(data, "")

    ft = root.table("factory")
    mode = ft.get("mode", "str", "github")
    if mode not in {"github", "local"}:
        raise ConfigError("factory.mode must be 'github' or 'local'")
    gt = root.table("github", required=mode == "github")
    defaults = GitHubConfig(owner="")
    api_url = gt.get("api_url", "str", defaults.api_url).rstrip("/")
    if not re.match(r"^https?://", api_url):
        raise ConfigError("github.api_url must start with http:// or https://")
    github = GitHubConfig(
        owner=gt.get("owner", "str", "local" if mode == "local" else _MISSING),
        api_url=api_url,
        bot_name=gt.get("bot_name", "str", defaults.bot_name),
        bot_email=gt.get("bot_email", "str", defaults.bot_email),
    )
    gt.done()

    base = FactoryConfig(github=github, repos={}, mode=mode)
    poll = _positive(
        "factory.poll_interval_seconds",
        ft.get("poll_interval_seconds", "number", base.poll_interval_seconds),
    )
    max_concurrent = ft.get("max_concurrent", "int", base.max_concurrent)
    if max_concurrent < 1:
        raise ConfigError("factory.max_concurrent must be at least 1")
    pi_path = _path(ft.get("pi_path", "str", str(base.pi_path)))
    state_default = "~/.local/state/pi-factory" if mode == "local" else str(base.state_root)
    worktree_default = (
        "~/.local/share/pi-factory/worktrees" if mode == "local" else str(base.worktree_root)
    )
    repos_default = "~/.local/share/pi-factory/repos" if mode == "local" else str(base.repos_root)
    state_root = _path(ft.get("state_root", "str", state_default))
    worktree_root = _path(ft.get("worktree_root", "str", worktree_default))
    repos_root = _path(ft.get("repos_root", "str", repos_default))
    retention = _positive(
        "factory.retention_days", ft.get("retention_days", "number", base.retention_days)
    )
    listen = ft.get("dashboard_listen", "str", f"{base.dashboard.host}:{base.dashboard.port}")
    host, port = _parse_listen(listen, "factory.dashboard_listen")
    ft.done()

    dt = root.table("design")
    design = DesignConfig(
        timeout_seconds=_positive("design.timeout_minutes", dt.get("timeout_minutes", "number", 15))
        * 60,
        tools=tuple(dt.get("tools", "strlist", list(DEFAULT_DESIGN_TOOLS))),
        settings=_phase_settings(dt),
    )
    dt.done()

    bt = root.table("build")
    repair_rounds = bt.get("repair_rounds", "int", base.build.repair_rounds)
    if repair_rounds < 0:
        raise ConfigError("build.repair_rounds must not be negative")
    build = BuildConfig(
        timeout_seconds=_positive("build.timeout_minutes", bt.get("timeout_minutes", "number", 45))
        * 60,
        command_timeout_seconds=_positive(
            "build.command_timeout_minutes", bt.get("command_timeout_minutes", "number", 20)
        )
        * 60,
        repair_rounds=repair_rounds,
        settings=_phase_settings(bt),
    )
    bt.done()

    vt = root.table("review")
    max_reviews = vt.get("max_rounds", "int", base.review.max_rounds)
    if max_reviews < 0:
        raise ConfigError("review.max_rounds must not be negative")
    review = ReviewConfig(
        max_rounds=max_reviews,
        timeout_seconds=_positive("review.timeout_minutes", vt.get("timeout_minutes", "number", 20))
        * 60,
        tools=tuple(vt.get("tools", "strlist", list(DEFAULT_DESIGN_TOOLS))),
        settings=_phase_settings(vt),
    )
    vt.done()

    rt = root.table("repos")
    repos = {key: _parse_repo(key, value, mode) for key, value in rt.data.items()}
    root.done()
    seen_repos: dict[str, str] = {}
    for key, repo_cfg in repos.items():
        other = seen_repos.setdefault(repo_cfg.repo.lower(), key)
        if other != key:
            raise ConfigError(
                f"repos.{key}.repo duplicates repos.{other}.repo ({repo_cfg.repo}); "
                "each GitHub repository may be configured once"
            )
    if not repos:
        raise ConfigError(
            "the configuration must define at least one repository under [repos.<key>]"
        )

    return FactoryConfig(
        github=github,
        repos=repos,
        mode=mode,
        dashboard=DashboardConfig(host=host, port=port),
        design=design,
        build=build,
        review=review,
        poll_interval_seconds=float(poll),
        max_concurrent=max_concurrent,
        pi_path=pi_path,
        state_root=state_root,
        worktree_root=worktree_root,
        repos_root=repos_root,
        retention_days=float(retention),
    )


def load_config(path: str | os.PathLike[str] | None = None) -> FactoryConfig:
    """Read and validate the TOML file at ``path`` (default: DEFAULT_CONFIG_PATH)."""
    p = Path(os.path.expanduser(str(path) if path else DEFAULT_CONFIG_PATH))
    try:
        raw = p.read_bytes()
    except OSError as exc:
        raise ConfigError(f"cannot read config file {p}: {exc.strerror or exc}") from exc
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise ConfigError(f"invalid TOML in {p}: {exc}") from exc
    return parse_config(data)
