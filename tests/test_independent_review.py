"""M3 independent-review and authenticated local-control coverage."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.config import settings
from app.db.models import (
    ActionProposal,
    Issue,
    OperatorControlAudit,
    PolicyVersion,
    Repository,
    ReviewDecision,
    User,
)
from app.schemas.ledger import EvidenceBundleDraft, ProposalDraft, ReviewDraft
from app.services.action_ledger import (
    append_review_decision,
    create_action_proposal,
    create_evidence_bundle,
    create_policy_version,
    create_repo_playbook_version,
    evaluate_proposal_reviews,
)
from app.services.independent_review import review_proposal

UPSTREAM_SHA = "a" * 40
ISSUE_HASH = "b" * 64
THREAD_HASH = "c" * 64
DIFF_HASH = "d" * 64


def _proposal(db, *, policy_status: str = "active") -> tuple[Repository, PolicyVersion, ActionProposal]:
    user = db.query(User).first()
    assert user is not None
    repo = Repository(
        user_id=user.id,
        upstream_url="https://github.com/acme/reviewable",
        upstream_owner="acme",
        upstream_name="reviewable",
        fork_url="https://github.com/operator/reviewable",
        fork_owner="operator",
        fork_name="reviewable",
    )
    db.add(repo)
    db.flush()
    issue = Issue(
        repo_id=repo.id,
        github_number=19,
        title="Parser misses the empty input case",
        github_state="open",
        repro_checks={},
    )
    db.add(issue)
    db.flush()
    playbook = create_repo_playbook_version(
        db,
        repo_id=repo.id,
        source_commit_sha=UPSTREAM_SHA,
        hard_rules={},
        commands={"test": ["pytest -q"]},
        pr_conventions={},
        voice_profile={},
        status="active",
    )
    policy = create_policy_version(
        db,
        policy_type="action",
        version=f"m3-review-{policy_status}",
        parameters={"allowed_actions": ["open_pr"]},
        created_by="human",
        status=policy_status,
        approved_by="operator" if policy_status in {"active", "canary"} else None,
    )
    evidence = create_evidence_bundle(
        db,
        EvidenceBundleDraft(
            repo_id=repo.id,
            issue_id=issue.id,
            upstream_commit_sha=UPSTREAM_SHA,
            issue_snapshot_hash=ISSUE_HASH,
            thread_snapshot_hash=THREAD_HASH,
            repo_playbook_version_id=playbook.id,
            diagnosis={"inspected_paths": ["parser.py"], "claims": [{"symbol": "parse"}]},
            validation_summary={"baseline": "passed", "regression": "passed"},
            diff_hash=DIFF_HASH,
            files_changed=["parser.py", "tests/test_parser.py"],
            loc_added=12,
            loc_removed=2,
            source_manifest={"commit": UPSTREAM_SHA, "issue": 19},
        ),
    )
    proposal = create_action_proposal(
        db,
        ProposalDraft(
            repo_id=repo.id,
            issue_id=issue.id,
            action_type="open_pr",
            evidence_bundle_id=evidence.id,
            policy_version_id=policy.id,
            payload={"title": "Handle empty parser input", "body": "Adds the focused regression case."},
            risk_tier="low",
            expires_at=datetime.now(UTC) + timedelta(hours=2),
        ),
    )
    return repo, policy, proposal


def test_deterministic_reviewers_and_advisory_critic_are_recorded(db):
    _repo, _policy, proposal = _proposal(db)

    assert review_proposal(db, proposal_id=proposal.id) == "allowed"
    decisions = db.query(ReviewDecision).filter(ReviewDecision.proposal_id == proposal.id).all()
    by_type = {row.reviewer_type: row for row in decisions}

    assert {"repository_policy", "evidence", "scope", "validation", "duplication", "security", "reputation", "follow_through", "maintainer_style"}.issubset(by_type)
    assert by_type["maintainer_style"].is_hard_gate is False
    assert all(row.policy_content_hash for row in decisions)


def test_advisory_critic_cannot_override_a_deterministic_block(db):
    repo, _policy, proposal = _proposal(db)
    repo.paused = True

    assert review_proposal(db, proposal_id=proposal.id) == "blocked"
    decisions = db.query(ReviewDecision).filter(ReviewDecision.proposal_id == proposal.id).all()
    assert next(row for row in decisions if row.reviewer_type == "repository_policy").verdict == "block"
    assert next(row for row in decisions if row.reviewer_type == "maintainer_style").is_hard_gate is False
    assert proposal.status == "blocked"


def test_hard_reviewer_disagreement_blocks(db):
    _repo, _policy, proposal = _proposal(db)
    assert review_proposal(db, proposal_id=proposal.id) == "allowed"

    append_review_decision(
        db,
        proposal_id=proposal.id,
        draft=ReviewDraft(
            reviewer_type="security",
            reviewer_version="m3-injected-test",
            verdict="block",
            reason_codes=["security_disagrees"],
            is_hard_gate=True,
        ),
    )

    assert evaluate_proposal_reviews(db, proposal) == "blocked"


def test_policy_hash_change_requires_a_new_review(db):
    _repo, policy, proposal = _proposal(db)
    assert review_proposal(db, proposal_id=proposal.id) == "allowed"

    policy.content_hash = "e" * 64

    assert evaluate_proposal_reviews(db, proposal) == "reviewing"


def test_operator_controls_require_token_and_create_audit_receipts(client, db):
    repo, _policy, proposal = _proposal(db, policy_status="shadow")
    assert review_proposal(db, proposal_id=proposal.id) == "human_review"
    db.commit()

    previous_token = settings.operator_control_token
    settings.operator_control_token = "test-local-control-token"
    try:
        unauthenticated = client.post(
            f"/api/v1/proposals/{proposal.id}/approve",
            json={"reason": "reviewed the ambiguity"},
        )
        assert unauthenticated.status_code == 401

        approved = client.post(
            f"/api/v1/proposals/{proposal.id}/approve",
            json={"reason": "reviewed the policy ambiguity"},
            headers={"X-Mergepath-Control-Token": "test-local-control-token"},
        )
        assert approved.status_code == 200
        assert approved.json()["status"] == "allowed"

        paused = client.post(
            f"/api/v1/repos/{repo.id}/pause",
            json={"reason": "hold while proposal is observed"},
            headers={"X-Mergepath-Control-Token": "test-local-control-token"},
        )
        assert paused.status_code == 200

        db.expire_all()
        assert db.get(Repository, repo.id).paused is True
        assert db.query(OperatorControlAudit).count() == 2
        assert db.get(ActionProposal, proposal.id).status == "allowed"
    finally:
        settings.operator_control_token = previous_token


def test_review_queue_returns_exact_evidence_and_disables_writes(client, db):
    _repo, _policy, proposal = _proposal(db, policy_status="shadow")
    assert review_proposal(db, proposal_id=proposal.id) == "human_review"
    db.commit()

    response = client.get("/api/v1/review-queue")

    assert response.status_code == 200
    body = response.json()
    assert body["writes_enabled"] is False
    item = next(row for row in body["items"] if row["proposal"]["id"] == proposal.id)
    assert item["proposal"]["issue_id"] is not None
    assert item["evidence"]["verification"]["verified"] is True
    assert all(row["policy_content_hash"] for row in item["reviews"])


def test_control_endpoints_fail_closed_when_not_configured(client, db):
    _repo, _policy, proposal = _proposal(db)
    db.commit()
    previous_token = settings.operator_control_token
    settings.operator_control_token = None
    try:
        response = client.post(
            f"/api/v1/proposals/{proposal.id}/reject",
            json={"reason": "hold"},
        )
        assert response.status_code == 503
    finally:
        settings.operator_control_token = previous_token
