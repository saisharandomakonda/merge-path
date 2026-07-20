"""Operator queue and authenticated controls for the M3 local review gate."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.auth import current_user
from app.api.ledger import _evidence_row, _proposal_row, _review_row
from app.db.models import ActionProposal, EvidenceBundle, Repository, ReviewDecision, User
from app.db.session import get_db
from app.schemas.ledger import OperatorControlRequest
from app.services.independent_review import review_proposal
from app.services.operator_controls import (
    approve_proposal,
    reject_proposal,
    require_operator_control,
)

router = APIRouter()
DbDep = Annotated[Session, Depends(get_db)]
UserDep = Annotated[User, Depends(current_user)]
ControlDep = Annotated[None, Depends(require_operator_control)]


@router.get("/review-queue")
def review_queue(
    db: DbDep,
    user: UserDep,
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=30, ge=1, le=100),
) -> dict[str, Any]:
    """Return operator work with exact evidence and current review reasons."""

    statuses = [status] if status else ["reviewing", "human_review", "allowed"]
    query = (
        db.query(ActionProposal)
        .join(Repository, Repository.id == ActionProposal.repo_id)
        .filter(Repository.user_id == user.id, ActionProposal.status.in_(statuses))
    )
    total = query.count()
    rows = (
        query.order_by(ActionProposal.created_at.asc(), ActionProposal.id.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return {
        "items": [_queue_row(db, row) for row in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
        "writes_enabled": False,
    }


@router.post("/proposals/{proposal_id}/review")
def run_independent_review(proposal_id: int, db: DbDep, user: UserDep) -> dict[str, Any]:
    """Re-run local deterministic/advisory review; this never queues a write."""

    proposal = _proposal_for_user(db, proposal_id, user)
    try:
        status = review_proposal(db, proposal_id=proposal.id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail={"error": "review_rejected", "message": str(exc)}) from None
    db.commit()
    db.refresh(proposal)
    result = _queue_row(db, proposal)
    result["status"] = status
    return result


@router.post("/proposals/{proposal_id}/approve")
def approve(
    proposal_id: int,
    body: OperatorControlRequest,
    db: DbDep,
    user: UserDep,
    _control: ControlDep,
) -> dict[str, Any]:
    proposal = _proposal_for_user(db, proposal_id, user)
    try:
        audit = approve_proposal(db, proposal=proposal, actor_user_id=user.id, reason=body.reason)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail={"error": "approval_rejected", "message": str(exc)}) from None
    db.commit()
    return {"proposal_id": proposal.id, "status": proposal.status, "audit": _audit_row(audit)}


@router.post("/proposals/{proposal_id}/reject")
def reject(
    proposal_id: int,
    body: OperatorControlRequest,
    db: DbDep,
    user: UserDep,
    _control: ControlDep,
) -> dict[str, Any]:
    proposal = _proposal_for_user(db, proposal_id, user)
    try:
        audit = reject_proposal(db, proposal=proposal, actor_user_id=user.id, reason=body.reason)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail={"error": "rejection_rejected", "message": str(exc)}) from None
    db.commit()
    return {"proposal_id": proposal.id, "status": proposal.status, "audit": _audit_row(audit)}


def _queue_row(db: Session, proposal: ActionProposal) -> dict[str, Any]:
    repo = db.get(Repository, proposal.repo_id)
    evidence = db.get(EvidenceBundle, proposal.evidence_bundle_id) if proposal.evidence_bundle_id else None
    reviews = (
        db.query(ReviewDecision)
        .filter(ReviewDecision.proposal_id == proposal.id)
        .order_by(ReviewDecision.created_at.asc(), ReviewDecision.id.asc())
        .all()
    )
    return {
        "proposal": _proposal_row(proposal),
        "repository": {
            "id": repo.id if repo else proposal.repo_id,
            "full_name": f"{repo.upstream_owner}/{repo.upstream_name}" if repo else "unknown",
            "paused": bool(repo.paused) if repo else True,
            "github_url": repo.upstream_url if repo else None,
        },
        "evidence": _evidence_row(db, evidence) if evidence else None,
        "reviews": [_review_row(row) for row in reviews],
    }


def _proposal_for_user(db: Session, proposal_id: int, user: User) -> ActionProposal:
    proposal = (
        db.query(ActionProposal)
        .join(Repository, Repository.id == ActionProposal.repo_id)
        .filter(ActionProposal.id == proposal_id, Repository.user_id == user.id)
        .first()
    )
    if proposal is None:
        raise HTTPException(status_code=404, detail={"error": "proposal_not_found"})
    return proposal


def _audit_row(row: Any) -> dict[str, Any]:
    return {
        "id": row.id,
        "action": row.action,
        "proposal_id": row.proposal_id,
        "repo_id": row.repo_id,
        "previous_state": row.previous_state,
        "resulting_state": row.resulting_state,
        "created_at": row.created_at,
    }
