"""Deterministic and advisory review for contribution proposals.

The reviewers here only inspect stored, redacted records. They neither call
GitHub nor invoke a model, so a proposal can be replayed exactly and a style
critique cannot weaken a hard safety decision.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from app.db.models import ActionProposal, EvidenceBundle, Issue, PolicyVersion, PullRequest, Repository
from app.schemas.ledger import ReviewDraft, ReviewVerdict
from app.services.action_ledger import (
    LedgerValidationError,
    append_review_decision,
    evaluate_proposal_reviews,
    redact_for_storage,
    verify_evidence_bundle,
    verify_policy_version,
)

HARD_REVIEWER_VERSION = "m3-deterministic-v1"
STYLE_CRITIC_VERSION = "m3-style-critic-v1"

_HARD_REVIEWERS: tuple[tuple[str, Callable[[ReviewContext], ReviewDraft]], ...] = ()


class ReviewContext:
    """The exact immutable proposal inputs available to every reviewer."""

    def __init__(
        self,
        *,
        db: Session,
        proposal: ActionProposal,
        repo: Repository,
        issue: Issue | None,
        evidence: EvidenceBundle | None,
        policy: PolicyVersion | None,
        pull_request: PullRequest | None,
    ) -> None:
        self.db = db
        self.proposal = proposal
        self.repo = repo
        self.issue = issue
        self.evidence = evidence
        self.policy = policy
        self.pull_request = pull_request


def review_proposal(db: Session, *, proposal_id: int) -> str:
    """Run all M3 reviewers and derive one fail-closed proposal status."""

    proposal = db.get(ActionProposal, proposal_id)
    if proposal is None:
        raise LedgerValidationError("proposal does not exist")
    if proposal.action_type == "silent_skip":
        proposal.status = "blocked"
        proposal.invalidated_reason = "silent_skip_has_no_public_action"
        db.flush()
        return proposal.status
    if proposal.status in {"executed", "invalidated"}:
        raise LedgerValidationError(f"cannot review {proposal.status} proposal")

    repo = db.get(Repository, proposal.repo_id)
    if repo is None:
        raise LedgerValidationError("proposal repository does not exist")
    context = ReviewContext(
        db=db,
        proposal=proposal,
        repo=repo,
        issue=db.get(Issue, proposal.issue_id) if proposal.issue_id is not None else None,
        evidence=db.get(EvidenceBundle, proposal.evidence_bundle_id)
        if proposal.evidence_bundle_id is not None
        else None,
        policy=db.get(PolicyVersion, proposal.policy_version_id)
        if proposal.policy_version_id is not None
        else None,
        pull_request=db.get(PullRequest, proposal.pr_id) if proposal.pr_id is not None else None,
    )

    for reviewer_type, reviewer in _HARD_REVIEWERS:
        decision = reviewer(context)
        if decision.reviewer_type != reviewer_type or not decision.is_hard_gate:
            raise RuntimeError(f"invalid M3 hard reviewer contract: {reviewer_type}")
        append_review_decision(db, proposal_id=proposal.id, draft=decision)

    append_review_decision(db, proposal_id=proposal.id, draft=_maintainer_style_critic(context))
    return evaluate_proposal_reviews(db, proposal)


def _hard_draft(
    reviewer_type: str,
    verdict: ReviewVerdict,
    *reason_codes: str,
    findings: dict[str, Any] | None = None,
) -> ReviewDraft:
    return ReviewDraft(
        reviewer_type=reviewer_type,
        reviewer_version=HARD_REVIEWER_VERSION,
        verdict=verdict,
        reason_codes=list(reason_codes),
        findings=redact_for_storage(findings or {}),
        is_hard_gate=True,
    )


def _repository_policy(context: ReviewContext) -> ReviewDraft:
    if context.repo.paused:
        return _hard_draft("repository_policy", "block", "repository_paused")
    if context.policy is None:
        return _hard_draft("repository_policy", "block", "missing_action_policy")
    if not verify_policy_version(context.policy):
        return _hard_draft("repository_policy", "block", "policy_content_hash_mismatch")
    if context.policy.status not in {"active", "canary"}:
        return _hard_draft("repository_policy", "human_review", "policy_not_active_or_canary")
    if context.policy.approved_by is None or context.policy.approved_at is None:
        return _hard_draft("repository_policy", "human_review", "policy_missing_human_approval")
    hard_rules = _hard_rules(context)
    if hard_rules.get("ai_contributions_allowed") is False or hard_rules.get("no_ai_contributions") is True:
        return _hard_draft("repository_policy", "block", "repository_policy_prohibits_ai_contribution")
    if hard_rules.get("public_actions_paused") is True:
        return _hard_draft("repository_policy", "block", "repository_policy_pauses_public_actions")
    stated = _stated_rules(context)
    if stated:
        # WP5: the repo's own CONTRIBUTING text is a hard boundary.
        if stated.get("prs_unwelcome"):
            return _hard_draft("repository_policy", "block", "repo_states_prs_unwelcome")
        if stated.get("ai_policy") == "disallowed":
            return _hard_draft("repository_policy", "block", "repo_states_ai_disallowed")
        if stated.get("ai_policy") == "disclosure_required" and not _payload_discloses(context):
            return _hard_draft("repository_policy", "human_review", "repo_requires_ai_disclosure")
        if stated.get("claim_first") and context.proposal.action_type == "open_pr":
            return _hard_draft("repository_policy", "human_review", "repo_requires_claim_first")
    return _hard_draft("repository_policy", "allow", "repository_policy_passed")


def _payload_discloses(context: ReviewContext) -> bool:
    """True when the outgoing text already carries an AI-assistance disclosure."""
    from app.services.pr_writer import body_has_disclosure

    payload = getattr(context.proposal, "payload", None) or {}
    return body_has_disclosure(payload.get("body"))


def _stated_rules(context: ReviewContext) -> dict | None:
    from app.services.repo_rules import stated_rules_for_repo

    try:
        return stated_rules_for_repo(context.db, context.repo.id)
    except Exception:  # never let rules lookup break fail-closed review flow
        return None


def _evidence(context: ReviewContext) -> ReviewDraft:
    if context.evidence is None:
        return _hard_draft("evidence", "block", "missing_evidence")
    verified, reasons = verify_evidence_bundle_for_context(context)
    if not verified:
        return _hard_draft("evidence", "block", *reasons)
    return _hard_draft("evidence", "allow", "evidence_verified")


def _scope(context: ReviewContext) -> ReviewDraft:
    evidence = context.evidence
    if evidence is None:
        return _hard_draft("scope", "block", "missing_evidence")
    changed = list(evidence.files_changed or [])
    total_loc = int(evidence.loc_added or 0) + int(evidence.loc_removed or 0)
    if context.proposal.action_type == "open_pr" and (not evidence.diff_hash or not changed):
        return _hard_draft("scope", "block", "missing_patch_scope")
    if any(path.startswith((".github/workflows/", "infra/", "terraform/")) for path in changed):
        return _hard_draft("scope", "human_review", "sensitive_automation_or_infrastructure_scope")
    from app.config import settings as _settings

    if len(changed) > _settings.review_scope_max_files or total_loc > _settings.review_scope_max_loc:
        return _hard_draft(
            "scope",
            "human_review",
            "scope_exceeds_small_change_budget",
            findings={"files_changed": len(changed), "total_loc": total_loc},
        )
    return _hard_draft(
        "scope",
        "allow",
        "scope_within_small_change_budget",
        findings={"files_changed": len(changed), "total_loc": total_loc},
    )


def _validation(context: ReviewContext) -> ReviewDraft:
    if context.proposal.action_type != "open_pr":
        return _hard_draft("validation", "allow", "validation_not_required_for_non_patch_action")
    if context.evidence is None:
        return _hard_draft("validation", "block", "missing_evidence")
    summary = context.evidence.validation_summary or {}
    baseline = _validation_passed(summary.get("baseline"))
    regression = _validation_passed(summary.get("regression"))
    if baseline and regression:
        return _hard_draft("validation", "allow", "baseline_and_regression_passed")
    if baseline is False or regression is False:
        return _hard_draft("validation", "block", "baseline_or_regression_failed")
    return _hard_draft("validation", "human_review", "validation_evidence_incomplete")


def _duplication(context: ReviewContext) -> ReviewDraft:
    issue = context.issue
    if issue is None:
        return _hard_draft("duplication", "human_review", "issue_context_missing")
    if issue.github_state and issue.github_state.lower() != "open":
        return _hard_draft("duplication", "block", "issue_not_open")
    checks = issue.repro_checks or {}
    owned_elsewhere = bool(
        checks.get("assigned")
        or checks.get("assignee")
        or checks.get("duplicate")
        or checks.get("linked_pr")
        or checks.get("competing_work")
    )
    if owned_elsewhere:
        # A competing PR is never allowed; a short evidence comment alongside
        # existing work is (volume mode) — it adds information, not noise.
        if context.proposal.action_type == "open_pr":
            return _hard_draft("duplication", "block", "duplicate_or_competing_work")
        return _hard_draft("duplication", "allow", "comment_alongside_existing_work_allowed")
    return _hard_draft("duplication", "allow", "no_duplicate_or_ownership_signal")


def _security(context: ReviewContext) -> ReviewDraft:
    if context.proposal.risk_tier == "prohibited":
        return _hard_draft("security", "block", "prohibited_risk_tier")
    issue_text = " ".join(
        part for part in ((context.issue.title if context.issue else None), (context.issue.body if context.issue else None)) if part
    ).lower()
    if any(term in issue_text for term in ("security vulnerability", "authentication bypass", "payment", "credential")):
        return _hard_draft("security", "block", "prohibited_sensitive_issue_class")
    safe_payload = redact_for_storage(context.proposal.payload)
    if safe_payload != context.proposal.payload:
        return _hard_draft("security", "block", "proposal_contains_sensitive_value")
    return _hard_draft("security", "allow", "security_scope_passed")


def _reputation(context: ReviewContext) -> ReviewDraft:
    pause_reason = (context.repo.pause_reason or "").lower()
    if "reputation" in pause_reason or "policy" in pause_reason:
        return _hard_draft("reputation", "block", "repository_reputation_or_policy_pause")
    text = _proposal_text(context.proposal.payload).lower()
    if "as an ai" in text or "generated by ai" in text:
        return _hard_draft("reputation", "human_review", "synthetic_persona_phrase")
    if "i will open a pr" in text or "i'll open a pr" in text:
        return _hard_draft("reputation", "human_review", "unsupported_pr_promise")
    return _hard_draft("reputation", "allow", "reputation_checks_passed")


def _follow_through(context: ReviewContext) -> ReviewDraft:
    if context.proposal.action_type != "reply_to_review":
        return _hard_draft("follow_through", "allow", "follow_through_not_required_for_action")
    if context.pull_request is None:
        return _hard_draft("follow_through", "block", "review_reply_missing_pull_request")
    checks = context.issue.repro_checks if context.issue and context.issue.repro_checks else {}
    if not (checks.get("review_request") or checks.get("maintainer_request")):
        return _hard_draft("follow_through", "human_review", "maintainer_request_not_captured")
    return _hard_draft("follow_through", "allow", "maintainer_request_captured")


def _maintainer_style_critic(context: ReviewContext) -> ReviewDraft:
    text = _proposal_text(context.proposal.payload).strip()
    reasons: list[str] = []
    if context.proposal.action_type in {"ask_one_question", "reply_to_review"}:
        if not text:
            reasons.append("missing_operator_visible_text")
        elif len(text.split()) > 120:
            reasons.append("response_not_brief")
        elif context.proposal.action_type == "ask_one_question" and text.count("?") != 1:
            reasons.append("question_is_not_singular_and_precise")
    if any(phrase in text.lower() for phrase in ("i would love to", "happy to help", "just checking in")):
        reasons.append("generic_contributor_phrase")
    return ReviewDraft(
        reviewer_type="maintainer_style",
        reviewer_version=STYLE_CRITIC_VERSION,
        verdict="human_review" if reasons else "allow",
        reason_codes=reasons or ["style_critic_passed"],
        findings={"text_words": len(text.split())},
        is_hard_gate=False,
    )


def verify_evidence_bundle_for_context(context: ReviewContext) -> tuple[bool, list[str]]:
    """Keep evidence verification injectable through one narrow deterministic call."""

    if context.evidence is None:
        return False, ["missing_evidence"]
    # The ledger verifier uses the database only for the referenced playbook.
    # `review_proposal` attaches its active session in this private attribute so
    # reviewers remain free of global state and network clients.
    return verify_evidence_bundle(context.db, context.evidence)


def _hard_rules(context: ReviewContext) -> dict[str, Any]:
    if context.evidence is None:
        return {}
    from app.db.models import RepoPlaybookVersion

    playbook = context.db.get(RepoPlaybookVersion, context.evidence.repo_playbook_version_id)
    return playbook.hard_rules if playbook is not None and playbook.hard_rules else {}


def _validation_passed(value: Any) -> bool | None:
    if isinstance(value, str):
        if value.lower() in {"passed", "pass", "success", "succeeded"}:
            return True
        if value.lower() in {"failed", "fail", "error"}:
            return False
    if isinstance(value, dict):
        return _validation_passed(value.get("status"))
    if value is True:
        return True
    if value is False:
        return False
    return None


def _proposal_text(payload: dict[str, Any]) -> str:
    values = [payload.get(key) for key in ("body", "question", "reply", "title")]
    return "\n".join(str(value) for value in values if isinstance(value, str))


_HARD_REVIEWERS = (
    ("repository_policy", _repository_policy),
    ("evidence", _evidence),
    ("scope", _scope),
    ("validation", _validation),
    ("duplication", _duplication),
    ("security", _security),
    ("reputation", _reputation),
    ("follow_through", _follow_through),
)
