"""/api/v1/comments — list with filters + counts."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.db.models import Issue, IssueComment, Repository, User
from app.db.session import session_scope


def _seed():
    """Two repos, two issues, four comments across all four kinds."""
    s = session_scope()
    try:
        u = s.query(User).first()
        repo_a = Repository(
            user_id=u.id, upstream_url="https://github.com/a/x",
            upstream_owner="a", upstream_name="x",
            fork_url="https://github.com/me/x", fork_owner="me", fork_name="x",
            health_score=80, health_verdict="alive",
        )
        repo_b = Repository(
            user_id=u.id, upstream_url="https://github.com/b/y",
            upstream_owner="b", upstream_name="y",
            fork_url="https://github.com/me/y", fork_owner="me", fork_name="y",
            health_score=70, health_verdict="alive",
        )
        s.add_all([repo_a, repo_b])
        s.commit()
        s.refresh(repo_a)
        s.refresh(repo_b)

        i1 = Issue(
            repo_id=repo_a.id, github_number=1, title="first bug",
            body="x", labels=["bug"], github_state="open",
            github_url="https://github.com/a/x/issues/1",
            score=80, eligibility_verdict="eligible", status="commented",
            reproducibility_confidence=0.85,
        )
        i2 = Issue(
            repo_id=repo_b.id, github_number=2, title="second bug",
            body="x", labels=["bug"], github_state="open",
            github_url="https://github.com/b/y/issues/2",
            score=70, eligibility_verdict="eligible", status="engaged",
            reproducibility_confidence=0.85,
        )
        s.add_all([i1, i2])
        s.commit()
        s.refresh(i1)
        s.refresh(i2)

        now = datetime.now(UTC)
        # four kinds, mixed statuses
        s.add_all([
            IssueComment(issue_id=i1.id, kind="first_contact", status="posted",
                         posted_text="grounded analysis on `parser.py:tokenize`",
                         posted_url="https://github.com/a/x/issues/1#c1",
                         github_comment_id=11, posted_at=now - timedelta(days=2)),
            IssueComment(issue_id=i1.id, kind="engagement_nudge", status="posted",
                         posted_text="nudge text",
                         posted_url="https://github.com/a/x/issues/1#c2",
                         github_comment_id=12, posted_at=now - timedelta(hours=12)),
            IssueComment(issue_id=i2.id, kind="discussion_reply", status="posted",
                         posted_text="repro reply with `parser.py:tokenize`",
                         posted_url="https://github.com/b/y/issues/2#c3",
                         github_comment_id=23, posted_at=now - timedelta(hours=6)),
            IssueComment(issue_id=i2.id, kind="pr_precursor", status="skipped",
                         drafted_text="drafted but not posted"),
        ])
        s.commit()
        return repo_a.id, repo_b.id, i1.id, i2.id
    finally:
        s.close()


def test_list_returns_all_with_counts(client):
    _seed()
    r = client.get("/api/v1/comments")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == 4
    assert len(body["items"]) == 4
    assert body["counts_by_kind"] == {
        "first_contact": 1,
        "engagement_nudge": 1,
        "discussion_reply": 1,
        "pr_precursor": 1,
    }
    # newest first → discussion_reply (most recent) leads or close to it
    assert body["items"][0]["kind"] in {"engagement_nudge", "discussion_reply", "pr_precursor"}
    # joined fields present
    assert body["items"][0]["repo_full_name"] in {"a/x", "b/y"}
    assert isinstance(body["items"][0]["issue_number"], int)


def test_filter_by_kind(client):
    _seed()
    r = client.get("/api/v1/comments?kind=first_contact")
    body = r.json()
    assert body["total"] == 1
    assert body["items"][0]["kind"] == "first_contact"
    assert body["items"][0]["status"] == "posted"


def test_filter_by_status_skipped(client):
    _seed()
    r = client.get("/api/v1/comments?status=skipped")
    body = r.json()
    assert body["total"] == 1
    assert body["items"][0]["kind"] == "pr_precursor"


def test_filter_by_repo(client):
    _, repo_b_id, _, _ = _seed()
    r = client.get(f"/api/v1/comments?repo_id={repo_b_id}")
    body = r.json()
    assert body["total"] == 2
    kinds = {it["kind"] for it in body["items"]}
    assert kinds == {"discussion_reply", "pr_precursor"}


def test_pagination(client):
    _seed()
    r = client.get("/api/v1/comments?page=1&page_size=2")
    body = r.json()
    assert body["total"] == 4
    assert len(body["items"]) == 2
    assert body["page"] == 1
    r2 = client.get("/api/v1/comments?page=2&page_size=2")
    body2 = r2.json()
    assert len(body2["items"]) == 2
    # no overlap between pages
    page1_ids = {it["id"] for it in body["items"]}
    page2_ids = {it["id"] for it in body2["items"]}
    assert page1_ids.isdisjoint(page2_ids)
