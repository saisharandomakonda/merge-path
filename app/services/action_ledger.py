"""Deterministic evidence verification and transactional action ledger.

This module never calls GitHub. It produces content-addressed records that a
later public-action gateway can inspect and execute after all gates pass.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.db.models import (
    ActionProposal,
    EvidenceBundle,
    Issue,
    PipelineRun,
    PolicyVersion,
    PublicAction,
    RepoPlaybookVersion,
    Repository,
    ReviewDecision,
)
from app.schemas.ledger import EvidenceBundleDraft, ProposalDraft, ProposalFreshness, ReviewDraft

_SHA40 = re.compile(r"^[0-9a-f]{40}$")
_SHA64 = re.compile(r"^[0-9a-f]{64}$")
_SECRET_KEY = re.compile(
    r"(?:authorization|cookie|password|passwd|secret|token|api[_-]?key|private[_-]?key|"
    r"access[_-]?key|github[_-]?pat|credential)",
    re.IGNORECASE,
)
_SECRET_PATTERNS = (
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    re.compile(r"(?i)(authorization\s*:\s*(?:bearer|basic)\s+)[^\s,;]+"),
    re.compile(
        r"(?i)\b[A-Z0-9_]*(?:TOKEN|SECRET|PASSWORD|API_KEY|ACCESS_KEY)[A-Z0-9_]*\s*=\s*[^\s]+"
    ),
    re.compile(r"https://[^\s/:@]+:[^\s/@]+@"),
)
_REDACTED = "[REDACTED]"
_NO_EVIDENCE_HASH = "0" * 64

COMMON_HARD_REVIEWERS = frozenset(
    {
        "repository_policy",
        "evidence",
        "scope",
        "validation",
        "duplication",
        "security",
        "reputation",
        "follow_through",
    }
)


class LedgerValidationError(ValueError):
    """Raised when a record violates a deterministic ledger invariant."""


class ProposalNotExecutableError(LedgerValidationError):
    """Raised when an action proposal cannot enter the outbox."""


def canonical_hash(value: Any) -> str:
    """Return a deterministic SHA-256 digest for a JSON-compatible value."""

    encoded = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def redact_for_storage(value: Any) -> Any:
    """Recursively redact credential-shaped keys and values before persistence."""

    if isinstance(value, dict):
        return {
            str(key): _REDACTED if _SECRET_KEY.search(str(key)) else redact_for_storage(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact_for_storage(item) for item in value]
    if isinstance(value, tuple):
        return [redact_for_storage(item) for item in value]
    if isinstance(value, str):
        if "-----BEGIN " in value and "PRIVATE KEY-----" in value:
            return _REDACTED
        redacted = value
        for pattern in _SECRET_PATTERNS:
            if pattern.pattern.startswith("(?i)(authorization"):
                redacted = pattern.sub(r"\1[REDACTED]", redacted)
            elif pattern.pattern.startswith("https://"):
                redacted = pattern.sub("https://[REDACTED]@", redacted)
            else:
                redacted = pattern.sub(_REDACTED, redacted)
        return redacted
    return value


def create_repo_playbook_version(
    db: Session,
    *,
    repo_id: int,
    source_commit_sha: str,
    hard_rules: dict[str, Any],
    commands: dict[str, Any],
    pr_conventions: dict[str, Any],
    voice_profile: dict[str, Any],
    status: str = "candidate",
) -> RepoPlaybookVersion:
    """Create the next immutable playbook version for a repository."""

    _require_sha(source_commit_sha, length=40, field="source_commit_sha")
    if status not in {"candidate", "active", "retired"}:
        raise LedgerValidationError(f"unsupported playbook status: {status}")
    if db.get(Repository, repo_id) is None:
        raise LedgerValidationError("repository does not exist")

    next_version = (
        db.query(func.max(RepoPlaybookVersion.version))
        .filter(RepoPlaybookVersion.repo_id == repo_id)
        .scalar()
        or 0
    ) + 1
    content = redact_for_storage(
        {
            "repo_id": repo_id,
            "version": next_version,
            "source_commit_sha": source_commit_sha.lower(),
            "hard_rules": hard_rules,
            "commands": commands,
            "pr_conventions": pr_conventions,
            "voice_profile": voice_profile,
        }
    )
    if status == "active":
        db.query(RepoPlaybookVersion).filter(
            RepoPlaybookVersion.repo_id == repo_id,
            RepoPlaybookVersion.status == "active",
        ).update({RepoPlaybookVersion.status: "retired"}, synchronize_session=False)
    playbook = RepoPlaybookVersion(
        repo_id=repo_id,
        version=next_version,
        source_commit_sha=source_commit_sha.lower(),
        source_hash=canonical_hash(content),
        hard_rules=content["hard_rules"],
        commands=content["commands"],
        pr_conventions=content["pr_conventions"],
        voice_profile=content["voice_profile"],
        status=status,
    )
    db.add(playbook)
    db.flush()
    return playbook


def create_policy_version(
    db: Session,
    *,
    policy_type: str,
    version: str,
    parameters: dict[str, Any],
    created_by: str,
    status: str = "candidate",
    parent_id: int | None = None,
    approved_by: str | None = None,
) -> PolicyVersion:
    """Create a content-addressed policy version without mutating its parameters."""

    allowed_types = {"selection", "action", "style", "follow_through"}
    allowed_statuses = {"candidate", "shadow", "canary", "active", "rolled_back", "retired"}
    if policy_type not in allowed_types:
        raise LedgerValidationError(f"unsupported policy type: {policy_type}")
    if status not in allowed_statuses:
        raise LedgerValidationError(f"unsupported policy status: {status}")
    if created_by not in {"human", "learner"}:
        raise LedgerValidationError(f"unsupported policy creator: {created_by}")
    if status in {"canary", "active"} and not approved_by:
        raise LedgerValidationError(f"{status} policy requires human approval")
    if parent_id is not None and db.get(PolicyVersion, parent_id) is None:
        raise LedgerValidationError("parent policy does not exist")

    safe_parameters = redact_for_storage(parameters)
    digest = canonical_hash(
        {
            "parent_id": parent_id,
            "policy_type": policy_type,
            "version": version,
            "parameters": safe_parameters,
        }
    )
    existing = db.query(PolicyVersion).filter(PolicyVersion.content_hash == digest).first()
    if existing is not None:
        return existing

    if status == "active":
        db.query(PolicyVersion).filter(
            PolicyVersion.policy_type == policy_type,
            PolicyVersion.status == "active",
        ).update({PolicyVersion.status: "retired"}, synchronize_session=False)
    policy = PolicyVersion(
        parent_id=parent_id,
        policy_type=policy_type,
        version=version,
        content_hash=digest,
        parameters=safe_parameters,
        status=status,
        created_by=created_by,
        approved_by=approved_by,
        approved_at=datetime.now(UTC) if approved_by else None,
    )
    db.add(policy)
    db.flush()
    return policy


def create_evidence_bundle(db: Session, draft: EvidenceBundleDraft) -> EvidenceBundle:
    """Verify, redact, content-address, and persist one immutable evidence bundle."""

    normalized = _normalize_evidence_draft(draft)
    _validate_evidence_context(db, draft, normalized)
    content_hash = canonical_hash(normalized)
    existing = db.query(EvidenceBundle).filter(EvidenceBundle.content_hash == content_hash).first()
    if existing is not None:
        return existing

    bundle = EvidenceBundle(**normalized, content_hash=content_hash)
    db.add(bundle)
    db.flush()
    verified, reasons = verify_evidence_bundle(db, bundle)
    if not verified:
        raise LedgerValidationError("evidence verification failed: " + ", ".join(reasons))
    return bundle


def verify_evidence_bundle(db: Session, bundle: EvidenceBundle) -> tuple[bool, list[str]]:
    """Derive evidence validity from persisted facts; no writable flag is consulted."""

    reasons: list[str] = []
    if not _SHA40.fullmatch(bundle.upstream_commit_sha):
        reasons.append("invalid_upstream_commit_sha")
    for field, value in (
        ("issue_snapshot_hash", bundle.issue_snapshot_hash),
        ("thread_snapshot_hash", bundle.thread_snapshot_hash),
        ("diff_hash", bundle.diff_hash),
    ):
        if value is not None and not _SHA64.fullmatch(value):
            reasons.append(f"invalid_{field}")
    playbook = db.get(RepoPlaybookVersion, bundle.repo_playbook_version_id)
    if playbook is None or playbook.repo_id != bundle.repo_id:
        reasons.append("playbook_repo_mismatch")
    elif not verify_repo_playbook_version(playbook):
        reasons.append("playbook_content_hash_mismatch")
    if not bundle.source_manifest:
        reasons.append("missing_source_manifest")
    if not bundle.reproduction and not bundle.diagnosis:
        reasons.append("missing_reproduction_or_diagnosis")
    if bundle.files_changed and not bundle.diff_hash:
        reasons.append("missing_diff_hash")
    if bundle.diff_hash and not bundle.files_changed:
        reasons.append("missing_files_changed")
    if bundle.diff_hash and not bundle.validation_summary:
        reasons.append("missing_validation_summary")

    canonical = _canonical_evidence_record(bundle)
    if redact_for_storage(canonical) != canonical:
        reasons.append("secret_detected")
    if canonical_hash(canonical) != bundle.content_hash:
        reasons.append("content_hash_mismatch")
    return not reasons, reasons


def verify_repo_playbook_version(playbook: RepoPlaybookVersion) -> bool:
    """Verify immutable playbook content against its stored source hash."""

    if not _SHA40.fullmatch(playbook.source_commit_sha):
        return False
    content = _canonical_playbook_record(playbook)
    return redact_for_storage(content) == content and canonical_hash(content) == playbook.source_hash


def verify_policy_version(policy: PolicyVersion) -> bool:
    """Verify immutable policy parameters against their content identity."""

    content = {
        "parent_id": policy.parent_id,
        "policy_type": policy.policy_type,
        "version": policy.version,
        "parameters": policy.parameters,
    }
    return redact_for_storage(content) == content and canonical_hash(content) == policy.content_hash


def create_action_proposal(db: Session, draft: ProposalDraft) -> ActionProposal:
    """Persist a redacted proposal bound to exact evidence and policy versions."""

    if db.get(Repository, draft.repo_id) is None:
        raise LedgerValidationError("repository does not exist")
    evidence: EvidenceBundle | None = None
    policy: PolicyVersion | None = None
    if draft.action_type != "silent_skip":
        if draft.evidence_bundle_id is None or draft.policy_version_id is None:
            raise LedgerValidationError("external action requires evidence and policy")
        evidence = db.get(EvidenceBundle, draft.evidence_bundle_id)
        policy = db.get(PolicyVersion, draft.policy_version_id)
        if evidence is None or evidence.repo_id != draft.repo_id:
            raise LedgerValidationError("evidence does not belong to repository")
        if policy is None:
            raise LedgerValidationError("policy does not exist")
        if draft.issue_id != evidence.issue_id:
            raise LedgerValidationError("proposal issue does not match evidence")
        verified, reasons = verify_evidence_bundle(db, evidence)
        if not verified:
            raise LedgerValidationError("proposal evidence is invalid: " + ", ".join(reasons))
    elif draft.evidence_bundle_id is not None or draft.policy_version_id is not None:
        raise LedgerValidationError("silent skip must not create executable context")

    safe_payload = redact_for_storage(draft.payload)
    payload_hash = canonical_hash(safe_payload)
    proposal = ActionProposal(
        repo_id=draft.repo_id,
        issue_id=draft.issue_id,
        pr_id=draft.pr_id,
        run_id=draft.run_id,
        action_type=draft.action_type,
        evidence_bundle_id=evidence.id if evidence else None,
        policy_version_id=policy.id if policy else None,
        payload=safe_payload,
        payload_hash=payload_hash,
        risk_tier=draft.risk_tier,
        status="blocked" if draft.risk_tier == "prohibited" else "draft",
        invalidated_reason="prohibited_risk_tier" if draft.risk_tier == "prohibited" else None,
        expires_at=draft.expires_at,
    )
    db.add(proposal)
    db.flush()
    return proposal


def append_review_decision(
    db: Session,
    *,
    proposal_id: int,
    draft: ReviewDraft,
) -> ReviewDecision:
    """Append a reviewer verdict bound to the proposal's current exact hashes."""

    proposal = db.get(ActionProposal, proposal_id)
    if proposal is None:
        raise LedgerValidationError("proposal does not exist")
    if proposal.status in {"executed", "invalidated"}:
        raise LedgerValidationError(f"cannot review {proposal.status} proposal")
    evidence_hash = _proposal_evidence_hash(db, proposal)
    policy_hash = _proposal_policy_hash(db, proposal)
    decision = ReviewDecision(
        proposal_id=proposal.id,
        reviewer_type=draft.reviewer_type,
        reviewer_version=draft.reviewer_version,
        proposal_payload_hash=proposal.payload_hash,
        evidence_content_hash=evidence_hash,
        policy_content_hash=policy_hash,
        verdict=draft.verdict,
        reason_codes=draft.reason_codes,
        findings=redact_for_storage(draft.findings),
        is_hard_gate=draft.is_hard_gate,
    )
    db.add(decision)
    if proposal.risk_tier != "prohibited":
        proposal.status = "reviewing"
    db.flush()
    return decision


