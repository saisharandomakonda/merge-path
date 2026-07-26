"""WP4: breached promises produce an honest withdrawal proposal, never silence."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.db.models import (
    ActionProposal,
    FollowThroughTask,
    Issue,
    ObservedEvent,
    Repository,
    User,
)
from app.services.action_ledger import create_policy_version
from app.services.promise_withdrawal import (
    compose_withdrawal,
    draft_withdrawals_for_breached_promises,
)

SHA = "a" * 40


def _breached(db, *, name="late", status="escalated"):
    user = db.query(User).first()
    repo = Repository(
        user_id=user.id,
        upstream_url=f"https://github.com/upstream/{name}",
        upstream_owner="upstream",
        upstream_name=name,
        fork_url=f"https://github.com/operator/{name}",
        fork_owner="operator",
        fork_name=name,
    )
    db.add(repo)
    db.flush()
    issue = Issue(
        repo_id=repo.id,
        github_number=11,
        title="promised but never delivered",
        github_state="open",
        github_url=f"https://github.com/upstream/{name}/issues/11",
        repro_checks={"upstream_commit_sha": SHA},
    )
    db.add(issue)
    db.flush()
    event = ObservedEvent(
        source="github",
        event_type="issue_comment",
        external_id=f"evt-{name}",
        subject_external_id=f"upstream/{name}#11",
        repo_id=repo.id,
        issue_id=issue.id,
        raw_payload_redacted={"body": "PR welcome"},
        payload_hash="h" * 64,
        occurred_at=datetime.now(UTC) - timedelta(days=9),
    )
    db.add(event)
    db.flush()
    task = FollowThroughTask(
        source_event_id=event.id,
        repo_id=repo.id,
        issue_id=issue.id,
        action_type="open_pr",
        status=status,
        reason_codes=["github_comment:invited"],
        due_at=datetime.now(UTC) - timedelta(days=2),
    )
    db.add(task)
    db.flush()
    create_policy_version(
        db, policy_type="action", version=f"wd-{name}",
        parameters={"allowed_actions": ["reply_to_review"]},
        created_by="human", status="active", approved_by="tester",
    )
    return repo, issue, task


def test_withdrawal_text_promises_nothing():
    text = compose_withdrawal()
    lowered = text.lower()
    assert "i would start by" not in lowered
    assert "i'll open" not in lowered
    assert "unclaimed" in lowered


def test_breached_promise_drafts_withdrawal_proposal(db):
    repo, issue, _ = _breached(db)
    result = draft_withdrawals_for_breached_promises(db)
    assert result["drafted"] == 1
    proposal = db.query(ActionProposal).filter(
        ActionProposal.issue_id == issue.id,
        ActionProposal.action_type == "reply_to_review",
    ).one()
    assert proposal.payload["body"] == compose_withdrawal()
    assert proposal.evidence_bundle_id is not None


def test_withdrawal_is_not_duplicated(db):
    _breached(db, name="once")
    first = draft_withdrawals_for_breached_promises(db)
    second = draft_withdrawals_for_breached_promises(db)
    assert first["drafted"] == 1
    assert second["drafted"] == 0


def test_pending_obligation_is_left_alone(db):
    _breached(db, name="pending", status="pending")
    result = draft_withdrawals_for_breached_promises(db)
    assert result["drafted"] == 0
