"""Engagement poller: signal classification, nudge, stale, kickoff."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from app.db.models import Issue, IssueComment, PipelineRun, Repository, User
from app.db.session import session_scope
from app.services import engagement_poller as ep


def _now(days_ago: int = 0) -> str:
    return (datetime.now(UTC) - timedelta(days=days_ago)).isoformat()


def _seed(*, issue_status="commented", first_contact_days_ago=1, github_username="myname",
          nudge_days_ago: int | None = None):
    s = session_scope()
    try:
        u = s.query(User).first()
        u.github_username = github_username
        repo = Repository(
            user_id=u.id,
            upstream_url="https://github.com/demoorg/demo",
            upstream_owner="demoorg", upstream_name="demo",
            fork_url="https://github.com/myname/demo",
            fork_owner="myname", fork_name="demo",
            health_score=80, health_verdict="alive",
        )
        s.add(repo)
        s.commit()
        s.refresh(repo)
        issue = Issue(
            repo_id=repo.id, github_number=7, title="bug",
            body="x", labels=["bug"], github_state="open",
            github_url="https://github.com/demoorg/demo/issues/7",
            score=80, eligibility_verdict="eligible", status=issue_status,
            reproducibility_confidence=0.85,
        )
        s.add(issue)
        s.commit()
        s.refresh(issue)
        fc = IssueComment(
            issue_id=issue.id, kind="first_contact", status="posted",
            posted_text="grounded comment referencing `parser.py:parse`",
            github_comment_id=5001,
            posted_at=datetime.now(UTC) - timedelta(days=first_contact_days_ago),
        )
        s.add(fc)
        if nudge_days_ago is not None:
            s.add(IssueComment(
                issue_id=issue.id, kind="engagement_nudge", status="posted",
                posted_text="nudge", github_comment_id=5002,
                posted_at=datetime.now(UTC) - timedelta(days=nudge_days_ago),
            ))
        s.commit()
        return repo.id, issue.id
    finally:
        s.close()


class _FakeGH:
    def __init__(self, *, assignees=None, comments=None):
        self._assignees = assignees or []
        self._comments = comments or []

    def get_issue(self, full, number):
        return {"assignees": [{"login": a} for a in self._assignees]}

    def list_issue_comments(self, full, number):
        return self._comments

    def create_issue_comment(self, full, number, body):
        return {"id": 6001, "html_url": f"https://github.com/{full}/issues/{number}#c6001"}


def _run_poll(repo_id, issue_id, gh):
    """Call poll_one_issue with enqueue_run stubbed (no background threads)."""
    with patch.object(ep, "enqueue_run", return_value=999):
        s = session_scope()
        try:
            issue = s.query(Issue).filter(Issue.id == issue_id).first()
            our = ep._our_logins(s)
            return ep.poll_one_issue(s, issue, gh, our)
        finally:
            s.close()


def test_maintainer_reply_promotes_to_engaged(tmp_env):
    repo_id, issue_id = _seed()
    gh = _FakeGH(comments=[
        {"id": 9001, "body": "Good find — a fix would be welcome here.",
         "author_association": "MEMBER", "created_at": _now(0)},
    ])
    outcome = _run_poll(repo_id, issue_id, gh)
    assert outcome == "engaged"
    s = session_scope()
    try:
        assert s.query(Issue).filter(Issue.id == issue_id).first().status == "engaged"
    finally:
        s.close()


def test_maintainer_decline_marks_declined(tmp_env):
    repo_id, issue_id = _seed()
    gh = _FakeGH(comments=[
        {"id": 9002, "body": "This is a duplicate of #5, closing.",
         "author_association": "OWNER", "created_at": _now(0)},
    ])
    outcome = _run_poll(repo_id, issue_id, gh)
    assert outcome == "declined"
    s = session_scope()
    try:
        i = s.query(Issue).filter(Issue.id == issue_id).first()
        assert i.status == "declined"
        assert i.abandon_reason == "maintainer_declined"
    finally:
        s.close()


def test_non_maintainer_reply_is_ignored(tmp_env):
    repo_id, issue_id = _seed()
    gh = _FakeGH(comments=[
        {"id": 9003, "body": "I have the same issue!",
         "author_association": "NONE", "created_at": _now(0)},
    ])
    outcome = _run_poll(repo_id, issue_id, gh)
    assert outcome == "waiting"
    s = session_scope()
    try:
        assert s.query(Issue).filter(Issue.id == issue_id).first().status == "commented"
    finally:
        s.close()


def test_assigned_to_us_promotes(tmp_env):
    repo_id, issue_id = _seed(github_username="myname")
    gh = _FakeGH(assignees=["myname"])
    outcome = _run_poll(repo_id, issue_id, gh)
    assert outcome == "engaged"


def test_assigned_to_other_declines(tmp_env):
    repo_id, issue_id = _seed(github_username="myname")
    gh = _FakeGH(assignees=["someoneelse"])
    outcome = _run_poll(repo_id, issue_id, gh)
    assert outcome == "declined"


def test_silence_past_window_posts_nudge(tmp_env):
    # first contact 12 days ago, default engagement_response_days=10
    repo_id, issue_id = _seed(first_contact_days_ago=12)
    gh = _FakeGH(comments=[])
    outcome = _run_poll(repo_id, issue_id, gh)
    assert outcome == "nudged"
    s = session_scope()
    try:
        n = s.query(IssueComment).filter(
            IssueComment.issue_id == issue_id, IssueComment.kind == "engagement_nudge"
        ).first()
        assert n is not None and n.status == "posted"
    finally:
        s.close()


def test_silence_within_window_keeps_waiting(tmp_env):
    repo_id, issue_id = _seed(first_contact_days_ago=3)
    gh = _FakeGH(comments=[])
    assert _run_poll(repo_id, issue_id, gh) == "waiting"


def test_nudged_and_still_silent_goes_stale(tmp_env):
    # nudge posted 6 days ago, default engagement_nudge_days=5
    repo_id, issue_id = _seed(first_contact_days_ago=20, nudge_days_ago=6)
    gh = _FakeGH(comments=[])
    outcome = _run_poll(repo_id, issue_id, gh)
    assert outcome == "stale"
    s = session_scope()
    try:
        assert s.query(Issue).filter(Issue.id == issue_id).first().status == "stale"
    finally:
        s.close()


def test_poll_engagement_sync_runs(tmp_env):
    _seed()
    gh = _FakeGH(comments=[])
    with patch.object(ep, "enqueue_run", return_value=1), patch(
        "app.services.engagement_poller.GitHubClient.for_user", return_value=gh
    ):
        counts = ep.poll_engagement_sync()
    assert counts["checked"] == 1


# --- kickoff_for_repo ------------------------------------------------------


def _seed_repo_with_detected_issues(n=4):
    s = session_scope()
    try:
        u = s.query(User).first()
        repo = Repository(
            user_id=u.id, upstream_url="https://github.com/o/r",
            upstream_owner="o", upstream_name="r",
            fork_url="https://github.com/me/r", fork_owner="me", fork_name="r",
            health_score=80, health_verdict="alive",
        )
        s.add(repo)
        s.commit()
        s.refresh(repo)
        for k in range(n):
            s.add(Issue(
                repo_id=repo.id, github_number=100 + k, title=f"bug {k}",
                body="x", labels=["bug"], github_state="open",
                github_url=f"https://github.com/o/r/issues/{100+k}",
                score=90 - k, eligibility_verdict="eligible", status="detected",
            ))
        s.commit()
        return repo.id
    finally:
        s.close()


def test_kickoff_noop_when_disabled(tmp_env, monkeypatch):
    from app.config import settings as cfg
    monkeypatch.setattr(cfg, "auto_engage_after_onboarding", False)
    repo_id = _seed_repo_with_detected_issues()
    assert ep.kickoff_for_repo(repo_id) == 0
    s = session_scope()
    try:
        assert s.query(PipelineRun).filter(PipelineRun.kind == "engagement").count() == 0
    finally:
        s.close()


def test_kickoff_respects_per_repo_cap(tmp_env, monkeypatch):
    repo_id = _seed_repo_with_detected_issues(n=5)
    from app.config import settings as cfg
    monkeypatch.setattr(cfg, "auto_engage_after_onboarding", True)
    monkeypatch.setattr(cfg, "max_outstanding_comments_per_repo", 2)
    with patch.object(ep, "enqueue_run", return_value=1) as m:
        queued = ep.kickoff_for_repo(repo_id)
    assert queued == 2
    assert m.call_count == 2