def invalidate_stale_proposal(
    db: Session,
    *,
    proposal_id: int,
    freshness: ProposalFreshness,
) -> list[str]:
    """Invalidate an exact proposal when any bound external-state hash changed."""

    proposal = db.get(ActionProposal, proposal_id)
    if proposal is None:
        raise LedgerValidationError("proposal does not exist")
    if proposal.action_type == "silent_skip":
        return []
    evidence = db.get(EvidenceBundle, proposal.evidence_bundle_id)
    if evidence is None:
        reasons = ["missing_evidence"]
    else:
        reasons = []
        if freshness.upstream_commit_sha.lower() != evidence.upstream_commit_sha:
            reasons.append("stale_upstream_commit")
        if freshness.issue_snapshot_hash != evidence.issue_snapshot_hash:
            reasons.append("stale_issue_snapshot")
        if freshness.thread_snapshot_hash != evidence.thread_snapshot_hash:
            reasons.append("stale_thread_snapshot")
        if freshness.repo_playbook_version_id != evidence.repo_playbook_version_id:
            reasons.append("stale_repo_playbook")
    if reasons:
        proposal.status = "invalidated"
        proposal.invalidated_reason = ",".join(reasons)
        action = db.query(PublicAction).filter(PublicAction.proposal_id == proposal.id).first()
        if action is not None and action.status in {"requested", "executing"}:
            action.status = "cancelled"
            action.last_error_code = "proposal_invalidated"
        db.flush()
    return reasons


