"""Build immutable local proposals for the contribution-first pipeline.

This service creates evidence and action drafts only.  It deliberately has no
GitHub client dependency and cannot queue or execute an external mutation.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import (
    ActionProposal,
    Issue,
    Patch,
    PipelineRun,
    PolicyVersion,
    PullRequest,
    RepoPlaybookVersion,
    Repository,
    ValidationResult,
)
from app.schemas.ledger import EvidenceBundleDraft, ProposalDraft
from app.services.action_ledger import (
    canonical_hash,
    create_action_proposal,
    create_evidence_bundle,
    create_policy_version,
    create_repo_playbook_version,
    redact_for_storage,
)
from app.services.contribution_decider import ContributionDecision, current_decision

_SHA40 = re.compile(r"^[0-9a-f]{40}$")


def prepare_proposal(db: Session, *, run_id: int) -> ActionProposal:
    """Create one exact local proposal (or recorded skip) for a decided run."""

    run, repo, issue = _context(db, run_id)
    decision = current_decision(db, run_id=run_id)
    if decision is None:
        raise ValueError("proposal requires a persisted contribution decision")
    existing = db.query(ActionProposal).filter(ActionProposal.run_id == run.id).first()
    if existing is not None:
        return existing
    if decision.path == "silent_skip":
        return _silent_skip(db, run=run, repo=repo, issue=issue, reason=decision.reason)

    upstream_sha = _upstream_commit_sha(issue)
    if upstream_sha is None:
        return _downgrade_to_skip(
            db,
            run=run,
            repo=repo,
            issue=issue,
            reason="missing_verified_upstream_commit_sha",
        )
    patch = _latest_patch(db, issue.id) if decision.path == "contribute" else None
    if decision.path == "contribute" and patch is None:
        return _downgrade_to_skip(
            db, run=run, repo=repo, issue=issue, reason="missing_tested_patch"
        )
    if patch is not None and not _validated_patch(db, patch):
        return _downgrade_to_skip(
            db, run=run, repo=repo, issue=issue, reason="patch_validation_not_passing"
        )

    playbook = _ensure_playbook(db, repo=repo, upstream_sha=upstream_sha)
    policy = _ensure_shadow_action_policy(db)
    evidence = create_evidence_bundle(
        db,
        _evidence_draft(
            repo=repo,
            issue=issue,
            run=run,
            decision=decision,
            patch=patch,
            playbook=playbook,
            upstream_sha=upstream_sha,
            validations=_validation_summary(db, patch),
        ),
    )
    pr = _latest_pr(db, repo.id, issue.id) if decision.path == "contribute" else None
    proposal = create_action_proposal(
        db,
        ProposalDraft(
            repo_id=repo.id,
            issue_id=issue.id,
            pr_id=pr.id if pr else None,
            run_id=run.id,
            action_type=_action_type(decision.path),
            evidence_bundle_id=evidence.id,
            policy_version_id=policy.id,
            payload=_payload(issue=issue, pr=pr, decision=decision),
            risk_tier="low" if decision.path == "contribute" else "medium",
            # The send queue is rate-limited by GitHub to ~72 actions/hour
            # while the pipeline drafts far more, so a 6-hour shelf life meant
            # sound proposals expired unsent in their thousands. Freshness is
            # still enforced for real at execution time, where the gateway
            # re-checks the issue snapshot and upstream commit — this is only
            # the outer bound.
            expires_at=datetime.now(UTC) + timedelta(hours=settings.proposal_ttl_hours),
        ),
    )
    return proposal


def _context(db: Session, run_id: int) -> tuple[PipelineRun, Repository, Issue]:
    run = db.get(PipelineRun, run_id)
    if run is None or run.issue_id is None:
        raise ValueError("proposal requires an issue-bound pipeline run")
    repo = db.get(Repository, run.repo_id)
    issue = db.get(Issue, run.issue_id)
    if repo is None or issue is None:
        raise ValueError("proposal is missing repository or issue")
    return run, repo, issue


def _upstream_commit_sha(issue: Issue) -> str | None:
    checks = issue.repro_checks if isinstance(issue.repro_checks, dict) else {}
    value = str(checks.get("upstream_commit_sha") or "").lower().strip()
    return value if _SHA40.fullmatch(value) else None


def _latest_patch(db: Session, issue_id: int) -> Patch | None:
    return (
        db.query(Patch)
        .filter(Patch.issue_id == issue_id)
        .order_by(Patch.created_at.desc(), Patch.id.desc())
        .first()
    )


def _latest_pr(db: Session, repo_id: int, issue_id: int) -> PullRequest | None:
    return (
        db.query(PullRequest)
        .filter(PullRequest.repo_id == repo_id, PullRequest.issue_id == issue_id)
        .order_by(PullRequest.updated_at.desc(), PullRequest.id.desc())
        .first()
    )


def _validated_patch(db: Session, patch: Patch) -> bool:
    rows = db.query(ValidationResult).filter(ValidationResult.patch_id == patch.id).all()
    return bool(rows) and all(row.passed is not False for row in rows) and any(
        row.passed is True for row in rows
    )


def _ensure_playbook(
    db: Session, *, repo: Repository, upstream_sha: str
) -> RepoPlaybookVersion:
    existing = (
        db.query(RepoPlaybookVersion)
        .filter(
            RepoPlaybookVersion.repo_id == repo.id,
            RepoPlaybookVersion.source_commit_sha == upstream_sha,
            RepoPlaybookVersion.status.in_(("candidate", "active")),
        )
        .order_by(RepoPlaybookVersion.id.desc())
        .first()
    )
    if existing is not None:
        return existing
    understanding: dict[str, Any] = (
        repo.understanding.structured
        if repo.understanding and isinstance(repo.understanding.structured, dict)
        else {}
    )
    profile = repo.profile
    raw_policy = understanding.get("contribution_policy")
    policy: dict[str, Any] = raw_policy if isinstance(raw_policy, dict) else {}
    raw_pr_culture = understanding.get("pr_culture")
    pr_culture: dict[str, Any] = raw_pr_culture if isinstance(raw_pr_culture, dict) else {}
    return create_repo_playbook_version(
        db,
        repo_id=repo.id,
        source_commit_sha=upstream_sha,
        hard_rules={"contribution_policy": policy, "paused": repo.paused},
        commands={
            "test": profile.test_commands if profile and profile.test_commands else [],
            "lint": profile.lint_commands if profile and profile.lint_commands else [],
        },
        pr_conventions=pr_culture,
        voice_profile={"mode": "evidence_first", "no_generic_first_comment": True},
        status="candidate",
    )


def _ensure_shadow_action_policy(db: Session) -> PolicyVersion:
    """Bind a proposal to the governing action policy.

    A human-approved ``active`` (or ``canary``) policy is the operator's
    standing authorisation, so proposals must bind to it — otherwise every
    proposal carries the shadow policy and the repository-policy reviewer
    escalates forever, no matter what the operator approved. Only when no
    approved policy exists do we fall back to the shadow default, which keeps
    a fresh install fail-closed.
    """
    approved = (
        db.query(PolicyVersion)
        .filter(
            PolicyVersion.policy_type == "action",
            PolicyVersion.status.in_(("active", "canary")),
            PolicyVersion.approved_by.isnot(None),
        )
        .order_by(PolicyVersion.id.desc())
        .first()
    )
    if approved is not None:
        return approved

    version = "m2-contribution-first-v1"
    existing = (
        db.query(PolicyVersion)
        .filter(PolicyVersion.policy_type == "action", PolicyVersion.version == version)
        .first()
    )
    if existing is not None:
        return existing
    return create_policy_version(
        db,
        policy_type="action",
        version=version,
        created_by="human",
        status="shadow",
        parameters={
            "allowed_paths": ["contribute", "ask_one_question", "reply_to_review", "silent_skip"],
            "require_evidence": True,
            "require_independent_review_before_execution": True,
            "execution_enabled": False,
        },
    )


def _evidence_draft(
    *,
    repo: Repository,
    issue: Issue,
    run: PipelineRun,
    decision: ContributionDecision,
    patch: Patch | None,
    playbook: RepoPlaybookVersion,
    upstream_sha: str,
    validations: dict[str, Any],
) -> EvidenceBundleDraft:
    investigation = {
        "id": decision.context.get("investigation_id"),
        "path": decision.path,
        "reason": decision.reason,
    }
    issue_snapshot = {
        "number": issue.github_number,
        "title": issue.title or "",
        "body": issue.body or "",
        "labels": issue.labels or [],
        "state": issue.github_state or "",
        "url": issue.github_url or "",
    }
    checks = issue.repro_checks if isinstance(issue.repro_checks, dict) else {}
    reproduction = {
        "confidence": float(issue.reproducibility_confidence or 0),
        "checks": checks.get("checks", []),
        "log_digest": canonical_hash(issue.reproduction_log or ""),
    }
    diagnosis = redact_for_storage({"investigation": investigation, "context": decision.context})
    files = sorted(set((patch.files_modified or []) if patch else []))
    diff_text = patch.diff_text if patch else ""
    return EvidenceBundleDraft(
        repo_id=repo.id,
        issue_id=issue.id,
        run_id=run.id,
        upstream_commit_sha=upstream_sha,
        issue_snapshot_hash=canonical_hash(redact_for_storage(issue_snapshot)),
        thread_snapshot_hash=canonical_hash(diagnosis),
        repo_playbook_version_id=playbook.id,
        reproduction=reproduction,
        diagnosis=diagnosis,
        validation_summary=validations,
        diff_hash=canonical_hash(redact_for_storage(diff_text)) if patch else None,
        files_changed=files,
        loc_added=int(patch.loc_added or 0) if patch else 0,
        loc_removed=int(patch.loc_removed or 0) if patch else 0,
        source_manifest={
            "repository": f"{repo.upstream_owner}/{repo.upstream_name}",
            "issue_snapshot_hash": canonical_hash(redact_for_storage(issue_snapshot)),
            "investigation": investigation,
            "validation_records": validations.get("records", []),
        },
    )


def _validation_summary(db: Session, patch: Patch | None) -> dict[str, Any]:
    if patch is None:
        return {}
    rows = db.query(ValidationResult).filter(ValidationResult.patch_id == patch.id).all()
    records = [
        {
            "command": row.command,
            "exit_code": row.exit_code,
            "passed": row.passed,
            "stdout_digest": canonical_hash(row.stdout or ""),
            "stderr_digest": canonical_hash(row.stderr or ""),
        }
        for row in rows
    ]
    # The independent validation reviewer reads `baseline` and `regression`
    # explicitly. The differential validator already establishes both — the
    # lint run is scoped to the patch (baseline), and the test run is compared
    # against the pre-patch tree (regression) — so surface them by name rather
    # than leaving the reviewer to infer completeness and escalate.
    by_command = {row.command: row for row in rows}
    summary: dict[str, Any] = {"records": records, "all_passing": _validated_patch(db, patch)}
    for key, command in (("baseline", "lint"), ("regression", "test")):
        row = by_command.get(command)
        if row is not None and row.passed is not None:
            summary[key] = "passed" if row.passed else "failed"
    return summary


def _action_type(path: str) -> str:
    return {"contribute": "open_pr", "ask_one_question": "ask_one_question", "reply_to_review": "reply_to_review"}[path]


def _payload(*, issue: Issue, pr: PullRequest | None, decision: ContributionDecision) -> dict[str, Any]:
    base = {"issue_number": issue.github_number, "issue_url": issue.github_url, "decision_reason": decision.reason}
    if decision.path == "contribute":
        if pr is None or not pr.title or not pr.body or not pr.fork_branch_name:
            raise ValueError("contribution proposal requires a prepared local PR draft")
        return {
            **base,
            "title": pr.title,
            "body": pr.body,
            "head": pr.fork_branch_name,
            "base": pr.upstream_base_branch,
            "prepared_locally": True,
        }
    if decision.path == "ask_one_question":
        return {**base, "body": decision.context["question"], "prepared_locally": True}
    return {
        **base,
        "pr_url": decision.context.get("latest_reply_url"),
        "in_reply_to": decision.context.get("latest_reply_excerpt"),
        "body": decision.context["prepared_reply"],
        "prepared_locally": True,
    }


def _downgrade_to_skip(
    db: Session, *, run: PipelineRun, repo: Repository, issue: Issue, reason: str
) -> ActionProposal:
    run.decision_path = "silent_skip"
    run.decision_reason = reason
    run.decision_context = {"downgraded_from": "contribution"}
    return _silent_skip(db, run=run, repo=repo, issue=issue, reason=reason)


def _silent_skip(
    db: Session, *, run: PipelineRun, repo: Repository, issue: Issue, reason: str
) -> ActionProposal:
    return create_action_proposal(
        db,
        ProposalDraft(
            repo_id=repo.id,
            issue_id=issue.id,
            run_id=run.id,
            action_type="silent_skip",
            payload={"reason": reason},
            risk_tier="prohibited" if "policy" in reason else "medium",
        ),
    )
