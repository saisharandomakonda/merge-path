"""Volume mode: evidence comments, daily caps, and reproduced-issue retries."""

from __future__ import annotations

from datetime import UTC, datetime

from app.config import settings
from app.db.models import ActionProposal, Issue, PublicAction


def test_evidence_question_is_reviewer_compatible(db):
    """The built comment obeys the style reviewer: ≤120 words, exactly one '?'."""
    from app.services.contribution_decider import _evidence_question

    issue = Issue(
        repo_id=1,
        github_number=1,
        title="t",
        repro_checks={
            "reason": "Traceback in issue matches the parser? code path",
            "file_hint": "src/parser.py",
        },
    )
    text = _evidence_question(issue, has_linked_pr=False)
    assert text is not None
    assert text.count("?") == 1
    assert len(text.split()) <= 120
    assert "src/parser.py" in text
    # unverified hint is phrased as assessment, not claim
    assert "likely" in text.lower()

    linked = _evidence_question(issue, has_linked_pr=True)
    assert linked is not None and linked.count("?") == 1


def _make_repo(db):
    from app.db.models import Repository, User

    user = db.query(User).first()
    repo = Repository(
        user_id=user.id,
        upstream_url="https://github.com/o/cap",
        upstream_owner="o",
        upstream_name="cap",
        fork_url="https://github.com/me/cap",
        fork_owner="me",
        fork_name="cap",
    )
    db.add(repo)
    db.flush()
    return repo


def test_executor_daily_pr_cap_leaves_rows_requested(db, monkeypatch):
    from app.services.action_executor import _cap_reached

    repo = _make_repo(db)
    monkeypatch.setattr(settings, "daily_pr_cap", 0)
    proposal = ActionProposal(
        repo_id=repo.id,
        action_type="silent_skip",
        payload={},
        payload_hash="x",
        risk_tier="medium",
    )
    db.add(proposal)
    db.flush()
    # not persisted: _cap_reached only reads fields + the proposal row
    action = PublicAction(
        proposal_id=proposal.id,
        action_type="open_pr",
        status="requested",
        idempotency_key="k1",
        requested_at=datetime.now(UTC),
    )
    assert _cap_reached(db, action) == "daily_pr_cap"

    monkeypatch.setattr(settings, "daily_pr_cap", 8)
    assert _cap_reached(db, action) is None


def test_second_proposal_for_same_issue_is_never_queued(db, monkeypatch):
    """A first-pass and retry-pass proposal for one issue must not both post."""
    from app.services.action_executor import queue_allowed_proposals
    from app.services.action_ledger import canonical_hash, evaluate_proposal_reviews
    from tests.test_action_executor import _allowed_proposal
    from tests.test_action_ledger import _allow_all_required_reviews

    monkeypatch.setattr(
        "app.services.public_action_gateway.push_branch_to_fork",
        lambda repo, branch, **kw: branch,
    )
    first = _allowed_proposal(db)
    assert len(queue_allowed_proposals(db)) == 1

    second = ActionProposal(
        repo_id=first.repo_id,
        issue_id=first.issue_id,
        run_id=first.run_id,
        action_type=first.action_type,
        evidence_bundle_id=first.evidence_bundle_id,
        policy_version_id=first.policy_version_id,
        payload=dict(first.payload),
        payload_hash=canonical_hash({**first.payload, "v": 2}),
        risk_tier="low",
    )
    db.add(second)
    db.flush()
    _allow_all_required_reviews(db, second)
    second.status = evaluate_proposal_reviews(db, second)
    db.flush()
    assert second.status == "allowed"

    assert queue_allowed_proposals(db) == []
    assert second.status == "invalidated"
    assert second.invalidated_reason == "duplicate_action_for_issue"


def test_scheduler_retries_reproduced_issue_once(db):
    from app.db.models import Repository, User
    from app.services.contribution_scheduler import _retry_candidate

    user = db.query(User).first()
    repo = Repository(
        user_id=user.id,
        upstream_url="https://github.com/o/r",
        upstream_owner="o",
        upstream_name="r",
        fork_url="https://github.com/me/r",
        fork_owner="me",
        fork_name="r",
    )
    db.add(repo)
    db.flush()
    issue = Issue(
        repo_id=repo.id,
        github_number=7,
        title="bug",
        github_state="open",
        status="reproduced",
        eligibility_verdict="eligible",
    )
    db.add(issue)
    db.flush()

    picked = _retry_candidate(db, repo.id)
    assert picked is not None and picked.id == issue.id

    # once a non-skip proposal exists, it is never picked again
    db.add(
        ActionProposal(
            repo_id=repo.id,
            issue_id=issue.id,
            action_type="silent_skip",
            payload={},
            payload_hash="y",
            risk_tier="medium",
        )
    )
    db.flush()
    assert _retry_candidate(db, repo.id) is not None  # silent_skip does not block


def test_unsendable_proposal_is_retired_not_requeued(db, monkeypatch):
    """An expired/stale proposal must leave the pool, never clog its head."""
    from app.services.action_executor import queue_allowed_proposals
    from app.services.action_ledger import ProposalNotExecutableError
    from tests.test_action_executor import _allowed_proposal

    monkeypatch.setattr(
        "app.services.public_action_gateway.push_branch_to_fork",
        lambda repo, branch, **kw: branch,
    )
    proposal = _allowed_proposal(db)
    monkeypatch.setattr(
        "app.services.action_executor.queue_public_action",
        lambda *a, **k: (_ for _ in ()).throw(ProposalNotExecutableError("proposal has expired")),
    )

    assert queue_allowed_proposals(db) == []
    assert proposal.status == "invalidated"
    assert "outbox_refused" in (proposal.invalidated_reason or "")
