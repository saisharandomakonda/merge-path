"""G3: one aggregate that answers "how close are we to 1 merged PR/day?".

Feeds the North Star dashboard page. Every number is a direct count over the
operational tables — no caching, no derived state — so the page can always be
verified against the database.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.db.models import (
    ActionProposal,
    EvidenceBundle,
    FollowThroughTask,
    Issue,
    Patch,
    PipelineRun,
    PolicyVersion,
    PublicAction,
    PullRequest,
    Repository,
    ReviewDecision,
    ValidationResult,
)


def _count(db: Session, query) -> int:
    return int(query.scalar() or 0)


def build_northstar_metrics(db: Session) -> dict[str, Any]:
    now = datetime.now(UTC)
    week_ago = now - timedelta(days=7)

    # --- funnel: the whole journey ---
    issues_total = _count(db, db.query(func.count(Issue.id)))
    issues_eligible = _count(
        db, db.query(func.count(Issue.id)).filter(Issue.eligibility_verdict == "eligible")
    )
    issues_verified = _count(
        db,
        db.query(func.count(Issue.id)).filter(
            Issue.repro_checks.isnot(None),
            Issue.repro_checks.op("->>")("public_value") != "internal_analysis_only",
        ),
    )
    patches = _count(db, db.query(func.count(Patch.id)))
    validated = _count(
        db,
        db.query(func.count(func.distinct(ValidationResult.patch_id))).filter(
            ValidationResult.passed.is_(True)
        ),
    )
    proposals_allowed = _count(
        db, db.query(func.count(ActionProposal.id)).filter(ActionProposal.status == "allowed")
    )
    prs_opened = _count(
        db, db.query(func.count(PullRequest.id)).filter(PullRequest.opened_at.isnot(None))
    )
    prs_merged = _count(
        db, db.query(func.count(PullRequest.id)).filter(PullRequest.status == "merged")
    )

    # --- reviewers ---
    reviewer_rows = (
        db.query(ReviewDecision.reviewer_type, ReviewDecision.verdict, func.count())
        .group_by(ReviewDecision.reviewer_type, ReviewDecision.verdict)
        .all()
    )
    reviewers: dict[str, dict[str, int]] = {}
    for rtype, verdict, count in reviewer_rows:
        reviewers.setdefault(rtype, {})[verdict] = int(count)

    # --- promises ---
    promise_rows = (
        db.query(FollowThroughTask.status, func.count())
        .group_by(FollowThroughTask.status)
        .all()
    )
    promises = {status: int(count) for status, count in promise_rows}

    # --- runs / resilience ---
    run_rows = db.query(PipelineRun.status, func.count()).group_by(PipelineRun.status).all()
    runs = {status: int(count) for status, count in run_rows}
    dead_lettered = _count(
        db, db.query(func.count(PipelineRun.id)).filter(PipelineRun.dead_lettered.is_(True))
    )
    runs_week = _count(
        db, db.query(func.count(PipelineRun.id)).filter(PipelineRun.created_at >= week_ago)
    )

    # --- gateway / actions ---
    action_rows = db.query(PublicAction.status, func.count()).group_by(PublicAction.status).all()
    public_actions = {status: int(count) for status, count in action_rows}

    # --- learning ---
    shadow_policies = _count(
        db,
        db.query(func.count(PolicyVersion.id)).filter(
            PolicyVersion.created_by == "learner", PolicyVersion.status == "shadow"
        ),
    )

    # --- corpus grades (comment era + new) ---
    from app.services.outcome_corpus import build_comment_corpus

    corpus = build_comment_corpus(db, limit=1000)

    repos_active = _count(
        db, db.query(func.count(Repository.id)).filter(Repository.paused.is_(False))
    )
    evidence_total = _count(db, db.query(func.count(EvidenceBundle.id)))

    merge_rate = round(prs_merged / prs_opened, 4) if prs_opened else 0.0

    return {
        "generated_at": now.isoformat(),
        "north_star": {
            "target": "1 merged PR per day",
            "prs_opened": prs_opened,
            "prs_merged": prs_merged,
            "merge_rate": merge_rate,
            "runs_last_7d": runs_week,
        },
        "funnel": [
            {"stage": "Issues indexed", "count": issues_total},
            {"stage": "Eligible", "count": issues_eligible},
            {"stage": "Evidence verified", "count": issues_verified},
            {"stage": "Patch generated", "count": patches},
            {"stage": "Validated", "count": validated},
            {"stage": "Review allowed", "count": proposals_allowed},
            {"stage": "PR opened", "count": prs_opened},
            {"stage": "PR merged", "count": prs_merged},
        ],
        "reviewers": reviewers,
        "promises": promises,
        "runs": {"by_status": runs, "dead_lettered": dead_lettered},
        "public_actions": public_actions,
        "learning": {"shadow_policies": shadow_policies},
        "corpus": {
            "counts": corpus["counts"],
            "good_rate": corpus["good_rate"],
            "conversion_rate": corpus["conversion_rate"],
            "total": corpus["total"],
        },
        "pool": {"repos_active": repos_active, "evidence_bundles": evidence_total},
    }