def evaluate_proposal_reviews(db: Session, proposal: ActionProposal) -> str:
    """Derive the proposal status from latest exact-hash reviewer decisions."""

    if proposal.risk_tier == "prohibited":
        proposal.status = "blocked"
        proposal.invalidated_reason = "prohibited_risk_tier"
        db.flush()
        return proposal.status
    evidence_hash = _proposal_evidence_hash(db, proposal)
    policy_hash = _proposal_policy_hash(db, proposal)
    rows = (
        db.query(ReviewDecision)
        .filter(ReviewDecision.proposal_id == proposal.id)
        .order_by(ReviewDecision.created_at.asc(), ReviewDecision.id.asc())
        .all()
    )
    latest: dict[str, ReviewDecision] = {}
    for row in rows:
        if (
            row.proposal_payload_hash != proposal.payload_hash
            or row.evidence_content_hash != evidence_hash
            or row.policy_content_hash != policy_hash
        ):
            continue
        latest[row.reviewer_type] = row
    required = set(COMMON_HARD_REVIEWERS)
    exact_hard = {
        reviewer_type: decision
        for reviewer_type, decision in latest.items()
        if decision.is_hard_gate
    }
    if any(row.verdict == "block" for row in exact_hard.values()):
        status = "blocked"
    elif not required.issubset(exact_hard):
        status = "reviewing"
    elif any(exact_hard[name].verdict == "block" for name in required):
        status = "blocked"
    elif any(exact_hard[name].verdict == "human_review" for name in required):
        operator = exact_hard.get("operator_approval")
        status = "allowed" if operator is not None and operator.verdict == "allow" else "human_review"
    elif any(
        not decision.is_hard_gate and decision.verdict in {"block", "human_review"}
        for decision in latest.values()
    ):
        # An advisory critic may ask a human to look, but it may never relax a
        # deterministic gate or directly authorize a public action.
        status = "human_review"
    else:
        status = "allowed"
    proposal.status = status
    proposal.reviewed_at = datetime.now(UTC) if status in {"allowed", "human_review", "blocked"} else None
    db.flush()
    return status


