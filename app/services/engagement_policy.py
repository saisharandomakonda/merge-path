"""Repository-level safety gates for public engagement."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.db.models import Issue, IssueEngagementSnapshot, Repository
from app.services.reply_signals import classify_reply

_POLICY_BLOCK_HINTS = (
    "no ai-generated",
    "no ai generated",
    "ai-generated contributions are not",
    "ai generated contributions are not",
    "llm-generated contributions are not",
    "llm generated contributions are not",
    "do not use ai",
    "do not use llm",
    "automated contributions are not",
    "do not comment on issues",
    "no me-too comments",
    "no me too comments",
)


def repository_policy_block_reason(repo: Repository) -> str | None:
    """Return a stable block reason found in the stored repository policy."""
    understanding = repo.understanding
    payload = understanding.structured if understanding and isinstance(understanding.structured, dict) else {}
    policy = payload.get("contribution_policy") or {}
    excerpts = policy.get("file_excerpts") or {}
    values: list[str] = []
    if isinstance(excerpts, dict):
        values.extend(str(value) for value in excerpts.values())
    contributing = policy.get("contributing_excerpt")
    if contributing:
        values.append(str(contributing))
    text = "\n".join(values).lower()
    matched = next((hint for hint in _POLICY_BLOCK_HINTS if hint in text), None)
    return f"repository_policy:{matched}" if matched else None


def historical_feedback_block_reason(db: Session, repo_id: int) -> str | None:
    """Recognize a previously stored maintainer warning before posting again.

    This intentionally reads the legacy latest-reply snapshot too, so the gate
    is effective immediately after migration while detailed reply rows backfill.
    """
    rows = (
        db.query(IssueEngagementSnapshot)
        .join(Issue, Issue.id == IssueEngagementSnapshot.issue_id)
        .filter(
            Issue.repo_id == repo_id,
            IssueEngagementSnapshot.latest_reply_kind == "maintainer",
            IssueEngagementSnapshot.latest_reply_excerpt.isnot(None),
        )
        .all()
    )
    for row in rows:
        signal = classify_reply(
            row.latest_reply_excerpt,
            row.latest_reply_association,
            "maintainer",
        )
        if signal.signal in {"reputation_warning", "policy_objection"}:
            return f"historical_{signal.signal}"
    return None


def public_comment_value_gate(
    issue: Issue,
    evidence: dict[str, Any],
) -> dict[str, Any]:
    """Require independently verified value before any public first contact.

    The former engageability score only judged whether the issue text looked
    discussable. It was not reproduction evidence. Until a pipeline stage
    records a targeted reproduction or a verified code diagnosis, a draft may
    be useful internally but must not be posted.
    """
    checks = issue.repro_checks if isinstance(issue.repro_checks, dict) else {}
    verified_reproduction = checks.get("verified_reproduction") is True
    # The reproduce stage records its verification in ``repro_checks``; older
    # callers pass it alongside in ``evidence``. Accept either, since both are
    # derived facts rather than model claims.
    verified_diagnosis = (
        evidence.get("verified_code_diagnosis") is True
        or checks.get("verified_code_diagnosis") is True
    )
    allowed = verified_reproduction or verified_diagnosis
    if verified_reproduction:
        value_type = "verified_reproduction"
    elif verified_diagnosis:
        value_type = "verified_code_diagnosis"
    else:
        value_type = "internal_analysis_only"
    return {
        "allowed": allowed,
        "value_type": value_type,
        "reason": None if allowed else "no_verified_public_value",
        "engageability_source": checks.get("source"),
    }
