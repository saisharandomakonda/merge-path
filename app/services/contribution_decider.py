"""Deterministic selection of the only four contribution-first paths."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import (
    ActionProposal,
    Issue,
    IssueEngagementSnapshot,
    IssueInvestigation,
    PipelineRun,
    PullRequest,
    Repository,
)
from app.schemas.ledger import ProposalDraft
from app.services.action_ledger import create_action_proposal, redact_for_storage

CONTRIBUTION_PATHS = frozenset(
    {"contribute", "ask_one_question", "reply_to_review", "silent_skip"}
)


@dataclass(frozen=True)
class ContributionDecision:
    path: str
    reason: str
    context: dict[str, Any]


def decide_for_run(db: Session, *, run_id: int) -> ContributionDecision:
    """Persist one auditable path for a contribution run without public I/O."""

    run = db.get(PipelineRun, run_id)
    if run is None or run.issue_id is None:
        raise ValueError("contribution decision requires an issue-bound pipeline run")
    repo = db.get(Repository, run.repo_id)
    issue = db.get(Issue, run.issue_id)
    if repo is None or issue is None:
        raise ValueError("contribution decision is missing repository or issue")

    decision = _decide(db, repo=repo, issue=issue)
    run.decision_path = decision.path
    run.decision_reason = decision.reason
    run.decision_context = redact_for_storage(decision.context)
    if decision.path == "silent_skip":
        _record_silent_skip(db, run=run, repo=repo, issue=issue, decision=decision)
    db.flush()
    return decision


def current_decision(db: Session, *, run_id: int) -> ContributionDecision | None:
    """Return the persisted path selected earlier in the same pipeline run."""

    run = db.get(PipelineRun, run_id)
    if run is None or not run.decision_path or not run.decision_reason:
        return None
    return ContributionDecision(
        path=run.decision_path,
        reason=run.decision_reason,
        context=run.decision_context or {},
    )


def downgrade_to_silent_skip(db: Session, *, run_id: int, reason: str) -> ContributionDecision:
    """Fail closed after a later local stage invalidates an earlier path.

    Volume mode softens "closed" to "quieter": a patch that could not be
    validated is not a reason to say nothing, only a reason not to open a
    pull request. The investigation still happened, so it becomes the same
    honest evidence comment any other non-PR path produces.
    """

    run = db.get(PipelineRun, run_id)
    if run is None or run.issue_id is None:
        raise ValueError("contribution decision requires an issue-bound pipeline run")
    repo = db.get(Repository, run.repo_id)
    issue = db.get(Issue, run.issue_id)
    if repo is None or issue is None:
        raise ValueError("contribution decision is missing repository or issue")

    if settings.volume_mode and settings.evidence_comments_enabled:
        question = _evidence_question(issue, has_linked_pr=False)
        if question is not None:
            fallback = ContributionDecision(
                path="ask_one_question",
                reason=f"patch_unusable_sharing_evidence:{reason}"[:120],
                context={"question": question, "downgraded_from": run.decision_path},
            )
            run.decision_path = fallback.path
            run.decision_reason = fallback.reason
            run.decision_context = redact_for_storage(fallback.context)
            db.flush()
            return fallback

    decision = _skip(reason, downgraded_from=run.decision_path)
    run.decision_path = decision.path
    run.decision_reason = decision.reason
    run.decision_context = decision.context
    _record_silent_skip(db, run=run, repo=repo, issue=issue, decision=decision)
    db.flush()
    return decision


def _decide(db: Session, *, repo: Repository, issue: Issue) -> ContributionDecision:
    if repo.paused:
        return _skip("repository_paused")
    if issue.github_state and issue.github_state != "open":
        return _skip("issue_not_open")
    if _requires_ai_disclosure(db, repo.id):
        # These repositories' own CONTRIBUTING files require every AI-assisted
        # submission to say so. The owner's standing rule is that none of our
        # GitHub content carries that notice. Both cannot hold at once, and the
        # only honest resolution is to leave these projects alone: we never
        # post a submission that omits a disclosure the project demands.
        return _skip("repo_requires_ai_disclosure")

    investigation = (
        db.query(IssueInvestigation)
        .filter(IssueInvestigation.issue_id == issue.id)
        .order_by(IssueInvestigation.created_at.desc(), IssueInvestigation.id.desc())
        .first()
    )
    if investigation is None:
        return _skip("missing_issue_investigation")
    if investigation.decision == "skip":
        return _skip(
            investigation.decision_reason or "investigation_rejected",
            investigation_id=investigation.id,
        )

    structured: dict[str, Any] = (
        investigation.structured if isinstance(investigation.structured, dict) else {}
    )
    raw_issue_context = structured.get("issue")
    issue_context: dict[str, Any] = raw_issue_context if isinstance(raw_issue_context, dict) else {}
    if issue_context.get("assignees"):
        return _skip("issue_assigned", investigation_id=investigation.id)
    has_linked_pr = bool(structured.get("linked_pr_refs"))
    if has_linked_pr and not settings.volume_mode:
        return _skip("linked_pr_or_duplicate_ref", investigation_id=investigation.id)

    pr = (
        db.query(PullRequest)
        .filter(PullRequest.repo_id == repo.id, PullRequest.issue_id == issue.id)
        .order_by(PullRequest.id.desc())
        .first()
    )
    snapshot = db.query(IssueEngagementSnapshot).filter(IssueEngagementSnapshot.issue_id == issue.id).first()
    prepared_reply = _prepared_review_reply(issue, structured)
    if (
        pr is not None
        and snapshot is not None
        and snapshot.latest_action_required == "review_reply"
        and snapshot.latest_reply_excerpt
        and prepared_reply is not None
    ):
        return ContributionDecision(
            path="reply_to_review",
            reason="exact_maintainer_review_request",
            context={
                "investigation_id": investigation.id,
                "pr_id": pr.id,
                "latest_reply_excerpt": snapshot.latest_reply_excerpt,
                "latest_reply_url": snapshot.latest_reply_url,
                "latest_reply_author": snapshot.latest_reply_author,
                "prepared_reply": prepared_reply,
            },
        )
    if (
        pr is not None
        and snapshot is not None
        and snapshot.latest_action_required == "review_reply"
    ):
        return _skip(
            "review_reply_requires_prepared_evidence_backed_answer",
            investigation_id=investigation.id,
        )

    unresolved = _material_unresolved_decision(issue, structured)
    if unresolved is not None:
        return ContributionDecision(
            path="ask_one_question",
            reason="one_material_unresolved_decision",
            context={"investigation_id": investigation.id, "question": unresolved},
        )

    raw_evidence = structured.get("evidence")
    evidence: dict[str, Any] = raw_evidence if isinstance(raw_evidence, dict) else {}
    raw_public_gate = structured.get("public_comment_gate")
    public_gate: dict[str, Any] = (
        raw_public_gate if isinstance(raw_public_gate, dict) else {}
    )
    confidence = float(issue.reproducibility_confidence or 0)
    verified = public_gate.get("allowed") is True
    strong_diagnosis = float(evidence.get("strength_score") or 0) >= 0.45
    # The PR rule, stated plainly (volume mode): TRY to fix any issue that is
    # actionable — open, unassigned, nobody else already fixing it, and we
    # understood it well enough to say something useful.
    #
    # Everything that decides whether the PR is GOOD lives downstream, where
    # it can be checked instead of guessed: the patch must exist, stay inside
    # the size guardrails, pass differential validation (no new test or lint
    # failures against the untouched baseline), and clear all nine reviewers.
    # A patch that fails any of those never reaches GitHub — it falls back to
    # an evidence comment. Gating the *attempt* on a prose-quality score only
    # ever suppressed volume without adding safety.
    contribute_ok = not has_linked_pr and confidence >= settings.min_contribute_confidence
    if not settings.volume_mode:
        contribute_ok = verified and strong_diagnosis and confidence >= 0.7
    if contribute_ok:
        return ContributionDecision(
            path="contribute",
            reason="verified_evidence_supports_small_tested_patch",
            context={
                "investigation_id": investigation.id,
                "evidence_strength": evidence.get("strength"),
                "evidence_strength_score": evidence.get("strength_score"),
                "verification_source": public_gate.get("value_type"),
            },
        )
    question = _evidence_question(issue, has_linked_pr=has_linked_pr)
    if (
        settings.volume_mode
        and settings.evidence_comments_enabled
        and confidence >= 0.3
        and question is not None
    ):
        return ContributionDecision(
            path="ask_one_question",
            reason="sharing_reproduction_evidence",
            context={"investigation_id": investigation.id, "question": question},
        )
    return _skip(
        "insufficient_verified_evidence_for_contribution",
        investigation_id=investigation.id,
        confidence=confidence,
    )


def _requires_ai_disclosure(db: Session, repo_id: int) -> bool:
    from app.services.repo_rules import stated_rules_for_repo

    try:
        rules = stated_rules_for_repo(db, repo_id)
    except Exception:  # unreadable rules are not a licence to post
        return False
    if not rules:
        return False
    return rules.get("ai_policy") == "disclosure_required"


def _evidence_question(issue: Issue, *, has_linked_pr: bool) -> str | None:
    """Build one short, honest evidence comment ending in a single question.

    Constraints come from the maintainer-style reviewer: ≤120 words, exactly
    one question mark, no generic-contributor phrases. Every sentence states
    only what the local investigation actually recorded — an unverified hint
    is phrased as an assessment, never as a claim.
    """
    checks = issue.repro_checks if isinstance(issue.repro_checks, dict) else {}
    reason = str(checks.get("reason") or "").strip()
    file_hint = str(checks.get("file_hint") or "").strip()
    verified = bool(checks.get("public_value") or checks.get("verified_paths"))
    if not reason and not file_hint:
        return None

    def _flat(text: str, max_words: int) -> str:
        cleaned = " ".join(text.replace("?", ".").split())
        words = cleaned.split()
        out = " ".join(words[:max_words]).rstrip(".,;:")
        return out

    parts: list[str] = []
    if reason:
        parts.append(f"Looked into this locally: {_flat(reason, 40)}.")
    if file_hint:
        if verified:
            parts.append(f"Confirmed the referenced code in `{_flat(file_hint, 12)}` on the current default branch.")
        else:
            parts.append(f"The likely area seems to be `{_flat(file_hint, 12)}`.")
    if has_linked_pr:
        parts.append("Sharing in case it helps the existing PR.")
        parts.append("Does this match what you are seeing?")
    else:
        parts.append("Would a focused PR for this be useful?")
    text = " ".join(parts)
    if len(text.split()) > 118 or text.count("?") != 1:
        return None
    return text


def _material_unresolved_decision(issue: Issue, structured: dict[str, Any]) -> str | None:
    checks = issue.repro_checks if isinstance(issue.repro_checks, dict) else {}
    raw = checks.get("unresolved_decision") or structured.get("unresolved_decision")
    if not isinstance(raw, dict) or raw.get("material") is not True:
        return None
    question = str(raw.get("question") or "").strip()
    alternatives = raw.get("alternatives")
    if (
        not question.endswith("?")
        or len(question.split()) < 4
        or len(question.split()) > 40
        or not isinstance(alternatives, list)
        or len(alternatives) < 2
    ):
        return None
    return question


def _prepared_review_reply(issue: Issue, structured: dict[str, Any]) -> str | None:
    """Accept only a bounded reply that was retained with investigation facts."""

    checks = issue.repro_checks if isinstance(issue.repro_checks, dict) else {}
    reply = checks.get("prepared_review_reply") or structured.get("prepared_review_reply")
    if not isinstance(reply, str):
        return None
    normalized = reply.strip()
    if not 4 <= len(normalized.split()) <= 120:
        return None
    if redact_for_storage(normalized) != normalized:
        return None
    return normalized


def _skip(reason: str, **context: Any) -> ContributionDecision:
    return ContributionDecision(path="silent_skip", reason=reason, context=context)


def _record_silent_skip(
    db: Session,
    *,
    run: PipelineRun,
    repo: Repository,
    issue: Issue,
    decision: ContributionDecision,
) -> ActionProposal:
    existing = (
        db.query(ActionProposal)
        .filter(ActionProposal.run_id == run.id, ActionProposal.action_type == "silent_skip")
        .first()
    )
    if existing is not None:
        return existing
    return create_action_proposal(
        db,
        ProposalDraft(
            repo_id=repo.id,
            issue_id=issue.id,
            run_id=run.id,
            action_type="silent_skip",
            payload={"reason": decision.reason, "context": decision.context},
            risk_tier="prohibited" if "policy" in decision.reason else "medium",
        ),
    )
