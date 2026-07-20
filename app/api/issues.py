"""Issue endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.auth import current_user
from app.db.models import (
    FixPlan,
    Issue,
    IssueComment,
    IssueInvestigation,
    Patch,
    PullRequest,
    Repository,
    User,
)
from app.db.session import get_db
from app.pipeline.queue import enqueue_run
from app.schemas.issue import IssueDetail, IssueRow, SkipRequest
from app.services.mode import ModeGateError

router = APIRouter()


def _enqueue_or_409(db: Session, *, repo_id: int, kind: str, issue_id: int) -> int:
    """Wrap enqueue_run so the mode gate becomes a clean 409."""
    try:
        return enqueue_run(db, repo_id=repo_id, kind=kind, issue_id=issue_id)
    except ModeGateError as exc:
        raise HTTPException(
            status_code=409,
            detail={"error": "mode_blocked", "message": str(exc)},
        ) from None


def _row(i: Issue) -> dict:
    return IssueRow(
        id=i.id,
        repo_id=i.repo_id,
        github_number=i.github_number,
        title=i.title,
        labels=i.labels or [],
        github_state=i.github_state,
        github_url=i.github_url,
        score=i.score,
        eligibility_verdict=i.eligibility_verdict,
        filter_reason=i.filter_reason,
        reproducibility_confidence=float(i.reproducibility_confidence)
        if i.reproducibility_confidence is not None
        else None,
        status=i.status,
        detected_at=i.detected_at,
    ).model_dump()


@router.get("/repos/{repo_id}/issues")
def list_issues(
    repo_id: int,
    status: str | None = None,
    min_score: int | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict:
    repo = db.query(Repository).filter(Repository.id == repo_id, Repository.user_id == user.id).first()
    if not repo:
        raise HTTPException(status_code=404, detail={"error": "repo_not_found", "message": "no such repo"})
    q = db.query(Issue).filter(Issue.repo_id == repo.id)
    if status:
        q = q.filter(Issue.status == status)
    if min_score is not None:
        q = q.filter(Issue.score >= min_score)
    total = q.count()
    rows = q.order_by(Issue.score.desc()).offset((page - 1) * page_size).limit(page_size).all()
    return {
        "items": [_row(i) for i in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.get("/issues/{issue_id}")
def issue_detail(issue_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)) -> dict:
    i = db.query(Issue).filter(Issue.id == issue_id).first()
    if not i:
        raise HTTPException(status_code=404, detail={"error": "issue_not_found", "message": "no such issue"})
    repo = db.query(Repository).filter(Repository.id == i.repo_id, Repository.user_id == user.id).first()
    if not repo:
        raise HTTPException(status_code=404, detail={"error": "issue_not_found", "message": "no such issue"})
    fp = db.query(FixPlan).filter(FixPlan.issue_id == i.id).order_by(FixPlan.id.desc()).first()
    patch = db.query(Patch).filter(Patch.issue_id == i.id).order_by(Patch.id.desc()).first()
    comment = (
        db.query(IssueComment).filter(IssueComment.issue_id == i.id).order_by(IssueComment.id.desc()).first()
    )
    investigation = (
        db.query(IssueInvestigation)
        .filter(IssueInvestigation.issue_id == i.id)
        .order_by(IssueInvestigation.created_at.desc())
        .first()
    )
    pr = db.query(PullRequest).filter(PullRequest.issue_id == i.id).order_by(PullRequest.id.desc()).first()
    detail = IssueDetail(
        **_row(i),
        body=i.body,
        score_breakdown=i.score_breakdown or {},
        reproduction_log=i.reproduction_log,
        abandon_reason=i.abandon_reason,
        fix_plan=(
            {
                "id": fp.id,
                "root_cause": fp.root_cause,
                "target_files": fp.target_files or [],
                "approach": fp.approach,
            }
            if fp
            else None
        ),
        latest_patch=(
            {
                "id": patch.id,
                "diff_text": patch.diff_text,
                "loc_added": patch.loc_added,
                "loc_removed": patch.loc_removed,
                "status": patch.status,
            }
            if patch
            else None
        ),
        comment=(
            {"id": comment.id, "posted_url": comment.posted_url, "status": comment.status}
            if comment
            else None
        ),
        investigation=(
            {
                "id": investigation.id,
                "decision": investigation.decision,
                "decision_reason": investigation.decision_reason,
                "confidence": float(investigation.confidence) if investigation.confidence is not None else None,
                "markdown_summary": investigation.markdown_summary,
                "created_at": investigation.created_at.isoformat() if investigation.created_at else None,
            }
            if investigation
            else None
        ),
        pr=(
            {
                "id": pr.id,
                "upstream_pr_number": pr.upstream_pr_number,
                "upstream_url": pr.upstream_url,
                "status": pr.status,
            }
            if pr
            else None
        ),
    )
    return detail.model_dump()


@router.get("/issues/{issue_id}/investigations")
def issue_investigations(
    issue_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict:
    i, _repo = _issue_and_repo(db, issue_id, user)
    rows = (
        db.query(IssueInvestigation)
        .filter(IssueInvestigation.issue_id == i.id)
        .order_by(IssueInvestigation.created_at.desc())
        .limit(20)
        .all()
    )
    return {
        "items": [
            {
                "id": row.id,
                "decision": row.decision,
                "decision_reason": row.decision_reason,
                "confidence": float(row.confidence) if row.confidence is not None else None,
                "markdown_summary": row.markdown_summary,
                "structured": row.structured or {},
                "source_manifest": row.source_manifest or {},
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
            for row in rows
        ],
        "total": len(rows),
    }


@router.post("/issues/{issue_id}/skip")
def skip_issue(
    issue_id: int,
    body: SkipRequest,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict:
    i = db.query(Issue).filter(Issue.id == issue_id).first()
    if not i:
        raise HTTPException(status_code=404, detail={"error": "issue_not_found", "message": "no such issue"})
    i.status = "skipped"
    i.abandon_reason = body.reason
    db.commit()
    return {"id": i.id, "status": "skipped"}


# Issue statuses from which a fix run may legitimately start (i.e. the
# maintainer signal already happened — see build_docs/policies/engagement_voice.md).
_CONTRIBUTION_ELIGIBLE_STATUSES = {
    "detected", "engaged", "fixing", "proposal_ready", "abandoned", "failed"
}


def _issue_and_repo(db: Session, issue_id: int, user: User) -> tuple[Issue, Repository]:
    i = db.query(Issue).filter(Issue.id == issue_id).first()
    if not i:
        raise HTTPException(status_code=404, detail={"error": "issue_not_found", "message": "no such issue"})
    repo = db.query(Repository).filter(Repository.id == i.repo_id, Repository.user_id == user.id).first()
    if not repo:
        raise HTTPException(status_code=404, detail={"error": "issue_not_found", "message": "no such issue"})
    return i, repo


@router.post("/issues/{issue_id}/retry", status_code=202)
def retry_issue(
    issue_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict:
    i, repo = _issue_and_repo(db, issue_id, user)
    if repo.paused:
        raise HTTPException(status_code=409, detail={"error": "repo_paused", "message": "repo is paused"})
    if i.status not in _CONTRIBUTION_ELIGIBLE_STATUSES:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "issue_not_contribution_eligible",
                "message": (
                    "issue has not been engaged yet — comment first via /engage, "
                    "or skip the wait via /fast-track"
                ),
            },
        )
    run_id = _enqueue_or_409(db, repo_id=repo.id, kind="contribution", issue_id=i.id)
    db.commit()
    return {"run_id": run_id, "kind": "contribution", "status": "pending"}


@router.post("/issues/{issue_id}/engage", status_code=202)
def engage_issue(
    issue_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict:
    """Kick off the comment-first engagement pipeline: reproduce → post a
    first-contact comment → mark the issue `commented`. No code is written."""
    i, repo = _issue_and_repo(db, issue_id, user)
    if repo.paused:
        raise HTTPException(status_code=409, detail={"error": "repo_paused", "message": "repo is paused"})
    if i.status not in ("detected",):
        raise HTTPException(
            status_code=409,
            detail={
                "error": "issue_not_engageable",
                "message": f"issue is in status '{i.status}', not 'detected'",
            },
        )
    run_id = enqueue_run(db, repo_id=repo.id, kind="contribution", issue_id=i.id)
    db.commit()
    return {"run_id": run_id, "kind": "contribution", "status": "pending"}


@router.post("/issues/{issue_id}/contribute", status_code=202)
def contribute_issue(
    issue_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict:
    """Start one local evidence-first contribution proposal run."""

    i, repo = _issue_and_repo(db, issue_id, user)
    if repo.paused:
        raise HTTPException(status_code=409, detail={"error": "repo_paused", "message": "repo is paused"})
    if i.status not in _CONTRIBUTION_ELIGIBLE_STATUSES:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "issue_not_contribution_eligible",
                "message": f"issue is in status '{i.status}', not eligible for contribution",
            },
        )
    run_id = _enqueue_or_409(db, repo_id=repo.id, kind="contribution", issue_id=i.id)
    db.commit()
    return {"run_id": run_id, "kind": "contribution", "status": "pending"}


@router.post("/issues/{issue_id}/fast-track", status_code=202)
def fast_track_issue(
    issue_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict:
    """Skip the wait — mark the issue `engaged` and queue the fix pipeline now.
    For when maintainer interest is already obvious."""
    i, repo = _issue_and_repo(db, issue_id, user)
    if repo.paused:
        raise HTTPException(status_code=409, detail={"error": "repo_paused", "message": "repo is paused"})
    # Queue the fix first; if mode blocks it, don't bump the issue status.
    try:
        run_id = enqueue_run(db, repo_id=repo.id, kind="contribution", issue_id=i.id)
    except ModeGateError as exc:
        raise HTTPException(
            status_code=409,
            detail={"error": "mode_blocked", "message": str(exc)},
        ) from None
    db.commit()
    return {"run_id": run_id, "kind": "contribution", "status": "pending", "issue_status": i.status}
