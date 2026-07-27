"""WP1: the gateway executes queued outbox rows for real — and only then."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.config import settings
from app.services.action_ledger import (
    ProposalDraft,
    create_action_proposal,
    queue_public_action,
)
from app.services.public_action_gateway import (
    PublicActionExecutionError,
    PublicActionGatewayNotReady,
    execute_public_action,
)
from tests.fixtures import patch_github
from tests.test_action_ledger import (
    _allow_all_required_reviews,
    _freshness,
    _ledger_context,
)


@pytest.fixture(autouse=True)
def _no_real_push(monkeypatch):
    """The gateway pushes the branch for real; stub it like the GitHub client."""
    monkeypatch.setattr(
        "app.services.public_action_gateway.push_branch_to_fork",
        lambda repo, branch, **kw: branch,
    )


def _queued_open_pr(db):
    """An allowed, queued open_pr outbox row with a complete payload."""
    repo, issue, playbook, policy, evidence, _ = _ledger_context(db)
    proposal = create_action_proposal(
        db,
        ProposalDraft(
            repo_id=repo.id,
            issue_id=issue.id,
            action_type="open_pr",
            evidence_bundle_id=evidence.id,
            policy_version_id=policy.id,
            payload={
                "title": "Handle the None edge case",
                "body": "Adds a focused regression test.",
                "head": "mergepath/issue-42",
                "base": "main",
                "issue_number": 42,
            },
            risk_tier="low",
            expires_at=datetime.now(UTC) + timedelta(hours=2),
        ),
    )
    _allow_all_required_reviews(db, proposal)
    action = queue_public_action(db, proposal_id=proposal.id, freshness=_freshness(playbook.id))
    return repo, proposal, action


def test_writes_disabled_fails_closed(db, monkeypatch):
    monkeypatch.setattr(settings, "github_writes_enabled", False)
    repo, proposal, action = _queued_open_pr(db)
    with pytest.raises(PublicActionGatewayNotReady):
        execute_public_action(db, public_action_id=action.id)
    assert action.status == "requested"


def test_open_pr_executes_and_records_receipt(db, monkeypatch):
    monkeypatch.setattr(settings, "github_writes_enabled", True)
    patch_github(monkeypatch)
    repo, proposal, action = _queued_open_pr(db)
    result = execute_public_action(db, public_action_id=action.id)
    assert result.status == "succeeded"
    assert result.github_resource_id == "4242"
    assert result.github_url and "/pull/4242" in result.github_url
    assert result.executed_at is not None
    assert result.attempt_count == 1


def test_succeeded_action_is_never_replayed(db, monkeypatch):
    monkeypatch.setattr(settings, "github_writes_enabled", True)
    patch_github(monkeypatch)
    repo, proposal, action = _queued_open_pr(db)
    execute_public_action(db, public_action_id=action.id)
    again = execute_public_action(db, public_action_id=action.id)
    assert again.status == "succeeded"
    assert again.attempt_count == 1  # no second GitHub write


def test_unreviewed_proposal_cannot_execute(db, monkeypatch):
    monkeypatch.setattr(settings, "github_writes_enabled", True)
    patch_github(monkeypatch)
    repo, issue, playbook, policy, evidence, proposal = _ledger_context(db)
    _allow_all_required_reviews(db, proposal)
    action = queue_public_action(db, proposal_id=proposal.id, freshness=_freshness(playbook.id))
    # Mutate payload after review: hash-bound reviews must stop execution.
    proposal.payload = {**proposal.payload, "body": "tampered"}
    from app.services.action_ledger import canonical_hash

    proposal.payload_hash = canonical_hash(proposal.payload)
    db.flush()
    with pytest.raises(PublicActionExecutionError):
        execute_public_action(db, public_action_id=action.id)
    assert action.status == "failed"
    assert action.last_error_code == "review_not_allowed"


def test_ask_one_question_posts_comment(db, monkeypatch):
    monkeypatch.setattr(settings, "github_writes_enabled", True)
    patch_github(monkeypatch)
    repo, issue, playbook, policy, evidence, _ = _ledger_context(db)
    proposal = create_action_proposal(
        db,
        ProposalDraft(
            repo_id=repo.id,
            issue_id=issue.id,
            action_type="ask_one_question",
            evidence_bundle_id=evidence.id,
            policy_version_id=policy.id,
            payload={"issue_number": 42, "body": "Does the failure also occur on 3.11?"},
            risk_tier="low",
            expires_at=datetime.now(UTC) + timedelta(hours=2),
        ),
    )
    _allow_all_required_reviews(db, proposal)
    action = queue_public_action(db, proposal_id=proposal.id, freshness=_freshness(playbook.id))
    result = execute_public_action(db, public_action_id=action.id)
    assert result.status == "succeeded"
    assert result.github_resource_id == "999"
