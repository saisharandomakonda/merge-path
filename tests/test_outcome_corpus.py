"""WP6: comment arcs are graded good / neutral / bad with stable reasons."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.db.models import (
    Issue,
    IssueComment,
    IssueEngagementSnapshot,
    Repository,
    User,
)
from app.services.outcome_corpus import build_comment_corpus


def _arc(db, *, name: str, maintainer_replies: int = 0, negative: int = 0):
    user = db.query(User).first()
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
        repo_id=repo.id,
        github_number=1,
        title=name,
        github_state="open",
        github_url=f"https://github.com/upstream/{name}/issues/1",
    )
    db.add(issue)
    db.flush()
    comment = IssueComment(
        issue_id=issue.id,
        status="posted",
        kind="first_contact",
        posted_text="evidence-based comment",
        posted_at=datetime.now(UTC) - timedelta(days=1),
    )
    db.add(comment)
    snapshot = IssueEngagementSnapshot(
        issue_id=issue.id,
        first_contact_at=datetime.now(UTC) - timedelta(days=1),
        human_reply_count=maintainer_replies + negative,
        maintainer_reply_count=maintainer_replies,
        negative_signal_count=negative,
    )
    db.add(snapshot)
    db.flush()
    return issue


def test_maintainer_engagement_grades_good(db):
    _arc(db, name="good", maintainer_replies=2)
    corpus = build_comment_corpus(db)
    assert corpus["counts"]["good"] == 1
    assert corpus["items"][0]["reasons"] == ["maintainer_engaged"]


def test_negative_signal_grades_bad(db):
    _arc(db, name="bad", maintainer_replies=1, negative=1)
    corpus = build_comment_corpus(db)
    assert corpus["counts"]["bad"] == 1


def test_silence_grades_neutral_and_rates_computed(db):
    _arc(db, name="quiet")
    corpus = build_comment_corpus(db)
    assert corpus["counts"]["neutral"] == 1
    assert corpus["total"] == 1
    assert corpus["conversion_rate"] == 0.0