def stable_idempotency_key(
    proposal: ActionProposal,
    *,
    evidence_hash: str,
    policy_hash: str,
) -> str:
    """Bind a retry-stable identity to external target and exact reviewed content."""

    return canonical_hash(
        {
            "action_type": proposal.action_type,
            "repo_id": proposal.repo_id,
            "issue_id": proposal.issue_id,
            "pr_id": proposal.pr_id,
            "payload_hash": proposal.payload_hash,
            "evidence_hash": evidence_hash,
            "policy_hash": policy_hash,
        }
    )


def queue_public_action(
    db: Session,
    *,
    proposal_id: int,
    freshness: ProposalFreshness,
) -> PublicAction:
    """Atomically create at most one non-executing outbox row for a proposal."""

    existing = db.query(PublicAction).filter(PublicAction.proposal_id == proposal_id).first()
    if existing is not None:
        return existing
    proposal = db.get(ActionProposal, proposal_id)
    if proposal is None:
        raise ProposalNotExecutableError("proposal does not exist")
    if proposal.action_type == "silent_skip":
        raise ProposalNotExecutableError("silent skip has no public action")
    if (
        redact_for_storage(proposal.payload) != proposal.payload
        or canonical_hash(proposal.payload) != proposal.payload_hash
    ):
        proposal.status = "invalidated"
        proposal.invalidated_reason = "proposal_payload_hash_mismatch"
        db.flush()
        raise ProposalNotExecutableError("proposal payload hash does not match stored content")
    stale_reasons = invalidate_stale_proposal(db, proposal_id=proposal.id, freshness=freshness)
    if stale_reasons:
        raise ProposalNotExecutableError("proposal is stale: " + ", ".join(stale_reasons))
    if proposal.expires_at is not None and _as_utc(proposal.expires_at) <= datetime.now(UTC):
        proposal.status = "invalidated"
        proposal.invalidated_reason = "proposal_expired"
        db.flush()
        raise ProposalNotExecutableError("proposal has expired")

    evidence = db.get(EvidenceBundle, proposal.evidence_bundle_id)
    policy = db.get(PolicyVersion, proposal.policy_version_id)
    if evidence is None or policy is None:
        raise ProposalNotExecutableError("proposal is missing evidence or policy")
    verified, reasons = verify_evidence_bundle(db, evidence)
    if not verified:
        raise ProposalNotExecutableError("evidence verification failed: " + ", ".join(reasons))
    if not verify_policy_version(policy):
        raise ProposalNotExecutableError("policy content hash does not match stored parameters")
    if policy.status not in {"active", "canary"} or not policy.approved_by or not policy.approved_at:
        raise ProposalNotExecutableError("policy is not approved active/canary")
    if evaluate_proposal_reviews(db, proposal) != "allowed":
        raise ProposalNotExecutableError(f"proposal review status is {proposal.status}")

    key = stable_idempotency_key(
        proposal,
        evidence_hash=evidence.content_hash,
        policy_hash=policy.content_hash,
    )
    duplicate = db.query(PublicAction).filter(PublicAction.idempotency_key == key).first()
    if duplicate is not None:
        proposal.status = "invalidated"
        proposal.invalidated_reason = f"duplicate_of_proposal:{duplicate.proposal_id}"
        db.flush()
        return duplicate

    action = PublicAction(
        proposal_id=proposal.id,
        idempotency_key=key,
        action_type=proposal.action_type,
        status="requested",
        policy_version_id=policy.id,
        evidence_content_hash=evidence.content_hash,
    )
    db.add(action)
    proposal.status = "queued"
    db.flush()
    return action


