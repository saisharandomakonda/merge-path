"""Architecture ①: notifications become engagement signals, mentions first."""

from __future__ import annotations

from app.db.models import Issue, Repository, User
from app.services.event_ingress import (
    _cursor,
    _match_target,
    _sort_key,
    poll_event_ingress,
)


class _Client:
    def __init__(self, notifications):
        self._n = notifications
        self.since_used = None

    def list_notifications(self, *, since=None, per_page=50):
        self.since_used = since
        return self._n

    def get_authenticated_user(self):
        return {"login": "operator"}


def _tracked_issue(db, *, owner="upstream", name="proj", number=42):
    user = db.query(User).first()
    repo = Repository(
        user_id=user.id,
        upstream_url=f"https://github.com/{owner}/{name}",
        upstream_owner=owner,
        upstream_name=name,
        fork_url=f"https://github.com/operator/{name}",
        fork_owner="operator",
        fork_name=name,
    )
    db.add(repo)
    db.flush()
    issue = Issue(
        repo_id=repo.id,
        github_number=number,
        title="tracked",
        github_state="open",
        github_url=f"https://github.com/{owner}/{name}/issues/{number}",
    )
    db.add(issue)
    db.flush()
    return issue


def _note(url, reason="mention", updated="2026-07-26T10:00:00Z"):
    return {"reason": reason, "updated_at": updated, "subject": {"url": url, "title": "t"}}


def test_subject_url_resolves_to_tracked_issue(db):
    issue = _tracked_issue(db)
    matched = _match_target(db, "https://api.github.com/repos/upstream/proj/issues/42")
    assert matched is not None and matched[0] == "issue"
    found = matched[1]
    assert found is not None and found.id == issue.id


def test_untracked_subject_is_ignored(db):
    _tracked_issue(db)
    assert _match_target(db, "https://api.github.com/repos/other/repo/issues/9") is None
    assert _match_target(db, None) is None


def test_mentions_are_processed_before_subscriptions():
    mention = _note("u", reason="mention", updated="2026-07-26T09:00:00Z")
    subscribed = _note("u", reason="subscribed", updated="2026-07-26T11:00:00Z")
    ordered = sorted([subscribed, mention], key=_sort_key)
    assert ordered[0] is mention


def test_poll_processes_matched_issue_and_stores_cursor(db, monkeypatch):
    issue = _tracked_issue(db)
    seen = []
    monkeypatch.setattr(
        "app.services.engagement_poller.poll_one_issue",
        lambda _db, i, _gh, _logins: seen.append(i.id) or "ok",
    )
    client = _Client([
        _note("https://api.github.com/repos/upstream/proj/issues/42", updated="2026-07-26T12:00:00Z"),
        _note("https://api.github.com/repos/nope/nope/issues/1"),
    ])
    result = poll_event_ingress(db, client=client)
    assert result["fetched"] == 2
    assert result["matched"] == 1
    assert result["processed"] == 1
    assert result["untracked"] == 1
    assert seen == [issue.id]
    assert _cursor(db) == "2026-07-26T12:00:00Z"


def test_second_poll_uses_stored_cursor(db, monkeypatch):
    _tracked_issue(db)
    monkeypatch.setattr(
        "app.services.engagement_poller.poll_one_issue",
        lambda _db, _i, _gh, _l: "ok",
    )
    first = _Client([_note("https://api.github.com/repos/upstream/proj/issues/42",
                           updated="2026-07-26T12:00:00Z")])
    poll_event_ingress(db, client=first)
    second = _Client([])
    poll_event_ingress(db, client=second)
    assert second.since_used == "2026-07-26T12:00:00Z"
