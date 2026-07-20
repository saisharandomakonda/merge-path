"""Milestone 1 evidence, review, and outbox invariants."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError
from sqlalchemy import inspect

from app.db.models import (
    ActionProposal,
    EvidenceBundle,
    Issue,
    PolicyVersion,
    PublicAction,
    Repository,
    ReviewDecision,
    User,
)
from app.db.session import engine
from app.schemas.ledger import EvidenceBundleDraft, ProposalDraft, ProposalFreshness, ReviewDraft
from app.services.action_ledger import (
    COMMON_HARD_REVIEWERS,
    ProposalNotExecutableError,
    append_review_decision,
    create_action_proposal,
    create_evidence_bundle,
    create_policy_version,
    create_repo_playbook_version,
    invalidate_stale_proposal,
    queue_public_action,
    verify_evidence_bundle,
)

UPSTREAM_SHA = "a" * 40
ISSUE_HASH = "b" * 64
THREAD_HASH = "c" * 64
DIFF_HASH = "d" * 64
TEST_GITHUB_TOKEN = "ghp_" + ("a" * 30)
TEST_FINE_GRAINED_TOKEN = "github_pat_" + ("A1" * 14)
TEST_OPENAI_KEY = "sk-" + ("b" * 30)


def _repo_and_issue(db):
    user = db.query(User).first()
    repo = Repository(
        user_id=user.id,
        upstream_url="https://github.com/upstream/project",
        upstream_owner="upstream",
        upstream_name="project",
        fork_url="https://github.com/operator/project",
        fork_owner="operator",
        fork_name="project",
    )
    db.add(repo)
    db.flush()
    issue = Issue(
        repo_id=repo.id,
        github_number=42,
        title="Fix deterministic edge case",
        github_state="open",
        github_url="https://github.com/upstream/project/issues/42",
    )
    db.add(issue)
    db.flush()
    return repo, issue


def _ledger_context(db, *, secret_payload: bool = False):
    repo, issue = _repo_and_issue(db)
    playbook = create_repo_playbook_version(
        db,
        repo_id=repo.id,
        source_commit_sha=UPSTREAM_SHA,
        hard_rules={"no_unsolicited_comments": True},
        commands={"test": ["pytest -q"]},
        pr_conventions={"title": "imperative"},
        voice_profile={"style": "brief"},
        status="active",
    )
    policy = create_policy_version(
        db,
        policy_type="action",
        version="m1-test",
        parameters={"allowed_actions": ["open_pr"]},
        created_by="human",
        status="active",
        approved_by="test-operator",
    )
    diagnosis = {
        "inspected_paths": ["app/service.py"],
        "claims": [{"symbol": "handle", "evidence": "branch misses None"}],
    }
    if secret_payload:
        diagnosis.update(
            {
                "github_token": TEST_GITHUB_TOKEN,
                "bounded_output": "Authorization: Bearer should-not-survive",
                "fine_grained_output": TEST_FINE_GRAINED_TOKEN,
                "environment_output": f"OPENAI_API_KEY={TEST_OPENAI_KEY}",
            }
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
            diagnosis=diagnosis,
            validation_summary={"baseline": "passed", "regression": "passed"},
            diff_hash=DIFF_HASH,
            files_changed=["app/service.py", "tests/test_service.py"],
            loc_added=18,
            loc_removed=2,
            source_manifest={"git": {"commit": UPSTREAM_SHA}, "issue": {"number": 42}},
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
            payload={"title": "Handle the None edge case", "body": "Adds a focused regression test."},
            risk_tier="low",
            expires_at=datetime.now(UTC) + timedelta(hours=2),
        ),
    )
    return repo, issue, playbook, policy, evidence, proposal


def _freshness(playbook_id: int, **changes: str | int | None) -> ProposalFreshness:
    values: dict[str, str | int | None] = {
        "upstream_commit_sha": UPSTREAM_SHA,
        "issue_snapshot_hash": ISSUE_HASH,
        "thread_snapshot_hash": THREAD_HASH,
        "repo_playbook_version_id": playbook_id,
    }
    values.update(changes)
    return ProposalFreshness.model_validate(values)


def _allow_all_required_reviews(db, proposal: ActionProposal) -> None:
    for reviewer_type in sorted(COMMON_HARD_REVIEWERS):
        append_review_decision(
            db,
            proposal_id=proposal.id,
            draft=ReviewDraft(
                reviewer_type=reviewer_type,
                reviewer_version="m1-test-v1",
                verdict="allow",
                reason_codes=["deterministic_check_passed"],
            ),
        )


def test_migration_creates_ledger_tables(db):
    tables = set(inspect(engine).get_table_names())
    assert {
        "repo_playbook_versions",
        "policy_versions",
        "evidence_bundles",
        "action_proposals",
        "review_decisions",
        "operator_control_audits",
        "public_actions",
    }.issubset(tables)


def test_llm_cannot_supply_verified_boolean(db):
    repo, issue = _repo_and_issue(db)
    playbook = create_repo_playbook_version(
        db,
        repo_id=repo.id,
        source_commit_sha=UPSTREAM_SHA,
        hard_rules={},
        commands={},
        pr_conventions={},
        voice_profile={},
    )
    with pytest.raises(ValidationError, match="verified"):
        EvidenceBundleDraft.model_validate(
            {
                "repo_id": repo.id,
                "issue_id": issue.id,
                "upstream_commit_sha": UPSTREAM_SHA,
                "issue_snapshot_hash": ISSUE_HASH,
                "repo_playbook_version_id": playbook.id,
                "diagnosis": {"inspected_paths": ["app/a.py"]},
                "source_manifest": {"commit": UPSTREAM_SHA},
                "verified": True,
            }
        )
    assert "verified" not in EvidenceBundle.__table__.columns


def test_evidence_is_deterministically_verified_and_append_only(db):
    *_context, evidence, _proposal = _ledger_context(db)
    db.commit()
    verified, reasons = verify_evidence_bundle(db, evidence)
    assert verified is True
    assert reasons == []

    evidence.diagnosis = {"rewritten": True}
    with pytest.raises(RuntimeError, match="append-only"):
        db.commit()
    db.rollback()


def test_secrets_are_redacted_before_evidence_persistence(db):
    *_context, evidence, _proposal = _ledger_context(db, secret_payload=True)
    stored = json.dumps(
        {
            "diagnosis": evidence.diagnosis,
            "source_manifest": evidence.source_manifest,
        }
    )
    assert TEST_GITHUB_TOKEN not in stored
    assert "should-not-survive" not in stored
    assert TEST_FINE_GRAINED_TOKEN not in stored
    assert TEST_OPENAI_KEY not in stored
    assert stored.count("[REDACTED]") >= 4
    verified, reasons = verify_evidence_bundle(db, evidence)
    assert (verified, reasons) == (True, [])


@pytest.mark.parametrize(
    ("change", "value", "reason"),
    [
        ("upstream_commit_sha", "e" * 40, "stale_upstream_commit"),
        ("issue_snapshot_hash", "e" * 64, "stale_issue_snapshot"),
        ("thread_snapshot_hash", "e" * 64, "stale_thread_snapshot"),
        ("repo_playbook_version_id", 999999, "stale_repo_playbook"),
    ],
)
def test_external_state_changes_invalidate_proposal(db, change, value, reason):
    *_context, playbook, _policy, _evidence, proposal = _ledger_context(db)
    reasons = invalidate_stale_proposal(
        db,
        proposal_id=proposal.id,
        freshness=_freshness(playbook.id, **{change: value}),
    )
    assert reason in reasons
    assert proposal.status == "invalidated"
    assert reason in proposal.invalidated_reason


def test_duplicate_queue_delivery_creates_one_outbox_row(db):
    *_context, playbook, _policy, _evidence, proposal = _ledger_context(db)
    _allow_all_required_reviews(db, proposal)
    db.commit()

    first = queue_public_action(
        db,
        proposal_id=proposal.id,
        freshness=_freshness(playbook.id),
    )
    db.commit()
    second = queue_public_action(
        db,
        proposal_id=proposal.id,
        freshness=_freshness(playbook.id),
    )
    assert second.id == first.id
    assert db.query(PublicAction).count() == 1
    assert first.status == "requested"
    assert first.attempt_count == 0
    assert proposal.status == "queued"


def test_rolled_back_policy_cannot_authorize_outbox(db):
    *_context, playbook, policy, _evidence, proposal = _ledger_context(db)
    _allow_all_required_reviews(db, proposal)
    policy.status = "rolled_back"
    db.commit()
    with pytest.raises(ProposalNotExecutableError, match="not approved active/canary"):
        queue_public_action(
            db,
            proposal_id=proposal.id,
            freshness=_freshness(playbook.id),
        )
    assert db.query(PublicAction).count() == 0


def test_exact_hash_reviews_are_required(db):
    *_context, playbook, _policy, _evidence, proposal = _ledger_context(db)
    _allow_all_required_reviews(db, proposal)
    proposal.payload = {"title": "Changed after review"}
    proposal.payload_hash = "f" * 64
    db.commit()
    with pytest.raises(ProposalNotExecutableError, match="payload hash does not match"):
        queue_public_action(
            db,
            proposal_id=proposal.id,
            freshness=_freshness(playbook.id),
        )


def test_mutated_policy_content_cannot_authorize_outbox(db):
    *_context, playbook, policy, _evidence, proposal = _ledger_context(db)
    _allow_all_required_reviews(db, proposal)
    policy.parameters = {"allowed_actions": ["open_pr"], "unreviewed_change": True}
    db.commit()
    with pytest.raises(ProposalNotExecutableError, match="policy content hash"):
        queue_public_action(
            db,
            proposal_id=proposal.id,
            freshness=_freshness(playbook.id),
        )
    assert db.query(PublicAction).count() == 0


def test_mutated_playbook_content_invalidates_evidence(db):
    *_context, playbook, _policy, evidence, _proposal = _ledger_context(db)
    playbook.hard_rules = {"rewritten_after_evidence": True}
    db.commit()
    verified, reasons = verify_evidence_bundle(db, evidence)
    assert verified is False
    assert "playbook_content_hash_mismatch" in reasons


def test_ledger_api_is_read_only_and_scoped(client, db):
    *_context, _playbook, _policy, evidence, proposal = _ledger_context(db)
    db.commit()

    evidence_response = client.get("/api/v1/evidence")
    assert evidence_response.status_code == 200
    assert evidence_response.json()["items"][0]["content_hash"] == evidence.content_hash
    assert evidence_response.json()["items"][0]["verification"]["verified"] is True

    proposal_response = client.get(f"/api/v1/proposals/{proposal.id}")
    assert proposal_response.status_code == 200
    assert proposal_response.json()["payload_hash"] == proposal.payload_hash
    assert proposal_response.json()["public_action"] is None

    paths = client.get("/openapi.json").json()["paths"]
    for path in (
        "/api/v1/evidence",
        "/api/v1/proposals",
        "/api/v1/playbooks",
        "/api/v1/policies",
        "/api/v1/public-actions",
    ):
        assert set(paths[path]) == {"get"}


def test_review_decisions_are_append_only(db):
    *_context, _playbook, _policy, _evidence, proposal = _ledger_context(db)
    review = append_review_decision(
        db,
        proposal_id=proposal.id,
        draft=ReviewDraft(
            reviewer_type="security",
            reviewer_version="m1-test-v1",
            verdict="allow",
        ),
    )
    db.commit()
    review.verdict = "block"
    with pytest.raises(RuntimeError, match="append-only"):
        db.commit()
    db.rollback()
    assert db.query(ReviewDecision).count() == 1


def test_prohibited_risk_never_reaches_outbox(db):
    repo, issue, _playbook, _policy, evidence, _proposal = _ledger_context(db)
    prohibited = create_action_proposal(
        db,
        ProposalDraft(
            repo_id=repo.id,
            issue_id=issue.id,
            action_type="open_pr",
            evidence_bundle_id=evidence.id,
            policy_version_id=_policy.id,
            payload={"title": "Unsafe"},
            risk_tier="prohibited",
        ),
    )
    assert prohibited.status == "blocked"
    with pytest.raises(ProposalNotExecutableError):
        queue_public_action(
            db,
            proposal_id=prohibited.id,
            freshness=_freshness(_playbook.id),
        )
    assert db.query(PublicAction).count() == 0
    assert db.query(PolicyVersion).count() == 1
