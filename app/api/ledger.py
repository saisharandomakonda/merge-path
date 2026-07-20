"""Read-only inspection endpoints for the evidence and action ledger."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.auth import current_user
from app.db.models import (
    ActionProposal,
    EvidenceBundle,
    PolicyVersion,
    PublicAction,
    RepoPlaybookVersion,
    Repository,
    ReviewDecision,
    User,
)
from app.db.session import get_db
from app.services.action_ledger import verify_evidence_bundle

router = APIRouter()
DbDep = Annotated[Session, Depends(get_db)]
UserDep = Annotated[User, Depends(current_user)]


def _page(items: list[dict[str, Any]], *, total: int, page: int, page_size: int) -> dict[str, Any]:
    return {"items": items, "total": total, "page": page, "page_size": page_size}


def _evidence_row(db: Session, row: EvidenceBundle) -> dict[str, Any]:
    verified, reasons = verify_evidence_bundle(db, row)
    return {
        "id": row.id,
        "repo_id": row.repo_id,
        "issue_id": row.issue_id,
        "run_id": row.run_id,
        "upstream_commit_sha": row.upstream_commit_sha,
        "issue_snapshot_hash": row.issue_snapshot_hash,
        "thread_snapshot_hash": row.thread_snapshot_hash,
        "repo_playbook_version_id": row.repo_playbook_version_id,
        "reproduction": row.reproduction,
        "diagnosis": row.diagnosis,
        "validation_summary": row.validation_summary,
        "diff_hash": row.diff_hash,
        "files_changed": row.files_changed,
        "loc_added": row.loc_added,
        "loc_removed": row.loc_removed,
        "source_manifest": row.source_manifest,
        "content_hash": row.content_hash,
        "verification": {"verified": verified, "reason_codes": reasons},
        "created_at": row.created_at,
    }


def _proposal_row(row: ActionProposal) -> dict[str, Any]:
    return {
        "id": row.id,
        "repo_id": row.repo_id,
        "issue_id": row.issue_id,
        "pr_id": row.pr_id,
        "run_id": row.run_id,
        "action_type": row.action_type,
        "evidence_bundle_id": row.evidence_bundle_id,
        "policy_version_id": row.policy_version_id,
        "payload": row.payload,
        "payload_hash": row.payload_hash,
        "risk_tier": row.risk_tier,
        "status": row.status,
        "invalidated_reason": row.invalidated_reason,
        "created_at": row.created_at,
        "reviewed_at": row.reviewed_at,
        "expires_at": row.expires_at,
    }


def _review_row(row: ReviewDecision) -> dict[str, Any]:
    return {
        "id": row.id,
        "reviewer_type": row.reviewer_type,
        "reviewer_version": row.reviewer_version,
        "proposal_payload_hash": row.proposal_payload_hash,
        "evidence_content_hash": row.evidence_content_hash,
        "policy_content_hash": row.policy_content_hash,
        "verdict": row.verdict,
        "reason_codes": row.reason_codes,
        "findings": row.findings,
        "is_hard_gate": row.is_hard_gate,
        "created_at": row.created_at,
    }


def _public_action_row(row: PublicAction) -> dict[str, Any]:
    return {
        "id": row.id,
        "proposal_id": row.proposal_id,
        "idempotency_key": row.idempotency_key,
        "action_type": row.action_type,
        "status": row.status,
        "github_resource_id": row.github_resource_id,
        "github_url": row.github_url,
        "attempt_count": row.attempt_count,
        "last_error_code": row.last_error_code,
        "policy_version_id": row.policy_version_id,
        "evidence_content_hash": row.evidence_content_hash,
        "requested_at": row.requested_at,
        "executed_at": row.executed_at,
        "reconciled_at": row.reconciled_at,
    }


@router.get("/evidence")
def list_evidence(
    db: DbDep,
    user: UserDep,
    repo_id: int | None = None,
    issue_id: int | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    query = (
        db.query(EvidenceBundle)
        .join(Repository, Repository.id == EvidenceBundle.repo_id)
        .filter(Repository.user_id == user.id)
    )
    if repo_id is not None:
        query = query.filter(EvidenceBundle.repo_id == repo_id)
    if issue_id is not None:
        query = query.filter(EvidenceBundle.issue_id == issue_id)
    total = query.count()
    rows = (
        query.order_by(EvidenceBundle.created_at.desc(), EvidenceBundle.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return _page([_evidence_row(db, row) for row in rows], total=total, page=page, page_size=page_size)


@router.get("/evidence/{evidence_id}")
def evidence_detail(evidence_id: int, db: DbDep, user: UserDep) -> dict[str, Any]:
    row = (
        db.query(EvidenceBundle)
        .join(Repository, Repository.id == EvidenceBundle.repo_id)
        .filter(EvidenceBundle.id == evidence_id, Repository.user_id == user.id)
        .first()
    )
    if row is None:
        raise HTTPException(status_code=404, detail={"error": "evidence_not_found"})
    return _evidence_row(db, row)


@router.get("/proposals")
def list_proposals(
    db: DbDep,
    user: UserDep,
    repo_id: int | None = None,
    status: str | None = None,
    action_type: str | None = None,
    risk_tier: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    query = (
        db.query(ActionProposal)
        .join(Repository, Repository.id == ActionProposal.repo_id)
        .filter(Repository.user_id == user.id)
    )
    if repo_id is not None:
        query = query.filter(ActionProposal.repo_id == repo_id)
    if status:
        query = query.filter(ActionProposal.status == status)
    if action_type:
        query = query.filter(ActionProposal.action_type == action_type)
    if risk_tier:
        query = query.filter(ActionProposal.risk_tier == risk_tier)
    total = query.count()
    rows = (
        query.order_by(ActionProposal.created_at.desc(), ActionProposal.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return _page([_proposal_row(row) for row in rows], total=total, page=page, page_size=page_size)


@router.get("/proposals/{proposal_id}")
def proposal_detail(proposal_id: int, db: DbDep, user: UserDep) -> dict[str, Any]:
    row = (
        db.query(ActionProposal)
        .join(Repository, Repository.id == ActionProposal.repo_id)
        .filter(ActionProposal.id == proposal_id, Repository.user_id == user.id)
        .first()
    )
    if row is None:
        raise HTTPException(status_code=404, detail={"error": "proposal_not_found"})
    result = _proposal_row(row)
    reviews = (
        db.query(ReviewDecision)
        .filter(ReviewDecision.proposal_id == row.id)
        .order_by(ReviewDecision.created_at.asc(), ReviewDecision.id.asc())
        .all()
    )
    action = db.query(PublicAction).filter(PublicAction.proposal_id == row.id).first()
    result["reviews"] = [_review_row(review) for review in reviews]
    result["public_action"] = _public_action_row(action) if action else None
    return result


@router.get("/playbooks")
def list_playbooks(
    db: DbDep,
    user: UserDep,
    repo_id: int | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    query = (
        db.query(RepoPlaybookVersion)
        .join(Repository, Repository.id == RepoPlaybookVersion.repo_id)
        .filter(Repository.user_id == user.id)
    )
    if repo_id is not None:
        query = query.filter(RepoPlaybookVersion.repo_id == repo_id)
    if status:
        query = query.filter(RepoPlaybookVersion.status == status)
    rows = query.order_by(RepoPlaybookVersion.repo_id, RepoPlaybookVersion.version.desc()).all()
    return {
        "items": [
            {
                "id": row.id,
                "repo_id": row.repo_id,
                "version": row.version,
                "source_commit_sha": row.source_commit_sha,
                "source_hash": row.source_hash,
                "hard_rules": row.hard_rules,
                "commands": row.commands,
                "pr_conventions": row.pr_conventions,
                "voice_profile": row.voice_profile,
                "status": row.status,
                "created_at": row.created_at,
            }
            for row in rows
        ],
        "total": len(rows),
    }


@router.get("/policies")
def list_policies(
    db: DbDep,
    _user: UserDep,
    policy_type: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    query = db.query(PolicyVersion)
    if policy_type:
        query = query.filter(PolicyVersion.policy_type == policy_type)
    if status:
        query = query.filter(PolicyVersion.status == status)
    rows = query.order_by(PolicyVersion.policy_type, PolicyVersion.created_at.desc()).all()
    return {
        "items": [
            {
                "id": row.id,
                "parent_id": row.parent_id,
                "policy_type": row.policy_type,
                "version": row.version,
                "content_hash": row.content_hash,
                "parameters": row.parameters,
                "status": row.status,
                "created_by": row.created_by,
                "approved_by": row.approved_by,
                "approved_at": row.approved_at,
                "created_at": row.created_at,
            }
            for row in rows
        ],
        "total": len(rows),
    }


@router.get("/public-actions")
def list_public_actions(
    db: DbDep,
    user: UserDep,
    status: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    query = (
        db.query(PublicAction)
        .join(ActionProposal, ActionProposal.id == PublicAction.proposal_id)
        .join(Repository, Repository.id == ActionProposal.repo_id)
        .filter(Repository.user_id == user.id)
    )
    if status:
        query = query.filter(PublicAction.status == status)
    total = query.count()
    rows = (
        query.order_by(PublicAction.requested_at.desc(), PublicAction.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return _page(
        [_public_action_row(row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
    )
