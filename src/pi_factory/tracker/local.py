"""SQLite-backed tracker for isolated local tasks."""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Iterable
from pathlib import Path

from ..config import RepoConfig
from ..naming import slugify
from .base import LOCAL_REVIEW, PUSHED, Comment, Issue, TrackerError

_STATES = (
    "factory:ready-for-design",
    "factory:designing",
    "factory:design-review",
    "factory:ready-for-build",
    "factory:building",
    "factory:in-review",
    "factory:blocked",
    LOCAL_REVIEW,
    PUSHED,
)


class LocalTracker:
    """A small local task store. State changes are compare-and-set transactions."""

    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                """CREATE TABLE IF NOT EXISTS tasks (
                    number INTEGER PRIMARY KEY AUTOINCREMENT,
                    repo TEXT NOT NULL, title TEXT NOT NULL, description TEXT NOT NULL,
                    state TEXT NOT NULL, created REAL NOT NULL,
                    closed INTEGER NOT NULL DEFAULT 0, close_reason TEXT NOT NULL DEFAULT ''
                )"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS comments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    number INTEGER NOT NULL, body TEXT NOT NULL, created REAL NOT NULL,
                    is_bot INTEGER
                )"""
            )
            if not any(c["name"] == "is_bot" for c in db.execute("PRAGMA table_info(comments)")):
                db.execute("ALTER TABLE comments ADD COLUMN is_bot INTEGER")
            # v1: before publishing existed, In review only ever meant "local review" (once).
            if db.execute("PRAGMA user_version").fetchone()[0] < 1:
                db.execute(
                    "UPDATE tasks SET state=? WHERE state='factory:in-review'", (LOCAL_REVIEW,)
                )
                db.execute("PRAGMA user_version = 1")

    def _db(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        return db

    def create_issue(self, repo: str, title: str, description: str) -> Issue:
        with self._db() as db:
            cur = db.execute(
                "INSERT INTO tasks(repo,title,description,state,created) VALUES(?,?,?,?,?)",
                (repo, title, description, _STATES[0], time.time()),
            )
            number = cur.lastrowid
        return self.get_issue(repo, number)

    @staticmethod
    def _issue(row, comments=()):
        return Issue(
            repo=row["repo"],
            number=row["number"],
            title=row["title"],
            description=row["description"],
            created_at=str(row["created"]),
            labels=[row["state"]] if not row["closed"] else [],
            closed=bool(row["closed"]),
            close_reason=row["close_reason"],
            branch_name=(
                f"local-factory/{row['number']}-{slugify(row['title'])}"
                if slugify(row["title"])
                else f"local-factory/{row['number']}"
            ),
            comments=list(comments),
        )

    def list_issues(self, tracked: Iterable[tuple[str, int]] = ()) -> list[Issue]:
        with self._db() as db:
            rows = db.execute("SELECT * FROM tasks WHERE closed=0 ORDER BY number").fetchall()
        return [self._issue(r) for r in rows]

    def list_closed(self, limit: int = 20) -> list[Issue]:
        with self._db() as db:
            rows = db.execute(
                "SELECT * FROM tasks WHERE closed=1 ORDER BY number DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._issue(r) for r in rows]

    def get_issue(self, repo_key: str, number: int) -> Issue:
        with self._db() as db:
            row = db.execute(
                "SELECT * FROM tasks WHERE repo=? AND number=?", (repo_key, number)
            ).fetchone()
            if row is None:
                raise TrackerError(f"local task {repo_key}#{number} not found")
            comments = db.execute(
                "SELECT * FROM comments WHERE number=? ORDER BY id", (number,)
            ).fetchall()
        issue = self._issue(row)
        for c in comments:
            is_bot = c["is_bot"]
            if is_bot is None:  # Older rows identify factory posts by their recovery marker.
                _, sep, tag = c["body"].rpartition(f"\n\n— pi-factory `{issue.key}/")
                is_bot = bool(sep and tag.endswith("`") and "\n" not in tag)
            issue.comments.append(
                self._comment(c["id"], c["body"], c["created"], is_bot=bool(is_bot))
            )
        return issue

    def set_state(self, issue: Issue, state: str, *, note: str = "") -> None:
        with self._db() as db:
            cur = db.execute(
                "UPDATE tasks SET state=? WHERE repo=? AND number=? AND closed=0 AND state=?",
                (state, issue.repo, issue.number, issue.state),
            )
            if cur.rowcount != 1:
                raise TrackerError("local task state changed concurrently")
            if note:
                self._insert_comment(db, issue, note, is_bot=False)
        issue.labels = [state]

    def remove_state(self, issue: Issue, state: str) -> None:
        with self._db() as db:
            db.execute(
                "UPDATE tasks SET state='' WHERE repo=? AND number=? AND state=?",
                (issue.repo, issue.number, state),
            )
        issue.labels = [x for x in issue.labels if x != state]

    def check_setup(self, repos: Iterable[RepoConfig]) -> list[str]:
        return []

    def setup_warnings(self, repos: Iterable[RepoConfig]) -> list[str]:
        return []

    def assign_owner(self, issue: Issue) -> None:
        return None

    @staticmethod
    def _comment(id_: int, body: str, created: float, *, is_bot: bool) -> Comment:
        return Comment(
            str(id_), body, str(created),
            author="pi-factory" if is_bot else "You", is_bot=is_bot, trusted=not is_bot,
        )  # fmt: skip

    def _insert_comment(self, db, issue: Issue, body: str, *, is_bot: bool) -> Comment:
        created = time.time()
        cur = db.execute(
            "INSERT INTO comments(number,body,created,is_bot) VALUES(?,?,?,?)",
            (issue.number, body, created, is_bot),
        )
        return self._comment(cur.lastrowid, body, created, is_bot=is_bot)

    def post_comment(self, issue: Issue, body: str) -> Comment:
        with self._db() as db:
            return self._insert_comment(db, issue, body, is_bot=True)

    def post_user_comment(self, issue: Issue, body: str) -> Comment:
        with self._db() as db:
            return self._insert_comment(db, issue, body, is_bot=False)

    def list_comments(self, issue: Issue) -> list[Comment]:
        return self.get_issue(issue.repo, issue.number).comments

    def list_trusted_comments(self, issue: Issue) -> list[Comment]:
        return [c for c in self.list_comments(issue) if c.trusted]

    def close_issue(self, issue: Issue, reason: str) -> None:
        if reason not in {"completed", "not_planned"}:
            raise ValueError("reason must be completed or not_planned")
        with self._db() as db:
            cur = db.execute(
                "UPDATE tasks SET closed=1, close_reason=? WHERE repo=? AND number=? "
                "AND closed=0 AND state=?",
                (reason, issue.repo, issue.number, issue.state),
            )
            if cur.rowcount != 1:
                raise TrackerError("local task state changed concurrently")
