"""Authenticated, audited local controls for proposal and repository state."""

from __future__ import annotations

import hmac

from fastapi import Header, HTTPException
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import ActionProposal, OperatorControlAudit, Repository
from app.schemas.ledger import ReviewDraft
from app.services.action_ledger import (
    LedgerValidationError,
    append_review_decision,
    evaluate_proposal_reviews,
    redact_for_storage,
)


def require_operator_control(
    x_mergepath_control_token: str | None = Header(default=None),
) -> None:
    """Require an environment-held local control token without logging it."""

    expected = settings.operator_control_token
    if not expected:
        raise HTTPException(status_code=503, detail={"error": "operator_control_not_configured"})
    if not x_mergepath_control_token or not hmac.compare_digest(x_mergepath_control_token, expected):
        raise HTTPException(status_code=401, detail={"error": "operator_control_auth_required"})


def approve_proposal(
    db: Session,
    *,
    proposal: ActionProposal,
    actor_user_id: int,
    reason: str,
) -> OperatorControlAudit:
    """Record a human approval without allowing it to overrule a hard block."""

    previous_state = proposal.status
    derived = evaluate_proposal_reviews(db, proposal)
    if derived == "blocked":
        raise LedgerValidationError("blocked proposals cannot be operator-approved")
    if derived == "reviewing":
        raise LedgerValidationError("complete deterministic review before operator approval")
    append_review_decision(
        db,
        proposal_id=proposal.id,
        draft=ReviewDraft(
            reviewer_type="operator_approval",
            reviewer_version="m3-local-control-v1",
            verdict="allow",
            reason_codes=["operator_approved_after_human_review"],
            findings={"reason": redact_for_storage(reason)},
            is_hard_gate=True,
        ),
    )
    resulting_state = evaluate_proposal_reviews(db, proposal)
    audit = _audit(
        actor_user_id=actor_user_id,
        proposal_id=proposal.id,
        action="approve",
        reason=reason,
        previous_state=previous_state,
        resulting_state=resulting_state,
    )
    db.add(audit)
    db.flush()
    return audit


def reject_proposal(
    db: Session,
    *,
    proposal: ActionProposal,
    actor_user_id: int,
    reason: str,
) -> OperatorControlAudit:
    """Record a human rejection as a hard, exact-hash review decision."""

    previous_state = proposal.status
    append_review_decision(
        db,
        proposal_id=proposal.id,
        draft=ReviewDraft(
            reviewer_type="operator_approval",
            reviewer_version="m3-local-control-v1",
            verdict="block",
            reason_codes=["operator_rejected"],
            findings={"reason": redact_for_storage(reason)},
            is_hard_gate=True,
        ),
    )
    resulting_state = evaluate_proposal_reviews(db, proposal)
    audit = _audit(
        actor_user_id=actor_user_id,
        proposal_id=proposal.id,
        action="reject",
        reason=reason,
        previous_state=previous_state,
        resulting_state=resulting_state,
    )
    db.add(audit)
    db.flush()
    return audit


def set_repository_pause(
    db: Session,
    *,
    repo: Repository,
    actor_user_id: int,
    paused: bool,
    reason: str,
) -> OperatorControlAudit:
    """Pause or resume one repository and store an immutable control receipt."""

    previous_state = "paused" if repo.paused else "active"
    repo.paused = paused
    repo.pause_reason = redact_for_storage(reason) if paused else None
    resulting_state = "paused" if paused else "active"
    audit = _audit(
        actor_user_id=actor_user_id,
        repo_id=repo.id,
        action="pause" if paused else "resume",
        reason=reason,
        previous_state=previous_state,
        resulting_state=resulting_state,
    )
    db.add(audit)
    db.flush()
    return audit


def _audit(
    *,
    actor_user_id: int,
    action: str,
    reason: str,
    previous_state: str | None,
    resulting_state: str | None,
    proposal_id: int | None = None,
    repo_id: int | None = None,
) -> OperatorControlAudit:
    return OperatorControlAudit(
        actor_user_id=actor_user_id,
        proposal_id=proposal_id,
        repo_id=repo_id,
        action=action,
        reason=redact_for_storage(reason),
        previous_state=previous_state,
        resulting_state=resulting_state,
    )
