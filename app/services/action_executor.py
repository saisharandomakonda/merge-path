"""F1: the outbox executor — the piece that lets the system actually act.

QA finding Q7: proposals reached ``allowed`` and then sat forever, because
nothing in the codebase ever called the Public Action Gateway.  The
transactional-outbox design (spec 08) requires exactly this sweep:

1. every ``allowed`` proposal without an outbox row is queued, with freshness
   taken from its own immutable evidence bundle;
2. every ``requested`` outbox row is executed through the gateway, which
   re-verifies review status, the write switch, and idempotency before any
   network call.

The sweep never widens permissions — a proposal that is not ``allowed`` is
untouchable here, and a failed execution stays visible instead of being
retried hot.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import ActionProposal, EvidenceBundle, PublicAction
from app.schemas.ledger import ProposalFreshness
from app.services.action_ledger import queue_public_action
from app.services.public_action_gateway import (
    PublicActionExecutionError,
    PublicActionGatewayNotReady,
    execute_public_action,
)
from app.utils.logging import get_logger

_log = get_logger(__name__)


def _freshness_from_evidence(evidence: EvidenceBundle) -> ProposalFreshness:
    return ProposalFreshness.model_validate(
        {
            "upstream_commit_sha": evidence.upstream_commit_sha,
            "issue_snapshot_hash": evidence.issue_snapshot_hash,
            "thread_snapshot_hash": evidence.thread_snapshot_hash,
            "repo_playbook_version_id": evidence.repo_playbook_version_id,
        }
    )


def review_pending_proposals(db: Session, *, limit: int = 10) -> dict[str, int]:
    """Run independent review over proposals no pipeline stage will visit.

    Sweep-drafted proposals (promise withdrawals, future ad-hoc replies) are
    created outside a run, so the pipeline's review stage never sees them.
    The reviewers themselves stay the only authority — this just invokes them.
    """
    from app.services.independent_review import review_proposal

    outcomes: dict[str, int] = {}
    rows = (
        db.query(ActionProposal)
        .filter(ActionProposal.status.in_(("draft", "reviewing")))
        .order_by(ActionProposal.id.asc())
        .limit(limit)
        .all()
    )
    for proposal in rows:
        try:
            status = review_proposal(db, proposal_id=proposal.id)
        except Exception as exc:
            _log.warning("sweep review failed proposal=%s: %s", proposal.id, exc)
            continue
        outcomes[status] = outcomes.get(status, 0) + 1
    return outcomes


def queue_allowed_proposals(db: Session, *, limit: int = 10) -> list[int]:
    """Create outbox rows for allowed proposals that have none yet."""
    queued: list[int] = []
    rows = (
        db.query(ActionProposal)
        .filter(ActionProposal.status == "allowed")
        .order_by(ActionProposal.id.asc())
        .limit(limit * 4)
        .all()
    )
    for proposal in rows:
        if len(queued) >= limit:
            break
        existing = (
            db.query(PublicAction)
            .filter(PublicAction.proposal_id == proposal.id)
            .first()
        )
        if existing is not None:
            continue
        evidence = db.get(EvidenceBundle, proposal.evidence_bundle_id)
        if evidence is None:
            continue
        try:
            action = queue_public_action(
                db,
                proposal_id=proposal.id,
                freshness=_freshness_from_evidence(evidence),
            )
        except Exception as exc:
            _log.warning(
                "outbox queue refused proposal=%s: %s: %s",
                proposal.id,
                type(exc).__name__,
                exc,
            )
            continue
        queued.append(action.id)
        _log.info("outbox_queued", extra={"proposal_id": proposal.id, "action_id": action.id})
    return queued


def execute_requested_actions(db: Session, *, limit: int = 5) -> dict[str, Any]:
    """Drive requested outbox rows through the gateway."""
    executed: list[dict[str, Any]] = []
    failed: list[int] = []
    rows = (
        db.query(PublicAction)
        .filter(PublicAction.status == "requested")
        .order_by(PublicAction.requested_at.asc())
        .limit(limit)
        .all()
    )
    for action in rows:
        try:
            result = execute_public_action(db, public_action_id=action.id)
            executed.append(
                {"action_id": result.id, "type": result.action_type, "url": result.github_url}
            )
            _log.info(
                "public_action_executed",
                extra={"action_id": result.id, "url": result.github_url},
            )
        except PublicActionGatewayNotReady:
            # Writes are switched off in this environment: leave rows queued.
            return {"executed": executed, "failed": failed, "writes_disabled": True}
        except PublicActionExecutionError as exc:
            failed.append(action.id)
            _log.warning("public action %s failed: %s", action.id, exc)
    return {"executed": executed, "failed": failed, "writes_disabled": False}


def run_action_executor(db: Session) -> dict[str, Any]:
    """One full sweep: queue what is allowed, execute what is queued."""
    if not settings.action_executor_enabled:
        return {"enabled": False, "queued": [], "executed": [], "failed": []}
    reviewed = review_pending_proposals(db)
    queued = queue_allowed_proposals(db)
    result = execute_requested_actions(db)
    return {"enabled": True, "reviewed": reviewed, "queued": queued, **result}
