"""Pulse endpoints — what the system posted, and what came back.

Feeds the installable Pulse dashboard. Read-only aggregations over the same
tables the gateway and the outcome observer write, so the numbers are the
system's real footprint rather than a parallel bookkeeping.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.auth import current_user
from app.db.models import (
    ActionProposal,
    DiscoveredRepository,
    Issue,
    ObservedEvent,
    OutcomeLabel,
    PublicAction,
    PullRequest,
    Repository,
    User,
)
from app.db.session import get_db
from app.services.reply_signals import NEGATIVE_SIGNALS
from app.services.working_pool import EXHAUSTED_REASON

router = APIRouter()

COMMENT_TYPES = ("ask_one_question", "reply_to_review")
# Anything the classifier calls negative, plus our comment being taken down.
_NEGATIVE_LABELS = tuple(NEGATIVE_SIGNALS | {"our_comment_removed"})
_WINDOWS: tuple[tuple[str, str, int], ...] = (
    ("1h", "Last hour", 1),
    ("5h", "Last 5 hours", 5),
    ("24h", "Last 24 hours", 24),
    ("7d", "Last 7 days", 24 * 7),
)
_REPLY_TYPES = ("issue_comment", "pr_comment")


def _repo_ids(db: Session, user: User) -> list[int]:
    return [row[0] for row in db.query(Repository.id).filter(Repository.user_id == user.id)]


def _window_counts(db: Session, *, repo_ids: list[int], since: datetime) -> dict[str, int]:
    """Counts for one window, aggregated in SQL.

    This used to load every row in the window and count in Python, then ask for
    outcome labels with an ``IN`` list of every event id. At a week's volume
    that single query took 10.5 seconds while the other three windows took 0.02
    — the dashboard appeared to hang because it waits on all four.
    """
    action_counts = dict(
        db.query(PublicAction.action_type, func.count())
        .join(ActionProposal, ActionProposal.id == PublicAction.proposal_id)
        .filter(
            ActionProposal.repo_id.in_(repo_ids),
            PublicAction.executed_at.isnot(None),
            PublicAction.executed_at >= since,
            PublicAction.status == "succeeded",
        )
        .group_by(PublicAction.action_type)
        .all()
    )
    failed = (
        db.query(func.count(PublicAction.id))
        .join(ActionProposal, ActionProposal.id == PublicAction.proposal_id)
        .filter(
            ActionProposal.repo_id.in_(repo_ids),
            PublicAction.status == "failed",
            PublicAction.requested_at >= since,
        )
        .scalar()
        or 0
    )
    event_counts = dict(
        db.query(ObservedEvent.event_type, func.count())
        .filter(
            ObservedEvent.repo_id.in_(repo_ids),
            ObservedEvent.occurred_at >= since,
        )
        .group_by(ObservedEvent.event_type)
        .all()
    )
    # `mentions_us` lives inside the redacted payload. Reading it in SQL keeps
    # the rows in the database instead of materialising a week of events.
    mentions = (
        db.query(func.count(ObservedEvent.id))
        .filter(
            ObservedEvent.repo_id.in_(repo_ids),
            ObservedEvent.occurred_at >= since,
            ObservedEvent.event_type.in_(_REPLY_TYPES),
            func.json_extract(ObservedEvent.raw_payload_redacted, "$.mentions_us").in_(
                (1, "true", True)
            ),
        )
        .scalar()
        or 0
    )
    # A join, not an IN list of every event id in the window.
    negative = (
        db.query(func.count(OutcomeLabel.id))
        .join(ObservedEvent, ObservedEvent.id == OutcomeLabel.observed_event_id)
        .filter(
            ObservedEvent.repo_id.in_(repo_ids),
            ObservedEvent.occurred_at >= since,
            OutcomeLabel.label.in_(_NEGATIVE_LABELS),
        )
        .scalar()
        or 0
    )
    merged = (
        db.query(func.count(PullRequest.id))
        .filter(
            PullRequest.repo_id.in_(repo_ids),
            PullRequest.merged_at.isnot(None),
            PullRequest.merged_at >= since,
        )
        .scalar()
        or 0
    )
    return {
        "comments_posted": sum(n for t, n in action_counts.items() if t in COMMENT_TYPES),
        "prs_opened": action_counts.get("open_pr", 0),
        "prs_merged": merged,
        "replies_received": sum(n for t, n in event_counts.items() if t in _REPLY_TYPES),
        "mentions": mentions,
        "reviews_received": sum(
            n for t, n in event_counts.items() if t in ("pr_review", "pr_review_request")
        ),
        "negative_signals": negative,
        "comments_removed": event_counts.get("our_comment_removed", 0),
        "actions_failed": failed,
    }


@router.get("/pulse/summary")
def pulse_summary(
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    now = datetime.now(UTC)
    repo_ids = _repo_ids(db, user)
    if not repo_ids:
        repo_ids = [-1]
    windows = [
        {
            "key": key,
            "label": label,
            **_window_counts(db, repo_ids=repo_ids, since=now - timedelta(hours=hours)),
        }
        for key, label, hours in _WINDOWS
    ]
    return {
        "generated_at": now.isoformat(),
        "pool": {
            "repos_active": (
                db.query(Repository)
                .filter(Repository.user_id == user.id, Repository.paused.is_(False))
                .count()
            ),
            "issues_indexed": db.query(Issue).filter(Issue.repo_id.in_(repo_ids)).count(),
            "prs_open": (
                db.query(PullRequest)
                .filter(
                    PullRequest.repo_id.in_(repo_ids),
                    PullRequest.opened_at.isnot(None),
                    PullRequest.merged_at.is_(None),
                    PullRequest.closed_at.is_(None),
                )
                .count()
            ),
            # Rotation state: repos resting until their cooldown expires, and
            # candidates waiting on the shelf to take a freed slot.
            "repos_resting": (
                db.query(Repository)
                .filter(
                    Repository.user_id == user.id,
                    Repository.paused.is_(True),
                    Repository.pause_reason == EXHAUSTED_REASON,
                )
                .count()
            ),
            "candidates_waiting": (
                db.query(DiscoveredRepository)
                .filter(
                    DiscoveredRepository.user_id == user.id,
                    DiscoveredRepository.status.in_(("pool", "awaiting_fork")),
                )
                .count()
            ),
        },
        "windows": windows,
        "health": _health_block(db),
    }


def _health_block(db: Session) -> dict[str, Any]:
    """The autonomy doctor's latest verdict, so a stall is visible at a glance."""
    from app.services.autonomy_doctor import last_report

    report = last_report(db) or {}
    # The outbox is the only path to GitHub, so its stall time is the single
    # most diagnostic number on the page: queue deep + minutes climbing means
    # the send worker is down, whatever the rest of the dashboard shows.
    waiting = db.query(PublicAction).filter(PublicAction.status == "requested").count()
    last_send = (
        db.query(PublicAction.executed_at)
        .filter(PublicAction.executed_at.isnot(None))
        .order_by(PublicAction.executed_at.desc())
        .first()
    )
    stalled_minutes = 0
    if last_send and last_send[0]:
        stamp = last_send[0] if last_send[0].tzinfo else last_send[0].replace(tzinfo=UTC)
        stalled_minutes = int((datetime.now(UTC) - stamp).total_seconds() // 60)
    return {
        "verdict": report.get("verdict", "unknown"),
        "checked_at": report.get("at"),
        "first_broken_link": report.get("first_broken_link"),
        "actions_taken": report.get("actions_taken", []),
        "outbox_waiting": waiting,
        "outbox_stalled_minutes": stalled_minutes,
    }


@router.get("/pulse/health")
def pulse_health(
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Full self-check report: every link in the chain and what was repaired."""
    from app.services.autonomy_doctor import last_report

    return last_report(db) or {"verdict": "unknown", "checks": []}


@router.get("/pulse/comments")
def pulse_comments(
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
    limit: int = Query(default=30, ge=1, le=100),
    before: int | None = Query(default=None),
) -> dict[str, Any]:
    """The exact comments the system posted, newest first."""
    repo_ids = _repo_ids(db, user) or [-1]
    query = (
        db.query(PublicAction, ActionProposal)
        .join(ActionProposal, ActionProposal.id == PublicAction.proposal_id)
        .filter(
            ActionProposal.repo_id.in_(repo_ids),
            PublicAction.action_type.in_(COMMENT_TYPES),
            PublicAction.status.in_(("succeeded", "failed")),
        )
    )
    total = query.count()
    if before is not None:
        query = query.filter(PublicAction.id < before)
    rows = query.order_by(PublicAction.id.desc()).limit(limit).all()

    repos = {r.id: r for r in db.query(Repository).filter(Repository.id.in_(repo_ids))}
    items: list[dict[str, Any]] = []
    for action, proposal in rows:
        repo = repos.get(proposal.repo_id)
        issue = db.get(Issue, proposal.issue_id) if proposal.issue_id else None
        payload = proposal.payload or {}
        events = (
            db.query(ObservedEvent)
            .filter(
                ObservedEvent.issue_id == proposal.issue_id,
                ObservedEvent.event_type.in_(_REPLY_TYPES),
            )
            .order_by(ObservedEvent.occurred_at.desc())
            .all()
            if proposal.issue_id
            else []
        )
        removed = (
            db.query(ObservedEvent)
            .filter(
                ObservedEvent.event_type == "our_comment_removed",
                ObservedEvent.subject_external_id
                == f"our-comment-removed:{action.github_resource_id}",
            )
            .first()
            if action.github_resource_id
            else None
        )
        latest = events[0].raw_payload_redacted if events else None
        state = "failed" if action.status == "failed" else ("removed" if removed else "live")
        items.append(
            {
                "id": action.id,
                "kind": action.action_type,
                "repo": f"{repo.upstream_owner}/{repo.upstream_name}" if repo else None,
                "issue_number": issue.github_number if issue else payload.get("issue_number"),
                "issue_title": issue.title if issue else None,
                "issue_url": issue.github_url if issue else None,
                "body": payload.get("body") or "",
                "url": action.github_url,
                "posted_at": action.executed_at.isoformat() if action.executed_at else None,
                "replies": len(events),
                "mentions": sum(
                    1
                    for e in events
                    if bool((e.raw_payload_redacted or {}).get("mentions_us"))
                ),
                "last_reply_excerpt": (latest or {}).get("body_excerpt"),
                "last_reply_author": ((latest or {}).get("user") or {}).get("login"),
                "state": state,
            }
        )
    return {
        "items": items,
        "next_before": rows[-1][0].id if len(rows) == limit else None,
        "total": total,
    }