def _normalize_evidence_draft(draft: EvidenceBundleDraft) -> dict[str, Any]:
    values = draft.model_dump(mode="json")
    values["upstream_commit_sha"] = draft.upstream_commit_sha.lower()
    for field in ("issue_snapshot_hash", "thread_snapshot_hash", "diff_hash"):
        value = values[field]
        if value is not None:
            values[field] = str(value).lower()
    return redact_for_storage(values)


def _validate_evidence_context(
    db: Session,
    draft: EvidenceBundleDraft,
    normalized: dict[str, Any],
) -> None:
    _require_sha(normalized["upstream_commit_sha"], length=40, field="upstream_commit_sha")
    for field in ("issue_snapshot_hash", "thread_snapshot_hash", "diff_hash"):
        value = normalized[field]
        if value is not None:
            _require_sha(value, length=64, field=field)
    repo = db.get(Repository, draft.repo_id)
    playbook = db.get(RepoPlaybookVersion, draft.repo_playbook_version_id)
    if repo is None:
        raise LedgerValidationError("repository does not exist")
    if playbook is None or playbook.repo_id != draft.repo_id:
        raise LedgerValidationError("playbook does not belong to repository")
    if draft.issue_id is not None:
        issue = db.get(Issue, draft.issue_id)
        if issue is None or issue.repo_id != draft.repo_id:
            raise LedgerValidationError("issue does not belong to repository")
        if not draft.issue_snapshot_hash:
            raise LedgerValidationError("issue-scoped evidence requires issue snapshot hash")
    if draft.run_id is not None:
        run = db.get(PipelineRun, draft.run_id)
        if run is None or run.repo_id != draft.repo_id:
            raise LedgerValidationError("run does not belong to repository")
    if not normalized["source_manifest"]:
        raise LedgerValidationError("source manifest is required")
    if not normalized["reproduction"] and not normalized["diagnosis"]:
        raise LedgerValidationError("reproduction or source-backed diagnosis is required")
    if normalized["files_changed"] and not normalized["diff_hash"]:
        raise LedgerValidationError("files_changed requires diff_hash")
    if normalized["diff_hash"] and not normalized["files_changed"]:
        raise LedgerValidationError("diff_hash requires files_changed")
    if normalized["diff_hash"] and not normalized["validation_summary"]:
        raise LedgerValidationError("patch evidence requires validation summary")


