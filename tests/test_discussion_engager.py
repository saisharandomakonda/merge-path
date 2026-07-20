"""Discussion engager: auto-replies to other contributors' comments."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from app.db.models import Issue, IssueComment, Repository, User
from app.db.session import session_scope
from app.services import discussion_engager as de


def _seed(*, first_contact_days_ago=2, last_reply_days_ago=None,
          issue_status="commented"):
    s = session_scope()
    try:
        u = s.query(User).first()
        u.github_username = "myname"
        repo = Repository(
            user_id=u.id, upstream_url="https://github.com/o/r",
            upstream_owner="o", upstream_name="r",
            fork_url="https://github.com/me/r", fork_owner="me", fork_name="r",
            health_score=80, health_verdict="alive",
        )
        s.add(repo)
        s.commit()
        s.refresh(repo)
        issue = Issue(
            repo_id=repo.id, github_number=42, title="bug", body="x",
            labels=["bug"], github_state="open",
            github_url="https://github.com/o/r/issues/42",
            score=80, eligibility_verdict="eligible", status=issue_status,
            reproducibility_confidence=0.85,
            reproduction_log="ran the snippet, got IndexError at parser.py:tokenize",
        )
        s.add(issue)
        s.commit()
        s.refresh(issue)
        s.add(IssueComment(
            issue_id=issue.id, kind="first_contact", status="posted",
            posted_text="first contact body", github_comment_id=5001,
            posted_at=datetime.now(UTC) - timedelta(days=first_contact_days_ago),
        ))
        if last_reply_days_ago is not None:
            s.add(IssueComment(
                issue_id=issue.id, kind="discussion_reply", status="posted",
                posted_text="prior reply", github_comment_id=5002,
                posted_at=datetime.now(UTC) - timedelta(days=last_reply_days_ago),
            ))
        s.commit()
        return repo.id, issue.id
    finally:
        s.close()


class _FakeGH:
    def __init__(self, comments):
        self._comments = comments
        self.posted = []

    def list_issue_comments(self, full, number):
        return self._comments

    def create_issue_comment(self, full, number, body):
        self.posted.append(body)
        return {"id": 7777, "html_url": f"https://github.com/{full}/issues/{number}#c7777"}


def _iso(days_ago: int) -> str:
    return (datetime.now(UTC) - timedelta(days=days_ago)).isoformat()


_GOOD_REPLY = (
    "Repro: I hit this with `pytest tests/test_parser.py::test_empty` on `main`. "
    "The trace points at `parser.py:tokenize` not guarding the empty-input case. "
    "If that matches your case, a small guard there should clear it."
)


def test_validate_reply_pass():
    ok, _ = de.validate_discussion_reply(_GOOD_REPLY)
    assert ok


def test_validate_reply_rejects_too_short():
    ok, reason = de.validate_discussion_reply("Bug in `parser.py`.")
    assert not ok and reason == "too_short"


def test_validate_reply_rejects_no_file_ref():
    ok, reason = de.validate_discussion_reply(
        "Yeah I've seen this too. Could you try the steps in the issue body?"
    )
    assert not ok and reason == "no_file_reference"


def test_validate_reply_rejects_banned():
    ok, reason = de.validate_discussion_reply(
        _GOOD_REPLY + " Can I work on this please?"
    )
    assert not ok and reason.startswith("banned")


def test_reply_for_issue_retains_a_local_draft_when_contributor_asks(tmp_env):
    _, issue_id = _seed()
    gh = _FakeGH([
        {"id": 9001, "body": "Anyone got repro steps for this?",
         "author_association": "NONE", "created_at": _iso(0)},
    ])
    s = session_scope()
    try:
        issue = s.query(Issue).filter(Issue.id == issue_id).first()
        with patch("app.services.discussion_engager.openai_client.chat", return_value=_GOOD_REPLY):
            outcome = de.reply_for_issue(s, issue, gh)
    finally:
        s.close()
    assert outcome == "drafted"
    assert gh.posted == []
    s = session_scope()
    try:
        rec = s.query(IssueComment).filter(
            IssueComment.issue_id == issue_id, IssueComment.kind == "discussion_reply"
        ).first()
        assert rec is not None and rec.status == "draft"
        assert rec.drafted_text == _GOOD_REPLY
    finally:
        s.close()


def test_reply_skipped_when_maintainer_in_thread(tmp_env):
    _, issue_id = _seed()
    gh = _FakeGH([
        {"id": 9002, "body": "I'll look at this soon, thanks.",
         "author_association": "MEMBER", "created_at": _iso(0)},
    ])
    s = session_scope()
    try:
        issue = s.query(Issue).filter(Issue.id == issue_id).first()
        outcome = de.reply_for_issue(s, issue, gh)
    finally:
        s.close()
    assert outcome == "no_target"
    assert gh.posted == []


def test_reply_skipped_when_per_issue_cooldown(tmp_env):
    _, issue_id = _seed(last_reply_days_ago=2)
    gh = _FakeGH([
        {"id": 9003, "body": "Anyone got steps?",
         "author_association": "NONE", "created_at": _iso(0)},
    ])
    s = session_scope()
    try:
        issue = s.query(Issue).filter(Issue.id == issue_id).first()
        outcome = de.reply_for_issue(s, issue, gh)
    finally:
        s.close()
    assert outcome == "cooldown"


def test_reply_ignores_old_comments(tmp_env):
    _, issue_id = _seed(first_contact_days_ago=30)
    gh = _FakeGH([
        {"id": 9004, "body": "Anyone got steps for this?",
         "author_association": "NONE", "created_at": _iso(20)},
    ])
    s = session_scope()
    try:
        issue = s.query(Issue).filter(Issue.id == issue_id).first()
        outcome = de.reply_for_issue(s, issue, gh)
    finally:
        s.close()
    assert outcome == "no_target"


def test_no_global_daily_cap_for_local_drafts(tmp_env, monkeypatch):
    """Historic posted rows cannot cap local shadow drafting."""
    from app.config import settings as cfg

    _, issue_id = _seed()
    s = session_scope()
    try:
        for k in range(cfg.discussion_max_per_day):
            s.add(IssueComment(
                issue_id=issue_id, kind="discussion_reply", status="posted",
                posted_text=f"r{k}", github_comment_id=8000 + k,
                posted_at=datetime.now(UTC) - timedelta(hours=1),
            ))
        s.commit()
    finally:
        s.close()

    gh = _FakeGH([
        {"id": 9005, "body": "Anyone got steps?",
         "author_association": "NONE", "created_at": _iso(0)},
    ])
    with patch("app.services.discussion_engager.GitHubClient.for_user", return_value=gh):
        out = de.run_discussion_engager_sync()
    assert "posted" not in out
    assert out["cap"] == 0
