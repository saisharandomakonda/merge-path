"""M2 decision and local-proposal coverage for the contribution-first flow."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.db.models import (
    ActionProposal,
    Issue,
    IssueEngagementSnapshot,
    IssueInvestigation,
    Patch,
    PipelineRun,
    PullRequest,
    Repository,
    User,
    ValidationResult,
)
from app.pipeline.stages import CONTRIBUTION_STAGES
from app.services import contribution_decider, contribution_proposer
from app.services.public_action_gateway import (
    PublicActionGatewayNotReady,
    execute_public_action,
)


def _seed(db, *, checks: dict | None = None) -> tuple[Repository, Issue, PipelineRun]:
    user = db.query(User).first()
    assert user is not None
    repo = Repository(
        user_id=user.id,
        upstream_url="https://github.com/acme/project",
        upstream_owner="acme",
        upstream_name="project",
        upstream_default_branch="main",
        fork_url="https://github.com/example/project",
        fork_owner="example",
        fork_name="project",
    )
    db.add(repo)
    db.flush()
    issue = Issue(
        repo_id=repo.id,
        github_number=17,
        title="parser fails on an empty value",
        body="Steps to reproduce show an exception with an empty value.",
        labels=["bug"],
        github_state="open",
        github_url="https://github.com/acme/project/issues/17",
        reproducibility_confidence=0.85,
        repro_checks={"upstream_commit_sha": "a" * 40, **(checks or {})},
        status="detected",
    )
    db.add(issue)
    db.flush()
    run = PipelineRun(repo_id=repo.id, issue_id=issue.id, kind="contribution", status="running")
    db.add(run)
    db.flush()
    return repo, issue, run


def _investigate(
    db,
    issue: Issue,
    run: PipelineRun,
    *,
    structured_overrides: dict | None = None,
) -> IssueInvestigation:
    structured = {
        "issue": {"assignees": []},
        "linked_pr_refs": [],
        "evidence": {"strength": "source_backed", "strength_score": 0.8},
        "public_comment_gate": {"allowed": True, "value_type": "verified_diagnosis"},
        **(structured_overrides or {}),
    }
    row = IssueInvestigation(
        issue_id=issue.id,
        run_id=run.id,
        structured=structured,
        markdown_summary="source-backed diagnosis",
        decision="comment",
        decision_reason="evidence available",
        confidence=0.85,
        source_manifest={"sources": ["issue", "code"]},
    )
    db.add(row)
    db.flush()
    return row


def test_contribute_creates_evidence_bound_local_pr_proposal(db):
    repo, issue, run = _seed(db)
    _investigate(db, issue, run)
    decision = contribution_decider.decide_for_run(db, run_id=run.id)
    assert decision.path == "contribute"

    patch = Patch(
        issue_id=issue.id,
        run_id=run.id,
        diff_text="diff --git a/parser.py b/parser.py\n+fix empty value\n",
        files_modified=["parser.py", "tests/test_parser.py"],
        loc_added=8,
        loc_removed=1,
        status="validated",
    )
    db.add(patch)
    db.flush()
    db.add(
        ValidationResult(
            patch_id=patch.id,
            command="test",
            command_text="pytest tests/test_parser.py",
            exit_code=0,
            stdout="1 passed",
            stderr="",
            passed=True,
        )
    )
    db.add(
        PullRequest(
            repo_id=repo.id,
            issue_id=issue.id,
            patch_id=patch.id,
            type="issue_fix",
            fork_branch_name="mergepath/issue-17-empty-value",
            fork_branch_sha="b" * 40,
            upstream_base_branch="main",
            title="fix: handle empty parser value",
            body="## What changed\n\nGuard empty input.\n\n## Why\n\nIt raised.\n\n## How tested\n\n- pytest\n\nFixes #17",
            status="draft",
        )
    )
    db.flush()

    proposal = contribution_proposer.prepare_proposal(db, run_id=run.id)

    assert proposal.action_type == "open_pr"
    assert proposal.status == "draft"
    assert proposal.evidence_bundle_id is not None
    assert proposal.policy_version_id is not None
    assert proposal.payload["prepared_locally"] is True
    assert db.query(ActionProposal).filter(ActionProposal.run_id == run.id).count() == 1


def test_one_material_question_beats_generic_comment(db):
    _, issue, run = _seed(
        db,
        checks={
            "unresolved_decision": {
                "material": True,
                "question": "Should the parser preserve whitespace before normalization?",
                "alternatives": ["preserve", "strip"],
            }
        },
    )
    _investigate(db, issue, run)

    decision = contribution_decider.decide_for_run(db, run_id=run.id)
    proposal = contribution_proposer.prepare_proposal(db, run_id=run.id)

    assert decision.path == "ask_one_question"
    assert proposal.action_type == "ask_one_question"
    assert proposal.payload["body"].endswith("?")


def test_review_reply_requires_a_prepared_answer(db):
    repo, issue, run = _seed(db, checks={"prepared_review_reply": "I added the focused regression test and updated the parser guard."})
    _investigate(db, issue, run)
    pr = PullRequest(
        repo_id=repo.id,
        issue_id=issue.id,
        type="issue_fix",
        upstream_pr_number=55,
        upstream_url="https://github.com/acme/project/pull/55",
        status="open",
    )
    db.add(pr)
    db.flush()
    db.add(
        IssueEngagementSnapshot(
            issue_id=issue.id,
            first_contact_at=datetime.now(UTC),
            latest_action_required="review_reply",
            latest_reply_excerpt="Please add a regression test.",
            latest_reply_url="https://github.com/acme/project/pull/55#discussion_r1",
            latest_reply_author="maintainer",
        )
    )
    db.flush()

    decision = contribution_decider.decide_for_run(db, run_id=run.id)
    proposal = contribution_proposer.prepare_proposal(db, run_id=run.id)

    assert decision.path == "reply_to_review"
    assert proposal.action_type == "reply_to_review"
    assert proposal.payload["body"].startswith("I added")


def test_assigned_issue_becomes_one_idempotent_silent_skip(db):
    _, issue, run = _seed(db)
    _investigate(
        db,
        issue,
        run,
        structured_overrides={"issue": {"assignees": ["someone-else"]}},
    )

    first = contribution_decider.decide_for_run(db, run_id=run.id)
    second = contribution_decider.decide_for_run(db, run_id=run.id)

    assert first.path == second.path == "silent_skip"
    assert first.reason == "issue_assigned"
    assert db.query(ActionProposal).filter(ActionProposal.run_id == run.id).count() == 1


def test_gateway_fails_closed_and_no_service_bypasses_it():
    """WP1: the gateway executes for real, so the invariant becomes twofold —
    it fails closed while the write switch is off, and it stays the ONLY
    module (besides the client itself) that touches a GitHub write method."""
    with pytest.raises(PublicActionGatewayNotReady):
        execute_public_action(None, public_action_id=1)  # type: ignore[arg-type]

    callers: list[Path] = []
    for path in Path("app").rglob("*.py"):
        if path.name in {"github_client.py", "public_action_gateway.py"}:
            continue
        text = path.read_text(encoding="utf-8")
        if any(name in text for name in (".create_issue_comment", ".create_pull", ".fork_repo")):
            callers.append(path)
    assert callers == []


def test_contribution_pipeline_reaches_independent_review_before_completion():
    assert CONTRIBUTION_STAGES.index("draft_proposal") < CONTRIBUTION_STAGES.index("independent_review")
    assert CONTRIBUTION_STAGES[-1] == "done"
