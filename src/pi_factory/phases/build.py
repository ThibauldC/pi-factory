"""The build phase: implement the approved design, run checks, commit, push, open the PR
(spec build-phase)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .. import logs
from ..codehost.base import CodeHostError
from ..commands import tail
from ..gitops import GitError
from ..pi_rpc import PiSession
from ..runs import STEPS, RunRecord
from ..secrets import redact
from ..tracker.base import IN_REVIEW, LOCAL_REVIEW, PUSHED
from .common import (
    Blocked,
    Deps,
    Task,
    block_issue,
    close_session,
    format_comments,
    human_comments,
    marker,
    open_session,
    post_comment,
    render_prompt,
    run_logged_command,
    run_turn,
    session_exists,
    set_step,
    strip_marker,
    swap_state,
)
from .design import _section_bodies

REPAIR_TAIL_BYTES = 16 * 1024
BLOCK_EXCERPT_BYTES = 3000
REVIEW_DIFF_BYTES = 60 * 1024
EVENT_TEXT_CHARS = 8000  # reviewer reply kept in the run history for the board
VERDICT_RE = re.compile(r"^\W*VERDICT:\W*(APPROVE|MINOR|CHANGES)\b", re.I | re.M)


# -- inputs --------------------------------------------------------------------------------
def recorded_design(task: Task, rec: RunRecord, *, local: bool = False) -> tuple[str, str]:
    """The design text and the time it was posted. Falls back to the factory's design
    comment in the issue if this host has no local copy."""
    if rec.design_text:
        return rec.design_text, rec.design_comment_at
    designs = [
        c for c in task.issue.comments
        if (not local or c.is_bot) and f"pi-factory `{rec.issue}/design-" in c.body
    ]  # fmt: skip
    if designs:
        latest = designs[-1]
        rec.design_comment_id, rec.design_comment_at = latest.id, latest.created_at
        rec.design_text = strip_marker(latest.body)
        return rec.design_text, latest.created_at
    return "", ""


def build_prompt(deps: Deps, task: Task, rec: RunRecord, continuation: bool) -> str:
    local = deps.config.mode == "local"
    design, design_at = recorded_design(task, rec, local=local)
    humans = human_comments(task.issue.comments, rec, local=local)
    if design and not local:
        since = (rec.last_build_comment_at if continuation else None) or design_at
        newer = [c for c in humans if not since or c.created_at > since]
        comments_block = (
            "\n## Comments posted after the design (answers and instructions)\n\n"
            f"{format_comments(newer)}\n"
        )
    else:
        comments_block = f"\n## Human comments\n\n{format_comments(humans)}\n"
    continuation_block = ""
    if continuation:
        continuation_block = (
            "\n## This is a continuation\n\n"
            "A pull request already exists for this branch and the work from earlier rounds is "
            "already committed. Address any feedback or clarification above.\n"
        )
    previous_block = "— " + marker(rec.issue, f"blocked-build-{rec.round - 1}")
    blocker = next(
        (
            c.body.partition("\n")[0]
            for c in reversed(task.issue.comments)
            if c.is_bot and c.created_at >= design_at and c.body.rstrip().endswith(previous_block)
        ),
        "",
    )
    return render_prompt(
        "build",
        repo=task.repo.key,
        branch=task.issue.branch_name,
        base_branch=task.repo.base_branch,
        identifier=task.issue.ref,
        title=task.issue.title,
        description=task.issue.description or "(no description)",
        design=design or "(no design was recorded; implement the issue description above)",
        blocker_block=f"\n## Previous build blocker\n\n{blocker}\n" if blocker else "",
        comments_block=comments_block,
        continuation_block=continuation_block,
        check_list="\n".join(f"  {i}. `{c}`" for i, c in enumerate(task.repo.checks, 1)),
    )


# -- PR body -------------------------------------------------------------------------------
def design_summary(design: str, limit: int = 1500) -> str:
    approach = _section_bodies(design).get("Approach") or design
    approach = approach.strip()
    return approach if len(approach) <= limit else approach[:limit].rstrip() + " ..."


def usage_table(rec: RunRecord) -> str:
    rows = [
        "| Phase | Model | Input | Output | Cache read | Cache write |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for key in sorted(rec.usage, key=lambda k: (k.split("-")[0], int(k.split("-")[1]))):
        for model, u in sorted(rec.usage[key].items()):
            rows.append(
                f"| {key} | {model} | {u.get('input', 0):,} | {u.get('output', 0):,} | "
                f"{u.get('cache_read', 0):,} | {u.get('cache_write', 0):,} |"
            )
    return "\n".join(rows) if len(rows) > 2 else "_no usage reported_"


def pr_body(task: Task, rec: RunRecord, *, closes: bool = True) -> str:
    design, _ = recorded_design(task, rec)
    attempts = rec.checks.get(str(rec.round), [])
    final = attempts[-1] if attempts else []
    check_rows = ["| Check | Result | Duration |", "|---|---|---:|"]
    for c in final:
        mark = "passed" if c["exit_code"] == 0 else f"failed ({c['exit_code']})"
        check_rows.append(f"| `{c['command']}` | {mark} | {c['duration']:.0f}s |")
    return "\n".join(
        [
            *([f"Closes #{task.issue.number}", ""] if closes else []),
            "## Design",
            design_summary(design) if design else "_No design was recorded for this issue._",
            "",
            f"## Checks (build round {rec.round})",
            "\n".join(check_rows),
            "",
            f"Repair rounds: {rec.repairs_used}",
            *(
                [
                    "Independent review: minor findings still open after "
                    f"{rec.reviews_used} review(s) (advisory, not blocking). Findings:",
                    "",
                    rec.review_notes,
                ]
                if rec.review_notes
                else [f"Independent review: approved after {rec.reviews_used} review(s)"]
                if rec.reviews_used
                else []
            ),
            "",
            "## Token usage",
            usage_table(rec),
            "",
            "_Opened by pi-factory. It never merges; a human reviews and merges this PR._",
        ]
    )


# -- steps ---------------------------------------------------------------------------------
def _record_check(deps: Deps, rec: RunRecord, attempt: int, index: int, result) -> dict[str, Any]:
    name = f"build-{rec.round}-attempt-{attempt}-check-{index}.txt"
    deps.runs.write_output(rec.issue, name, f"$ {result.command}\n{result.output}")
    entry = {
        "command": result.command,
        "exit_code": result.exit_code,
        "duration": round(result.duration, 2),
        "timed_out": result.timed_out,
        "output_file": name,
    }
    rec.checks.setdefault(str(rec.round), [])
    while len(rec.checks[str(rec.round)]) <= attempt:
        rec.checks[str(rec.round)].append([])
    rec.checks[str(rec.round)][attempt].append(entry)
    return entry


def run_checks(deps: Deps, task: Task, rec: RunRecord, wt: Path):
    """Run the checks in order, stopping at the first failure. Returns the failing
    :class:`CommandResult` or None when every check passed."""
    attempt = rec.repairs_used + rec.reviews_used  # each repair or review fix is a new attempt
    rec.checks.setdefault(str(rec.round), [])
    if len(rec.checks[str(rec.round)]) > attempt:  # a replayed attempt starts over
        rec.checks[str(rec.round)][attempt] = []
    for index, command in enumerate(task.repo.checks, 1):
        result = run_logged_command(
            deps, task, command, wt, deps.config.build.command_timeout_seconds
        )
        _record_check(deps, rec, attempt, index, result)
        deps.runs.save(rec)
        logs.event(
            "check_result",
            rec.ref,
            command=command,
            exit_code=result.exit_code,
            duration_s=f"{result.duration:.1f}",
            timed_out=result.timed_out or None,
        )
        if not result.ok:
            return result
    return None


def _publishing_problem(task: Task, rec: RunRecord, policy: str) -> str:
    """Why this run may not publish as recorded, or ``""``. Retargeting a task that already
    has a publication needs a new task; opting out to ``local`` is always allowed."""
    repo = task.repo
    if policy != "local" and repo.publish != policy:
        return (
            f"the project's publishing policy changed from '{policy}' to '{repo.publish}' "
            "during this run; requeue the task to build with the new policy"
        )
    if policy != "local" and rec.publish:
        if (rec.publish["url"], rec.publish["base"]) != (repo.publish_url, repo.base_branch):
            return (
                f"this task was already published to {rec.publish['url']} "
                f"(base '{rec.publish['base']}'); create a new task to target another "
                "repository or base branch"
            )
    return ""


def _failure_text(result) -> str:
    if result.timed_out:
        return "timed out"
    return f"exit code {result.exit_code}"


def review_verdict(text: str) -> str:
    """The last verdict line as approve, minor or changes; no verdict line counts as changes."""
    found = VERDICT_RE.findall(text)
    return found[-1].lower() if found else "changes"


def run_review(deps: Deps, task: Task, rec: RunRecord, wt: Path, summary: str) -> str:
    """One independent review in a fresh read-only pi session. Returns the reviewer's reply;
    raises Blocked if the reviewer changed the working tree."""
    design, _ = recorded_design(task, rec, local=deps.config.mode == "local")
    diff = deps.git.diff_from_base(wt, task.repo)
    shown = diff
    if len(shown) > REVIEW_DIFF_BYTES:
        shown = shown[:REVIEW_DIFF_BYTES] + "\n... (diff truncated; read the files themselves)\n"
    message = render_prompt(
        "review",
        repo=task.repo.key,
        branch=task.issue.branch_name,
        base_branch=task.repo.base_branch,
        identifier=task.issue.ref,
        title=task.issue.title,
        description=task.issue.description or "(no description)",
        design=design or "(no design was recorded)",
        summary=summary or "(not available)",
        diff=shown or "(empty)",
    )
    cfg = deps.config.review
    session = open_session(deps, task, rec, tools=cfg.tools, role=f"review-{rec.reviews_used}")
    try:
        text = run_turn(deps, task, rec, session, message, cfg.timeout_seconds).text
    finally:
        close_session(task, session)
    deps.runs.write_output(rec.issue, f"build-{rec.round}-review-{rec.reviews_used}.md", text)
    if deps.git.diff_from_base(wt, task.repo) != diff:
        raise Blocked("the independent reviewer changed the working tree")
    return text


def _implementer_turn(deps: Deps, task: Task, rec: RunRecord, session: PiSession, message: str):
    result = run_turn(deps, task, rec, session, message, deps.config.build.timeout_seconds)
    first_line = result.text.strip().splitlines()[:1]
    if first_line and first_line[0].startswith("BLOCKED:"):
        reason = redact(first_line[0].removeprefix("BLOCKED:").strip())[:450]
        raise Blocked(
            f"the implementer reported a blocker: {reason}"
            if reason
            else "the implementer stopped without explaining what it needs"
        )
    return result


def run_build(deps: Deps, task: Task, rec: RunRecord, *, resume: bool = False) -> None:
    """Run (or, with ``resume``, continue from ``rec.step``) one build round."""
    issue = task.issue
    cfg = deps.config.build
    start = STEPS.index(rec.step) if resume and rec.step in STEPS else 0
    publish_only = rec.publish_only and deps.config.mode == "local"
    if publish_only:  # checks already passed for the existing commit: go straight to publishing
        start = max(start, STEPS.index("push"))
    logs.event("phase_start", issue.ref, phase="build", round=rec.round, resume=resume)

    # The publishing policy is chosen when the build starts; a pre-feature run resumes local-only.
    local = deps.config.mode == "local"
    policy = "local"
    if local:
        if not resume:
            rec.policy = task.repo.publish
            deps.runs.save(rec)
        policy = rec.policy or "local"
        problem = _publishing_problem(task, rec, policy)
        if problem:
            block_issue(deps, issue, rec, problem, "", task)
            return
    wt = deps.git.ensure_worktree(task.repo, task.worktree_name, issue.branch_name)
    task.check_interrupt()
    if publish_only and (deps.git.status(wt) or deps.git.commits_ahead(wt, task.repo) == 0):
        block_issue(
            deps,
            issue,
            rec,
            "nothing to publish: the worktree has no clean commit to push",
            "",
            task,
        )
        return
    existing_pr = deps.codehost.find_open_pr(task.repo, issue.branch_name)
    continuation = existing_pr is not None or rec.pr_number is not None

    session = None
    summary = ""  # the implementer's last words, shown in local-mode comments
    notes = ""  # the same, always kept for the reviewer
    try:
        # setup ---------------------------------------------------------------------------
        if start <= STEPS.index("setup"):
            set_step(deps, task, rec, "setup")
            if task.repo.setup:
                res = run_logged_command(
                    deps, task, task.repo.setup, wt, cfg.command_timeout_seconds
                )
                deps.runs.write_output(
                    rec.issue, f"build-{rec.round}-setup.txt", f"$ {task.repo.setup}\n{res.output}"
                )
                logs.event("setup_result", rec.ref, exit_code=res.exit_code)
                if not res.ok:
                    raise Blocked(
                        f"the setup command `{task.repo.setup}` failed ({_failure_text(res)})",
                        tail(res.output, BLOCK_EXCERPT_BYTES),
                    )

        # implementer turn, repair turns, independent reviews ---------------------------------
        if start <= STEPS.index("review"):
            if start <= STEPS.index("pi_turn"):
                set_step(deps, task, rec, "pi_turn")
                session = open_session(deps, task, rec, tools=None)
                if resume and start == STEPS.index("pi_turn") and session_exists(rec):
                    message = render_prompt("resume")
                else:
                    message = build_prompt(deps, task, rec, continuation)
                result = _implementer_turn(deps, task, rec, session, message)
                notes = tail(result.text, BLOCK_EXCERPT_BYTES).strip()
                if local:
                    summary = notes

            # checks with bounded repair rounds on the same session, then the reviewer --
            redo_review = start == STEPS.index("review")
            max_reviews = (
                task.repo.review_max_rounds
                if task.repo.review_max_rounds is not None
                else deps.config.review.max_rounds
            )
            while True:
                if redo_review:  # resumed mid-review: run that review again
                    failed, redo_review = None, False
                else:
                    set_step(deps, task, rec, "checks")
                    failed = run_checks(deps, task, rec, wt)
                if failed is None:
                    if not max_reviews:
                        break
                    close_session(task, session)  # one pi child at a time per task
                    session = None
                    if rec.step != "review":
                        rec.reviews_used += 1
                        set_step(deps, task, rec, "review")
                    logs.event("review_round", rec.ref, number=rec.reviews_used)
                    review = run_review(deps, task, rec, wt, notes)
                    verdict = review_verdict(review)
                    logs.event("review_result", rec.ref, number=rec.reviews_used, verdict=verdict)
                    deps.runs.add_event(
                        rec,
                        "review",
                        number=rec.reviews_used,
                        verdict=verdict,
                        text=review.strip()[:EVENT_TEXT_CHARS],
                    )
                    if verdict == "approve":
                        break
                    if rec.reviews_used >= max_reviews:
                        # advisory lets only minor findings through; blocking ones still block
                        if task.repo.review_advisory and verdict == "minor":
                            rec.review_notes = review.strip()[:EVENT_TEXT_CHARS]
                            break
                        raise Blocked(
                            "the independent reviewer still requested changes after "
                            f"{rec.reviews_used} review(s)",
                            tail(review, BLOCK_EXCERPT_BYTES),
                        )
                    set_step(deps, task, rec, "pi_turn")
                    session = open_session(deps, task, rec, tools=None)  # resumes the build session
                    fix = render_prompt("review_fix", findings=review.strip())
                    result = run_turn(deps, task, rec, session, fix, cfg.timeout_seconds)
                    if result.text.strip():
                        notes = tail(result.text, BLOCK_EXCERPT_BYTES).strip()
                        summary = notes if local else summary
                    continue
                if rec.repairs_used >= cfg.repair_rounds:
                    raise Blocked(
                        f"checks still fail after {rec.repairs_used} repair round(s): "
                        f"`{failed.command}` ({_failure_text(failed)})",
                        tail(failed.output, BLOCK_EXCERPT_BYTES),
                    )
                rec.repairs_used += 1
                deps.runs.add_event(rec, "repair", number=rec.repairs_used)
                set_step(deps, task, rec, "pi_turn")
                if session is None:
                    session = open_session(deps, task, rec, tools=None)
                repair = render_prompt(
                    "repair",
                    command=failed.command,
                    result=_failure_text(failed),
                    output=tail(failed.output, REPAIR_TAIL_BYTES),
                )
                logs.event("repair_round", rec.ref, number=rec.repairs_used, command=failed.command)
                result = _implementer_turn(deps, task, rec, session, repair)
                if result.text.strip():
                    notes = tail(result.text, BLOCK_EXCERPT_BYTES).strip()
                    summary = notes if local else summary
    except Blocked as exc:
        close_session(task, session)
        task.check_interrupt()
        details = "\n\n".join(filter(None, (exc.details, summary)))
        block_issue(deps, issue, rec, exc.reason, details, task)
        return
    except BaseException:
        close_session(task, session)
        raise
    close_session(task, session)

    task.check_interrupt()
    # commit ------------------------------------------------------------------------------
    if start <= STEPS.index("commit"):
        set_step(deps, task, rec, "commit")
        message = f"#{issue.number}: {issue.title} (round {rec.round})"
        committed = deps.git.commit_all(wt, message)
        logs.event("commit", rec.ref, created=committed, head=deps.git.head(wt)[:10])
        if deps.git.commits_ahead(wt, task.repo) == 0:
            block_issue(
                deps,
                issue,
                rec,
                "the implementer made no changes and did not report a blocker",
                summary,
                task,
            )
            return

    if local and policy == "local":
        task.check_interrupt()
        set_step(deps, task, rec, "pr")
        body = (
            f"Local worktree: `{wt}`\n\nBranch: `{issue.branch_name}`\n\n"
            f"All {len(task.repo.checks)} checks passed (build round {rec.round})."
        )
        if summary:
            body += f"\n\n{summary}"
        post_comment(deps, issue, rec, f"build-{rec.round}-local-review", body)
        task.finishing = True
        swap_state(deps, rec, issue, LOCAL_REVIEW)
        rec.outcome, rec.step = "local_review", ""
        deps.runs.add_event(rec, "outcome", outcome="local_review")
        deps.runs.save(rec)
        return

    # push --------------------------------------------------------------------------------
    task.check_interrupt()
    if start <= STEPS.index("push"):
        set_step(deps, task, rec, "push")
        if local:  # record the target and commit before the first push (recovery reuses them)
            rec.publish = {
                "url": task.repo.publish_url or "",
                "base": task.repo.base_branch,
                "commit": deps.git.head(wt),
                "pushed": rec.publish.get("pushed", ""),
            }
            deps.runs.save(rec)
        try:
            deps.git.push_branch(
                task.repo, wt, issue.branch_name, attempted=bool(rec.publish.get("pushed"))
            )
        except GitError as exc:
            if not local:
                raise
            block_issue(deps, issue, rec, f"publishing failed at the push step: {exc}", "", task)
            return
        if local:
            rec.publish["pushed"] = "1"
            deps.runs.save(rec)
        logs.event("push", rec.ref, branch=issue.branch_name)

    if local and policy == "push":
        task.check_interrupt()
        body = (
            f"Pushed `{issue.branch_name}` to `{task.repo.publish_url}`.\n\n"
            f"Local worktree: `{wt}`\n\n"
            f"All {len(task.repo.checks)} checks passed (build round {rec.round}). "
            "No pull request was opened."
        )
        if summary:
            body += f"\n\n{summary}"
        post_comment(deps, issue, rec, f"build-{rec.round}-pushed", body)
        task.finishing = True
        swap_state(deps, rec, issue, PUSHED)
        rec.outcome, rec.step, rec.publish_only = "pushed", "", False
        deps.runs.add_event(rec, "outcome", outcome="pushed")
        deps.runs.save(rec)
        return

    # pr ----------------------------------------------------------------------------------
    task.check_interrupt()
    set_step(deps, task, rec, "pr")
    title = f"#{issue.number}: {issue.title}"
    body = pr_body(task, rec, closes=not local)
    deps.runs.write_posted(rec.issue, f"pr-body-round-{rec.round}.md", body)
    try:
        pr = deps.codehost.find_open_pr(task.repo, issue.branch_name)
        if pr is None:
            pr = deps.codehost.create_pr(task.repo, issue.branch_name, title, body)
            logs.event("pr_created", rec.ref, number=pr.number, url=pr.url)
        else:
            deps.codehost.update_pr(task.repo, pr.number, body, title)
            logs.event("pr_updated", rec.ref, number=pr.number, url=pr.url)
        if local and not pr.url.startswith("https://"):
            raise CodeHostError("the provider returned no usable pull request URL")
    except CodeHostError as exc:
        if not local:
            raise
        block_issue(
            deps, issue, rec, f"publishing failed at the pull request step: {exc}", "", task
        )
        return
    rec.pr_number, rec.pr_url = pr.number, pr.url
    task.pr_url = pr.url
    deps.runs.save(rec)

    try:
        mergeable = deps.codehost.is_mergeable(task.repo, pr.number)
    except CodeHostError:
        if not local:
            raise
        mergeable = None  # advisory only; the PR is already recorded
    lines = [
        f"Pull request ready for review: {pr.url}",
        "",
        f"All {len(task.repo.checks)} checks passed "
        f"({rec.repairs_used} repair round{'s' if rec.repairs_used != 1 else ''}), "
        f"build round {rec.round}.",
    ]
    if mergeable is False:
        lines += [
            "",
            "**Merge conflict:** the code host reports that this branch no longer merges "
            "cleanly into "
            f"`{task.repo.base_branch}`. The factory never rebases or force-pushes; please "
            "resolve the conflicts yourself.",
        ]
    comment = post_comment(deps, issue, rec, f"build-{rec.round}-in-review", "\n".join(lines))
    rec.last_build_comment_at = comment.created_at
    deps.runs.save(rec)
    task.finishing = True
    swap_state(deps, rec, issue, IN_REVIEW)
    rec.outcome = "in_review"
    deps.runs.add_event(rec, "outcome", outcome="in_review")
    rec.step = ""
    rec.publish_only = False
    deps.runs.save(rec)
    logs.event("phase_end", issue.ref, phase="build", round=rec.round, outcome="in_review")
