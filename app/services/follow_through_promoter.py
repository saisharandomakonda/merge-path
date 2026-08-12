"""WP3: convert pending follow-through obligations into contribution runs.

The outcome observer records that a maintainer invited work (an ``open_pr``
follow-through task with an SLA), but until now nothing consumed that signal —
the defining gap that produced 807 comments and zero PRs.  This sweep promotes
each pending invitation into a ``contribution`` pipeline run exactly once, and
reports escalated (SLA-breached) obligations so the operator surface can show
them instead of letting promises rot silently.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.db.models import FollowThroughTask, Issue, PipelineRun, PullRequest
from app.pipeline.queue import enqueue_run
from app.utils.logging import get_logger

_log = get_logger(__name__)

_ACTIVE_RUN_STATUSES = ("pending", "running", "paused")
_PROMOTABLE_KINDS = ("contribution", "issue_fix")


def _has_active_contribution_run(db: Session, issue_id: int) -> bool:
    return (
        db.query(PipelineRun)
        .filter(
            PipelineRun.issue_id == issue_id,
            PipelineRun.kind.in_(_PROMOTABLE_KINDS),
            PipelineRun.status.in_(_ACTIVE_RUN_STATUSES),
        )
        .first()
        is not None
    )


def _has_active_run_of_any_kind(db: Session, issue_id: int) -> bool:
    return (
        db.query(PipelineRun)
        .filter(
            PipelineRun.issue_id == issue_id,
            PipelineRun.status.in_(_ACTIVE_RUN_STATUSES),
        )
        .first()
        is not None
    )


def _has_opened_pr(db: Session, issue_id: int) -> bool:
    return (
        db.query(PullRequest)
        .filter(PullRequest.issue_id == issue_id, PullRequest.opened_at.is_not(None))
        .first()
        is not None
    )


def promote_pending_follow_through(db: Session, *, limit: int = 10) -> dict[str, Any]:
    """Enqueue a contribution run for each pending open_pr obligation.

    Idempotent per issue: an active contribution/issue_fix run or an already
    opened PR suppresses re-promotion; the task itself is only fulfilled by
    the outcome observer once GitHub truth confirms the PR.
    """
    promoted: list[int] = []
    skipped = 0
    # A promoted run reads GitHub before it can do anything, so while the
    # credential is rejected every one abandons at preflight — and because the
    # task is only fulfilled by observed GitHub truth, it stays pending and is
    # promoted again next sweep. That loop produced ~130 doomed runs an hour on
    # 2026-08-12 and the write contention behind the remaining lock errors.
    # The obligations are not lost: they keep their due dates and promote as
    # soon as access returns.
    from app.services.github_health import credential_known_bad

    if credential_known_bad(db):
        return {"promoted": [], "skipped": 0, "blocked": "github_credential_rejected"}
    tasks = (
        db.query(FollowThroughTask)
        .filter(
            FollowThroughTask.status.in_(("pending", "escalated")),
            FollowThroughTask.action_type.in_(("open_pr", "reply_to_review")),
            FollowThroughTask.issue_id.is_not(None),
        )
        .order_by(FollowThroughTask.due_at.asc())
        .limit(limit * 4)
        .all()
    )
    for task in tasks:
        if len(promoted) >= limit:
            break
        issue = db.get(Issue, task.issue_id)
        if issue is None:
            skipped += 1
            continue
        if task.action_type == "open_pr":
            # An invitation to contribute: an already-opened PR fulfils it.
            if _has_active_contribution_run(db, issue.id) or _has_opened_pr(db, issue.id):
                skipped += 1
                continue
            run_kind = "contribution"
        else:
            # G2 PR shepherd: a review comment awaits our reply. The engagement
            # pipeline drafts and reviews the response; an opened PR is exactly
            # the situation this runs in, so only an active run suppresses it.
            if _has_active_run_of_any_kind(db, issue.id):
                skipped += 1
                continue
            run_kind = "engagement"
        run_id = enqueue_run(db, repo_id=task.repo_id, kind=run_kind, issue_id=issue.id)
        promoted.append(run_id)
        _log.info(
            "follow_through_promoted",
            extra={"task_id": task.id, "issue_id": issue.id, "run_id": run_id},
        )
    escalated = (
        db.query(FollowThroughTask)
        .filter(FollowThroughTask.status == "escalated")
        .count()
    )
    return {"promoted": len(promoted), "skipped": skipped, "escalated_open": escalated}
