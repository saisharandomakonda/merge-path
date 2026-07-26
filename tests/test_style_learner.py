"""Architecture 9: the learner proposes shadow policy and can never deploy."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.db.models import (
    Issue,
    IssueComment,
    IssueEngagementSnapshot,
    PolicyVersion,
    Repository,
    User,
)
from app.services.style_learner import (
    MIN_SAMPLES,
    _features,
    analyze_style,
    propose_style_policy,
)


def _arc(db, *, idx, good, text):
    user = db.query(User).first()
    name = f"r{idx}"
    repo = Repository(
        user_id=user.id,
        upstream_url=f"https://github.com/upstream/{name}",
        upstream_owner="upstream",
        upstream_name=name,
        fork_url=f"https://github.com/operator/{name}",
        fork_owner="operator",
        fork_name=name,
    )
    db.add(repo)
    db.flush()
    issue = Issue(
        repo_id=repo.id, github_number=idx, title=name, github_state="open",
        github_url=f"https://github.com/upstream/{name}/issues/{idx}",
    )
    db.add(issue)
    db.flush()
    db.add(IssueComment(
        issue_id=issue.id, status="posted", kind="first_contact",
        posted_text=text, posted_at=datetime.now(UTC) - timedelta(days=1),
    ))
    db.add(IssueEngagementSnapshot(
        issue_id=issue.id,
        first_contact_at=datetime.now(UTC) - timedelta(days=1),
        human_reply_count=1 if good else 1,
        maintainer_reply_count=1 if good else 0,
        negative_signal_count=0 if good else 1,
    ))
    db.flush()


def test_feature_extraction():
    f = _features("The bug is in `app/main.py` and I would start by fixing it. Right?")
    assert f["cites_file"] is True
    assert f["promises_pr"] is True
    assert f["asks_question"] is True
    assert f["short"] is True


def test_analysis_separates_good_from_bad(db):
    for i in range(6):
        _arc(db, idx=i, good=True, text=f"Root cause looks like `app/mod{i}.py` line 20.")
    for i in range(6, 12):
        _arc(db, idx=i, good=False, text="For a PR, I would start by looking into this issue soon.")
    analysis = analyze_style(db)
    assert analysis["sampled"] >= MIN_SAMPLES
    assert analysis["counts"]["good"] == 6
    assert analysis["counts"]["bad"] == 6
    assert analysis["feature_rates"]["cites_file"]["good"] > analysis["feature_rates"]["cites_file"]["bad"]
    assert analysis["feature_rates"]["promises_pr"]["bad"] > analysis["feature_rates"]["promises_pr"]["good"]


def test_learner_creates_shadow_policy_only(db):
    for i in range(6):
        _arc(db, idx=i, good=True, text=f"Root cause is `pkg/file{i}.py` at the parser.")
    for i in range(6, 12):
        _arc(db, idx=i, good=False, text="For a PR, I would start by investigating this.")
    result = propose_style_policy(db)
    assert result["policy_version_id"] is not None
    policy = db.get(PolicyVersion, result["policy_version_id"])
    assert policy.status == "shadow"
    assert policy.created_by == "learner"
    assert policy.approved_by is None
    assert any(r["feature"] == "cites_file" and r["direction"] == "prefer"
               for r in result["recommendations"])
    assert any(r["feature"] == "promises_pr" and r["direction"] == "avoid"
               for r in result["recommendations"])


def test_learner_abstains_without_enough_data(db):
    _arc(db, idx=99, good=True, text="Tiny sample in `a.py`.")
    result = propose_style_policy(db)
    assert result["policy_version_id"] is None
    assert result["reason"] == "insufficient_data"
