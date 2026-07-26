"""WP6: the outcome corpus — every public act's full arc, graded.

architecture.html ⑧: one queryable place where each first-contact comment (and
later each gateway action) carries its whole story — what we said, who replied,
what the maintainer signal was, and whether it converted into a PR.  The grade
is deliberately simple and versioned so the nightly learner (⑨) trains on
stable labels:

- ``good``     — a maintainer engaged, or the thread converted to an opened PR
- ``neutral``  — posted, no human response yet
- ``bad``      — negative/stop signal, or an SLA obligation was breached
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.db.models import (
    FollowThroughTask,
    Issue,
    IssueComment,
    IssueEngagementSnapshot,
    PullRequest,
    Repository,
)

GRADER_VERSION = "grader-v1"

_NEGATIVE_KINDS = frozenset(
    {"rejected", "duplicate", "already_fixed", "reputation_warning", "policy_objection"}
)


def _grade(
    snapshot: IssueEngagementSnapshot | None,
    *,
    pr_opened: bool,
    breached: bool,
) -> tuple[str, list[str]]:
    reasons: list[str] = []
    if breached:
        reasons.append("sla_breached")
    if snapshot is not None:
        if (snapshot.negative_signal_count or 0) > 0:
            reasons.append("negative_signal")
        if (snapshot.maintainer_reply_count or 0) > 0:
            reasons.append("maintainer_engaged")
        elif (snapshot.human_reply_count or 0) > 0:
            reasons.append("human_engaged")
    if pr_opened:
        reasons.append("converted_to_pr")

    if "sla_breached" in reasons or "negative_signal" in reasons:
        return "bad", reasons
    if "converted_to_pr" in reasons or "maintainer_engaged" in reasons:
        return "good", reasons
    return "neutral", reasons


def build_comment_corpus(db: Session, *, limit: int = 500) -> dict[str, Any]:
    """Grade every posted first-contact comment's arc; newest first."""
    rows = (
        db.query(IssueComment, Issue, Repository)
        .join(Issue, Issue.id == IssueComment.issue_id)
        .join(Repository, Repository.id == Issue.repo_id)
        .filter(IssueComment.status == "posted")
        .order_by(IssueComment.created_at.desc())
        .limit(limit)
        .all()
    )
    counts = {"good": 0, "neutral": 0, "bad": 0}
    items: list[dict[str, Any]] = []
    for comment, issue, repo in rows:
        snapshot = (
            db.query(IssueEngagementSnapshot)
            .filter(IssueEngagementSnapshot.issue_id == issue.id)
            .first()
        )
        pr_opened = (
            db.query(PullRequest)
            .filter(PullRequest.issue_id == issue.id, PullRequest.opened_at.is_not(None))
            .first()
            is not None
        )
        breached = (
            db.query(FollowThroughTask)
            .filter(
                FollowThroughTask.issue_id == issue.id,
                FollowThroughTask.status == "escalated",
            )
            .first()
            is not None
        )
        grade, reasons = _grade(snapshot, pr_opened=pr_opened, breached=breached)
        counts[grade] += 1
        items.append(
            {
                "comment_id": comment.id,
                "repo": f"{repo.upstream_owner}/{repo.upstream_name}",
                "issue_number": issue.github_number,
                "issue_url": issue.github_url,
                "posted_at": comment.posted_at.isoformat() if comment.posted_at else None,
                "grade": grade,
                "reasons": reasons,
                "maintainer_replies": snapshot.maintainer_reply_count if snapshot else 0,
                "human_replies": snapshot.human_reply_count if snapshot else 0,
                "converted_to_pr": pr_opened,
            }
        )
    total = sum(counts.values())
    return {
        "grader_version": GRADER_VERSION,
        "total": total,
        "counts": counts,
        "good_rate": round(counts["good"] / total, 4) if total else 0.0,
        "conversion_rate": (
            round(sum(1 for i in items if i["converted_to_pr"]) / total, 4) if total else 0.0
        ),
        "items": items,
    }
