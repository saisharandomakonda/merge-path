"""F1/Q7: allowed proposals are queued and executed by the system itself."""

from __future__ import annotations

import pytest

from app.config import settings
from app.db.models import PublicAction
from app.services.action_executor import (
    execute_requested_actions,
    queue_allowed_proposals,
    run_action_executor,
)
from tests.fixtures import patch_github
from tests.test_action_ledger import (
    _allow_all_required_reviews,
    _ledger_context,
)


@pytest.fixture(autouse=True)
def _no_real_push(monkeypatch):
    monkeypatch.setattr(
        "app.services.public_action_gateway.push_branch_to_fork",
        lambda repo, branch, **kw: branch,
    )


def _allowed_proposal(db):
    repo, issue, playbook, policy, evidence, proposal = _ledger_context(db)
    proposal.payload = {
        "title": "t",
        "body": "b",
        "head": "mergepath/x",
        "base": "main",
        "issue_number": issue.github_number,
    }
    from app.services.action_ledger import canonical_hash

    proposal.payload_hash = canonical_hash(proposal.payload)
    _allow_all_required_reviews(db, proposal)
    from app.services.action_ledger import evaluate_proposal_reviews

    proposal.status = evaluate_proposal_reviews(db, proposal)
    db.flush()
    assert proposal.status == "allowed"
    return proposal


def test_allowed_proposal_is_queued(db):
    proposal = _allowed_proposal(db)
    queued = queue_allowed_proposals(db)
    assert len(queued) == 1
    action = db.query(PublicAction).one()
    assert action.proposal_id == proposal.id and action.status == "requested"


def test_unallowed_proposal_is_never_queued(db):
    _ledger_context(db)  # no reviews appended -> proposal not allowed
    assert queue_allowed_proposals(db) == []
    assert db.query(PublicAction).count() == 0


def test_sweep_reviews_orphan_drafts(db):
    """Proposals created outside a pipeline run still get judged by the sweep."""
    from app.db.models import ActionProposal
    from app.services.action_executor import review_pending_proposals

    _ledger_context(db)  # leaves a draft proposal with no reviews
    outcomes = review_pending_proposals(db)
    assert sum(outcomes.values()) == 1
    proposal = db.query(ActionProposal).one()
    assert proposal.status in ("allowed", "human_review", "blocked", "reviewing")


def test_full_sweep_executes_through_gateway(db, monkeypatch):
    monkeypatch.setattr(settings, "github_writes_enabled", True)
    patch_github(monkeypatch)
    _allowed_proposal(db)
    result = run_action_executor(db)
    assert result["enabled"] is True
    assert len(result["queued"]) == 1
    assert len(result["executed"]) == 1
    assert result["executed"][0]["url"]
    action = db.query(PublicAction).one()
    assert action.status == "succeeded"


def test_writes_disabled_leaves_rows_queued(db, monkeypatch):
    monkeypatch.setattr(settings, "github_writes_enabled", False)
    _allowed_proposal(db)
    queue_allowed_proposals(db)
    result = execute_requested_actions(db)
    assert result["writes_disabled"] is True
    assert db.query(PublicAction).one().status == "requested"


def test_executor_can_be_disabled(db, monkeypatch):
    monkeypatch.setattr(settings, "action_executor_enabled", False)
    _allowed_proposal(db)
    result = run_action_executor(db)
    assert result["enabled"] is False
    assert db.query(PublicAction).count() == 0


def test_rate_limit_pauses_the_outbox_instead_of_hammering_it(db, monkeypatch):
    """GitHub's "later" must stop the sweep, not burn every retry attempt."""
    from app.db.models import SettingKV
    from app.services import action_executor
    from app.services.action_executor import (
        RATE_LIMIT_COOLDOWN_KEY,
        _cooldown_active,
        _start_cooldown,
        execute_requested_actions,
    )

    assert _cooldown_active(db) == 0
    _start_cooldown(db)
    db.flush()
    assert db.query(SettingKV).filter(SettingKV.key == RATE_LIMIT_COOLDOWN_KEY).first() is not None
    assert _cooldown_active(db) > 0

    # While cooling, the sweep must not touch the gateway at all.
    def _boom(*a, **k):
        raise AssertionError("gateway called during rate-limit cooldown")

    monkeypatch.setattr(action_executor, "execute_public_action", _boom)
    result = execute_requested_actions(db, limit=5)
    assert result["executed"] == []
    assert result["rate_limit_cooldown_minutes"] > 0


def test_a_locked_thread_does_not_pause_the_whole_queue(db, monkeypatch):
    """A bare 403 is about one thread. Pausing everything for it throttled
    521 waiting comments down to three an hour (2026-08-04)."""
    from app.db.models import SettingKV
    from app.services.action_executor import (
        RATE_LIMIT_COOLDOWN_KEY,
        _is_global_throttle,
    )

    assert _is_global_throttle("forbidden:issue is locked") is False
    assert _is_global_throttle("forbidden:you have exceeded a secondary rate limit") is True
    assert _is_global_throttle("rate_limited:github secondary rate limit persists") is True
    assert db.query(SettingKV).filter(SettingKV.key == RATE_LIMIT_COOLDOWN_KEY).first() is None


def test_pull_requests_jump_the_comment_queue(db, monkeypatch):
    """Strict FIFO put approved PRs eight hours behind a comment backlog."""
    from datetime import UTC, datetime, timedelta

    from app.config import settings as app_settings
    from app.db.models import PublicAction
    from app.services.action_executor import execute_requested_actions, queue_allowed_proposals
    from tests.fixtures import patch_github

    monkeypatch.setattr(app_settings, "github_writes_enabled", True)
    patch_github(monkeypatch)
    monkeypatch.setattr(
        "app.services.public_action_gateway.push_branch_to_fork",
        lambda repo, branch, **kw: branch,
    )
    _allowed_proposal(db)  # an open_pr proposal
    assert len(queue_allowed_proposals(db)) == 1
    pr_action = db.query(PublicAction).one()
    # An older comment already waiting: FIFO alone would send it first.
    pr_action.requested_at = datetime.now(UTC)
    from app.db.models import ActionProposal

    pr_proposal = db.get(ActionProposal, pr_action.proposal_id)
    comment_proposal = ActionProposal(
        repo_id=pr_proposal.repo_id,
        issue_id=pr_proposal.issue_id,
        action_type="ask_one_question",
        evidence_bundle_id=pr_proposal.evidence_bundle_id,
        policy_version_id=pr_proposal.policy_version_id,
        payload={"body": "q?"},
        payload_hash="older-comment-hash",
        risk_tier="low",
        status="allowed",
    )
    db.add(comment_proposal)
    db.flush()
    db.add(
        PublicAction(
            proposal_id=comment_proposal.id,
            idempotency_key="older-comment",
            action_type="ask_one_question",
            status="requested",
            policy_version_id=pr_action.policy_version_id,
            evidence_content_hash="e",
            requested_at=datetime.now(UTC) - timedelta(hours=6),
        )
    )
    db.flush()

    result = execute_requested_actions(db, limit=1)
    assert [e["type"] for e in result["executed"]] == ["open_pr"]
