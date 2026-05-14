"""Comments endpoint — every issue comment the bot has touched.

A read-only aggregator over `issue_comments`, joined to `issues` +
`repositories` so the UI can show repo + issue number alongside each row.
Filters: kind, status, repo_id, issue_id. Most recent first.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.auth import current_user
from app.db.models import Issue, IssueComment, Repository, User
from app.db.session import get_db
from app.schemas.comment import CommentRow

router = APIRouter()


@router.get("/comments")
def list_comments(
    kind: str | None = Query(default=None, description="first_contact | engagement_nudge | discussion_reply | pr_precursor"),
    status: str | None = Query(default=None, description="posted | skipped"),
    repo_id: int | None = None,
    issue_id: int | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict:
    """List comments the bot has drafted/posted, newest first.

    Scoped to the current user's repositories.
    """
    q = (
        db.query(IssueComment, Issue, Repository)
        .join(Issue, Issue.id == IssueComment.issue_id)
        .join(Repository, Repository.id == Issue.repo_id)
        .filter(Repository.user_id == user.id)
    )
    if kind:
        q = q.filter(IssueComment.kind == kind)
    if status:
        q = q.filter(IssueComment.status == status)
    if repo_id is not None:
        q = q.filter(Repository.id == repo_id)
    if issue_id is not None:
        q = q.filter(IssueComment.issue_id == issue_id)

    total = q.count()
    rows = (
        q.order_by(IssueComment.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    items = [
        CommentRow(
            id=c.id,
            issue_id=c.issue_id,
            issue_number=i.github_number,
            issue_title=i.title,
            repo_id=r.id,
            repo_full_name=f"{r.upstream_owner}/{r.upstream_name}",
            kind=c.kind,
            status=c.status,
            drafted_text=c.drafted_text,
            posted_text=c.posted_text,
            posted_url=c.posted_url,
            github_comment_id=c.github_comment_id,
            posted_at=c.posted_at,
            created_at=c.created_at,
        ).model_dump()
        for (c, i, r) in rows
    ]

    # Counts by kind so the UI can show tab badges without a second request.
    from sqlalchemy import func

    rows_by_kind = (
        db.query(IssueComment.kind, func.count(IssueComment.id))
        .join(Issue, Issue.id == IssueComment.issue_id)
        .join(Repository, Repository.id == Issue.repo_id)
        .filter(Repository.user_id == user.id)
        .group_by(IssueComment.kind)
        .all()
    )
    counts_by_kind = {k: n for (k, n) in rows_by_kind}

    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "counts_by_kind": counts_by_kind,
    }
