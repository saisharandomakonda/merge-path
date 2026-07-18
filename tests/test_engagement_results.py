"""Result snapshots and the result-only dashboard metrics."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.db.models import (
    Issue,
    IssueComment,
    IssueEngagementReply,
    IssueEngagementSnapshot,
    Repository,
    User,
)
from app.db.session import session_scope
from app.services.engagement_results import (
    record_engagement_snapshot,
    summarize_external_replies,
    sync_engagement_results_sync,
)
from app.services.github_client import GitHubClient


def _seed_repo(owner: str = "project") -> tuple[int, int]:
    db = session_scope()
    try:
        user = db.query(User).first()
        user.github_username = "mergepath-user"
        repo = Repository(
            user_id=user.id,
            upstream_url=f"https://github.com/{owner}/repo",
            upstream_owner=owner,
            upstream_name="repo",
            fork_url="https://github.com/mergepath-user/repo",
            fork_owner="mergepath-user",
            fork_name="repo",
            health_score=80,
            health_verdict="alive",
        )
        db.add(repo)
        db.commit()
        return user.id, repo.id
    finally:
        db.close()


def _seed_contact(
    repo_id: int,
    number: int,
    *,
    status: str = "commented",
    days_ago: int = 1,
) -> tuple[int, int]:
    db = session_scope()
    try:
        issue = Issue(
            repo_id=repo_id,
            github_number=number,
            title=f"Issue {number}",
            body="Reproduction details",
            github_state="open",
            github_url=f"https://github.com/project/repo/issues/{number}",
            eligibility_verdict="eligible",
            status=status,
        )
        db.add(issue)
        db.commit()
        posted_at = datetime.now(UTC) - timedelta(days=days_ago)
        comment = IssueComment(
            issue_id=issue.id,
            kind="first_contact",
            status="posted",
            posted_text="Grounded result",
            posted_url=f"https://github.com/project/repo/issues/{number}#issuecomment-{number}",
            github_comment_id=1000 + number,
            posted_at=posted_at,
        )
        db.add(comment)
        db.commit()
        return issue.id, comment.id
    finally:
        db.close()


def _github_comment(
    comment_id: int,
    login: str,
    association: str,
    *,
    hours_ago: int,
    user_type: str = "User",
) -> dict:
    return {
        "id": comment_id,
        "body": f"Reply from {login} with useful context.",
        "author_association": association,
        "created_at": (datetime.now(UTC) - timedelta(hours=hours_ago)).isoformat(),
        "html_url": f"https://github.com/project/repo/issues/1#issuecomment-{comment_id}",
        "user": {"login": login, "type": user_type},
    }


def test_summarize_external_replies_classifies_humans_bots_and_ours():
    first_at = datetime.now(UTC) - timedelta(days=2)
    comments = [
        _github_comment(10, "mergepath-user", "NONE", hours_ago=8),
        _github_comment(11, "mergepath-user", "NONE", hours_ago=7),
        _github_comment(12, "maintainer", "MEMBER", hours_ago=6),
        _github_comment(13, "contributor", "CONTRIBUTOR", hours_ago=5),
        _github_comment(14, "renovate[bot]", "NONE", hours_ago=4, user_type="Bot"),
        {
            "id": 15,
            "body": "Anonymous but still an external human response.",
            "author_association": "NONE",
            "created_at": (datetime.now(UTC) - timedelta(hours=3)).isoformat(),
        },
        {
            **_github_comment(16, "old-maintainer", "OWNER", hours_ago=72),
            "created_at": (first_at - timedelta(hours=1)).isoformat(),
        },
    ]

    summary = summarize_external_replies(
        first_contact_at=first_at,
        comments=comments,
        our_comment_ids={10},
        our_logins={"mergepath-user"},
    )

    assert summary.external_reply_count == 4
    assert summary.human_reply_count == 3
    assert summary.maintainer_reply_count == 1
    assert summary.contributor_reply_count == 2
    assert summary.bot_reply_count == 1
    assert summary.maintainer_logins == ("maintainer",)
    assert summary.contributor_logins == ("contributor",)
    assert summary.bot_logins == ("renovate[bot]",)
    assert summary.latest_reply_author is None
    assert summary.latest_reply_kind == "contributor"


def test_record_engagement_snapshot_upserts_in_place(tmp_env):
    _, repo_id = _seed_repo()
    issue_id, comment_id = _seed_contact(repo_id, 1)
    db = session_scope()
    try:
        issue = db.query(Issue).filter(Issue.id == issue_id).one()
        first_contact = db.query(IssueComment).filter(IssueComment.id == comment_id).one()
        record_engagement_snapshot(
            db,
            issue=issue,
            first_contact=first_contact,
            comments=[_github_comment(20, "maintainer", "OWNER", hours_ago=2)],
            our_comment_ids={first_contact.github_comment_id},
            our_logins={"mergepath-user"},
        )
        db.commit()
        record_engagement_snapshot(
            db,
            issue=issue,
            first_contact=first_contact,
            comments=[
                _github_comment(20, "maintainer", "OWNER", hours_ago=2),
                _github_comment(21, "dependabot[bot]", "NONE", hours_ago=1, user_type="Bot"),
            ],
            our_comment_ids={first_contact.github_comment_id},
            our_logins={"mergepath-user"},
        )
        db.commit()

        snapshots = db.query(IssueEngagementSnapshot).all()
        assert len(snapshots) == 1
        assert snapshots[0].external_reply_count == 2
        assert snapshots[0].maintainer_reply_count == 1
        assert snapshots[0].bot_reply_count == 1
        assert snapshots[0].latest_reply_kind == "bot"
    finally:
        db.close()


class _FakeGitHub:
    def __init__(self) -> None:
        self.calls: list[int] = []

    def list_issue_comments(self, _full_name: str, number: int) -> list[dict]:
        self.calls.append(number)
        return [_github_comment(8000 + number, "fresh-human", "NONE", hours_ago=1)]


def test_sync_prioritizes_unsynced_first_contacts(tmp_env, monkeypatch):
    _, repo_id = _seed_repo()
    existing_issue_id, existing_comment_id = _seed_contact(repo_id, 1)
    fresh_issue_id, _fresh_comment_id = _seed_contact(repo_id, 2)
    db = session_scope()
    try:
        existing = db.query(Issue).filter(Issue.id == existing_issue_id).one()
        first = db.query(IssueComment).filter(IssueComment.id == existing_comment_id).one()
        record_engagement_snapshot(
            db,
            issue=existing,
            first_contact=first,
            comments=[],
            our_comment_ids={first.github_comment_id},
            our_logins={"mergepath-user"},
        )
        db.commit()
    finally:
        db.close()

    fake = _FakeGitHub()
    monkeypatch.setattr(
        GitHubClient,
        "for_user",
        classmethod(lambda _cls, _user: fake),
    )
    result = sync_engagement_results_sync(batch_size=1)

    assert result == {"total": 2, "selected": 1, "synced": 1, "failed": 0}
    assert fake.calls == [2]
    db = session_scope()
    try:
        fresh = (
            db.query(IssueEngagementSnapshot)
            .filter(IssueEngagementSnapshot.issue_id == fresh_issue_id)
            .one()
        )
        assert fresh.human_reply_count == 1
    finally:
        db.close()


def _add_snapshot(
    issue_id: int,
    *,
    human: int = 0,
    maintainer: int = 0,
    contributor: int = 0,
    bot: int = 0,
    maintainers: list[str] | None = None,
    contributors: list[str] | None = None,
    bots: list[str] | None = None,
    signal: str | None = None,
    action: str = "none",
    mentions: int = 0,
    good: int = 0,
    negative: int = 0,
) -> None:
    db = session_scope()
    try:
        issue = db.query(Issue).filter(Issue.id == issue_id).one()
        first = (
            db.query(IssueComment)
            .filter(IssueComment.issue_id == issue_id, IssueComment.kind == "first_contact")
            .one()
        )
        latest = datetime.now(UTC) - timedelta(minutes=issue.github_number)
        db.add(
            IssueEngagementSnapshot(
                issue_id=issue_id,
                first_contact_at=first.posted_at,
                external_reply_count=human + bot,
                human_reply_count=human,
                maintainer_reply_count=maintainer,
                contributor_reply_count=contributor,
                bot_reply_count=bot,
                maintainer_logins=maintainers or [],
                contributor_logins=contributors or [],
                bot_logins=bots or [],
                mention_count=mentions,
                mentioner_logins=(maintainers or contributors or [])[:1] if mentions else [],
                good_signal_count=good,
                negative_signal_count=negative,
                action_required_count=1 if action != "none" else 0,
                latest_reply_at=latest if human + bot else None,
                latest_reply_url=(
                    f"https://github.com/project/repo/issues/{issue.github_number}#reply"
                    if human + bot
                    else None
                ),
                latest_reply_author=(maintainers or contributors or bots or [None])[0],
                latest_reply_kind=(
                    "maintainer" if maintainer else "contributor" if contributor else "bot" if bot else None
                ),
                latest_signal=signal,
                latest_action_required=action if signal else None,
                synced_at=datetime.now(UTC),
            )
        )
        if signal:
            kind = "maintainer" if maintainer else "contributor" if contributor else "bot"
            db.add(
                IssueEngagementReply(
                    issue_id=issue_id,
                    github_comment_id=50_000 + issue_id,
                    author_login=(maintainers or contributors or bots or [None])[0],
                    author_association="MEMBER" if maintainer else "NONE",
                    responder_kind=kind,
                    github_created_at=latest,
                    mentions_us=bool(mentions),
                    signal=signal,
                    signal_reason="test",
                    action_required=action,
                    classifier_version="rules-v1",
                    is_current=True,
                )
            )
        db.commit()
    finally:
        db.close()


def test_results_dashboard_reports_outcomes_not_effort(client):
    _, repo_id = _seed_repo()
    engaged, _ = _seed_contact(repo_id, 1, status="engaged")
    contributor, _ = _seed_contact(repo_id, 2)
    bot_only, _ = _seed_contact(repo_id, 3)
    declined, _ = _seed_contact(repo_id, 4, status="declined")
    stale, _ = _seed_contact(repo_id, 5, status="stale")
    awaiting, _ = _seed_contact(repo_id, 6)
    _pending, _ = _seed_contact(repo_id, 7)
    _old, _ = _seed_contact(repo_id, 8, days_ago=40)

    _add_snapshot(
        engaged,
        human=1,
        maintainer=1,
        bot=1,
        maintainers=["alice"],
        bots=["ci[bot]"],
        signal="explicit_go_ahead",
        action="open_pr",
        mentions=1,
        good=1,
    )
    _add_snapshot(
        contributor,
        human=2,
        contributor=2,
        contributors=["bob"],
        signal="contributor_context",
    )
    _add_snapshot(bot_only, bot=2, bots=["triage[bot]"], signal="bot")
    _add_snapshot(
        declined,
        human=1,
        maintainer=1,
        maintainers=["carol"],
        signal="rejected",
        action="stop",
        negative=1,
    )
    _add_snapshot(stale)
    _add_snapshot(awaiting)

    db = session_scope()
    try:
        db.add(
            IssueComment(
                issue_id=engaged,
                kind="discussion_reply",
                status="posted",
                posted_text="Our useful follow-up",
                posted_at=datetime.now(UTC),
            )
        )
        db.commit()
    finally:
        db.close()

    response = client.get("/api/v1/metrics/results?days=30")
    assert response.status_code == 200, response.text
    body = response.json()
    totals = body["totals"]
    assert totals["comments_posted"] == 8
    assert totals["first_contacts_posted"] == 7
    assert totals["followups_posted"] == 1
    assert totals["conversations_started"] == 4
    assert totals["human_engaged_comments"] == 3
    assert totals["maintainer_engaged_comments"] == 2
    assert totals["bot_only_comments"] == 1
    assert totals["human_replies"] == 4
    assert totals["bot_replies"] == 3
    assert totals["unique_maintainers"] == 2
    assert totals["unique_contributors"] == 1
    assert totals["unique_bots"] == 2
    assert body["sync"]["synced_first_contacts"] == 6
    assert body["sync"]["pending_first_contacts"] == 1
    assert body["outcomes"] == {
        "explicit_go_ahead": 1,
        "positive_feedback": 0,
        "needs_review": 0,
        "stop_signal": 1,
        "neutral_maintainer": 0,
        "contributor_only": 1,
        "bot_only": 1,
        "awaiting": 1,
        "stale": 1,
        "unsynced": 1,
    }
    assert totals["good_signals"] == 1
    assert totals["negative_signals"] == 1
    assert totals["mentions"] == 1
    assert totals["unique_mentioners"] == 1
    assert body["pull_requests"]["raised"] == 0
    assert body["pull_requests"]["ready_for_pr"] == 1
    assert body["needs_attention"][0]["latest_action_required"] in {"open_pr", "stop"}
    assert body["responders"]["maintainers"] == ["alice", "carol"]
    assert body["by_repo"][0]["conversations"] == 4
    assert len(body["recent"]) == 4
    assert len(body["bot_recent"]) == 2
    assert "runs" not in totals
    assert "issues_detected" not in totals

    all_time = client.get("/api/v1/metrics/results?days=0").json()
    assert all_time["totals"]["first_contacts_posted"] == 8


def test_results_dashboard_rejects_invalid_window(client):
    response = client.get("/api/v1/metrics/results?days=-1")
    assert response.status_code == 422


def test_bot_results_have_an_independent_recent_limit(client):
    _, repo_id = _seed_repo()
    bot_issue, _ = _seed_contact(repo_id, 100)
    _add_snapshot(bot_issue, bot=1, bots=["triage[bot]"])

    for number in range(1, 27):
        issue_id, _ = _seed_contact(repo_id, number)
        _add_snapshot(issue_id, human=1, contributor=1, contributors=[f"person-{number}"])

    body = client.get("/api/v1/metrics/results?days=30").json()

    assert len(body["recent"]) == 25
    assert all(row["issue_id"] != bot_issue for row in body["recent"])
    assert [row["issue_id"] for row in body["bot_recent"]] == [bot_issue]