def _canonical_evidence_record(bundle: EvidenceBundle) -> dict[str, Any]:
    return {
        "repo_id": bundle.repo_id,
        "issue_id": bundle.issue_id,
        "run_id": bundle.run_id,
        "upstream_commit_sha": bundle.upstream_commit_sha,
        "issue_snapshot_hash": bundle.issue_snapshot_hash,
        "thread_snapshot_hash": bundle.thread_snapshot_hash,
        "repo_playbook_version_id": bundle.repo_playbook_version_id,
        "reproduction": bundle.reproduction,
        "diagnosis": bundle.diagnosis,
        "validation_summary": bundle.validation_summary,
        "diff_hash": bundle.diff_hash,
        "files_changed": bundle.files_changed,
        "loc_added": bundle.loc_added,
        "loc_removed": bundle.loc_removed,
        "source_manifest": bundle.source_manifest,
    }


def _canonical_playbook_record(playbook: RepoPlaybookVersion) -> dict[str, Any]:
    return {
        "repo_id": playbook.repo_id,
        "version": playbook.version,
        "source_commit_sha": playbook.source_commit_sha,
        "hard_rules": playbook.hard_rules,
        "commands": playbook.commands,
        "pr_conventions": playbook.pr_conventions,
        "voice_profile": playbook.voice_profile,
    }


def _proposal_evidence_hash(db: Session, proposal: ActionProposal) -> str:
    if proposal.evidence_bundle_id is None:
        return _NO_EVIDENCE_HASH
    evidence = db.get(EvidenceBundle, proposal.evidence_bundle_id)
    if evidence is None:
        raise LedgerValidationError("proposal evidence does not exist")
    return evidence.content_hash


def _proposal_policy_hash(db: Session, proposal: ActionProposal) -> str:
    if proposal.policy_version_id is None:
        return _NO_EVIDENCE_HASH
    policy = db.get(PolicyVersion, proposal.policy_version_id)
    if policy is None:
        return _NO_EVIDENCE_HASH
    return policy.content_hash


def _require_sha(value: str, *, length: int, field: str) -> None:
    pattern = _SHA40 if length == 40 else _SHA64
    if not pattern.fullmatch(value.lower()):
        raise LedgerValidationError(f"{field} must be a {length}-character hexadecimal hash")


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
