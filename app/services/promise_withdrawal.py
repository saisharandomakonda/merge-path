"""WP4: withdraw gracefully when a public commitment can't be met.

architecture.html ⑦ requires that no obligation rots silently. The outcome
observer escalates a follow-through task once its SLA passes; this module turns
that escalation into an honest, short public reply — drafted, then routed
through the normal proposal → review → gateway chain like any other public act.

Withdrawal text never promises anything new. That is the whole point: the
failure mode being corrected is a promise that was never kept.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.db.models import (
    ActionProposal,
    FollowThroughTask,
    Issue,
    PolicyVersion,
    Repository,
)
from app.services.action_ledger import ProposalDraft, create_action_proposal
from app.utils.logging import get_logger

_log = get_logger(__name__)

WITHDRAWAL_VERSION = "withdrawal-v1"

_WITHDRAWAL_TEXT = (
    "Following up on my earlier comment here: I'm not able to take this "
    "forward, so I don't want to leave it looking claimed. Treating it as "
    "unclaimed from my side — apologies for the noise."
)


def compose_withdrawal(issue: Issue | None = None) -> str:
    """The withdrawal body. Deliberately short, and promises nothing."""
    return _WITHDRAWAL_TEXT


def _already_withdrawn(db: Session, issue_id: int) -> bool:
    return (
        db.query(ActionProposal)
        .filter(
            ActionProposal.issue_id == issue_id,
            ActionProposal.action_type == "reply_to_review",
            ActionProposal.status.notin_(("invalidated", "blocked")),
        )
        .first()
        is not None
    )


def _active_policy(db: Session) -> PolicyVersion | None:
    return (
        db.query(PolicyVersion)
        .filter(PolicyVersion.policy_type == "action", PolicyVersion.status == "active")
        .order_by(PolicyVersion.id.desc())
        .first()
    )


def _withdrawal_evidence(
    db: Session,
    *,
    repo: Repository,
    issue: Issue,
    task: FollowThroughTask,
    now: datetime,
):
    """Build the evidence bundle backing a withdrawal.

    The facts are entirely local and checkable: an obligation was recorded, its
    SLA elapsed, and no pull request exists for the issue. No reproduction or
    diff is claimed, so the bundle carries diagnosis only.
    """
    from app.schemas.ledger import EvidenceBundleDraft
    from app.services.action_ledger import (
        canonical_hash,
        create_evidence_bundle,
        redact_for_storage,
    )
    from app.services.contribution_proposer import _ensure_playbook, _upstream_commit_sha

    upstream_sha = _upstream_commit_sha(issue)
    if upstream_sha is None:
        return None
    playbook = _ensure_playbook(db, repo=repo, upstream_sha=upstream_sha)
    due_at = task.due_at.isoformat() if task.due_at else None
    issue_snapshot = {
        "number": issue.github_number,
        "title": issue.title,
        "state": issue.github_state,
        "url": issue.github_url,
    }
    return create_evidence_bundle(
        db,
        EvidenceBundleDraft(
            repo_id=repo.id,
            issue_id=issue.id,
            upstream_commit_sha=upstream_sha,
            issue_snapshot_hash=canonical_hash(redact_for_storage(issue_snapshot)),
            repo_playbook_version_id=playbook.id,
            diagnosis={
                "obligation": task.action_type,
                "reason_codes": list(task.reason_codes or []),
                "due_at": due_at,
                "evaluated_at": now.isoformat(),
                "claims": [
                    {
                        "symbol": "follow_through_task",
                        "evidence": f"task {task.id} escalated without fulfilment by {due_at}",
                    }
                ],
            },
            source_manifest={
                "follow_through_task": {"id": task.id, "status": task.status},
                "issue": {"number": issue.github_number},
                "withdrawal_version": WITHDRAWAL_VERSION,
            },
        ),
    )


def draft_withdrawals_for_breached_promises(
    db: Session, *, limit: int = 10, now: datetime | None = None
) -> dict[str, Any]:
    """Draft one withdrawal proposal per escalated obligation.

    Only escalated tasks are considered — a task is escalated exactly when its
    SLA elapsed without fulfilment. Each issue gets at most one outstanding
    withdrawal proposal, and nothing is sent here: the gateway still applies
    review and idempotency.
    """
    current = now or datetime.now(UTC)
    policy = _active_policy(db)
    drafted: list[int] = []
    skipped = 0

    tasks = (
        db.query(FollowThroughTask)
        .filter(
            FollowThroughTask.status == "escalated",
            FollowThroughTask.issue_id.is_not(None),
        )
        .order_by(FollowThroughTask.due_at.asc())
        .limit(limit * 4)
        .all()
    )
    for task in tasks:
        if len(drafted) >= limit:
            break
        issue = db.get(Issue, task.issue_id)
        repo = db.get(Repository, task.repo_id)
        if issue is None or repo is None or policy is None:
            skipped += 1
            continue
        if _already_withdrawn(db, issue.id):
            skipped += 1
            continue
        evidence = _withdrawal_evidence(db, repo=repo, issue=issue, task=task, now=current)
        if evidence is None:
            skipped += 1
            continue
        proposal = create_action_proposal(
            db,
            ProposalDraft(
                repo_id=repo.id,
                issue_id=issue.id,
                action_type="reply_to_review",
                evidence_bundle_id=evidence.id,
                policy_version_id=policy.id,
                payload={
                    "issue_number": issue.github_number,
                    "issue_url": issue.github_url,
                    "body": compose_withdrawal(issue),
                    "withdrawal_version": WITHDRAWAL_VERSION,
                    "prepared_locally": True,
                },
                risk_tier="low",
                expires_at=current + timedelta(days=3),
            ),
        )
        drafted.append(proposal.id)
        _log.info(
            "withdrawal_drafted",
            extra={"task_id": task.id, "issue_id": issue.id, "proposal_id": proposal.id},
        )
    return {"drafted": len(drafted), "skipped": skipped, "proposal_ids": drafted}
