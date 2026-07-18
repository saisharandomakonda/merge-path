from __future__ import annotations

from app.db.models import Issue, IssueComment, Repository, RepositoryUnderstanding, User
from app.db.session import session_scope
from app.services.github_client import GitHubError
from app.services.issue_preflight import preflight_issue


class _FakeGH:
    def __init__(self, *, payload=None, comments=None, error: GitHubError | None = None):
        self.payload = payload or {
            "state": "open",
            "locked": False,
            "assignees": [],
            "labels": [],
            "comments": 0,
            "html_url": "https://github.com/o/r/issues/9",
        }
        self.comments = comments or []
        self.error = error

    def get_issue(self, full_name, number):
        if self.error:
            raise self.error
        return self.payload

    def list_issue_comments(self, full_name, number):
        return self.comments

    def get_authenticated_user(self):
        return {"login": "me"}


def _seed_issue():
    db = session_scope()
    try:
        user = db.query(User).first()
        user.github_username = "me"
        repo = Repository(
            user_id=user.id,
            upstream_url="https://github.com/o/r",
            upstream_owner="o",
            upstream_name="r",
            fork_url="https://github.com/me/r",
            fork_owner="me",
            fork_name="r",
            health_score=80,
            health_verdict="alive",
        )
        db.add(repo)
        db.commit()
        db.refresh(repo)
        issue = Issue(
            repo_id=repo.id,
            github_number=9,
            title="bug",
            body="body",
            labels=["bug"],
            github_state="open",
            github_url="https://github.com/o/r/issues/9",
            score=90,
            eligibility_verdict="eligible",
            status="detected",
        )
        db.add(issue)
        db.commit()
        db.refresh(issue)
        return repo.id, issue.id
    finally:
        db.close()


def test_preflight_closed_issue_abandons(tmp_env):
    repo_id, issue_id = _seed_issue()
    gh = _FakeGH(payload={"state": "closed", "locked": False, "assignees": [], "labels": [], "comments": 0})
    db = session_scope()
    try:
        repo = db.query(Repository).filter(Repository.id == repo_id).first()
        issue = db.query(Issue).filter(Issue.id == issue_id).first()
        decision = preflight_issue(db, repo=repo, issue=issue, gh=gh, our_logins={"me"})
        assert not decision.ok
        assert decision.terminal
        assert decision.reason == "preflight_issue_not_open"
        db.refresh(issue)
        assert issue.status == "abandoned"
        assert issue.abandon_reason == "preflight_issue_not_open"
    finally:
        db.close()


def test_preflight_existing_github_comment_abandons(tmp_env):
    repo_id, issue_id = _seed_issue()
    gh = _FakeGH(
        payload={"state": "open", "locked": False, "assignees": [], "labels": [], "comments": 1},
        comments=[{"user": {"login": "me"}, "body": "already here"}],
    )
    db = session_scope()
    try:
        repo = db.query(Repository).filter(Repository.id == repo_id).first()
        issue = db.query(Issue).filter(Issue.id == issue_id).first()
        decision = preflight_issue(db, repo=repo, issue=issue, gh=gh, our_logins={"me"})
        assert decision.reason == "preflight_existing_github_comment"
        db.refresh(issue)
        assert issue.status == "abandoned"
    finally:
        db.close()


def test_preflight_existing_local_attempt_abandons(tmp_env):
    repo_id, issue_id = _seed_issue()
    db = session_scope()
    try:
        db.add(IssueComment(issue_id=issue_id, kind="first_contact", status="skipped"))
        db.commit()
        repo = db.query(Repository).filter(Repository.id == repo_id).first()
        issue = db.query(Issue).filter(Issue.id == issue_id).first()
        decision = preflight_issue(db, repo=repo, issue=issue, gh=_FakeGH(), our_logins={"me"})
        assert decision.reason == "preflight_existing_first_contact_attempt"
        db.refresh(issue)
        assert issue.status == "abandoned"
    finally:
        db.close()


def test_preflight_transient_error_does_not_abandon(tmp_env):
    repo_id, issue_id = _seed_issue()
    gh = _FakeGH(error=GitHubError("network_error", "temporary", status=502))
    db = session_scope()
    try:
        repo = db.query(Repository).filter(Repository.id == repo_id).first()
        issue = db.query(Issue).filter(Issue.id == issue_id).first()
        decision = preflight_issue(db, repo=repo, issue=issue, gh=gh, our_logins={"me"})
        assert not decision.ok
        assert not decision.terminal
        db.refresh(issue)
        assert issue.status == "detected"
        assert issue.abandon_reason is None
    finally:
        db.close()


def test_preflight_pauses_repo_when_policy_blocks_ai_contributions(tmp_env):
    repo_id, issue_id = _seed_issue()
    db = session_scope()
    try:
        db.add(
            RepositoryUnderstanding(
                repo_id=repo_id,
                structured={
                    "contribution_policy": {
                        "file_excerpts": {
                            "CONTRIBUTING.md": "AI-generated contributions are not accepted."
                        }
                    }
                },
                confidence=0.8,
            )
        )
        db.commit()
        repo = db.query(Repository).filter(Repository.id == repo_id).one()
        issue = db.query(Issue).filter(Issue.id == issue_id).one()
        decision = preflight_issue(db, repo=repo, issue=issue, gh=_FakeGH(), our_logins={"me"})
        assert decision.ok is False
        assert decision.reason and decision.reason.startswith("preflight_repository_policy")
        db.refresh(repo)
        assert repo.paused is True
        assert repo.pause_reason and repo.pause_reason.startswith("repository_policy")
    finally:
        db.close()
