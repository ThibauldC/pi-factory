"""Minimal keyboard-driven curses UI for local SQLite tasks."""

from __future__ import annotations

import curses

from .config import FactoryConfig
from .rex import ensure_tab
from .tracker.base import (
    DESIGN_REVIEW,
    IN_REVIEW,
    READY_FOR_BUILD,
    READY_FOR_DESIGN,
)
from .tracker.local import LocalTracker


def run_board(cfg: FactoryConfig) -> int:
    if cfg.mode != "local":
        raise ValueError("board requires factory.mode = 'local'")
    tracker = LocalTracker(cfg.state_root / "tasks.sqlite3")

    def draw(screen):
        curses.curs_set(0)
        selected = 0
        message = (
            "n new | a approve design | r redesign | b approve build | f feedback | "
            "t transcript | d done | c cancel | q quit"
        )
        while True:
            screen.erase()
            screen.addnstr(0, 0, "pi-factory local board — " + message, max(1, curses.COLS - 1))
            tasks = tracker.list_issues()
            if tasks:
                selected = min(selected, len(tasks) - 1)
            for row, task in enumerate(tasks, 2):
                marker = ">" if row - 2 == selected else " "
                text = f"{marker} {task.state:28} {task.repo}#{task.number} {task.title}"
                screen.addnstr(row, 0, text, max(1, curses.COLS - 1))
            screen.refresh()
            key = screen.getch()
            if key in (ord("q"), 27):
                return
            if key in (curses.KEY_UP, ord("k")):
                selected = max(0, selected - 1)
            elif key in (curses.KEY_DOWN, ord("j")):
                selected = min(max(0, len(tasks) - 1), selected + 1)
            elif key == ord("n"):
                repo = _input(screen, "repo key: ")
                title = _input(screen, "title: ")
                desc = _input(screen, "description: ")
                if repo in cfg.repos and title:
                    task = tracker.create_issue(repo, title, desc)
                    selected = len(tracker.list_issues()) - 1
                    message = f"created {task.repo}#{task.number}"
                else:
                    message = "unknown repo or empty title"
            elif tasks and selected < len(tasks):
                issue = tasks[selected]
                targets = {
                    ord("a"): (DESIGN_REVIEW, READY_FOR_BUILD),
                    ord("r"): (DESIGN_REVIEW, READY_FOR_DESIGN),
                    ord("b"): (READY_FOR_BUILD, IN_REVIEW),
                }
                if key in targets and issue.state == targets[key][0]:
                    tracker.set_state(issue, targets[key][1])
                    message = f"moved {issue.ref} to {targets[key][1]}"
                elif key in (ord("d"), ord("c")) and issue.state == IN_REVIEW:
                    tracker.close_issue(issue, "completed" if key == ord("d") else "not_planned")
                    message = f"closed {issue.ref}"
                elif key in (ord("d"), ord("c")):
                    tracker.close_issue(issue, "not_planned")
                    message = f"canceled {issue.ref}"
                elif key == ord("t"):
                    transcript = cfg.runs_dir / f"{issue.repo}-{issue.number}" / "transcript.txt"
                    ensure_tab(issue.ref, transcript)
                    message = f"opened/reused transcript for {issue.ref}"
                elif key == ord("f"):
                    note = _input(screen, "review feedback: ")
                    if note:
                        tracker.post_comment(issue, note)
                        tracker.set_state(issue, READY_FOR_BUILD)
                        message = "feedback saved; queued for build"

    curses.wrapper(draw)
    return 0


def _input(screen, prompt: str) -> str:
    curses.echo()
    try:
        screen.addnstr(curses.LINES - 1, 0, prompt, max(1, curses.COLS - 1))
        screen.clrtoeol()
        screen.refresh()
        return (
            screen.getstr(curses.LINES - 1, len(prompt), max(1, curses.COLS - len(prompt) - 1))
            .decode("utf-8", "replace")
            .strip()
        )
    finally:
        curses.noecho()
