"""Architecture layer ⑨: learn from graded outcomes, propose — never deploy.

Reads the WP6 corpus, compares what good arcs share against what bad ones
share, and emits a *candidate* rubric as a policy version.  The guarded
learning contract from the PRD is preserved exactly: this module may only
create ``shadow`` policies with execution disabled, so nothing it produces can
reach GitHub without a human promoting it.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

from sqlalchemy.orm import Session

from app.db.models import IssueComment, PolicyVersion
from app.utils.logging import get_logger

_log = get_logger(__name__)

LEARNER_VERSION = "style-learner-v1"
MIN_SAMPLES = 10

_FILE_REF = re.compile(r"`[^`]*\.(py|js|ts|tsx|go|rs|java|rb|md|ya?ml|toml)[^`]*`")
_PROMISE = re.compile(r"\b(i would start by|i'll open|i will open|for a pr, i)\b", re.I)
_QUESTION = re.compile(r"\?")


def _features(text: str) -> dict[str, Any]:
    """Structural features of a comment, computed deterministically."""
    words = len(text.split())
    return {
        "words": words,
        "short": words <= 80,
        "cites_file": bool(_FILE_REF.search(text)),
        "asks_question": bool(_QUESTION.search(text)),
        "promises_pr": bool(_PROMISE.search(text)),
    }


def _rate(rows: list[dict[str, Any]], key: str) -> float:
    if not rows:
        return 0.0
    return round(sum(1 for r in rows if r["features"].get(key)) / len(rows), 3)


def analyze_style(db: Session, *, limit: int = 500) -> dict[str, Any]:
    """Compare feature rates between good and bad comment arcs."""
    from app.services.outcome_corpus import build_comment_corpus

    corpus = build_comment_corpus(db, limit=limit)
    by_id = {item["comment_id"]: item for item in corpus["items"]}
    rows: list[dict[str, Any]] = []
    if by_id:
        comments = (
            db.query(IssueComment)
            .filter(IssueComment.id.in_(list(by_id)))
            .all()
        )
        for comment in comments:
            text = comment.posted_text or comment.drafted_text or ""
            if not text:
                continue
            rows.append({"grade": by_id[comment.id]["grade"], "features": _features(text)})

    good = [r for r in rows if r["grade"] == "good"]
    bad = [r for r in rows if r["grade"] == "bad"]
    neutral = [r for r in rows if r["grade"] == "neutral"]

    features = ("short", "cites_file", "asks_question", "promises_pr")
    comparison = {
        f: {"good": _rate(good, f), "bad": _rate(bad, f), "neutral": _rate(neutral, f)}
        for f in features
    }
    repos = Counter(
        item["repo"] for item in corpus["items"] if item["grade"] == "good"
    ).most_common(5)

    return {
        "learner_version": LEARNER_VERSION,
        "sampled": len(rows),
        "counts": {"good": len(good), "bad": len(bad), "neutral": len(neutral)},
        "feature_rates": comparison,
        "best_repos": repos,
        "sufficient_data": len(rows) >= MIN_SAMPLES,
    }


def _recommendations(analysis: dict[str, Any]) -> list[dict[str, Any]]:
    """Turn feature gaps into explicit, evidence-carrying suggestions."""
    out: list[dict[str, Any]] = []
    for feature, rates in analysis["feature_rates"].items():
        good, bad = rates["good"], rates["bad"]
        if good - bad >= 0.15:
            out.append(
                {
                    "feature": feature,
                    "direction": "prefer",
                    "evidence": f"present in {good:.0%} of good arcs vs {bad:.0%} of bad",
                }
            )
        elif bad - good >= 0.15:
            out.append(
                {
                    "feature": feature,
                    "direction": "avoid",
                    "evidence": f"present in {bad:.0%} of bad arcs vs {good:.0%} of good",
                }
            )
    return out


def propose_style_policy(db: Session, *, limit: int = 500) -> dict[str, Any]:
    """Emit a shadow, execution-disabled candidate policy from the corpus.

    Returns the analysis plus the created policy id, or ``None`` for the id
    when there is not enough graded data to justify a proposal.
    """
    from app.services.action_ledger import create_policy_version

    analysis = analyze_style(db, limit=limit)
    if not analysis["sufficient_data"]:
        return {**analysis, "policy_version_id": None, "reason": "insufficient_data"}

    recommendations = _recommendations(analysis)
    if not recommendations:
        return {**analysis, "policy_version_id": None, "reason": "no_significant_signal"}

    existing = (
        db.query(PolicyVersion)
        .filter(PolicyVersion.policy_type == "style", PolicyVersion.status == "shadow")
        .count()
    )
    policy = create_policy_version(
        db,
        policy_type="style",
        version=f"{LEARNER_VERSION}-{existing + 1}",
        parameters={
            "recommendations": recommendations,
            "feature_rates": analysis["feature_rates"],
            "sampled": analysis["sampled"],
        },
        created_by="learner",
        status="shadow",
    )
    _log.info(
        "style_policy_proposed",
        extra={"policy_id": policy.id, "recommendations": len(recommendations)},
    )
    return {
        **analysis,
        "policy_version_id": policy.id,
        "recommendations": recommendations,
        "status": "shadow",
        "execution_enabled": False,
    }


def propose_style_policy_sync() -> dict[str, Any]:
    from app.db.session import session_scope

    db = session_scope()
    try:
        result = propose_style_policy(db)
        db.commit()
        return result
    except Exception as exc:
        db.rollback()
        _log.warning("style learner failed: %s", exc)
        return {"policy_version_id": None, "error": type(exc).__name__}
    finally:
        db.close()


async def propose_style_policy_job(ctx: dict[str, Any]) -> dict[str, Any]:
    from app.pipeline.queue import offload

    return await offload(propose_style_policy_sync)
