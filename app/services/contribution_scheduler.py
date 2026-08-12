"""G1: the autonomy organ — the system starts contribution work by itself.

Until now a ``contribution`` run began only when a maintainer invitation was
promoted or a human hit an API endpoint.  The architecture's Candidate
Selector says the system must pick its own work: highest-scored eligible
issues, spread round-robin across repositories, never flooding any single one
and never exceeding a global in-flight budget.

Selection is deliberately conservative:
- repo must be active (not paused, not cooling down);
- issue must be open, eligible, still in ``detected`` state, and not already
  carrying an active run or an opened PR;
- one new run per repo per sweep (round-robin), global cap on in-flight work.

The quality gates downstream (verifier, decider, reviewers, gateway) remain
the arbiters; the scheduler only decides *what to look at next*.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import Issue, PipelineRun, PullRequest, Repository
from app.pipeline.queue import enqueue_run
from app.utils.logging import get_logger

_log = get_logger(__name__)

_ACTIVE = ("pending", "running", "paused")
_WORK_KINDS = ("contribution", "issue_fix")


def _global_inflight(db: Session) -> int:
    return (
        db.query(PipelineRun)
        .filter(PipelineRun.kind.in_(_WORK_KINDS), PipelineRun.status.in_(_ACTIVE))
        .count()
    )


def _repo_inflight(db: Session, repo_id: int) -> int:
    return (
        db.query(PipelineRun)
        .filter(
            PipelineRun.repo_id == repo_id,
            PipelineRun.kind.in_(_WORK_KINDS),
            PipelineRun.status.in_(_ACTIVE),
        )
        .count()
    )


def _issue_busy(db: Session, issue_id: int) -> bool:
    if (
        db.query(PipelineRun)
        .filter(
            PipelineRun.issue_id == issue_id,
            PipelineRun.kind.in_(_WORK_KINDS),
            PipelineRun.status.in_(_ACTIVE),
        )
        .first()
        is not None
    ):
        return True
    return (
        db.query(PullRequest)
        .filter(PullRequest.issue_id == issue_id, PullRequest.opened_at.is_not(None))
        .first()
        is not None
    )


def _best_candidate(db: Session, repo_id: int) -> Issue | None:
    rows = (
        db.query(Issue)
        .filter(
            Issue.repo_id == repo_id,
            Issue.github_state == "open",
            Issue.eligibility_verdict == "eligible",
            Issue.status == "detected",
        )
        .order_by(Issue.score.desc().nullslast(), Issue.id.asc())
        .limit(10)
        .all()
    )
    for issue in rows:
        if not _issue_busy(db, issue.id):
            return issue
    if settings.volume_mode:
        return _retry_candidate(db, repo_id)
    return None


def _retry_candidate(db: Session, repo_id: int) -> Issue | None:
    """Volume mode: revisit reproduced issues that never produced an action.

    These were silent-skipped under the strict rules; the loosened decider can
    now turn them into an evidence comment or a PR. One retry only.
    """
    from app.db.models import ActionProposal

    rows = (
        db.query(Issue)
        .filter(
            Issue.repo_id == repo_id,
            Issue.github_state == "open",
            Issue.status == "reproduced",
        )
        .order_by(Issue.score.desc().nullslast(), Issue.id.asc())
        .limit(20)
        .all()
    )
    for issue in rows:
        if _issue_busy(db, issue.id):
            continue
        runs = (
            db.query(PipelineRun)
            .filter(PipelineRun.issue_id == issue.id, PipelineRun.kind.in_(_WORK_KINDS))
            .count()
        )
        if runs >= 2:
            continue
        acted = (
            db.query(ActionProposal)
            .filter(
                ActionProposal.issue_id == issue.id,
                ActionProposal.action_type != "silent_skip",
            )
            .first()
        )
        if acted is not None:
            continue
        return issue
    return None


def schedule_contributions(db: Session, *, now: datetime | None = None) -> dict[str, Any]:
    """One sweep: enqueue at most one contribution run per active repo.

    Round-robin comes from ordering repos by ``next_action_at`` (oldest first)
    and stamping it on selection, so every sweep starts with the repo that has
    waited longest.
    """
    current = now or datetime.now(UTC)

    # Every stage of a contribution run reads from GitHub. With a credential
    # GitHub will not accept, each one dies on a timeout after burning a slot:
    # 3,129 failed runs against 70 successes in a day (2026-08-07). Scheduling
    # more of them cannot help and buries the real signal.
    from app.services.github_health import credential_ok

    if not credential_ok(db):
        _log.warning("scheduler idle: GitHub is not accepting our credential")
        return {"scheduled": 0, "skipped_no_github": True, "runs": []}

    # Sending is capped by GitHub at roughly 72 actions/hour; drafting is not
    # capped at all. Left alone the pipeline builds a backlog it can never
    # send, and sound proposals expire unsent by the thousand. When the
    # unsent queue is already deep, the bottleneck is delivery — adding more
    # analyses burns Codex compute for work that will rot.
    from app.db.models import ActionProposal, PublicAction

    unsent = (
        db.query(ActionProposal)
        .outerjoin(PublicAction, PublicAction.proposal_id == ActionProposal.id)
        .filter(ActionProposal.status == "allowed", PublicAction.id.is_(None))
        .count()
    )
    from app.services.pacing import queue_depth_target

    backlog_ceiling = queue_depth_target()
    if unsent >= backlog_ceiling:
        _log.info("scheduler idle: %s approved actions already waiting to send", unsent)
        return {"scheduled": 0, "skipped_backlog": True, "unsent": unsent, "runs": []}

    budget = settings.max_inflight_contributions - _global_inflight(db)
    if budget <= 0:
        return {"scheduled": 0, "skipped_budget": True, "runs": []}

    repos = (
        db.query(Repository)
        .filter(Repository.paused.is_(False))
        .order_by(Repository.next_action_at.asc().nullsfirst(), Repository.id.asc())
        .all()
    )
    scheduled: list[dict[str, Any]] = []
    for repo in repos:
        if len(scheduled) >= budget:
            break
        if repo.cooldown_until is not None:
            cooldown = repo.cooldown_until
            if cooldown.tzinfo is None:
                cooldown = cooldown.replace(tzinfo=UTC)
            if cooldown > current:
                continue
        if _repo_inflight(db, repo.id) >= settings.max_inflight_per_repo:
            continue
        issue = _best_candidate(db, repo.id)
        if issue is None:
            continue
        run_id = enqueue_run(db, repo_id=repo.id, kind="contribution", issue_id=issue.id)
        repo.next_action_at = current
        scheduled.append({"repo_id": repo.id, "issue_id": issue.id, "run_id": run_id})
        _log.info(
            "contribution_scheduled",
            extra={"repo_id": repo.id, "issue_id": issue.id, "run_id": run_id},
        )
    db.flush()
    return {"scheduled": len(scheduled), "skipped_budget": False, "runs": scheduled}
